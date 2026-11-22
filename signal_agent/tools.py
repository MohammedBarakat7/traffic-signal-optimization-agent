"""Typed tool calls: the only way any policy, Llama 3 included, can change a plan.

Pydantic rejects malformed calls, `apply_call` rejects impossible ones with a message the
LLM can act on, and `safety.validate_plan` runs on the result before anything is simulated.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

import sumolib
from pydantic import BaseModel, ConfigDict, Field

from .config import Rules
from .plan import NetworkPlan, Stage, TlsTopology, set_tls_cycle
from .scenarios import Scenario


class _Call(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ShiftGreen(_Call):
    """Move green seconds between two stages of one signal. The cycle length stays the same."""

    tool: Literal["shift_green"] = "shift_green"
    tls: str
    give_to: int = Field(ge=0, description="Stage that gains green")
    take_from: int = Field(ge=0, description="Stage that loses green")
    seconds: int = Field(ge=1, le=20)


class SetCycle(_Call):
    """Change the cycle length of every signal, scaling their greens proportionally."""

    tool: Literal["set_cycle"] = "set_cycle"
    cycle: int = Field(ge=20, le=300)


class SetOffset(_Call):
    """Set when one signal's cycle starts, relative to the network clock."""

    tool: Literal["set_offset"] = "set_offset"
    tls: str
    offset: int = Field(ge=0)


class SetPhaseOrder(_Call):
    """Reorder one signal's green stages. Change intervals are re-derived automatically."""

    tool: Literal["set_phase_order"] = "set_phase_order"
    tls: str
    order: list[int]


class GreenWave(_Call):
    """Set main-street offsets so a platoon meets consecutive greens in one direction."""

    tool: Literal["green_wave"] = "green_wave"
    direction: Literal["eastbound", "westbound"]
    speed_mps: float = Field(default=11.0, ge=5.0, le=16.0)


class Finish(_Call):
    """Stop optimizing and keep the best plan found."""

    tool: Literal["finish"] = "finish"
    reason: str = Field(default="", max_length=200)


ToolCall = Annotated[Union[ShiftGreen, SetCycle, SetOffset, SetPhaseOrder, GreenWave, Finish], Field(discriminator="tool")]


class AgentDecision(BaseModel):
    """A complete agent response: a diagnosis and the tool calls that act on it."""

    model_config = ConfigDict(extra="forbid")

    diagnosis: str = Field(default="", max_length=400)
    calls: list[ToolCall] = Field(min_length=1, max_length=3)


class ToolError(ValueError):
    """A well-formed call that cannot be applied. The message goes back to the LLM."""


def decision_schema(tls_ids: list[str], max_calls: int = 2) -> dict:
    """JSON schema passed to Ollama's constrained decoder, restricted to this network's signals."""
    tls = {"type": "string", "enum": sorted(tls_ids)}
    stage = {"type": "integer", "minimum": 0, "maximum": 7}
    variants = [
        {"tool": {"const": "shift_green"}, "tls": tls, "give_to": stage, "take_from": stage,
         "seconds": {"type": "integer", "minimum": 1, "maximum": 20}},
        {"tool": {"const": "set_cycle"}, "cycle": {"type": "integer", "minimum": 20, "maximum": 300}},
        {"tool": {"const": "set_offset"}, "tls": tls, "offset": {"type": "integer", "minimum": 0, "maximum": 299}},
        {"tool": {"const": "set_phase_order"}, "tls": tls, "order": {"type": "array", "items": stage, "minItems": 2, "maxItems": 8}},
        {"tool": {"const": "green_wave"}, "direction": {"enum": ["eastbound", "westbound"]},
         "speed_mps": {"type": "number", "minimum": 5, "maximum": 16}},
        {"tool": {"const": "finish"}, "reason": {"type": "string", "maxLength": 120}},
    ]
    items = [{"type": "object", "properties": v, "required": list(v)} for v in variants]
    return {
        "type": "object",
        "properties": {
            "diagnosis": {"type": "string", "maxLength": 240},
            "calls": {"type": "array", "minItems": 1, "maxItems": max_calls, "items": {"anyOf": items}},
        },
        "required": ["diagnosis", "calls"],
    }


def corridor_positions(scenario: Scenario, topology: dict[str, TlsTopology]) -> dict[str, float]:
    """Distance of each main-street signal from the first one, in meters."""
    if not scenario.corridor:
        return {}
    first = topology[scenario.corridor[0]].position
    return {t: abs(topology[t].position[0] - first[0]) for t in scenario.corridor}


