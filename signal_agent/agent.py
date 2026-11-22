"""The closed loop: simulate, read telemetry, diagnose, update the signals, and re-simulate."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from .config import Gate, Rules, Settings
from .plan import NetworkPlan, TlsTopology, read_topology
from .policies import Context, Policy
from .safety import assert_safe
from .scenarios import Scenario
from .simulate import Evaluation, Evaluator

log = logging.getLogger(__name__)


def gate_check(candidate: Evaluation, incumbent: Evaluation, gate: Gate) -> tuple[bool, str]:
    """Accept only a real improvement that creates no new jam elsewhere in the network."""
    if candidate.score > incumbent.score - gate.min_improvement:
        return False, "no improvement"
    c, i = candidate.metrics, incumbent.metrics
    if c["teleports"] > i["teleports"] + gate.max_teleport_rise:
        return False, "more teleports (gridlock)"
    if c["spillback_pct"] > i["spillback_pct"] + gate.max_spillback_rise:
        return False, "more spillback"
    if c["worst_origin_delay"] > i["worst_origin_delay"] * (1 + gate.max_worst_origin_rise):
        return False, "worse for the slowest origin"
    if c["insertion_backlog"] > i["insertion_backlog"]:
        return False, "vehicles left waiting to enter"
    return True, "accepted"


def _gain_by_source(accepted: list[dict]) -> dict[str, float]:
    """Score improvement credited to whichever policy proposed each accepted move."""
    out: dict[str, float] = {}
    for h in accepted:
        out[h["source"]] = out.get(h["source"], 0.0) + h["score_before"] - h["score"]
    return {k: round(v, 2) for k, v in out.items()}


@dataclass
class RunResult:
    scenario: str
    policy: str
    start_plan: NetworkPlan
    best_plan: NetworkPlan
    start_score: float
    best_score: float
    best_metrics: dict
    history: list[dict]
    sim_runs: int
    stopped: str

    def summary(self) -> dict:
        accepted = [h for h in self.history if h["accepted"]]
        return {
            "scenario": self.scenario,
            "policy": self.policy,
            "start_score": round(self.start_score, 2),
            "best_score": round(self.best_score, 2),
            "gain_pct": round(100 * (self.start_score - self.best_score) / max(self.start_score, 1e-9), 2),
            "trials": len(self.history),
            "accepted": len(accepted),
            "invalid_attempts": sum(h.get("invalid_attempts", 0) for h in self.history),
            "llm_trials": sum(1 for h in self.history if "llama" in h.get("source", "")),
            "llm_accepted": sum(1 for h in accepted if h.get("source") == "llama"),
            "no_action": sum(1 for h in self.history if h.get("action") == "no_action"),
            "gain_by_source": _gain_by_source(accepted),
            "fallbacks": sum(1 for h in self.history if h.get("source", "").endswith("_fallback")),
            "llm_latency_s": round(sum(h.get("llm_latency_s", 0.0) for h in self.history), 1),
            "sim_runs": self.sim_runs,
            "stopped": self.stopped,
        }

    def save(self, folder: str | Path, tag: str = "") -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{self.scenario}_{self.policy}{tag}"
        self.best_plan.to_json(folder / f"{stem}.plan.json")
        (folder / f"{stem}.run.json").write_text(
            json.dumps({"summary": self.summary(), "best_metrics": self.best_metrics, "history": self.history}, indent=1),
            encoding="utf-8",
        )
        return folder / f"{stem}.run.json"


def optimize(
    scenario: Scenario,
    start: NetworkPlan,
    policy: Policy,
    settings: Settings,
    budget: int,
    evaluator: Evaluator | None = None,
    reference: NetworkPlan | None = None,
) -> RunResult:
    """Run the closed loop for up to `budget` simulated candidates, on training seeds only."""
    topology: dict[str, TlsTopology] = read_topology(scenario.net)
    rules: Rules = settings.rules
    seeds = settings.seeds.train
    evaluator = evaluator or Evaluator(scenario, settings.objective, settings.workers)
    reference = reference or start
    assert_safe(start, topology, rules, reference)

    incumbent = evaluator.evaluate(start, seeds)
    first_score = incumbent.score
    runs_before = evaluator.sim_runs
    history: list[dict] = []
    tried: set[str] = set()
    stall = 0
    stopped = "budget"

    for iteration in range(1, budget + 1):
        ctx = Context(
            plan=incumbent.plan, evaluation=incumbent, scenario=scenario, topology=topology, rules=rules,
            reference=reference, history=history, iteration=iteration, budget=budget, tried=tried, stall=stall,
        )
        proposal = policy.propose(ctx)
        record = {
            "iteration": iteration,
            "source": proposal.source,
            "action": proposal.action,
            "diagnosis": proposal.diagnosis,
            "invalid_attempts": proposal.invalid_attempts,
            "errors": proposal.errors,
            "llm_latency_s": round(proposal.llm_latency_s, 2),
            "llm_tokens": proposal.llm_tokens,
            "score_before": incumbent.score,
        }
        if proposal.finish:
            record.update(accepted=False, reason="finish", score=incumbent.score)
            history.append(record)
            stopped = f"finish by {proposal.source}"
            break
        if proposal.candidate is None:
            record.update(accepted=False, reason="no valid action", score=incumbent.score)
            history.append(record)
            stall += 1
            continue
        # The final checkpoint: nothing unsafe is simulated, whatever produced it.
        assert_safe(proposal.candidate, topology, rules, reference)
        trial = evaluator.evaluate(proposal.candidate, seeds)
        accepted, reason = gate_check(trial, incumbent, settings.gate)
        record.update(
            accepted=accepted, reason=reason, score=trial.score, mean_delay=trial.metrics["mean_delay"],
            worst_origin=trial.metrics["worst_origin_delay"], spillback=trial.metrics["spillback_pct"],
            cycle=next(iter(proposal.candidate.tls.values())).cycle,
        )
        history.append(record)
        log.info(
            "%s/%s %d/%d %s: %s %.2f -> %.2f %s",
            scenario.name, policy.name, iteration, budget, proposal.source, proposal.action,
            incumbent.score, trial.score, reason,
        )
        if accepted:
            incumbent = trial
            tried = set()
            stall = 0
        else:
            tried.add(proposal.candidate.signature())
            stall += 1

    best = incumbent.plan.model_copy(update={"name": f"{scenario.name}_{policy.name}"})
    return RunResult(
        scenario=scenario.name, policy=policy.name, start_plan=start, best_plan=best, start_score=first_score,
        best_score=incumbent.score, best_metrics=incumbent.metrics, history=history,
        sim_runs=evaluator.sim_runs - runs_before, stopped=stopped,
    )
