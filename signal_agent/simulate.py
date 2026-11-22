"""Headless SUMO runs through libsumo, with the telemetry engine.

`run_simulation` returns one seed's metrics plus a per-stage diagnostic table.
`Evaluator` runs a plan across seeds in parallel and caches the result, using the same
seeds for every candidate so that comparisons are paired.
"""

from __future__ import annotations

import os
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .config import ObjectiveWeights
from .plan import NetworkPlan, TlsTopology, read_topology
from .scenarios import Scenario
from .sumo_env import binary

SAMPLE_S = 5  # telemetry sampling period
QUEUE_BIN_S = 60  # resolution of the queue time series
PEAK = (900, 2700)  # stage statistics describe the peak period
INCIDENT_ID = "incident"
SPILLBACK_FILL = 0.75  # share of a lane's storage that counts as about to spill back


@dataclass
class SimResult:
    seed: int
    metrics: dict[str, float]
    origin_delay: dict[str, float]
    stages: dict[str, list[dict]]
    queue_series: list[float]
    lane_flow_vph: dict[str, float] = field(default_factory=dict)


class StepHook:
    """Called once per simulated second, used by the online controller."""

    def on_step(self, conn, t: int, telemetry: "TelemetryEngine") -> None:  # pragma: no cover
        raise NotImplementedError


class TelemetryEngine:
    """Samples queues, residual queues, idle green and spillback from a running simulation."""

    def __init__(self, conn, topology: dict[str, TlsTopology], plan: NetworkPlan, track_flow: bool = False):
        self.conn = conn
        self.track_flow = track_flow
        self.topology = topology
        self.plan = plan
        self.phase_stage = {tid: [p.stage for p in tp.phases()] for tid, tp in plan.tls.items()}
        self.window_seconds = 0
        self.stage_lanes = {
            tid: [topology[tid].stage_lanes(s.state) for s in tp.stages] for tid, tp in plan.tls.items()
        }
        self.lanes = sorted({l.in_lane for t in topology.values() for l in t.links})
        self.capacity = {lane: max(1.0, conn.lane.getLength(lane) / 7.5) for lane in self.lanes}
        self.halting: dict[str, int] = {lane: 0 for lane in self.lanes}
        self.prev_ids: dict[str, set] = {lane: set() for lane in self.lanes}
        self.lane_exits: dict[str, int] = {lane: 0 for lane in self.lanes}
        self.last_phase = {tid: conn.trafficlight.getPhase(tid) for tid in plan.tls}
        self.reset_window()
        self.queue_series: list[float] = []
        self._bin: list[int] = []
        self.queue_sum = 0.0
        self.queue_samples = 0
        self.queue_max = 0
        self.spill_hits = 0
        self.spill_samples = 0
        self.idle_co2_mg = 0.0

    def reset_window(self) -> None:
        self.win: dict[str, list[dict]] = {
            tid: [
                {"queue_sum": 0.0, "n": 0, "active_n": 0, "idle_n": 0, "residual_sum": 0.0, "residual_n": 0, "queue_max": 0}
                for _ in tp.stages
            ]
            for tid, tp in self.plan.tls.items()
        }

    def step(self, t: int, in_stats_window: bool) -> None:
        conn = self.conn
        if self.track_flow:
            for lane in self.lanes:
                ids = set(conn.lane.getLastStepVehicleIDs(lane))
                self.lane_exits[lane] += len(self.prev_ids[lane] - ids) if in_stats_window else 0
                self.prev_ids[lane] = ids
        sampling = t % SAMPLE_S == 0
        if sampling:
            for lane in self.lanes:
                self.halting[lane] = conn.lane.getLastStepHaltingNumber(lane)
            total = sum(self.halting.values())
            self.queue_sum += total
            self.queue_samples += 1
            self.queue_max = max(self.queue_max, total)
            self._bin.append(total)
            if len(self._bin) * SAMPLE_S >= QUEUE_BIN_S:
                self.queue_series.append(float(np.mean(self._bin)))
                self._bin = []
            self.spill_samples += len(self.lanes)
            self.spill_hits += sum(self.halting[l] >= SPILLBACK_FILL * self.capacity[l] for l in self.lanes)
            for veh in conn.vehicle.getIDList():
                if conn.vehicle.getSpeed(veh) < 0.1:
                    self.idle_co2_mg += conn.vehicle.getCO2Emission(veh) * SAMPLE_S

        if not in_stats_window:
            for tid in self.plan.tls:
                self.last_phase[tid] = conn.trafficlight.getPhase(tid)
            return
        for tid in self.plan.tls:
            phase = conn.trafficlight.getPhase(tid)
            mapping = self.phase_stage[tid]
            current = mapping[phase] if phase < len(mapping) else None
            previous = self.last_phase[tid]
            prev_stage = mapping[previous] if previous < len(mapping) else None
            if prev_stage is not None and phase != previous:
                # The stage just ended: how many vehicles did its green leave behind?
                w = self.win[tid][prev_stage]
                w["residual_sum"] += sum(conn.lane.getLastStepHaltingNumber(l) for l in self.stage_lanes[tid][prev_stage])
                w["residual_n"] += 1
            self.last_phase[tid] = phase
            if sampling:
                for i, lanes in enumerate(self.stage_lanes[tid]):
                    q = sum(self.halting.get(l, 0) for l in lanes)
                    w = self.win[tid][i]
                    w["queue_sum"] += q
                    w["n"] += 1
                    w["queue_max"] = max(w["queue_max"], q)
                    if current == i:
                        w["active_n"] += 1
                        w["idle_n"] += q == 0

    def stage_table(self) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for tid, stages in self.win.items():
            rows = []
            for i, w in enumerate(stages):
                rows.append({
                    "stage": i,
                    "queue": w["queue_sum"] / max(1, w["n"]),
                    "queue_max": w["queue_max"],
                    "residual": w["residual_sum"] / max(1, w["residual_n"]),
                    "idle_pct": 100.0 * w["idle_n"] / max(1, w["active_n"]),
                })
            out[tid] = rows
        return out

    def finish(self, window_s: float) -> None:
        if self._bin:
            self.queue_series.append(float(np.mean(self._bin)))
        self.lane_flow = {l: 3600.0 * n / window_s for l, n in self.lane_exits.items()}


