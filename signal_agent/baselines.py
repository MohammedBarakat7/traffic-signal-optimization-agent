"""Comparison plans: the fixed default, Webster's method, and SUMO's gap-actuated control."""

from __future__ import annotations

from .config import Rules
from .plan import NetworkPlan, Stage, TlsPlan, TlsTopology, repair_greens, set_tls_cycle

SATURATION_VPH = 1800.0  # per lane
MAX_Y = 0.90  # keeps Webster's formula finite when an intersection is near capacity


def webster_cycle(lost_time: float, y_total: float) -> float:
    """Webster's optimal cycle: (1.5 L + 5) / (1 - Y)."""
    return (1.5 * lost_time + 5.0) / (1.0 - min(y_total, MAX_Y))


def webster_plan(
    base: NetworkPlan,
    lane_flow_vph: dict[str, float],
    topology: dict[str, TlsTopology],
    rules: Rules,
) -> NetworkPlan:
    """Split green in proportion to each stage's critical flow ratio, using measured lane flows."""
    ratios: dict[str, list[float]] = {}
    cycles: dict[str, float] = {}
    for tid, tp in base.tls.items():
        topo = topology[tid]
        y = []
        for stage in tp.stages:
            lanes = topo.stage_lanes(stage.state)
            y.append(max((lane_flow_vph.get(l, 0.0) for l in lanes), default=0.0) / SATURATION_VPH)
        ratios[tid] = [max(v, 0.01) for v in y]
        cycles[tid] = webster_cycle(tp.lost_time, sum(y))

    def fit(tid: str, cycle: int) -> TlsPlan:
        tp, topo = base.tls[tid], topology[tid]
        share = ratios[tid]
        target = cycle - tp.lost_time
        mins = [topo.min_green(s.state, rules) for s in tp.stages]
        maxs = [rules.max_green] * len(tp.stages)
        greens = repair_greens([target * v / sum(share) for v in share], mins, maxs, target)
        stages = [Stage(state=s.state, green=g) for s, g in zip(tp.stages, greens)]
        return tp.model_copy(update={"stages": stages, "offset": 0})

    def feasible_floor(tid: str) -> int:
        tp, topo = base.tls[tid], topology[tid]
        return sum(topo.min_green(s.state, rules) for s in tp.stages) + tp.lost_time

    if rules.common_cycle:
        common = max(max(cycles.values()), max(feasible_floor(t) for t in base.tls))
        common = int(min(rules.max_cycle, max(rules.min_cycle, round(common))))
        return NetworkPlan(name="webster", tls={t: fit(t, common) for t in base.tls})
    out = {}
    for t in base.tls:
        c = int(min(rules.max_cycle, max(rules.min_cycle, feasible_floor(t), round(cycles[t]))))
        out[t] = fit(t, c)
    return NetworkPlan(name="webster", tls=out)


def actuated_plan(base: NetworkPlan, topology: dict[str, TlsTopology], rules: Rules) -> NetworkPlan:
    """SUMO gap-based actuated control, with each stage's minimum set to its safety minimum."""
    out = {}
    for tid, tp in base.tls.items():
        topo = topology[tid]
        stages = [Stage(state=s.state, green=topo.min_green(s.state, rules)) for s in tp.stages]
        out[tid] = tp.model_copy(update={"stages": stages, "offset": 0})
    return NetworkPlan(name="actuated", tls=out, actuated=True)


def scale_to_cycle(plan: NetworkPlan, topology: dict[str, TlsTopology], cycle: int, rules: Rules) -> NetworkPlan:
    return plan.model_copy(update={"tls": {t: set_tls_cycle(tp, topology[t], cycle, rules) for t, tp in plan.tls.items()}})
