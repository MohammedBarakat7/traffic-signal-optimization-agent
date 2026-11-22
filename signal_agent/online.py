"""Live control: re-time signals through TraCI while the simulation is running.

Every `interval` seconds the controller reads the telemetry window and asks a policy for
green shifts. Each change passes the safety validator, then takes effect when that signal
next starts its cycle. Only cycle-preserving shifts are allowed, so coordination holds.

The live layer has no simulator to check its moves against, so it is deliberately limited. It
stays within MAX_DEVIATION of the tuned plan and drifts back once pressure clears. An earlier,
unbounded version took main-street green during a quiet period and was then caught by a surge.
"""

from __future__ import annotations

import json

from pydantic import ValidationError

from .config import Rules
from .llm import LLMClient, LLMError
from .plan import NetworkPlan, TlsTopology
from .prompts import stage_table
from .safety import validate_plan
from .scenarios import Scenario
from .simulate import StepHook, TelemetryEngine
from .tools import AgentDecision, ShiftGreen, ToolError, apply_call, describe

MAX_DEVIATION = 10  # s a stage may move away from the tuned plan
MIN_OVERFLOW = 2.0  # residual queue that justifies a live change
DONOR_QUEUE_RATIO = 0.5  # a donor stage's queue must be below this share of the receiver's
CALM_RESIDUAL = 1.0  # below this at every stage, the signal starts returning to its tuned plan

ONLINE_SYSTEM = """You re-time traffic signals live during an incident or a demand surge.
Every 5 minutes you see each signal's last-5-minute telemetry. Return JSON with a short "diagnosis" and 1 or 2 shift_green calls.
shift_green {tool, tls, give_to, take_from, seconds}: the stage in give_to GAINS green and the stage in take_from LOSES it.
Put a NEEDS GREEN stage in give_to. In take_from, put the stage with the LARGEST spare. seconds must not exceed its spare. Move 3 to 10 seconds.
No stage may end up more than 10 seconds away from its starting green.
Keep the diagnosis under 20 words.

EXAMPLE
{"diagnosis": "X stage 0 has residual 6; stage 2 has spare 12.", "calls": [{"tool": "shift_green", "tls": "X", "give_to": 0, "take_from": 2, "seconds": 5}]}"""


