"""Signal plan model, intersection topology, and .add.xml import/export.

A plan stores only *green stages*. Yellow and all-red intervals are always derived
from the transition between consecutive stages, so no caller, including the LLM,
can write an unsafe change interval or a new set of simultaneous movements.
"""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import sumolib
from pydantic import BaseModel, ConfigDict

from .config import Rules


ACTUATED_EXTENSION = 45  # s an actuated stage may extend past its minimum
MAX_ACTUATED_GREEN = 90


# ---------------------------------------------------------------------------
# Topology: what each signal controls
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    index: int
    in_lane: str
    out_lane: str
    direction: str  # SUMO direction code: s, l, r, t
    approach: str  # compass side the traffic comes from: N, E, S, W


@dataclass(frozen=True)
class TlsTopology:
    id: str
    links: tuple[Link, ...]
    leg_lanes: dict  # compass side -> lanes in that leg, both directions
    position: tuple[float, float]

    def stage_lanes(self, state: str) -> tuple[str, ...]:
        """Lanes whose movement has priority green in this stage."""
        return tuple(sorted({l.in_lane for l in self.links if state[l.index] == "G"}))

    def stage_is_through(self, state: str) -> bool:
        return any(state[l.index] == "G" and l.direction == "s" for l in self.links)

    def stage_label(self, state: str) -> str:
        served = {l.approach for l in self.links if state[l.index] == "G"}
        sides = "+".join(sorted(served)) or "none"
        return f"{sides} {'through' if self.stage_is_through(state) else 'left'}"

    def ped_crossing_m(self, state: str, lane_width: float) -> float:
        """Distance pedestrians walk during a through stage: the widest perpendicular leg."""
        served = {l.approach for l in self.links if state[l.index] == "G" and l.direction == "s"}
        perpendicular = {"N": "EW", "S": "EW", "E": "NS", "W": "NS"}
        legs = {side for a in served for side in perpendicular[a]}
        return max((self.leg_lanes.get(s, 0) for s in legs), default=0) * lane_width

    def min_green(self, state: str, rules: Rules) -> int:
        """Minimum green for a stage, including pedestrian walk and clearance when served."""
        if not self.stage_is_through(state):
            return rules.min_green_left
        ped_total = rules.ped_walk + self.ped_crossing_m(state, rules.lane_width) / rules.ped_speed
        # The yellow and all-red intervals count toward pedestrian clearance.
        ped_green = int(ped_total - rules.yellow - rules.all_red + 0.999)
        return max(rules.min_green_through, ped_green)


def _side(from_xy, to_xy) -> str:
    dx, dy = from_xy[0] - to_xy[0], from_xy[1] - to_xy[1]
    if abs(dx) >= abs(dy):
        return "E" if dx > 0 else "W"
    return "N" if dy > 0 else "S"


@lru_cache(maxsize=16)
def read_topology(net_path: str) -> dict[str, TlsTopology]:
    net = sumolib.net.readNet(str(net_path), withPrograms=True)
    out: dict[str, TlsTopology] = {}
    for tls in net.getTrafficLights():
        links: list[Link] = []
        directions: dict[tuple[str, str], str] = {}
        for edge in net.getEdges():
            for lane in edge.getLanes():
                for conn in lane.getOutgoing():
                    directions[(lane.getID(), conn.getToLane().getID())] = conn.getDirection()
        node = None
        for in_lane, out_lane, idx in tls.getConnections():
            node = in_lane.getEdge().getToNode()
            side = _side(in_lane.getEdge().getFromNode().getCoord(), node.getCoord())
            direction = directions.get((in_lane.getID(), out_lane.getID()), "s")
            links.append(Link(idx, in_lane.getID(), out_lane.getID(), direction, side))
        links.sort(key=lambda l: l.index)
        legs: dict[str, int] = {}
        for edge in node.getIncoming():
            s = _side(edge.getFromNode().getCoord(), node.getCoord())
            legs[s] = legs.get(s, 0) + edge.getLaneNumber()
        for edge in node.getOutgoing():
            s = _side(edge.getToNode().getCoord(), node.getCoord())
            legs[s] = legs.get(s, 0) + edge.getLaneNumber()
        out[tls.getID()] = TlsTopology(tls.getID(), tuple(links), legs, node.getCoord())
    return out


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------


class Stage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str
    green: int


class RenderedPhase(BaseModel):
    state: str
    duration: int
    stage: int | None  # stage index when this is a green stage, else None


class TlsPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    stages: list[Stage]
    offset: int = 0
    yellow: int = 3
    all_red: int = 1

    def _transition_time(self, i: int) -> int:
        cur = self.stages[i].state
        nxt = self.stages[(i + 1) % len(self.stages)].state
        if any(c in "Gg" and n == "r" for c, n in zip(cur, nxt)):
            return self.yellow + self.all_red
        return 0

    @property
    def lost_time(self) -> int:
        return sum(self._transition_time(i) for i in range(len(self.stages)))

    @property
    def cycle(self) -> int:
        return sum(s.green for s in self.stages) + self.lost_time

    def phases(self) -> list[RenderedPhase]:
        """Expand stages into SUMO phases, deriving yellow and all-red."""
        out: list[RenderedPhase] = []
        n = len(self.stages)
        for i, stage in enumerate(self.stages):
            out.append(RenderedPhase(state=stage.state, duration=stage.green, stage=i))
            nxt = self.stages[(i + 1) % n].state
            ending = [c in "Gg" and x == "r" for c, x in zip(stage.state, nxt)]
            if not any(ending):
                continue
            yellow = "".join("y" if e else c for c, e in zip(stage.state, ending))
            out.append(RenderedPhase(state=yellow, duration=self.yellow, stage=None))
            if self.all_red > 0:
                red = "".join("r" if e else c for c, e in zip(stage.state, ending))
                out.append(RenderedPhase(state=red, duration=self.all_red, stage=None))
        return out


class NetworkPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "plan"
    tls: dict[str, TlsPlan]
    actuated: bool = False

    def signature(self) -> str:
        payload = json.dumps(
            {k: v.model_dump() for k, v in sorted(self.tls.items())} | {"_a": self.actuated},
            sort_keys=True,
        )
        return hashlib.sha1(payload.encode()).hexdigest()[:12]

    def to_add_xml(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        root = ET.Element("additional")
        for tls_id, tp in sorted(self.tls.items()):
            logic = ET.SubElement(
                root,
                "tlLogic",
                id=tls_id,
                type="actuated" if self.actuated else "static",
                programID="agent",
                offset=str(tp.offset),
            )
            for ph in tp.phases():
                attrs = {"duration": str(ph.duration), "state": ph.state}
                if self.actuated and ph.stage is not None:
                    attrs["minDur"] = str(ph.duration)
                    attrs["maxDur"] = str(min(ph.duration + ACTUATED_EXTENSION, MAX_ACTUATED_GREEN))
                ET.SubElement(logic, "phase", attrs)
        ET.indent(root)
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        return path

    def to_json(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return path

    @classmethod
    def from_json(cls, path: str | Path) -> "NetworkPlan":
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))


def repair_greens(greens: list[float], mins: list[int], maxs: list[int], target: int) -> list[int]:
    """Integer greens summing to target within [min, max]; keeps proportions where possible."""
    if sum(mins) > target or sum(maxs) < target:
        raise ValueError(f"cannot fit greens: mins={mins}, maxs={maxs}, target={target}")
    values = [max(lo, min(hi, float(g))) for g, lo, hi in zip(greens, mins, maxs)]
    for _ in range(50):
        gap = target - sum(values)
        if abs(gap) < 1e-9:
            break
        room = [hi - v if gap > 0 else v - lo for v, lo, hi in zip(values, mins, maxs)]
        total = sum(room)
        if total <= 0:
            break
        values = [v + gap * r / total for v, r in zip(values, room)]
    result = [int(v) for v in values]
    order = sorted(range(len(values)), key=lambda i: values[i] - result[i], reverse=True)
    i = 0
    while sum(result) < target:
        k = order[i % len(order)]
        if result[k] < maxs[k]:
            result[k] += 1
        i += 1
    while sum(result) > target:
        k = order[-1 - (i % len(order))]
        if result[k] > mins[k]:
            result[k] -= 1
        i += 1
    return result


def set_tls_cycle(tp: TlsPlan, topo: TlsTopology, cycle: int, rules: Rules) -> TlsPlan:
    """Scale a signal's greens to reach a target cycle length."""
    mins = [topo.min_green(s.state, rules) for s in tp.stages]
    maxs = [rules.max_green] * len(tp.stages)
    target = cycle - tp.lost_time
    new = repair_greens([s.green * target / max(1, sum(x.green for x in tp.stages)) for s in tp.stages], mins, maxs, target)
    stages = [Stage(state=s.state, green=g) for s, g in zip(tp.stages, new)]
    return tp.model_copy(update={"stages": stages, "offset": tp.offset % cycle})


def plan_from_net(net_path: str | Path, rules: Rules, name: str = "default", cycle: int | None = 90) -> NetworkPlan:
    """Extract the network's generated program as a stage-based plan.

    Interval phases are dropped and re-derived, so every plan compared in this project
    uses the same yellow and all-red times.
    """
    net = sumolib.net.readNet(str(net_path), withPrograms=True)
    topo = read_topology(str(net_path))
    plans: dict[str, TlsPlan] = {}
    for tls in net.getTrafficLights():
        program = next(iter(tls.getPrograms().values()))
        stages = [
            Stage(state=ph.state, green=int(ph.duration))
            for ph in program.getPhases()
            if "y" not in ph.state and any(c in "Gg" for c in ph.state)
        ]
        tp = TlsPlan(id=tls.getID(), stages=stages, yellow=rules.yellow, all_red=rules.all_red)
        plans[tls.getID()] = set_tls_cycle(tp, topo[tls.getID()], cycle or tp.cycle, rules)
    return NetworkPlan(name=name, tls=plans)
