"""Black-box numeric optimizers over a continuous encoding of the plan.

These exist to answer the proposal's open question "which optimization method should we use?"
They use the same training seeds, evaluation budget, safety validator and acceptance gate as
the tool-based policies.
"""

from __future__ import annotations

import numpy as np
from scipy import optimize as sciopt

from .agent import RunResult, gate_check
from .config import Rules, Settings
from .plan import NetworkPlan, Stage, TlsPlan, TlsTopology, read_topology, repair_greens
from .safety import assert_safe
from .scenarios import Scenario
from .simulate import Evaluator

METHODS = ("spsa", "nelder-mead", "powell", "de", "random-search")


class _BudgetSpent(Exception):
    pass


class PlanCodec:
    """Encodes a plan as x in [0, 1]^n: cycle, per-stage green weights, and per-signal offsets."""

    def __init__(self, start: NetworkPlan, topology: dict[str, TlsTopology], rules: Rules):
        self.start = start
        self.topology = topology
        self.rules = rules
        self.ids = sorted(start.tls)
        self.n_stages = [len(start.tls[t].stages) for t in self.ids]
        self.has_offsets = len(self.ids) > 1
        self.floor = max(
            sum(topology[t].min_green(s.state, rules) for s in start.tls[t].stages) + start.tls[t].lost_time
            for t in self.ids
        )
        self.floor = max(self.floor, rules.min_cycle)

    @property
    def dim(self) -> int:
        return 1 + sum(self.n_stages) + (len(self.ids) if self.has_offsets else 0)

    def encode(self, plan: NetworkPlan) -> np.ndarray:
        cycle = next(iter(plan.tls.values())).cycle
        span = max(1, self.rules.max_cycle - self.floor)
        x = [(cycle - self.floor) / span]
        for t in self.ids:
            x.extend(s.green / self.rules.max_green for s in plan.tls[t].stages)
        if self.has_offsets:
            x.extend(plan.tls[t].offset / max(1, plan.tls[t].cycle) for t in self.ids)
        return np.clip(np.array(x, dtype=float), 0.0, 1.0)

    def decode(self, x: np.ndarray) -> NetworkPlan:
        x = np.clip(x, 0.0, 1.0)
        cycle = int(round(self.floor + x[0] * (self.rules.max_cycle - self.floor)))
        i = 1
        out: dict[str, TlsPlan] = {}
        offsets = x[1 + sum(self.n_stages):] if self.has_offsets else np.zeros(len(self.ids))
        for k, t in enumerate(self.ids):
            tp = self.start.tls[t]
            n = self.n_stages[k]
            weights = np.maximum(x[i:i + n], 1e-3)
            i += n
            target = cycle - tp.lost_time
            mins = [self.topology[t].min_green(s.state, self.rules) for s in tp.stages]
            maxs = [self.rules.max_green] * n
            greens = repair_greens(list(weights / weights.sum() * target), mins, maxs, target)
            stages = [Stage(state=s.state, green=g) for s, g in zip(tp.stages, greens)]
            offset = int(round(float(offsets[k]) * cycle)) % cycle
            out[t] = tp.model_copy(update={"stages": stages, "offset": offset})
        return NetworkPlan(name=self.start.name, tls=out)


def run_numeric(
    method: str,
    scenario: Scenario,
    start: NetworkPlan,
    settings: Settings,
    budget: int,
    seed: int = 0,
    evaluator: Evaluator | None = None,
) -> RunResult:
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}, expected one of {METHODS}")
    topology = read_topology(scenario.net)
    rules = settings.rules
    seeds = settings.seeds.train
    evaluator = evaluator or Evaluator(scenario, settings.objective, settings.workers)
    assert_safe(start, topology, rules, start)
    codec = PlanCodec(start, topology, rules)
    rng = np.random.default_rng(seed)

    first = evaluator.evaluate(start, seeds)
    state = {"best": first, "spent": 0}
    runs_before = evaluator.sim_runs
    history: list[dict] = []

    def f(x: np.ndarray) -> float:
        if state["spent"] >= budget:
            raise _BudgetSpent
        plan = codec.decode(np.asarray(x))
        assert_safe(plan, topology, rules, start)
        state["spent"] += 1
        trial = evaluator.evaluate(plan, seeds)
        accepted, reason = gate_check(trial, state["best"], settings.gate)
        history.append({
            "iteration": state["spent"], "source": method, "action": method, "diagnosis": "",
            "accepted": accepted, "reason": reason, "score": trial.score, "score_before": state["best"].score,
            "mean_delay": trial.metrics["mean_delay"], "worst_origin": trial.metrics["worst_origin_delay"],
            "spillback": trial.metrics["spillback_pct"], "cycle": next(iter(plan.tls.values())).cycle,
        })
        if accepted:
            state["best"] = trial
        return trial.score

    x0 = codec.encode(start)
    bounds = [(0.0, 1.0)] * codec.dim
    try:
        if method == "spsa":
            _spsa(f, x0, rng, budget)
        elif method == "random-search":
            while True:
                f(np.clip(state_x(codec, state) + rng.normal(0, 0.08, codec.dim), 0, 1))
        elif method == "nelder-mead":
            sciopt.minimize(f, x0, method="Nelder-Mead", bounds=bounds, options={"maxfev": budget, "initial_simplex": _simplex(x0)})
        elif method == "powell":
            sciopt.minimize(f, x0, method="Powell", bounds=bounds, options={"maxfev": budget, "xtol": 0.01, "ftol": 0.001})
        elif method == "de":
            popsize = max(1, budget // max(1, codec.dim * 3))
            sciopt.differential_evolution(
                f, bounds, x0=x0, maxiter=budget, popsize=popsize, seed=seed, polish=False, tol=0, init="sobol",
            )
    except _BudgetSpent:
        pass
    best = state["best"]
    plan = best.plan.model_copy(update={"name": f"{scenario.name}_{method}"})
    return RunResult(
        scenario=scenario.name, policy=method, start_plan=start, best_plan=plan, start_score=first.score,
        best_score=best.score, best_metrics=best.metrics, history=history,
        sim_runs=evaluator.sim_runs - runs_before, stopped="budget",
    )


def state_x(codec: PlanCodec, state: dict) -> np.ndarray:
    return codec.encode(state["best"].plan)


def _simplex(x0: np.ndarray, step: float = 0.08) -> np.ndarray:
    simplex = np.tile(x0, (len(x0) + 1, 1))
    for i in range(len(x0)):
        simplex[i + 1, i] = x0[i] + step if x0[i] + step <= 1 else x0[i] - step
    return simplex


def _spsa(f, x0: np.ndarray, rng: np.random.Generator, budget: int, a: float = 0.04, c: float = 0.06) -> None:
    """Simultaneous-perturbation stochastic approximation: two evaluations per step in any dimension.

    The gradient is normalized because score differences of 20 or more would otherwise send
    every update straight to the edge of the [0, 1] box.
    """
    x = x0.copy()
    for k in range(budget):
        ak = a / (k + 1) ** 0.602
        ck = c / (k + 1) ** 0.101
        delta = rng.choice([-1.0, 1.0], size=len(x))
        up = f(np.clip(x + ck * delta, 0, 1))
        down = f(np.clip(x - ck * delta, 0, 1))
        gradient = (up - down) / (2 * ck) * (1.0 / delta)
        size = np.max(np.abs(gradient))
        if size > 0:
            x = np.clip(x - ak * gradient / size, 0, 1)
