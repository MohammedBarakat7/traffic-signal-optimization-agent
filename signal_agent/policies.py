"""Decision policies. All share one action space, so comparisons between them are fair.

llama  : Llama 3 reads the telemetry digest and chooses every action, with rules as a fallback.
llama_pure : the same, with no fallback, to measure what the model achieves alone.
hybrid : the rule policy runs until progress stalls, then Llama 3 steps in.
rule   : hand-written engineering heuristics with no LLM (the control for LLM value).
random : random valid tool calls (the lower-bound control).
"""

from __future__ import annotations

import json
import random as _random
from dataclasses import dataclass, field

from pydantic import TypeAdapter, ValidationError

from .config import LLMConfig, Rules
from .llm import LLMClient, LLMError
from .plan import NetworkPlan, TlsTopology
from .prompts import SYSTEM_PROMPT, rank_signals, telemetry_digest
from .safety import validate_plan
from .scenarios import Scenario
from .simulate import Evaluation
from .tools import (
    AgentDecision, Finish, GreenWave, SetCycle, SetOffset, SetPhaseOrder, ShiftGreen, ToolError,
    apply_call, decision_schema, describe,
)


@dataclass
class Context:
    plan: NetworkPlan
    evaluation: Evaluation
    scenario: Scenario
    topology: dict[str, TlsTopology]
    rules: Rules
    reference: NetworkPlan
    history: list[dict]
    iteration: int
    budget: int
    tried: set[str] = field(default_factory=set)  # candidate signatures tested since the last acceptance
    stall: int = 0  # consecutive rejected trials


@dataclass
class Proposal:
    candidate: NetworkPlan | None
    action: str
    diagnosis: str
    source: str
    finish: bool = False
    invalid_attempts: int = 0
    errors: list[str] = field(default_factory=list)
    llm_latency_s: float = 0.0
    llm_tokens: int = 0


def build_candidate(ctx: Context, calls: list) -> tuple[NetworkPlan, str]:
    """Apply calls and run the safety validator. Raises ToolError with an LLM-readable reason."""
    plan = ctx.plan
    for call in calls:
        plan = apply_call(plan, call, ctx.scenario, ctx.topology, ctx.rules)
    problems = validate_plan(plan, ctx.topology, ctx.rules, ctx.reference)
    if problems:
        raise ToolError("; ".join(str(p) for p in problems[:3]))
    return plan, " + ".join(describe(c) for c in calls)


class Policy:
    name = "policy"

    def propose(self, ctx: Context) -> Proposal:  # pragma: no cover
        raise NotImplementedError


