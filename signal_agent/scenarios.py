"""Frozen evaluation scenarios: road networks and traffic demand.

Three networks (single intersection, arterial corridor, 3x3 grid) and demand variants
for stress testing. Everything is generated deterministically from the tables here.
Arrivals are Poisson (`exp` flow periods), so each simulation seed draws different traffic.
"""

from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import sumolib

from .sumo_env import binary

SPEED = 13.89  # m/s, 50 km/h
DEMAND_END = 3600
SIM_END = 4500  # 15 minutes for queues to drain after demand stops
# Off-peak, peak and off-peak multipliers across the demand hour.
PROFILE = ((0, 900, 0.75), (900, 2700, 1.15), (2700, 3600, 0.75))
VARIANTS = ("nominal", "high", "low", "spike", "blockage")
SCENARIOS = ("single", "corridor", "grid")


@dataclass(frozen=True)
class Scenario:
    name: str
    variant: str
    net: str
    routes: str
    additionals: tuple[str, ...] = ()
    end: int = SIM_END
    corridor: tuple[str, ...] = ()  # signals along the main street, west to east
    corridor_edges: tuple[str, ...] = ()  # eastbound main-street edges, for time-space plots
    meta: dict = field(default_factory=dict, hash=False, compare=False)


@dataclass
class Layout:
    nodes: dict[str, tuple[float, float]]
    signals: set[str]
    edges: list[tuple[str, str, int]]  # from, to, lanes
    flows: list[tuple[str, str, float]]  # origin edge, destination edge, veh/h
    corridor: tuple[str, ...] = ()
    corridor_edges: tuple[str, ...] = ()
    hot_approach: str = ""  # most loaded entry edge, the target of stress events


def _two_way(edges: list, a: str, b: str, lanes_ab: int, lanes_ba: int) -> None:
    edges.append((a, b, lanes_ab))
    edges.append((b, a, lanes_ba))


def single_layout() -> Layout:
    nodes = {"C": (0, 0), "N": (0, 400), "S": (0, -400), "E": (400, 0), "W": (-400, 0)}
    edges: list = []
    _two_way(edges, "W", "C", 3, 2)
    _two_way(edges, "E", "C", 3, 2)
    _two_way(edges, "N", "C", 2, 1)
    _two_way(edges, "S", "C", 2, 1)
    flows = [
        ("W_C", "C_E", 980), ("W_C", "C_N", 190), ("W_C", "C_S", 110),
        ("E_C", "C_W", 620), ("E_C", "C_S", 90), ("E_C", "C_N", 70),
        ("N_C", "C_S", 190), ("N_C", "C_E", 70), ("N_C", "C_W", 60),
        ("S_C", "C_N", 380), ("S_C", "C_W", 130), ("S_C", "C_E", 70),
    ]
    return Layout(nodes, {"C"}, edges, flows, ("C",), ("W_C", "C_E"), "W_C")


def corridor_layout() -> Layout:
    # Uneven spacing, so no single trivial offset works for every pair.
    xs = {"A": 0, "B": 320, "C": 560, "D": 920}
    nodes: dict[str, tuple[float, float]] = {k: (v, 0) for k, v in xs.items()}
    nodes |= {"W": (-400, 0), "E": (1320, 0)}
    edges: list = []
    _two_way(edges, "W", "A", 3, 2)
    _two_way(edges, "A", "B", 3, 3)
    _two_way(edges, "B", "C", 3, 3)
    _two_way(edges, "C", "D", 3, 3)
    _two_way(edges, "D", "E", 2, 3)
    for k, x in xs.items():
        nodes[f"{k}n"] = (x, 300)
        nodes[f"{k}s"] = (x, -300)
        _two_way(edges, f"{k}n", k, 2, 1)
        _two_way(edges, f"{k}s", k, 2, 1)
    flows = [
        ("W_A", "D_E", 800), ("E_D", "A_W", 520),
        ("W_A", "A_An", 90), ("W_A", "B_Bs", 80), ("W_A", "C_Cn", 80),
        ("E_D", "C_Cs", 70), ("E_D", "B_Bn", 70), ("E_D", "D_Ds", 60),
        ("An_A", "A_As", 120), ("As_A", "A_An", 140), ("An_A", "D_E", 70), ("As_A", "D_E", 60),
        ("Bn_B", "B_Bs", 240), ("Bs_B", "B_Bn", 170), ("Bn_B", "D_E", 60), ("Bs_B", "A_W", 60),
        ("Cn_C", "C_Cs", 110), ("Cs_C", "C_Cn", 150), ("Cn_C", "A_W", 60), ("Cs_C", "D_E", 60),
        ("Dn_D", "D_Ds", 170), ("Ds_D", "D_Dn", 110), ("Dn_D", "A_W", 80), ("Ds_D", "A_W", 60),
    ]
    return Layout(nodes, set(xs), edges, flows, tuple(xs), ("W_A", "A_B", "B_C", "C_D", "D_E"), "W_A")