def _main_through_start(plan_tls, topo: TlsTopology) -> int:
    """Cycle time when the first stage serving main-street through traffic turns green."""
    elapsed = 0
    for i, stage in enumerate(plan_tls.stages):
        served = {l.approach for l in topo.links if stage.state[l.index] == "G" and l.direction == "s"}
        if served & {"E", "W"}:
            return elapsed
        elapsed += stage.green + plan_tls._transition_time(i)
    return 0


def apply_call(
    plan: NetworkPlan,
    call,
    scenario: Scenario,
    topology: dict[str, TlsTopology],
    rules: Rules,
) -> NetworkPlan:
    """Return a new plan with the call applied, or raise ToolError."""
    tls = dict(plan.tls)

    def require_tls(tid: str):
        if tid not in tls:
            raise ToolError(f"unknown signal {tid!r}; valid signals are {sorted(tls)}")
        return tls[tid]

    if isinstance(call, ShiftGreen):
        tp = require_tls(call.tls)
        n = len(tp.stages)
        if call.take_from >= n or call.give_to >= n:
            raise ToolError(f"{call.tls} only has stages 0 to {n - 1}")
        if call.take_from == call.give_to:
            raise ToolError("give_to and take_from must differ")
        donor = tp.stages[call.take_from]
        floor = topology[call.tls].min_green(donor.state, rules)
        if donor.green - call.seconds < floor:
            raise ToolError(
                f"{call.tls} stage {call.take_from} has {donor.green}s and a safety minimum of {floor}s, "
                f"so at most {donor.green - floor}s can move"
            )
        receiver = tp.stages[call.give_to]
        if receiver.green + call.seconds > rules.max_green:
            raise ToolError(f"{call.tls} stage {call.give_to} would exceed the {rules.max_green}s max green")
        stages = list(tp.stages)
        stages[call.take_from] = Stage(state=donor.state, green=donor.green - call.seconds)
        stages[call.give_to] = Stage(state=receiver.state, green=receiver.green + call.seconds)
        tls[call.tls] = tp.model_copy(update={"stages": stages})

    elif isinstance(call, SetCycle):
        if not rules.min_cycle <= call.cycle <= rules.max_cycle:
            raise ToolError(f"cycle must be within [{rules.min_cycle}, {rules.max_cycle}]")
        for tid, tp in plan.tls.items():
            try:
                tls[tid] = set_tls_cycle(tp, topology[tid], call.cycle, rules)
            except ValueError as exc:
                raise ToolError(f"{tid} cannot run a {call.cycle}s cycle within its safety limits") from exc

    elif isinstance(call, SetOffset):
        tp = require_tls(call.tls)
        tls[call.tls] = tp.model_copy(update={"offset": call.offset % tp.cycle})

    elif isinstance(call, SetPhaseOrder):
        tp = require_tls(call.tls)
        if sorted(call.order) != list(range(len(tp.stages))):
            raise ToolError(f"order must be a permutation of 0..{len(tp.stages) - 1}, got {call.order}")
        tls[call.tls] = tp.model_copy(update={"stages": [tp.stages[i] for i in call.order]})

    elif isinstance(call, GreenWave):
        positions = corridor_positions(scenario, topology)
        if len(positions) < 2:
            raise ToolError("green_wave needs at least two signals along the main street")
        span = max(positions.values())
        for tid, x in positions.items():
            tp = tls[tid]
            travel = (x if call.direction == "eastbound" else span - x) / call.speed_mps
            start = _main_through_start(tp, topology[tid])
            tls[tid] = tp.model_copy(update={"offset": int(round(travel - start)) % tp.cycle})

    elif isinstance(call, Finish):
        return plan
    else:  # pragma: no cover
        raise ToolError(f"unsupported call {call!r}")

    return plan.model_copy(update={"tls": tls})


def describe(call) -> str:
    """Short one-line form of a call, for logs and for the LLM's trial history."""
    if isinstance(call, ShiftGreen):
        return f"shift_green({call.tls},give_to={call.give_to},take_from={call.take_from},{call.seconds}s)"
    if isinstance(call, SetCycle):
        return f"set_cycle({call.cycle})"
    if isinstance(call, SetOffset):
        return f"set_offset({call.tls},{call.offset})"
    if isinstance(call, SetPhaseOrder):
        return f"set_phase_order({call.tls},{call.order})"
    if isinstance(call, GreenWave):
        return f"green_wave({call.direction},{call.speed_mps:g})"
    if isinstance(call, Finish):
        return "finish"
    return repr(call)