def online_schema(tls_ids: list[str]) -> dict:
    stage = {"type": "integer", "minimum": 0, "maximum": 7}
    item = {
        "type": "object",
        "properties": {
            "tool": {"const": "shift_green"},
            "tls": {"type": "string", "enum": sorted(tls_ids)},
            "give_to": stage,
            "take_from": stage,
            "seconds": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        "required": ["tool", "tls", "give_to", "take_from", "seconds"],
    }
    return {
        "type": "object",
        "properties": {
            "diagnosis": {"type": "string", "maxLength": 200},
            "calls": {"type": "array", "minItems": 1, "maxItems": 2, "items": item},
        },
        "required": ["diagnosis", "calls"],
    }


def within_bound(plan: NetworkPlan, base: NetworkPlan, tid: str) -> bool:
    return all(
        abs(a.green - b.green) <= MAX_DEVIATION
        for a, b in zip(plan.tls[tid].stages, base.tls[tid].stages)
    )


def relax_shifts(plan: NetworkPlan, base: NetworkPlan, table: dict[str, list[dict]], skip: set[str] = frozenset(), step: int = 5) -> list[ShiftGreen]:
    """Walk calm signals back toward their tuned plan."""
    calls = []
    for tid, rows in table.items():
        if tid in skip or any(r["residual"] >= CALM_RESIDUAL for r in rows):
            continue
        gaps = [a.green - b.green for a, b in zip(plan.tls[tid].stages, base.tls[tid].stages)]
        if not any(gaps):
            continue
        over, under = gaps.index(max(gaps)), gaps.index(min(gaps))
        calls.append(ShiftGreen(tls=tid, give_to=under, take_from=over, seconds=min(step, gaps[over], -gaps[under])))
    return calls


def rule_shifts(
    plan: NetworkPlan,
    base: NetworkPlan,
    table: dict[str, list[dict]],
    topology: dict[str, TlsTopology],
    rules: Rules,
    step: int = 5,
) -> list[ShiftGreen]:
    """Respond to real overflow by borrowing from a stage with a much shorter queue."""
    calls = []
    for tid, rows in table.items():
        tp, bp = plan.tls[tid], base.tls[tid]
        receiver = max(range(len(rows)), key=lambda i: rows[i]["residual"])
        if rows[receiver]["residual"] < MIN_OVERFLOW:
            continue
        room = bp.stages[receiver].green + MAX_DEVIATION - tp.stages[receiver].green
        donors = {}
        for i, row in enumerate(rows):
            if i == receiver or row["queue"] >= DONOR_QUEUE_RATIO * rows[receiver]["queue"] or row["idle_pct"] < 50:
                continue
            lowest = max(topology[tid].min_green(tp.stages[i].state, rules), bp.stages[i].green - MAX_DEVIATION)
            if tp.stages[i].green - lowest >= 2:
                donors[i] = tp.stages[i].green - lowest
        if room < 2 or not donors:
            continue
        donor = max(donors, key=lambda i: rows[i]["idle_pct"])
        calls.append(ShiftGreen(tls=tid, give_to=receiver, take_from=donor, seconds=min(step, room, donors[donor])))
    return calls + relax_shifts(plan, base, table)


class OnlineController(StepHook):
    """Periodically decide and apply green shifts through the TraCI signal driver."""

    def __init__(
        self,
        plan: NetworkPlan,
        scenario: Scenario,
        topology: dict[str, TlsTopology],
        rules: Rules,
        client: LLMClient | None = None,
        interval: int = 300,
        last_decision: int = 3600,
        seed: int = 0,
    ):
        self.plan = plan  # the latest decision
        self.running = dict(plan.tls)  # what each signal is actually running; changes wait for its cycle start
        self.reference = plan
        self.scenario = scenario
        self.topology = topology
        self.rules = rules
        self.client = client
        self.interval = interval
        self.last_decision = last_decision
        self.seed = seed
        self.pending: dict[str, bool] = {}
        self.log: list[dict] = []
        self._window = None

    def on_step(self, conn, t: int, telemetry: TelemetryEngine) -> None:
        if self._window is None:
            self._window = _Window(telemetry)
        self._window.observe(conn, t, telemetry)
        if t % self.interval == 0 and t <= self.last_decision:
            self._decide(t, telemetry)
        if self.pending:
            self._apply_pending(conn, telemetry)

    def _decide(self, t: int, telemetry: TelemetryEngine) -> None:
        table = self._window.table()
        self._window.reset()
        entry: dict = {"t": t, "source": "llama" if self.client else "rule", "diagnosis": "", "actions": [], "errors": []}
        if self.client is None:
            calls = rule_shifts(self.plan, self.reference, table, self.topology, self.rules)
        else:
            calls, entry = self._ask_llm(t, table, entry)
            calls = list(calls) + relax_shifts(self.plan, self.reference, table, {c.tls for c in calls})
        new_plan = self.plan
        for call in calls:
            try:
                candidate = apply_call(new_plan, call, self.scenario, self.topology, self.rules)
            except ToolError as exc:
                entry["errors"].append(str(exc))
                continue
            if validate_plan(candidate, self.topology, self.rules, self.reference):
                entry["errors"].append(f"unsafe: {describe(call)}")
                continue
            if not within_bound(candidate, self.reference, call.tls):
                entry["errors"].append(f"beyond the {MAX_DEVIATION}s bound: {describe(call)}")
                continue
            new_plan = candidate
            entry["actions"].append(describe(call))
            self.pending[call.tls] = True
        self.plan = new_plan
        self.log.append(entry)

    def _ask_llm(self, t: int, table: dict[str, list[dict]], entry: dict) -> tuple[list, dict]:
        order = sorted(table, key=lambda k: sum(r["residual"] for r in table[k]) * 3 + sum(r["queue"] for r in table[k]), reverse=True)
        blocks = [stage_table(k, self.plan.tls[k], table[k], self.topology[k], self.rules) for k in order[:2]]
        user = f"Time {t}s. Worst signals first.\n\n" + "\n\n".join(blocks) + "\n\nRespond with JSON only."
        feedback = ""
        for attempt in range(3):
            try:
                reply = self.client.chat(ONLINE_SYSTEM, user + feedback, online_schema(sorted(table)), seed=self.seed + t + attempt, temperature=0.2 + 0.4 * attempt)
            except LLMError as exc:
                entry["errors"].append(f"llm_error: {exc}")
                break
            try:
                decision = AgentDecision.model_validate(json.loads(reply.text))
            except (json.JSONDecodeError, ValidationError) as exc:
                feedback = f"\n\nYour last response was invalid: {str(exc).splitlines()[0][:120]}"
                entry["errors"].append("schema")
                continue
            entry["diagnosis"] = decision.diagnosis
            return decision.calls, entry
        # Keep control safe and useful even if the model is unavailable.
        entry["source"] = "rule_fallback"
        return rule_shifts(self.plan, self.reference, table, self.topology, self.rules), entry

    def _apply_pending(self, conn, telemetry: TelemetryEngine) -> None:
        for tid in list(self.pending):
            if conn.trafficlight.getPhase(tid) != 0:
                continue
            tp = self.plan.tls[tid]
            remaining = max(0.0, conn.trafficlight.getNextSwitch(tid) - conn.simulation.getTime())
            elapsed = max(0.0, self.running[tid].stages[0].green - remaining)
            new_remaining = tp.stages[0].green - elapsed
            if new_remaining < 1.0:
                # The new first stage would already be over, so wait for the next cycle start.
                continue
            phases = [conn.trafficlight.Phase(p.duration, p.state) for p in tp.phases()]
            conn.trafficlight.setProgramLogic(tid, conn.trafficlight.Logic("agent", 0, 0, phases))
            # Keep the signal on its coordinated clock when the first stage's length changes.
            conn.trafficlight.setPhaseDuration(tid, new_remaining)
            self.running[tid] = tp
            del self.pending[tid]


class _Window:
    """Stage statistics for the most recent decision interval."""

    def __init__(self, telemetry: TelemetryEngine):
        self.telemetry = telemetry
        self.reset()

    def reset(self) -> None:
        self.stats = {
            tid: [{"queue_sum": 0.0, "n": 0, "active_n": 0, "idle_n": 0, "residual_sum": 0.0, "residual_n": 0} for _ in tp.stages]
            for tid, tp in self.telemetry.plan.tls.items()
        }
        self.last = dict(self.telemetry.last_phase)

    def observe(self, conn, t: int, telemetry: TelemetryEngine) -> None:
        sampling = t % 5 == 0
        for tid in telemetry.plan.tls:
            mapping = telemetry.phase_stage[tid]
            phase = conn.trafficlight.getPhase(tid)
            current = mapping[phase] if phase < len(mapping) else None
            previous = self.last.get(tid, phase)
            prev_stage = mapping[previous] if previous < len(mapping) else None
            if prev_stage is not None and phase != previous:
                s = self.stats[tid][prev_stage]
                s["residual_sum"] += sum(conn.lane.getLastStepHaltingNumber(l) for l in telemetry.stage_lanes[tid][prev_stage])
                s["residual_n"] += 1
            self.last[tid] = phase
            if sampling:
                for i, lanes in enumerate(telemetry.stage_lanes[tid]):
                    q = sum(telemetry.halting.get(l, 0) for l in lanes)
                    s = self.stats[tid][i]
                    s["queue_sum"] += q
                    s["n"] += 1
                    if current == i:
                        s["active_n"] += 1
                        s["idle_n"] += q == 0

    def table(self) -> dict[str, list[dict]]:
        out = {}
        for tid, stages in self.stats.items():
            out[tid] = [
                {
                    "stage": i,
                    "queue": s["queue_sum"] / max(1, s["n"]),
                    "residual": s["residual_sum"] / max(1, s["residual_n"]),
                    "idle_pct": 100.0 * s["idle_n"] / max(1, s["active_n"]),
                }
                for i, s in enumerate(stages)
            ]
        return out
