"""Experiment pipeline. Every step saves its result and skips itself if already done.

pilot    : small tests answering the proposal's open questions, on the corridor.
optimize : run the selected methods on every frozen scenario, using training seeds.
select   : pick each scenario's best fixed-time plan on validation seeds.
holdout  : measure final numbers on seeds nothing has seen.
stress   : traffic spikes, lane blockages and demand errors, with and without live control.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
from scipy import stats as sstats

from .agent import RunResult, optimize
from .baselines import actuated_plan, webster_plan
from .config import ObjectiveWeights, Settings
from .llm import OllamaClient
from .online import OnlineController
from .optimizer import run_numeric
from .plan import NetworkPlan, plan_from_net, read_topology
from .policies import HybridPolicy, LlamaPolicy, Policy, RandomPolicy, RulePolicy
from .safety import assert_safe
from .scenarios import SCENARIOS, Scenario, build_scenario
from .simulate import Evaluator, objective, run_simulation

log = logging.getLogger(__name__)

PILOT_BUDGET = 24
FULL_BUDGET = 24
BALANCE_BUDGET = 16
PILOT_NUMERIC = (("random-search", 0), ("random-search", 1), ("spsa", 0), ("spsa", 1), ("nelder-mead", 0), ("powell", 0), ("de", 0))
REPORT_METRICS = (
    "mean_delay", "p95_delay", "mean_wait", "mean_travel", "mean_queue", "max_queue", "throughput",
    "co2_kg", "idle_co2_kg", "fuel_kg", "worst_origin_delay", "spillback_pct", "teleports", "unfinished", "insertion_backlog",
)


class Paths:
    def __init__(self, settings: Settings):
        root = Path(settings.results_dir)
        self.root = root
        self.pilot = root / "pilot"
        self.runs = root / "runs"
        self.plans = root / "signal_plans"
        self.holdout = root / "holdout"
        self.stress = root / "stress"
        self.transcripts = root / "llm_transcripts"
        for folder in (self.pilot, self.runs, self.plans, self.holdout, self.stress, self.transcripts):
            folder.mkdir(parents=True, exist_ok=True)


def baseline_plans(scenario: Scenario, settings: Settings, evaluator: Evaluator) -> dict[str, NetworkPlan]:
    topology = read_topology(scenario.net)
    default = plan_from_net(scenario.net, settings.rules)
    measured = evaluator.evaluate(default, settings.seeds.train, track_flow=True)
    webster = webster_plan(default, measured.lane_flow_vph, topology, settings.rules)
    actuated = actuated_plan(default, topology, settings.rules)
    for plan in (default, webster, actuated):
        assert_safe(plan, topology, settings.rules, default)
    return {"default": default, "webster": webster, "actuated": actuated}


def warm_start(scenario: Scenario, settings: Settings, evaluator: Evaluator) -> tuple[NetworkPlan, dict[str, NetworkPlan]]:
    """Start the loop from whichever fixed-time baseline scores better on training seeds."""
    plans = baseline_plans(scenario, settings, evaluator)
    fixed = [plans["default"], plans["webster"]]
    best = min(fixed, key=lambda p: evaluator.evaluate(p, settings.seeds.train).score)
    return best, plans


def make_policy(name: str, settings: Settings, transcript: Path, seed: int = 0) -> Policy:
    if name == "rule":
        return RulePolicy()
    if name == "random":
        return RandomPolicy(seed)
    client = OllamaClient(settings.llm, transcript)
    if name == "llama_pure":
        return LlamaPolicy(client, settings.llm, seed=seed, use_fallback=False)
    llama = LlamaPolicy(client, settings.llm, seed=seed)
    return llama if name == "llama" else HybridPolicy(llama)


def _run_or_load(path: Path, build) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["summary"]
    result: RunResult = build()
    path.parent.mkdir(parents=True, exist_ok=True)
    result.best_plan.to_json(path.with_suffix("").with_suffix(".plan.json"))
    path.write_text(
        json.dumps({"summary": result.summary(), "best_metrics": result.best_metrics, "history": result.history}, indent=1),
        encoding="utf-8",
    )
    log.info("saved %s: %s", path.name, result.summary())
    return result.summary()


def run_pilot(settings: Settings) -> None:
    """Which optimizer? How often should Llama 3 step in? How should metrics be balanced?"""
    paths = Paths(settings)
    scenario = build_scenario("corridor", build_dir=settings.build_dir)
    evaluator = Evaluator(scenario, settings.objective, settings.workers)
    start, plans = warm_start(scenario, settings, evaluator)
    reference = plans["default"]
    validation_seeds = settings.seeds.validation

    entries: list[tuple[str, int, object]] = []
    for method, seed in PILOT_NUMERIC:
        entries.append((method, seed, lambda m=method, s=seed: run_numeric(m, scenario, start, settings, PILOT_BUDGET, s, evaluator)))
    for name, seed in (("rule", 0), ("random", 0), ("random", 1), ("hybrid", 0), ("llama", 0), ("llama", 1)):
        transcript = paths.transcripts / f"pilot_{name}_{seed}.jsonl"
        entries.append((name, seed, lambda n=name, s=seed, tr=transcript: optimize(
            scenario, start, make_policy(n, settings, tr, s * 1000), settings, PILOT_BUDGET, evaluator, reference,
        )))
    rows = []
    for name, seed, build in entries:
        path = paths.pilot / f"corridor_{name}_s{seed}.run.json"
        summary = _run_or_load(path, build)
        plan = NetworkPlan.from_json(path.with_suffix("").with_suffix(".plan.json"))
        check = evaluator.evaluate(plan, validation_seeds)
        rows.append(summary | {"seed": seed, "validation_score": round(check.score, 2), "validation_delay": round(check.metrics["mean_delay"], 2)})
        (paths.pilot / "summary.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")

    # Metric balance: same policy and budget, different weight on the slowest origin.
    balance = []
    for weight in (0.0, 0.25, 0.5):
        weights = settings.objective.model_copy(update={"worst_origin": weight})
        tuned = settings.model_copy(update={"objective": weights})
        ev = Evaluator(scenario, weights, settings.workers)
        path = paths.pilot / f"balance_w{weight}.run.json"
        _run_or_load(path, lambda t=tuned, e=ev: optimize(scenario, start, RulePolicy(), t, BALANCE_BUDGET, e, reference))
        plan = NetworkPlan.from_json(path.with_suffix("").with_suffix(".plan.json"))
        check = ev.evaluate(plan, validation_seeds)
        balance.append({
            "worst_origin_weight": weight,
            "validation_delay": round(check.metrics["mean_delay"], 2),
            "validation_worst_origin": round(check.metrics["worst_origin_delay"], 2),
        })
        (paths.pilot / "balance.json").write_text(json.dumps(balance, indent=1), encoding="utf-8")


def best_numeric_method(settings: Settings) -> str:
    """The numeric method with the lowest mean validation score in the pilot."""
    rows = json.loads((Paths(settings).pilot / "summary.json").read_text(encoding="utf-8"))
    scores: dict[str, list[float]] = {}
    numeric = {m for m, _ in PILOT_NUMERIC}
    for r in rows:
        if r["policy"] in numeric:
            scores.setdefault(r["policy"], []).append(r["validation_score"])
    return min(scores, key=lambda m: float(np.mean(scores[m])))


def run_optimize(settings: Settings, scenarios=SCENARIOS, policies=("rule", "hybrid", "llama", "llama_pure")) -> None:
    paths = Paths(settings)
    numeric = best_numeric_method(settings) if (paths.pilot / "summary.json").exists() else "spsa"
    for name in scenarios:
        scenario = build_scenario(name, build_dir=settings.build_dir)
        evaluator = Evaluator(scenario, settings.objective, settings.workers)
        start, plans = warm_start(scenario, settings, evaluator)
        for key, plan in plans.items():
            plan.to_json(paths.runs / f"{name}_{key}.baseline.json")
        reference = plans["default"]
        _run_or_load(
            paths.runs / f"{name}_numeric.run.json",
            lambda: run_numeric(numeric, scenario, start, settings, FULL_BUDGET, 0, evaluator),
        )
        for policy in policies:
            transcript = paths.transcripts / f"{name}_{policy}.jsonl"
            _run_or_load(
                paths.runs / f"{name}_{policy}.run.json",
                lambda p=policy, tr=transcript: optimize(scenario, start, make_policy(p, settings, tr), settings, FULL_BUDGET, evaluator, reference),
            )


AGENT_METHODS = ("numeric", "rule", "hybrid", "llama", "llama_pure")
# The per-step gate lets small rises add up over a search, so the final choice is also checked
# against the original plan. Without this, the grid's best-delay plan hurt its slowest origin.
MAX_SLOWEST_ORIGIN_RISE = 0.05


def choose_plan(scores: dict[str, float], slowest: dict[str, float], default_slowest: float) -> tuple[str, list[str]]:
    """Lowest score among plans that do not make the slowest origin much worse than the default."""
    limit = default_slowest * (1 + MAX_SLOWEST_ORIGIN_RISE)
    excluded = sorted(k for k in scores if slowest[k] > limit)
    eligible = {k: v for k, v in scores.items() if k not in excluded}
    if not eligible:
        return min(slowest, key=slowest.get), excluded
    return min(eligible, key=eligible.get), excluded


def run_select(settings: Settings, scenarios=SCENARIOS) -> dict[str, str]:
    """Choose the deployable fixed-time plan on validation seeds; holdout seeds stay unseen."""
    paths = Paths(settings)
    selection_path = paths.plans / "selection.json"
    chosen: dict[str, dict] = json.loads(selection_path.read_text(encoding="utf-8")) if selection_path.exists() else {}
    for name in scenarios:
        scenario = build_scenario(name, build_dir=settings.build_dir)
        evaluator = Evaluator(scenario, settings.objective, settings.workers)
        topology = read_topology(scenario.net)
        reference = NetworkPlan.from_json(paths.runs / f"{name}_default.baseline.json")
        scored = {}
        slowest = {}
        for method in AGENT_METHODS:
            path = paths.runs / f"{name}_{method}.plan.json"
            if path.exists():
                check = evaluator.evaluate(NetworkPlan.from_json(path), settings.seeds.validation)
                scored[method] = check.score
                slowest[method] = check.metrics["worst_origin_delay"]
        for baseline in ("default", "webster"):
            check = evaluator.evaluate(NetworkPlan.from_json(paths.runs / f"{name}_{baseline}.baseline.json"), settings.seeds.validation)
            scored[baseline] = check.score
            slowest[baseline] = check.metrics["worst_origin_delay"]
        agent_scores = {k: v for k, v in scored.items() if k in AGENT_METHODS}
        agent_slowest = {k: slowest[k] for k in agent_scores}
        best, excluded = choose_plan(agent_scores, agent_slowest, slowest["default"])
        plan = NetworkPlan.from_json(paths.runs / f"{name}_{best}.plan.json")
        assert_safe(plan, topology, settings.rules, reference)
        plan.model_copy(update={"name": f"{name}_final"}).to_json(paths.plans / f"{name}.plan.json")
        plan.to_add_xml(paths.plans / f"{name}.add.xml")
        chosen[name] = {
            "method": best,
            "excluded_for_slowest_origin": excluded,
            "validation_scores": {k: round(v, 2) for k, v in scored.items()},
            "validation_slowest_origin": {k: round(v, 2) for k, v in slowest.items()},
        }
    selection_path.write_text(json.dumps(chosen, indent=1), encoding="utf-8")
    return {k: v["method"] for k, v in chosen.items()}


def paired_stats(a: list[float], b: list[float], rng_seed: int = 7) -> dict:
    """Compare plan b with plan a on the same seeds. Negative differences mean b is lower."""
    x, y = np.asarray(a, float), np.asarray(b, float)
    d = y - x
    rng = np.random.default_rng(rng_seed)
    boot = rng.choice(d, size=(10000, len(d))).mean(axis=1)
    p_wilcoxon = 1.0 if np.allclose(d, 0) else float(sstats.wilcoxon(d, zero_method="wilcox").pvalue)
    return {
        "mean_a": float(x.mean()),
        "mean_b": float(y.mean()),
        "diff": float(d.mean()),
        "pct": float(100 * d.mean() / max(x.mean(), 1e-9)),
        "ci95": [float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))],
        "p_wilcoxon": p_wilcoxon,
        "b_better_seeds": int((d < 0).sum()),
        "n": len(d),
    }


def holdout_plans(paths: Paths, name: str) -> dict[str, NetworkPlan]:
    plans = {b: NetworkPlan.from_json(paths.runs / f"{name}_{b}.baseline.json") for b in ("default", "webster", "actuated")}
    for method in AGENT_METHODS:
        path = paths.runs / f"{name}_{method}.plan.json"
        if path.exists():
            plans[method] = NetworkPlan.from_json(path)
    plans["final"] = NetworkPlan.from_json(paths.plans / f"{name}.plan.json")
    return plans


def run_holdout(settings: Settings, scenarios=SCENARIOS) -> None:
    paths = Paths(settings)
    for name in scenarios:
        scenario = build_scenario(name, build_dir=settings.build_dir)
        evaluator = Evaluator(scenario, settings.objective, settings.workers)
        seeds = settings.seeds.holdout
        out: dict = {"seeds": seeds, "plans": {}}
        per_metric: dict[str, dict[str, list[float]]] = {}
        for key, plan in holdout_plans(paths, name).items():
            ev = evaluator.evaluate(plan, seeds)
            out["plans"][key] = {
                "metrics": {m: ev.metrics[m] for m in REPORT_METRICS},
                "score": ev.score,
                "origin_delay": ev.origin_delay,
                "queue_series_mean": np.mean([r.queue_series for r in ev.results], axis=0).tolist(),
                "queue_series_p10": np.percentile([r.queue_series for r in ev.results], 10, axis=0).tolist(),
                "queue_series_p90": np.percentile([r.queue_series for r in ev.results], 90, axis=0).tolist(),
                "cycle": next(iter(plan.tls.values())).cycle if not plan.actuated else None,
            }
            per_metric[key] = {m: [r.metrics[m] for r in ev.results] for m in REPORT_METRICS}
            per_metric[key]["score"] = [objective(r.metrics, settings.objective) for r in ev.results]
        out["per_seed"] = per_metric
        comparisons = {}
        for ref in ("default", "webster", "actuated"):
            comparisons[ref] = {
                m: paired_stats(per_metric[ref][m], per_metric["final"][m])
                for m in ("mean_delay", "p95_delay", "mean_travel", "mean_queue", "co2_kg", "idle_co2_kg", "fuel_kg", "worst_origin_delay", "score")
            }
        out["final_vs"] = comparisons
        (paths.holdout / f"{name}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        log.info("holdout %s: %s", name, {k: round(v["metrics"]["mean_delay"], 1) for k, v in out["plans"].items()})


def run_start_sensitivity(settings: Settings) -> dict | None:
    """Corridor only: the same rule policy, started from the default plan instead of Webster's."""
    paths = Paths(settings)
    alternative = paths.pilot / "balance_w0.0.plan.json"
    if not alternative.exists():
        return None
    scenario = build_scenario("corridor", build_dir=settings.build_dir)
    evaluator = Evaluator(scenario, settings.objective, settings.workers)
    seeds = settings.seeds.holdout
    out = {}
    for key, path in (("from_default", alternative), ("selected", paths.plans / "corridor.plan.json")):
        plan = NetworkPlan.from_json(path)
        ev = evaluator.evaluate(plan, seeds)
        out[key] = {
            "mean_delay": ev.metrics["mean_delay"],
            "worst_origin_delay": ev.metrics["worst_origin_delay"],
            "cycle": next(iter(plan.tls.values())).cycle,
        }
    (paths.holdout / "corridor_start_sensitivity.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


REPLICATE_SEEDS = (1, 2)


def run_replicates(settings: Settings, scenarios=SCENARIOS) -> None:
    """Repeat Llama 3 alone with other model seeds, to show run-to-run variation.

    These runs measure variability only. They are not candidates for the deployed plan.
    """
    paths = Paths(settings)
    folder = paths.root / "replicates"
    folder.mkdir(parents=True, exist_ok=True)
    summary: dict[str, list[dict]] = {}
    for name in scenarios:
        scenario = build_scenario(name, build_dir=settings.build_dir)
        evaluator = Evaluator(scenario, settings.objective, settings.workers)
        start, plans = warm_start(scenario, settings, evaluator)
        rows = []
        for seed in REPLICATE_SEEDS:
            path = folder / f"{name}_llama_pure_s{seed}.run.json"
            transcript = paths.transcripts / f"replicate_{name}_s{seed}.jsonl"
            run = _run_or_load(path, lambda s=seed, tr=transcript: optimize(
                scenario, start, make_policy("llama_pure", settings, tr, s * 1000), settings, FULL_BUDGET, evaluator, plans["default"],
            ))
            check = evaluator.evaluate(NetworkPlan.from_json(path.with_suffix("").with_suffix(".plan.json")), settings.seeds.holdout)
            rows.append({
                "seed": seed, "train_score": run["best_score"], "holdout_delay": check.metrics["mean_delay"],
                "holdout_slowest_origin": check.metrics["worst_origin_delay"], "accepted": run["accepted"], "no_action": run.get("no_action", 0),
            })
            summary[name] = rows
            (folder / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")


STRESS_VARIANTS = ("spike", "blockage", "high", "low")
STRESS_SCENARIOS = ("corridor", "grid")
STRESS_SEEDS = 10
ONLINE_LLM_SEEDS = 3


def _online_run(args: tuple) -> dict:
    scenario, plan_json, seed, rules_json, weights_json = args
    from .config import Rules

    plan = NetworkPlan.model_validate_json(plan_json)
    rules = Rules.model_validate_json(rules_json)
    weights = ObjectiveWeights.model_validate_json(weights_json)
    topology = read_topology(scenario.net)
    controller = OnlineController(plan, scenario, topology, rules, seed=seed)
    return _run_controller(scenario, plan, seed, controller, weights)


def _run_controller(scenario: Scenario, plan: NetworkPlan, seed: int, controller: OnlineController, weights: ObjectiveWeights) -> dict:
    path = plan.to_add_xml(Path(scenario.net).parent / f"_online_{plan.signature()}_{seed}.add.xml")
    try:
        result = run_simulation(scenario, str(path), seed, plan, hook=controller)
    finally:
        path.unlink(missing_ok=True)
    return {
        "seed": seed,
        "metrics": result.metrics,
        "score": objective(result.metrics, weights),
        "decisions": controller.log,
    }


def run_stress(settings: Settings, include_llm: bool = True) -> None:
    from .simulate import shared_pool

    paths = Paths(settings)
    seeds = settings.seeds.holdout[:STRESS_SEEDS]
    for name in STRESS_SCENARIOS:
        for variant in STRESS_VARIANTS:
            out_path = paths.stress / f"{name}_{variant}.json"
            out = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {"seeds": seeds, "plans": {}}
            scenario = build_scenario(name, variant, settings.build_dir)
            evaluator = Evaluator(scenario, settings.objective, settings.workers)
            final = NetworkPlan.from_json(paths.plans / f"{name}.plan.json")
            plans = {b: NetworkPlan.from_json(paths.runs / f"{name}_{b}.baseline.json") for b in ("default", "webster", "actuated")}
            plans["final"] = final
            for key, plan in plans.items():
                if key in out["plans"]:
                    continue
                ev = evaluator.evaluate(plan, seeds)
                out["plans"][key] = {
                    "metrics": {m: ev.metrics[m] for m in REPORT_METRICS},
                    "per_seed_delay": [r.metrics["mean_delay"] for r in ev.results],
                    "score": ev.score,
                    "seeds": seeds,
                }
            if "final+online_rule" not in out["plans"]:
                jobs = [(scenario, final.model_dump_json(), s, settings.rules.model_dump_json(), settings.objective.model_dump_json()) for s in seeds]
                runs = list(shared_pool(settings.workers).map(_online_run, jobs))
                out["plans"]["final+online_rule"] = _collect_online(runs)
            out_path.write_text(json.dumps(out, indent=1), encoding="utf-8")
            if include_llm and name == "corridor" and variant in ("spike", "blockage") and "final+online_llama" not in out["plans"]:
                topology = read_topology(scenario.net)
                transcript = paths.transcripts / f"online_{name}_{variant}.jsonl"
                client = OllamaClient(settings.llm, transcript)
                runs = []
                for seed in seeds[:ONLINE_LLM_SEEDS]:
                    controller = OnlineController(final, scenario, topology, settings.rules, client=client, seed=seed)
                    runs.append(_run_controller(scenario, final, seed, controller, settings.objective))
                out["plans"]["final+online_llama"] = _collect_online(runs)
                out_path.write_text(json.dumps(out, indent=1), encoding="utf-8")
            log.info("stress %s/%s: %s", name, variant, {k: round(v["metrics"]["mean_delay"], 1) for k, v in out["plans"].items()})


COMPARISON_MODELS = ("qwen3:8b", "qwen3.5:9b")


def run_model_comparison(settings: Settings, models=COMPARISON_MODELS, scenarios=SCENARIOS) -> dict:
    """Other models in Llama 3's place: same networks, prompt, tools, budget, gate and seeds.

    Each runs alone, with no rule fallback, exactly like Llama 3's first run (model seed 0).
    Transcripts stay out of results/llm_transcripts so the Llama 3 audit is unchanged.
    """
    from .report import audit_transcripts

    paths = Paths(settings)
    folder = paths.root / "models"
    summary_path = folder / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    for name in scenarios:
        scenario = build_scenario(name, build_dir=settings.build_dir)
        evaluator = Evaluator(scenario, settings.objective, settings.workers)
        start, plans = warm_start(scenario, settings, evaluator)
        for model in models:
            tag = model.replace(":", "_")
            llm = settings.llm.model_copy(update={"model": model, "think": False})
            path = folder / tag / f"{name}.run.json"
            transcript = folder / tag / f"{name}.jsonl"
            run = _run_or_load(path, lambda llm=llm, transcript=transcript: optimize(
                scenario, start, LlamaPolicy(OllamaClient(llm, transcript), llm, seed=0, use_fallback=False),
                settings, FULL_BUDGET, evaluator, plans["default"],
            ))
            # A lost connection would look like the model giving no usable action, so discard such runs.
            history = json.loads(path.read_text(encoding="utf-8"))["history"]
            if any(e.startswith("llm_error") for h in history for e in h.get("errors", [])):
                for leftover in (path, path.with_suffix("").with_suffix(".plan.json"), transcript):
                    leftover.unlink(missing_ok=True)
                raise RuntimeError(f"{model} on {name} hit a connection error; run discarded, rerun the command")
            check = evaluator.evaluate(NetworkPlan.from_json(path.with_suffix("").with_suffix(".plan.json")), settings.seeds.holdout)
            audit = audit_transcripts([transcript]) if transcript.exists() else None
            summary.setdefault(model, {})[name] = {
                "holdout_delay": check.metrics["mean_delay"],
                "holdout_slowest_origin": check.metrics["worst_origin_delay"],
                "train_score": run["best_score"],
                "accepted": run["accepted"],
                "no_action": run.get("no_action", 0),
                "invalid_attempts": run["invalid_attempts"],
                "llm_minutes": run["llm_latency_s"] / 60,
                "audit": audit,
            }
            summary_path.parent.mkdir(parents=True, exist_ok=True)
            summary_path.write_text(json.dumps(summary, indent=1), encoding="utf-8")
            log.info("model comparison %s/%s: holdout delay %.1f", model, name, check.metrics["mean_delay"])
    return summary


ONLINE_EXTENDED_SEEDS = 6


def run_online_extended(settings: Settings) -> None:
    """Does live Llama 3 respond to incidents, or correct the plan? Normal traffic separates the two."""
    paths = Paths(settings)
    seeds = settings.seeds.holdout[:ONLINE_EXTENDED_SEEDS]
    final = NetworkPlan.from_json(paths.plans / "corridor.plan.json")
    out_path = paths.stress / "online_llama_extended.json.final"
    out = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    for label, variant in (("Traffic spike", "spike"), ("Lane blockage", "blockage"), ("Normal traffic", "nominal")):
        if label in out:
            continue
        scenario = build_scenario("corridor", variant, settings.build_dir)
        topology = read_topology(scenario.net)
        static = Evaluator(scenario, settings.objective, settings.workers).evaluate(final, seeds)
        client = OllamaClient(settings.llm, paths.transcripts / f"online_extended_{variant}.jsonl")
        runs = []
        for seed in seeds:
            controller = OnlineController(final, scenario, topology, settings.rules, client=client, seed=seed)
            runs.append(_run_controller(scenario, final, seed, controller, settings.objective))
        out[label] = {
            "seeds": seeds,
            "stats": paired_stats([r.metrics["mean_delay"] for r in static.results], [r["metrics"]["mean_delay"] for r in runs]),
            "slowest_origin_static": static.metrics["worst_origin_delay"],
            "slowest_origin_live": float(np.mean([r["metrics"]["worst_origin_delay"] for r in runs])),
            "moves": [[a for e in r["decisions"] for a in e["actions"]] for r in runs],
            "final_greens": [],
        }
        out_path.write_text(json.dumps(out, indent=1), encoding="utf-8")
        log.info("online extended %s: %s", label, out[label]["stats"])


def _collect_online(runs: list[dict]) -> dict:
    return {
        "metrics": {m: float(np.mean([r["metrics"][m] for r in runs])) for m in REPORT_METRICS},
        "per_seed_delay": [r["metrics"]["mean_delay"] for r in runs],
        "score": float(np.mean([r["score"] for r in runs])),
        "seeds": [r["seed"] for r in runs],
        "decisions": runs[0]["decisions"],
    }