class RulePolicy(Policy):
    """Engineering heuristics: move green toward residual queues and away from idle stages."""

    name = "rule"

    def __init__(self, min_residual: float = 0.3):
        self.min_residual = min_residual

    def _shift_candidates(self, ctx: Context) -> list[tuple[list, str]]:
        ev, plan = ctx.evaluation, ctx.plan
        scored: list[tuple[float, tuple, list, str]] = []
        for tid in rank_signals(ev):
            rows = ev.stages[tid]
            tp = plan.tls[tid]
            topo = ctx.topology[tid]
            for r_i, receiver in enumerate(rows):
                if receiver["residual"] < self.min_residual:
                    continue
                pressure = receiver["residual"] + 0.05 * receiver["queue"]
                for d_i, donor in enumerate(rows):
                    if d_i == r_i:
                        continue
                    slack = tp.stages[d_i].green - topo.min_green(tp.stages[d_i].state, ctx.rules)
                    relief = donor["idle_pct"] / 100.0 - 0.2 * donor["residual"]
                    if relief <= 0:
                        continue
                    for step in (8, 4, 2):
                        if step <= slack:
                            call = ShiftGreen(tls=tid, give_to=r_i, take_from=d_i, seconds=step)
                            why = f"{tid} stage {r_i} has residual {receiver['residual']:.1f}; stage {d_i} is {donor['idle_pct']:.0f}% idle"
                            scored.append((pressure * relief * (1.0 + step / 16.0), (tid, r_i, d_i), [call], why))
        scored.sort(key=lambda c: c[0], reverse=True)
        # Try each distinct signal and stage pair once before refining step sizes.
        first, rest, seen = [], [], set()
        for _, pair, calls, why in scored:
            (rest if pair in seen else first).append((calls, why))
            seen.add(pair)
        return first + rest

    def _global_candidates(self, ctx: Context) -> list[tuple[list, str]]:
        ev, plan = ctx.evaluation, ctx.plan
        total_residual = sum(r["residual"] for rows in ev.stages.values() for r in rows)
        stages = max(1, sum(len(rows) for rows in ev.stages.values()))
        mean_idle = sum(r["idle_pct"] for rows in ev.stages.values() for r in rows) / stages
        cycle = next(iter(plan.tls.values())).cycle
        preferred = -1 if total_residual / stages < 0.5 and mean_idle > 50 else 1
        why = f"mean idle {mean_idle:.0f}%, mean residual {total_residual / stages:.1f}"

        def cycle_move(direction: int, delta: int) -> list[tuple[list, str]]:
            target = cycle + direction * delta
            if ctx.rules.min_cycle <= target <= ctx.rules.max_cycle:
                return [([SetCycle(cycle=target)], f"{why}: {'shorten' if direction < 0 else 'lengthen'} the cycle")]
            return []

        def wave(direction: str, speed: float) -> list[tuple[list, str]]:
            if len(ctx.scenario.corridor) < 2:
                return []
            return [([GreenWave(direction=direction, speed_mps=speed)], f"coordinate the main street {direction}")]

        return (
            cycle_move(preferred, 10) + wave("eastbound", 11.0) + cycle_move(-preferred, 10)
            + wave("westbound", 11.0) + cycle_move(preferred, 5) + wave("eastbound", 9.0)
            + cycle_move(-preferred, 5) + wave("westbound", 9.0) + cycle_move(preferred, 20)
            + wave("eastbound", 13.0) + wave("westbound", 13.0) + cycle_move(-preferred, 20)
        )

    def _candidates(self, ctx: Context) -> list[tuple[list, str]]:
        """Alternate local green shifts with network-wide moves, so neither crowds out the other."""
        shifts, globals_ = self._shift_candidates(ctx), self._global_candidates(ctx)
        out: list[tuple[list, str]] = []
        for i in range(max(len(shifts), len(globals_))):
            out.extend(shifts[i:i + 1])
            out.extend(globals_[i:i + 1])
        return out

    def propose(self, ctx: Context) -> Proposal:
        for calls, why in self._candidates(ctx):
            try:
                candidate, action = build_candidate(ctx, calls)
            except ToolError:
                continue
            if candidate.signature() in ctx.tried or candidate.signature() == ctx.plan.signature():
                continue
            return Proposal(candidate, action, why, "rule")
        return Proposal(None, "finish", "no untried heuristic moves left", "rule", finish=True)


class RandomPolicy(Policy):
    """Random valid tool calls."""

    name = "random"

    def __init__(self, seed: int = 0):
        self.rng = _random.Random(seed)

    def _call(self, ctx: Context):
        rng = self.rng
        tid = rng.choice(sorted(ctx.plan.tls))
        tp = ctx.plan.tls[tid]
        kind = rng.random()
        if kind < 0.6:
            a, b = rng.sample(range(len(tp.stages)), 2)
            return ShiftGreen(tls=tid, give_to=a, take_from=b, seconds=rng.choice([2, 4, 8]))
        if kind < 0.75:
            return SetCycle(cycle=rng.randrange(ctx.rules.min_cycle, ctx.rules.max_cycle, 5))
        if kind < 0.9:
            return SetOffset(tls=tid, offset=rng.randrange(tp.cycle))
        order = list(range(len(tp.stages)))
        rng.shuffle(order)
        return SetPhaseOrder(tls=tid, order=order)

    def propose(self, ctx: Context) -> Proposal:
        for _ in range(200):
            try:
                candidate, action = build_candidate(ctx, [self._call(ctx)])
            except ToolError:
                continue
            if candidate.signature() not in ctx.tried and candidate.signature() != ctx.plan.signature():
                return Proposal(candidate, action, "random move", "random")
        return Proposal(None, "finish", "no valid random move found", "random", finish=True)


