"""Record real vehicle positions and signal states from SUMO, for the deck's replay animations.

Run from the project root with the project's Python:
    .venv/Scripts/python presentation/extract_replay.py
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from signal_agent.config import Settings  # noqa: E402
from signal_agent.plan import NetworkPlan, read_topology  # noqa: E402
from signal_agent.scenarios import build_scenario  # noqa: E402
from signal_agent.simulate import StepHook, run_simulation  # noqa: E402

BEGIN, END = 1500, 1800  # five minutes of the peak period


class Recorder(StepHook):
    def __init__(self, tls_ids: list[str]):
        self.tls_ids = tls_ids
        self.frames: list[dict] = []

    def on_step(self, conn, t, telemetry) -> None:
        if not BEGIN <= t <= END:
            return
        vehicles = []
        halted = 0
        for vid in conn.vehicle.getIDList():
            x, y = conn.vehicle.getPosition(vid)
            speed = conn.vehicle.getSpeed(vid)
            halted += speed < 0.1
            vehicles.append([vid, round(x, 1), round(y, 1), round(speed, 1), round(conn.vehicle.getAngle(vid))])
        signals = {tid: conn.trafficlight.getRedYellowGreenState(tid) for tid in self.tls_ids}
        self.frames.append({"t": t, "v": vehicles, "s": signals, "halted": halted})


def record(name: str, plans: dict[str, NetworkPlan], seed: int, settings: Settings, build_dir: str) -> dict:
    scenario = build_scenario(name, build_dir=build_dir)
    topology = read_topology(scenario.net)
    out: dict = {
        "scenario": name, "seed": seed, "begin": BEGIN, "end": END,
        "tls": {
            tid: {
                "position": list(topo.position),
                "links": [{"index": l.index, "approach": l.approach, "direction": l.direction, "lane": l.in_lane} for l in topo.links],
            }
            for tid, topo in topology.items()
        },
        "corridor": list(scenario.corridor),
        "runs": {},
    }
    short = dataclasses.replace(scenario, end=END)
    for key, plan in plans.items():
        path = plan.to_add_xml(Path(build_dir) / f"_replay_{name}_{key}.add.xml")
        recorder = Recorder(sorted(plan.tls))
        run_simulation(short, str(path), seed, plan, hook=recorder)
        path.unlink()
        out["runs"][key] = {"frames": recorder.frames, "cycle": next(iter(plan.tls.values())).cycle}
        print(name, key, "frames", len(recorder.frames), "peak halted", max(f["halted"] for f in recorder.frames))
    return out


if __name__ == "__main__":
    settings = Settings()
    results = ROOT / "results"
    build_dir = str(ROOT / "build")
    data_dir = ROOT / "presentation" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in ("single", "corridor"):
        plans = {
            "default": NetworkPlan.from_json(results / "runs" / f"{name}_default.baseline.json"),
            "final": NetworkPlan.from_json(results / "signal_plans" / f"{name}.plan.json"),
        }
        replay = record(name, plans, settings.seeds.holdout[0], settings, build_dir)
        (data_dir / f"replay_{name}.json").write_text(json.dumps(replay, separators=(",", ":")), encoding="utf-8")