def grid_layout() -> Layout:
    spacing = 300
    nodes: dict[str, tuple[float, float]] = {}
    signals: set[str] = set()
    for r in range(3):
        for c in range(3):
            name = f"G{r}{c}"
            nodes[name] = (c * spacing, r * spacing)
            signals.add(name)
    for i in range(3):
        nodes[f"W{i}"] = (-400, i * spacing)
        nodes[f"E{i}"] = (2 * spacing + 400, i * spacing)
        nodes[f"S{i}"] = (i * spacing, -400)
        nodes[f"N{i}"] = (i * spacing, 2 * spacing + 400)
    edges: list = []
    for r in range(3):  # east-west arterials have left-turn lanes and carry more traffic
        _two_way(edges, f"W{r}", f"G{r}0", 3, 2)
        _two_way(edges, f"G{r}0", f"G{r}1", 3, 3)
        _two_way(edges, f"G{r}1", f"G{r}2", 3, 3)
        _two_way(edges, f"G{r}2", f"E{r}", 2, 3)
    for c in range(3):
        _two_way(edges, f"S{c}", f"G0{c}", 2, 1)
        _two_way(edges, f"G0{c}", f"G1{c}", 2, 2)
        _two_way(edges, f"G1{c}", f"G2{c}", 2, 2)
        _two_way(edges, f"G2{c}", f"N{c}", 1, 2)
    entries = {
        "W0_G00": 420, "W1_G10": 980, "W2_G20": 380,
        "E0_G02": 340, "E1_G12": 720, "E2_G22": 340,
        "S0_G00": 210, "S1_G01": 460, "S2_G02": 180,
        "N0_G20": 180, "N1_G21": 380, "N2_G22": 210,
    }
    exits = {
        "W": ["G00_W0", "G10_W1", "G20_W2"], "E": ["G02_E0", "G12_E1", "G22_E2"],
        "S": ["G00_S0", "G01_S1", "G02_S2"], "N": ["G20_N0", "G21_N1", "G22_N2"],
    }
    opposite = {"W": "E", "E": "W", "S": "N", "N": "S"}
    flows: list = []
    for entry, rate in entries.items():
        side, index = entry[0], int(entry[1])
        # 70% go straight across, 30% split across the two perpendicular sides' same-index exits.
        flows.append((entry, exits[opposite[side]][index], rate * 0.70))
        others = [s for s in "WESN" if s not in (side, opposite[side])]
        for s in others:
            flows.append((entry, exits[s][index], rate * 0.15))
    corridor = ("G10", "G11", "G12")
    return Layout(nodes, signals, edges, flows, corridor, ("W1_G10", "G10_G11", "G11_G12", "G12_E1"), "W1_G10")


LAYOUTS = {"single": single_layout, "corridor": corridor_layout, "grid": grid_layout}


def _write_network(layout: Layout, folder: Path) -> Path:
    nod = ET.Element("nodes")
    for nid, (x, y) in layout.nodes.items():
        ET.SubElement(
            nod, "node", id=nid, x=str(x), y=str(y),
            type="traffic_light" if nid in layout.signals else "priority",
        )
    ET.ElementTree(nod).write(folder / "net.nod.xml", encoding="utf-8")
    edg = ET.Element("edges")
    for a, b, lanes in layout.edges:
        ET.SubElement(edg, "edge", {"id": f"{a}_{b}", "from": a, "to": b, "numLanes": str(lanes), "speed": str(SPEED)})
    ET.ElementTree(edg).write(folder / "net.edg.xml", encoding="utf-8")
    out = folder / "scenario.net.xml"
    subprocess.run(
        [
            binary("netconvert"), "-n", str(folder / "net.nod.xml"), "-e", str(folder / "net.edg.xml"),
            "-o", str(out), "--no-turnarounds", "--tls.default-type", "static", "--no-warnings",
        ],
        check=True, capture_output=True, text=True,
    )
    return out


