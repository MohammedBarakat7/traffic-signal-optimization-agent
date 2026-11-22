"""Hard safety validation. No plan reaches the simulator or an output file without passing."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Rules
from .plan import NetworkPlan, TlsTopology


@dataclass(frozen=True)
class Violation:
    tls: str
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"{self.tls}: {self.rule}: {self.detail}"


class UnsafePlanError(ValueError):
    pass


def validate_plan(
    plan: NetworkPlan,
    topology: dict[str, TlsTopology],
    rules: Rules,
    reference: NetworkPlan | None = None,
) -> list[Violation]:
    """Return all rule violations. An empty list means the plan is deployable.

    `reference` supplies the allowed green-state sets. A stage may be reordered or retimed,
    but its set of simultaneous movements must match the reference exactly.
    """
    out: list[Violation] = []
    if set(plan.tls) != set(topology):
        out.append(Violation("*", "coverage", f"plan covers {sorted(plan.tls)}, network has {sorted(topology)}"))
        return out

    for tls_id, tp in plan.tls.items():
        topo = topology[tls_id]
        n_links = len(topo.links)

        def bad(rule: str, detail: str) -> None:
            out.append(Violation(tls_id, rule, detail))

        if not tp.stages:
            bad("stages", "no green stages")
            continue
        if any(len(s.state) != n_links for s in tp.stages):
            bad("state_length", f"state strings must have {n_links} links")
            continue
        if any(set(s.state) - set("rGg") for s in tp.stages):
            bad("state_chars", "green stages may only use r, G and g")
            continue
        if tp.yellow < rules.yellow:
            bad("yellow", f"{tp.yellow}s is below the required {rules.yellow}s")
        if tp.all_red < rules.all_red:
            bad("all_red", f"{tp.all_red}s is below the required {rules.all_red}s")
        for i, s in enumerate(tp.stages):
            lo = topo.min_green(s.state, rules)
            if s.green < lo:
                bad("min_green", f"stage {i} ({topo.stage_label(s.state)}) has {s.green}s, needs at least {lo}s")
            if s.green > rules.max_green:
                bad("max_green", f"stage {i} has {s.green}s, limit is {rules.max_green}s")
        if not plan.actuated and not rules.min_cycle <= tp.cycle <= rules.max_cycle:
            bad("cycle", f"cycle {tp.cycle}s is outside [{rules.min_cycle}, {rules.max_cycle}]")
        if not 0 <= tp.offset < max(tp.cycle, 1):
            bad("offset", f"offset {tp.offset}s is outside [0, {tp.cycle})")
        for link in topo.links:
            if not any(s.state[link.index] in "Gg" for s in tp.stages):
                bad("starvation", f"link {link.index} ({link.in_lane}) never receives green")
        if reference is not None and tls_id in reference.tls:
            allowed = sorted(s.state for s in reference.tls[tls_id].stages)
            if sorted(s.state for s in tp.stages) != allowed:
                bad("movement_set", "stages must keep the reference's simultaneous movements")

    if rules.common_cycle and not plan.actuated:
        cycles = {tp.cycle for tp in plan.tls.values()}
        if len(cycles) > 1:
            out.append(Violation("*", "common_cycle", f"signals have different cycles: {sorted(cycles)}"))
    return out


def assert_safe(
    plan: NetworkPlan,
    topology: dict[str, TlsTopology],
    rules: Rules,
    reference: NetworkPlan | None = None,
) -> None:
    problems = validate_plan(plan, topology, rules, reference)
    if problems:
        raise UnsafePlanError("; ".join(str(p) for p in problems))
