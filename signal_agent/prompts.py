"""Prompt templates and the telemetry digest given to Llama 3.

The system prompt never changes between calls, so Ollama can reuse its evaluated prefix.
This matters on CPU, where prompt evaluation dominates each call's latency.
"""

from __future__ import annotations

from .config import Rules
from .plan import NetworkPlan, TlsTopology
from .scenarios import Scenario
from .simulate import Evaluation

SYSTEM_PROMPT = """You are a traffic signal engineer tuning fixed-time signal plans in a SUMO simulation.
Each turn you read telemetry and return JSON with a short "diagnosis" and 1 or 2 tool "calls".
A simulator then tests your change. It is kept only if the score falls and no new jam appears.

TOOLS
shift_green {tls, give_to, take_from, seconds}: the stage in give_to GAINS green and the stage in take_from LOSES it. Cycle is unchanged.
set_cycle {cycle}: set the cycle of ALL signals; greens scale proportionally.
set_offset {tls, offset}: shift when one signal's cycle starts.
set_phase_order {tls, order}: reorder a signal's stages, for example [1,0,2,3] makes left turns lead.
green_wave {direction, speed_mps}: set main-street offsets for "eastbound" or "westbound" platoons. Use speed 9 to 13.
finish {reason}: stop. Use only when nothing is left to try.

HOW TO READ THE TABLE
residual = vehicles still queued when that stage's green ended.
idle% = share of that stage's green with no queue.
need = NEEDS GREEN when a stage should gain green. spare = seconds that stage can safely give away.
Put a NEEDS GREEN stage in give_to. In take_from, put the stage with the LARGEST spare and a low residual.
seconds must not exceed that stage's spare. A stage with spare 0 can never be take_from.

STRATEGY
1. Fix the worst residual first: give it 3 to 8 seconds from the stage with the largest spare at that signal.
2. If most stages are idle and residuals are near 0, a shorter cycle reduces delay.
3. If many signals have residuals, a longer cycle adds capacity.
4. On a main street where signals are close together, try green_wave for the heavier direction.
5. Do not repeat a trial listed as rejected. Try a different signal, a different stage, or a smaller step.
Keep the diagnosis under 20 words and name the signal and stage.

EXAMPLE
{"diagnosis": "X stage 0 has residual 6; stage 2 has spare 12.", "calls": [{"tool": "shift_green", "tls": "X", "give_to": 0, "take_from": 2, "seconds": 5}]}"""


def signal_block(tid: str, plan: NetworkPlan, evaluation: Evaluation, topo: TlsTopology, rules: Rules) -> str:
    tp = plan.tls[tid]
    return stage_table(tid, tp, evaluation.stages[tid], topo, rules)


def stage_table(tid: str, tp, rows: list[dict], topo: TlsTopology, rules: Rules) -> str:
    lines = [f"Signal {tid} (offset {tp.offset}s). stage | movement | green | spare | queue | residual | idle% | need"]
    for i, stage in enumerate(tp.stages):
        row = rows[i]
        spare = max(0, stage.green - topo.min_green(stage.state, rules))
        need = "NEEDS GREEN" if row["residual"] >= 1.0 else "-"
        lines.append(
            f"{i} | {topo.stage_label(stage.state)} | {stage.green} | {spare} | "
            f"{row['queue']:.1f} | {row['residual']:.1f} | {row['idle_pct']:.0f} | {need}"
        )
    return "\n".join(lines)


def rank_signals(evaluation: Evaluation) -> list[str]:
    """Worst first, by residual queue and then by total queue."""

    def badness(tid: str) -> float:
        rows = evaluation.stages[tid]
        return 3.0 * sum(r["residual"] for r in rows) + sum(r["queue"] for r in rows)

    return sorted(evaluation.stages, key=badness, reverse=True)


def telemetry_digest(
    plan: NetworkPlan,
    evaluation: Evaluation,
    topology: dict[str, TlsTopology],
    scenario: Scenario,
    rules: Rules,
    history: list[dict],
    iteration: int,
    budget: int,
    feedback: str = "",
    max_signals: int = 2,
    max_history: int = 5,
) -> str:
    m = evaluation.metrics
    cycle = next(iter(plan.tls.values())).cycle
    parts = [
        f"Trial {iteration} of {budget}. Network: {scenario.name}, {len(plan.tls)} signal(s). Cycle {cycle}s, allowed {rules.min_cycle} to {rules.max_cycle}.",
        f"Current best score {evaluation.score:.1f}. Mean delay {m['mean_delay']:.1f} s/veh, worst origin {m['worst_origin_delay']:.1f} s/veh, spillback {m['spillback_pct']:.1f}%, teleports {m['teleports']:.1f}.",
    ]
    worst_origins = sorted(evaluation.origin_delay.items(), key=lambda kv: kv[1], reverse=True)[:3]
    parts.append("Slowest origins: " + ", ".join(f"{k} {v:.0f}s" for k, v in worst_origins))
    ranked = rank_signals(evaluation)
    for tid in ranked[:max_signals]:
        parts.append(signal_block(tid, plan, evaluation, topology[tid], rules))
    rest = ranked[max_signals:]
    if rest:
        parts.append("Other signals are less congested: " + ", ".join(rest))
    if len(scenario.corridor) > 1:
        parts.append("Main street, west to east: " + ", ".join(scenario.corridor))
    if history:
        lines = ["Recent trials:"]
        for h in history[-max_history:]:
            outcome = "accepted" if h["accepted"] else f"rejected ({h['reason']})"
            lines.append(f"- {h['action']}: {h.get('score_before', 0):.1f} -> {h.get('score', 0):.1f}, {outcome}")
        parts.append("\n".join(lines))
    untried = []
    tested = " ".join(h["action"] for h in history)
    if "set_cycle" not in tested:
        untried.append(f"set_cycle (try {max(rules.min_cycle, cycle - 15)} or {min(rules.max_cycle, cycle + 15)})")
    if len(scenario.corridor) > 1 and "green_wave" not in tested:
        untried.append("green_wave")
    if "set_phase_order" not in tested:
        untried.append("set_phase_order")
    if untried:
        parts.append("Not tried yet: " + ", ".join(untried))
    if feedback:
        parts.append(f"YOUR LAST RESPONSE WAS INVALID: {feedback}\nReturn a corrected response.")
    parts.append("Respond with JSON only.")
    return "\n\n".join(parts)


SUMMARY_SYSTEM = """You write plain-language summaries of traffic engineering results for city officials.
Use short sentences and no jargon. Use only numbers given in the facts, exactly as written.
Do not add numbers, causes, or recommendations that are not in the facts. Write at most 90 words."""