def _write_routes(layout: Layout, folder: Path, variant: str) -> Path:
    scale = {"high": 1.20, "low": 0.80}.get(variant, 1.0)
    root = ET.Element("routes")
    ET.SubElement(root, "vType", id="car", vClass="passenger", speedDev="0.1", sigma="0.5")
    entries: list[tuple[int, dict]] = []

    def add(fid: str, origin: str, dest: str, begin: int, end: int, vph: float) -> None:
        if vph <= 0:
            return
        entries.append((begin, {
            "id": fid, "type": "car", "from": origin, "to": dest,
            "begin": str(begin), "end": str(end), "period": f"exp({vph / 3600:.6f})",
            "departLane": "best", "departSpeed": "max",
        }))

    for i, (origin, dest, vph) in enumerate(layout.flows):
        for p, (begin, end, mult) in enumerate(PROFILE):
            add(f"f{i}_{p}", origin, dest, begin, end, vph * mult * scale)
    if variant == "spike":
        # Ten-minute surge on the busiest approach, for instance a stadium letting out.
        extra = [(o, d, v) for o, d, v in layout.flows if o == layout.hot_approach]
        for i, (origin, dest, vph) in enumerate(extra):
            add(f"spike{i}", origin, dest, 1500, 2100, vph * 0.60)
    entries.sort(key=lambda e: e[0])
    for _, attrs in entries:
        ET.SubElement(root, "flow", attrs)
    path = folder / f"{variant}.rou.xml"
    ET.ElementTree(root).write(path, encoding="utf-8")
    return path


def _write_incident(layout: Layout, folder: Path, net_path: Path) -> Path:
    """A vehicle stalls at the stop line of the busiest approach's middle lane for 15 minutes.

    At the stop line it removes discharge capacity. Further upstream, drivers would simply
    merge around it and return to the lane, and intersection capacity would barely change.
    """
    root = ET.Element("additional")
    lane_length = sumolib.net.readNet(str(net_path)).getLane(f"{layout.hot_approach}_1").getLength()
    ET.SubElement(root, "vType", id="incident_car", vClass="passenger", color="1,0,0")
    edge = layout.hot_approach
    ET.SubElement(root, "route", id="incident_route", edges=edge)
    vehicle = ET.SubElement(
        root, "vehicle", id="incident", type="incident_car", route="incident_route",
        depart="1500", departLane="1", departPos="0", departSpeed="0",
    )
    ET.SubElement(vehicle, "stop", lane=f"{edge}_1", endPos=f"{lane_length - 10:.1f}", duration="900")
    path = folder / "incident.add.xml"
    ET.ElementTree(root).write(path, encoding="utf-8")
    return path


def build_scenario(name: str, variant: str = "nominal", build_dir: str | Path = "build") -> Scenario:
    if name not in LAYOUTS:
        raise ValueError(f"unknown scenario {name!r}, expected one of {SCENARIOS}")
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}, expected one of {VARIANTS}")
    layout = LAYOUTS[name]()
    folder = Path(build_dir).resolve() / name
    folder.mkdir(parents=True, exist_ok=True)
    net = folder / "scenario.net.xml"
    if not net.exists():
        net = _write_network(layout, folder)
    routes = _write_routes(layout, folder, variant)
    additionals = (str(_write_incident(layout, folder, net)),) if variant == "blockage" else ()
    return Scenario(
        name=name, variant=variant, net=str(net), routes=str(routes), additionals=additionals,
        corridor=layout.corridor, corridor_edges=layout.corridor_edges,
        meta={"hot_approach": layout.hot_approach, "demand_vph": sum(v for _, _, v in layout.flows)},
    )


def custom_scenario(net: str | Path, routes: str | Path, name: str = "custom", end: int = SIM_END) -> Scenario:
    """Wrap a user-supplied .net.xml and .rou.xml pair."""
    return Scenario(name=name, variant="nominal", net=str(Path(net).resolve()), routes=str(Path(routes).resolve()), end=end)