_DECISION = TypeAdapter(AgentDecision)


class LlamaPolicy(Policy):
    """Llama 3 picks each action. Invalid output is fed back and retried, then falls back."""

    name = "llama"

    def __init__(
        self,
        client: LLMClient,
        config: LLMConfig | None = None,
        seed: int = 0,
        fallback: Policy | None = None,
        use_fallback: bool = True,
    ):
        self.client = client
        self.config = config or LLMConfig()
        self.seed = seed
        self.fallback = fallback or RulePolicy()
        self.use_fallback = use_fallback
        if not use_fallback:
            self.name = "llama_pure"

    def propose(self, ctx: Context) -> Proposal:
        schema = decision_schema(sorted(ctx.plan.tls))
        feedback = ""
        errors: list[str] = []
        latency = 0.0
        tokens = 0
        diagnosis = ""
        for attempt in range(self.config.max_retries + 1):
            user = telemetry_digest(
                ctx.plan, ctx.evaluation, ctx.topology, ctx.scenario, ctx.rules,
                ctx.history, ctx.iteration, ctx.budget, feedback,
            )
            try:
                # A stuck model repeats itself at low temperature, so each retry samples more widely.
                reply = self.client.chat(
                    SYSTEM_PROMPT, user, schema,
                    seed=self.seed + ctx.iteration * 10 + attempt,
                    temperature=self.config.temperature + 0.4 * attempt,
                )
            except LLMError as exc:
                errors.append(f"llm_error: {exc}")
                break
            latency += reply.latency_s
            tokens += reply.prompt_tokens + reply.output_tokens
            try:
                decision = _DECISION.validate_python(json.loads(reply.text))
            except (json.JSONDecodeError, ValidationError) as exc:
                feedback = f"output did not match the schema: {str(exc).splitlines()[0][:160]}"
                errors.append(f"schema: {feedback}")
                continue
            diagnosis = decision.diagnosis
            if any(isinstance(c, Finish) for c in decision.calls):
                if ctx.iteration * 2 < ctx.budget:
                    feedback = "finish is not allowed in the first half of the budget. Propose a change."
                    errors.append("premature_finish")
                    continue
                return Proposal(None, "finish", diagnosis, "llama", True, attempt, errors, latency, tokens)
            try:
                candidate, action = build_candidate(ctx, decision.calls)
            except ToolError as exc:
                feedback = f"tool call rejected: {exc}"
                errors.append(f"tool: {exc}")
                continue
            if candidate.signature() == ctx.plan.signature():
                feedback = "that call does not change the plan."
                errors.append("no_op")
                continue
            if candidate.signature() in ctx.tried:
                feedback = f"{action} was already tried and rejected. Try something different."
                errors.append("repeat")
                continue
            return Proposal(candidate, action, diagnosis, "llama", False, attempt, errors, latency, tokens)
        if not self.use_fallback:
            return Proposal(None, "no_action", diagnosis, "llama", False, len(errors), errors, latency, tokens)
        # The model could not give a usable action, so use the deterministic policy for this step.
        fallback = self.fallback.propose(ctx)
        fallback.source = "llama_fallback"
        fallback.invalid_attempts = len(errors)
        fallback.errors = errors
        fallback.llm_latency_s = latency
        fallback.llm_tokens = tokens
        return fallback


class HybridPolicy(Policy):
    """Run the fast rule policy, and consult Llama 3 only after `patience` straight rejections."""

    name = "hybrid"

    def __init__(self, llama: LlamaPolicy, rule: Policy | None = None, patience: int = 3):
        self.llama = llama
        self.rule = rule or RulePolicy()
        self.patience = patience

    def propose(self, ctx: Context) -> Proposal:
        if ctx.stall >= self.patience:
            return self.llama.propose(ctx)
        return self.rule.propose(ctx)