def _parse_tripinfo(path: Path) -> tuple[dict[str, float], dict[str, float]]:
    rows = []
    for _, el in ET.iterparse(path):
        if el.tag != "tripinfo":
            continue
        if el.get("id") == INCIDENT_ID:
            el.clear()
            continue
        emission = el.find("emissions")
        arrival = float(el.get("arrival", -1))
        depart = float(el.get("depart", -1))
        depart_lane = el.get("departLane", "")
        rows.append({
            "id": el.get("id"),
            "origin": depart_lane.rsplit("_", 1)[0] if depart_lane else "",
            "finished": arrival >= 0,
            "inserted": depart >= 0,
            "delay": float(el.get("timeLoss", 0)) + float(el.get("departDelay", 0)),
            "wait": float(el.get("waitingTime", 0)),
            "duration": float(el.get("duration", 0)),
            "co2": float(emission.get("CO2_abs", 0)) if emission is not None else 0.0,
            "fuel": float(emission.get("fuel_abs", 0)) if emission is not None else 0.0,
        })
        el.clear()
    n = len(rows)
    delay = np.array([r["delay"] for r in rows]) if rows else np.zeros(1)
    finished = [r for r in rows if r["finished"]]
    by_origin: dict[str, list[float]] = {}
    for r in rows:
        if r["origin"]:
            by_origin.setdefault(r["origin"], []).append(r["delay"])
    metrics = {
        "vehicles": float(n),
        "completed": float(len(finished)),
        "unfinished": float(n - len(finished)),
        "mean_delay": float(delay.mean()),
        "p95_delay": float(np.percentile(delay, 95)),
        "mean_wait": float(np.mean([r["wait"] for r in rows])) if rows else 0.0,
        "mean_travel": float(np.mean([r["duration"] for r in finished])) if finished else 0.0,
        "co2_kg": sum(r["co2"] for r in rows) / 1e6,
        "fuel_kg": sum(r["fuel"] for r in rows) / 1e6,
    }
    origin_delay = {k: float(np.mean(v)) for k, v in sorted(by_origin.items())}
    return metrics, origin_delay


def run_simulation(
    scenario: Scenario,
    plan_path: str | None,
    seed: int,
    plan: NetworkPlan,
    hook: StepHook | None = None,
    extra_args: list[str] | None = None,
    track_flow: bool = False,
) -> SimResult:
    """Run one seed headlessly and return its metrics. Not safe to call concurrently in one process."""
    import libsumo as traci

    topology = read_topology(scenario.net)
    with tempfile.TemporaryDirectory(prefix="signal_agent_") as tmp:
        trip = Path(tmp) / "trip.xml"
        additionals = [str(plan_path)] if plan_path else []
        additionals.extend(scenario.additionals)
        cmd = [
            binary("sumo"), "-n", scenario.net, "-r", scenario.routes,
            "--seed", str(seed), "--begin", "0", "--end", str(scenario.end),
            "--tripinfo-output", str(trip), "--tripinfo-output.write-unfinished", "true",
            "--device.emissions.probability", "1",
            "--no-step-log", "true", "--no-warnings", "true", "--duration-log.disable", "true",
            "--time-to-teleport", "300", "--collision.action", "warn",
        ]
        if additionals:
            cmd += ["-a", ",".join(additionals)]
        cmd += extra_args or []
        traci.start(cmd)
        try:
            telemetry = TelemetryEngine(traci, topology, plan, track_flow)
            teleports = 0
            collisions = 0
            for t in range(1, scenario.end + 1):
                traci.simulationStep()
                teleports += traci.simulation.getStartingTeleportNumber()
                collisions += traci.simulation.getCollidingVehiclesNumber()
                telemetry.step(t, PEAK[0] <= t < PEAK[1])
                if hook is not None:
                    hook.on_step(traci, t, telemetry)
            # Vehicles still waiting to enter never appear in tripinfo, so count them here.
            insertion_backlog = max(0, traci.simulation.getMinExpectedNumber() - traci.vehicle.getIDCount())
        finally:
            traci.close()
        telemetry.finish(PEAK[1] - PEAK[0])
        metrics, origin_delay = _parse_tripinfo(trip)

    metrics.update(
        teleports=float(teleports),
        collisions=float(collisions),
        insertion_backlog=float(insertion_backlog),
        mean_queue=telemetry.queue_sum / max(1, telemetry.queue_samples),
        max_queue=float(telemetry.queue_max),
        spillback_pct=100.0 * telemetry.spill_hits / max(1, telemetry.spill_samples),
        idle_co2_kg=telemetry.idle_co2_mg / 1e6,
        throughput=metrics["completed"],
        worst_origin_delay=max(origin_delay.values()) if origin_delay else 0.0,
    )
    return SimResult(seed, metrics, origin_delay, telemetry.stage_table(), telemetry.queue_series, telemetry.lane_flow)


