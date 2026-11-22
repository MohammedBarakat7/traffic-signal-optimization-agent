"""Independent check of the deliverables.

Replays each exported .add.xml with the plain `sumo` binary in a new process, without libsumo
and without any agent code, then compares the result with the pipeline's own numbers. It also
re-runs the safety validator on the file as parsed back from disk, not on the in-memory plan.
"""

from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import Settings
from .plan import NetworkPlan, Stage, TlsPlan, read_topology
from .safety import validate_plan
from .scenarios import SCENARIOS, Scenario, build_scenario
from .simulate import Evaluator
from .sumo_env import binary

log = logging.getLogger(__name__)


def parse_add_xml(path: str | Path, template: NetworkPlan) -> NetworkPlan:
    """Read a signal file back into a plan. Stages are the phases with no yellow or clearance role."""
    root = ET.parse(path).getroot()
    out: dict[str, TlsPlan] = {}
    for logic in root.findall("tlLogic"):
        tid = logic.get("id")
        known = {s.state for s in template.tls[tid].stages}
        stages = [
            Stage(state=ph.get("state"), green=int(float(ph.get("duration"))))
            for ph in logic.findall("phase")
            if ph.get("state") in known
        ]
        out[tid] = TlsPlan(
            id=tid, stages=stages, offset=int(float(logic.get("offset", 0))),
            yellow=template.tls[tid].yellow, all_red=template.tls[tid].all_red,
        )
    return NetworkPlan(name=f"parsed_{Path(path).stem}", tls=out)


def replay_with_cli(scenario: Scenario, add_file: str | Path, seed: int) -> dict[str, float]:
    """Mean delay and trip count from a plain SUMO subprocess."""
    with tempfile.TemporaryDirectory(prefix="signal_verify_") as tmp:
        trip = Path(tmp) / "trip.xml"
        subprocess.run(
            [
                binary("sumo"), "-n", scenario.net, "-r", scenario.routes, "-a", str(add_file),
                "--seed", str(seed), "--begin", "0", "--end", str(scenario.end),
                "--tripinfo-output", str(trip), "--tripinfo-output.write-unfinished", "true",
                "--device.emissions.probability", "1", "--no-step-log", "true", "--no-warnings", "true",
                "--duration-log.disable", "true", "--time-to-teleport", "300", "--collision.action", "warn",
            ],
            check=True, capture_output=True, text=True,
        )
        delays = []
        for _, el in ET.iterparse(trip):
            if el.tag == "tripinfo":
                delays.append(float(el.get("timeLoss", 0)) + float(el.get("departDelay", 0)))
                el.clear()
    return {"mean_delay": sum(delays) / max(1, len(delays)), "vehicles": float(len(delays))}


def verify_exports(settings: Settings, scenarios=SCENARIOS, seeds: list[int] | None = None, tolerance_s: float = 0.01) -> dict:
    root = Path(settings.results_dir)
    seeds = seeds or settings.seeds.holdout[:3]
    report: dict = {}
    for name in scenarios:
        scenario = build_scenario(name, build_dir=settings.build_dir)
        topology = read_topology(scenario.net)
        add_file = root / "signal_plans" / f"{name}.add.xml"
        plan = NetworkPlan.from_json(root / "signal_plans" / f"{name}.plan.json")
        reference = NetworkPlan.from_json(root / "runs" / f"{name}_default.baseline.json")
        parsed = parse_add_xml(add_file, plan)
        violations = [str(v) for v in validate_plan(parsed, topology, settings.rules, reference)]
        evaluator = Evaluator(scenario, settings.objective, settings.workers)
        pipeline = evaluator.evaluate(plan, seeds)
        checks = []
        for result in pipeline.results:
            cli = replay_with_cli(scenario, add_file, result.seed)
            difference = abs(cli["mean_delay"] - result.metrics["mean_delay"])
            checks.append({
                "seed": result.seed, "pipeline_delay": round(result.metrics["mean_delay"], 4),
                "cli_delay": round(cli["mean_delay"], 4), "difference": round(difference, 6), "match": difference <= tolerance_s,
            })
        report[name] = {
            "file": str(add_file.as_posix()), "safety_violations": violations, "replays": checks,
            "verified": not violations and all(c["match"] for c in checks),
        }
        log.info("verify %s: %s", name, "PASS" if report[name]["verified"] else "FAIL")
    (root / "signal_plans" / "verification.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report