def objective(metrics: dict[str, float], weights: ObjectiveWeights) -> float:
    """Single score to minimise, in seconds of delay per vehicle. Lower is better."""
    vehicles = max(1.0, metrics["vehicles"])
    return (
        metrics["mean_delay"]
        + weights.worst_origin * max(0.0, metrics["worst_origin_delay"] - metrics["mean_delay"])
        + weights.teleport_per_100 * 100.0 * metrics["teleports"] / vehicles
        + weights.unfinished_per_100 * 100.0 * (metrics["unfinished"] + metrics["insertion_backlog"]) / vehicles
        + weights.spillback * metrics["spillback_pct"]
    )


@dataclass
class Evaluation:
    plan: NetworkPlan
    seeds: list[int]
    results: list[SimResult]
    metrics: dict[str, float]
    score: float
    stages: dict[str, list[dict]]
    origin_delay: dict[str, float]
    lane_flow_vph: dict[str, float]


def _aggregate(plan: NetworkPlan, seeds: list[int], results: list[SimResult], weights: ObjectiveWeights) -> Evaluation:
    keys = results[0].metrics.keys()
    metrics = {k: float(np.mean([r.metrics[k] for r in results])) for k in keys}
    score = float(np.mean([objective(r.metrics, weights) for r in results]))
    stages: dict[str, list[dict]] = {}
    for tid, rows in results[0].stages.items():
        stages[tid] = [
            {k: float(np.mean([r.stages[tid][i][k] for r in results])) for k in rows[i]}
            for i in range(len(rows))
        ]
    origins = results[0].origin_delay.keys()
    origin = {k: float(np.mean([r.origin_delay.get(k, 0.0) for r in results])) for k in origins}
    lanes = results[0].lane_flow_vph.keys()
    flow = {k: float(np.mean([r.lane_flow_vph[k] for r in results])) for k in lanes}
    return Evaluation(plan, seeds, results, metrics, score, stages, origin, flow)


def _worker(args: tuple) -> SimResult:
    scenario, plan_path, seed, plan_json, track_flow = args
    return run_simulation(scenario, plan_path, seed, NetworkPlan.model_validate_json(plan_json), track_flow=track_flow)


_POOL: ProcessPoolExecutor | None = None


def shared_pool(workers: int) -> ProcessPoolExecutor:
    """One long-lived worker pool. Each libsumo instance needs its own process."""
    global _POOL
    if _POOL is None:
        _POOL = ProcessPoolExecutor(max_workers=workers)
    return _POOL


class Evaluator:
    """Evaluates plans on fixed seeds, in parallel, and caches by plan signature."""

    def __init__(self, scenario: Scenario, weights: ObjectiveWeights, workers: int = 6):
        self.scenario = scenario
        self.weights = weights
        self.workers = workers
        self.cache: dict[tuple, Evaluation] = {}
        self.sim_runs = 0
        self._tmp = tempfile.TemporaryDirectory(prefix="signal_plans_")

    def evaluate(self, plan: NetworkPlan, seeds: list[int], track_flow: bool = False) -> Evaluation:
        key = (plan.signature(), tuple(seeds), track_flow)
        if key in self.cache:
            return self.cache[key]
        path = plan.to_add_xml(Path(self._tmp.name) / f"{plan.signature()}.add.xml")
        jobs = [(self.scenario, str(path), s, plan.model_dump_json(), track_flow) for s in seeds]
        if self.workers > 1 and len(seeds) > 1:
            results = list(shared_pool(self.workers).map(_worker, jobs))
        else:
            results = [_worker(j) for j in jobs]
        self.sim_runs += len(seeds)
        out = _aggregate(plan, seeds, results, self.weights)
        self.cache[key] = out
        return out


def default_workers() -> int:
    return max(1, min(6, (os.cpu_count() or 2) - 2))
