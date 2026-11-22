"""Real SUMO runs: scenario generation, telemetry, signal driving, and stress variants.

These use a shortened horizon where possible so the suite stays practical.
"""

from __future__ import annotations

import dataclasses
import json
import xml.etree.ElementTree as ET

import pytest

from signal_agent.llm import ScriptedClient
from signal_agent.online import OnlineController, relax_shifts, rule_shifts, within_bound
from signal_agent.plan import plan_from_net, read_topology
from signal_agent.scenarios import PROFILE, SCENARIOS, VARIANTS, build_scenario
from signal_agent.simulate import Evaluator, StepHook, run_simulation
from signal_agent.tools import ShiftGreen, apply_call
from signal_agent.verify import replay_with_cli


def short(scenario, end=600):
    return dataclasses.replace(scenario, end=end)


def run(scenario, plan, tmp_path, seed=1, hook=None, end=600, **kw):
    path = plan.to_add_xml(tmp_path / f"{plan.signature()}.add.xml")
    return run_simulation(short(scenario, end), str(path), seed, plan, hook=hook, **kw)


class Probe(StepHook):
    def __init__(self, tid):
        self.tid = tid
        self.states = []
        self.programs = set()

    def on_step(self, conn, t, telemetry):
        self.states.append((t, conn.trafficlight.getRedYellowGreenState(self.tid), conn.trafficlight.getPhase(self.tid)))
        self.programs.add(conn.trafficlight.getProgram(self.tid))


class TestScenarios:
    @pytest.mark.parametrize("name", SCENARIOS)
    def test_network_has_expected_signal_count(self, name, build_dir):
        scenario = build_scenario(name, build_dir=build_dir)
        assert len(read_topology(scenario.net)) == {"single": 1, "corridor": 4, "grid": 9}[name]

    @pytest.mark.parametrize("variant", VARIANTS)
    def test_every_variant_builds(self, variant, build_dir):
        scenario = build_scenario("single", variant, build_dir)
        assert ET.parse(scenario.routes).getroot().findall("flow")

    def test_unknown_names_rejected(self, build_dir):
        with pytest.raises(ValueError):
            build_scenario("mars", build_dir=build_dir)
        with pytest.raises(ValueError):
            build_scenario("single", "tornado", build_dir)

    def test_arrivals_are_random(self, build_dir):
        scenario = build_scenario("single", build_dir=build_dir)
        assert all(f.get("period").startswith("exp(") for f in ET.parse(scenario.routes).getroot().findall("flow"))

    def test_profile_covers_the_hour_contiguously(self):
        for a, b in zip(PROFILE, PROFILE[1:]):
            assert a[1] == b[0]
        assert PROFILE[0][0] == 0 and PROFILE[-1][1] == 3600

    def test_high_demand_is_really_higher(self, build_dir, tmp_path):
        def total(variant):
            s = build_scenario("single", variant, build_dir)
            rates = [float(f.get("period")[4:-1]) for f in ET.parse(s.routes).getroot().findall("flow")]
            return sum(rates)
        assert total("low") < total("nominal") < total("high")

    def test_spike_adds_flow_only_on_hot_approach(self, build_dir):
        s = build_scenario("corridor", "spike", build_dir)
        spikes = [f for f in ET.parse(s.routes).getroot().findall("flow") if f.get("id").startswith("spike")]
        assert spikes and all(f.get("from") == s.meta["hot_approach"] for f in spikes)

    def test_flow_ids_are_sorted_by_departure(self, build_dir):
        s = build_scenario("corridor", "spike", build_dir)
        begins = [float(f.get("begin")) for f in ET.parse(s.routes).getroot().findall("flow")]
        assert begins == sorted(begins)


class TestSimulation:
    def test_metrics_are_sane(self, single, single_plan, tmp_path):
        m = run(single, single_plan, tmp_path).metrics
        assert m["vehicles"] > 100
        assert m["mean_delay"] > 0
        assert m["co2_kg"] > 0 and m["idle_co2_kg"] > 0
        assert m["idle_co2_kg"] < m["co2_kg"], "idling can only be part of total emissions"
        assert m["max_queue"] >= m["mean_queue"] >= 0
        assert m["collisions"] == 0

    def test_same_seed_is_deterministic(self, single, single_plan, tmp_path):
        a = run(single, single_plan, tmp_path, seed=7).metrics
        b = run(single, single_plan, tmp_path, seed=7).metrics
        assert a["mean_delay"] == b["mean_delay"] and a["vehicles"] == b["vehicles"]

    def test_different_seed_draws_different_traffic(self, single, single_plan, tmp_path):
        a = run(single, single_plan, tmp_path, seed=7).metrics
        b = run(single, single_plan, tmp_path, seed=8).metrics
        assert a["mean_delay"] != b["mean_delay"]

    def test_the_agent_program_is_what_actually_runs(self, single, single_plan, tmp_path):
        probe = Probe("C")
        run(single, single_plan, tmp_path, hook=probe, end=120)
        assert probe.programs == {"agent"}
        expected = {p.state for p in single_plan.tls["C"].phases()}
        assert {s for _, s, _ in probe.states} == expected

    def test_phase_durations_match_the_plan(self, single, single_plan, tmp_path):
        probe = Probe("C")
        run(single, single_plan, tmp_path, hook=probe, end=400)
        changes = [t for (t, _, a), (_, _, b) in zip(probe.states, probe.states[1:]) if a != b]
        phases = single_plan.tls["C"].phases()
        observed = [b - a for a, b in zip(changes, changes[1:])][:len(phases)]
        first_index = probe.states[changes[0]][2]
        expected = [phases[(first_index + i) % len(phases)].duration for i in range(len(observed))]
        assert observed == expected

    def test_offset_delays_the_cycle_start(self, corridor, corridor_plan, tmp_path):
        shifted = corridor_plan.model_copy(update={
            "tls": {**corridor_plan.tls, "A": corridor_plan.tls["A"].model_copy(update={"offset": 10})},
        })
        a, b = Probe("A"), Probe("B")

        class Both(StepHook):
            def on_step(self, conn, t, telemetry):
                a.on_step(conn, t, telemetry)
                b.on_step(conn, t, telemetry)

        run(corridor, shifted, tmp_path, hook=Both(), end=200)
        first_start = lambda p: next(t for (t, _, x), (_, _, y) in zip(p.states, p.states[1:]) if y == 0 and x != 0) + 1
        assert (first_start(a) - first_start(b)) % shifted.tls["A"].cycle == 10

    def test_starving_the_main_street_increases_delay(self, single, single_plan, single_topo, rules):
        """Physics check: the simulator must respond to timing in the expected direction."""
        worse = apply_call(single_plan, ShiftGreen(tls="C", give_to=3, take_from=0, seconds=15), single, single_topo, rules)
        ev = Evaluator(single, _weights(), workers=1)
        seeds = [11, 12]
        assert ev.evaluate(worse, seeds).metrics["mean_delay"] > ev.evaluate(single_plan, seeds).metrics["mean_delay"] * 1.2

    def test_telemetry_table_covers_every_stage(self, corridor, corridor_plan, tmp_path):
        result = run(corridor, corridor_plan, tmp_path, end=1200)
        for tid, tp in corridor_plan.tls.items():
            assert len(result.stages[tid]) == len(tp.stages)
            for row in result.stages[tid]:
                assert row["queue"] >= 0 and 0 <= row["idle_pct"] <= 100 and row["residual"] >= 0

    def test_flow_tracking_measures_lanes(self, single, single_plan, tmp_path):
        result = run(single, single_plan, tmp_path, end=1500, track_flow=True)
        assert sum(result.lane_flow_vph.values()) > 500

    def test_incident_vehicle_is_excluded_from_metrics(self, build_dir, single_plan, tmp_path):
        scenario = build_scenario("single", "blockage", build_dir)
        probe_ids = []

        class Seen(StepHook):
            def on_step(self, conn, t, telemetry):
                if "incident" in conn.vehicle.getIDList():
                    probe_ids.append((t, conn.vehicle.getSpeed("incident"), conn.vehicle.getLaneID("incident")))

        run(scenario, single_plan, tmp_path, hook=Seen(), end=2000)
        assert probe_ids, "the stalled vehicle should exist"
        stopped = [s for _, s, _ in probe_ids if s < 0.1]
        assert len(stopped) > 300, "the stalled vehicle should block its lane"
        assert probe_ids[-1][2].endswith("_1")

    def test_blockage_increases_delay(self, build_dir, corridor_plan):
        nominal = build_scenario("corridor", build_dir=build_dir)
        blocked = build_scenario("corridor", "blockage", build_dir)
        seeds = [21, 22]
        a = Evaluator(nominal, _weights(), 1).evaluate(corridor_plan, seeds).metrics["mean_delay"]
        b = Evaluator(blocked, _weights(), 1).evaluate(corridor_plan, seeds).metrics["mean_delay"]
        assert b > a * 1.05, f"blockage delay {b} vs nominal {a}"


class TestCliReplay:
    def test_plain_sumo_matches_libsumo_exactly(self, single, single_plan, tmp_path):
        scenario = short(single, 900)
        path = single_plan.to_add_xml(tmp_path / "s.add.xml")
        pipeline = run_simulation(scenario, str(path), 5, single_plan).metrics
        cli = replay_with_cli(scenario, path, 5)
        assert cli["mean_delay"] == pytest.approx(pipeline["mean_delay"], abs=0.01)
        assert cli["vehicles"] == pipeline["vehicles"]


class TestOnlineDriver:
    def test_live_change_takes_effect_without_clock_drift(self, corridor, corridor_plan, corridor_topo, rules, tmp_path):
        class Driver(OnlineController):
            starts = []
            greens = {}
            last = None

            def on_step(self, conn, t, telemetry):
                if t == 300:
                    self.plan = apply_call(self.plan, ShiftGreen(tls="A", give_to=0, take_from=2, seconds=7), self.scenario, self.topology, self.rules)
                    self.pending["A"] = True
                if self.pending:
                    self._apply_pending(conn, telemetry)
                phase = conn.trafficlight.getPhase("A")
                if phase == 0 and self.last != 0:
                    self.starts.append(t)
                self.last = phase

        driver = Driver(corridor_plan, corridor, corridor_topo, rules)
        driver.starts = []
        run(corridor, corridor_plan, tmp_path, hook=driver, end=900)
        cycle = corridor_plan.tls["A"].cycle
        gaps = {b - a for a, b in zip(driver.starts, driver.starts[1:])}
        assert gaps == {cycle}, f"cycle starts drifted: {driver.starts}"

    @pytest.mark.parametrize("change_at", [300, 317, 340, 365])
    def test_offsets_survive_repeated_changes_in_both_directions(self, corridor, corridor_plan, corridor_topo, rules, tmp_path, change_at):
        """A coordinated signal must keep its offset whichever phase it is in when a change arrives."""
        offsets = {"A": 0, "B": 29, "C": 51, "D": 84}
        plan = corridor_plan.model_copy(update={
            "tls": {t: tp.model_copy(update={"offset": offsets[t]}) for t, tp in corridor_plan.tls.items()},
        })
        cycle = plan.tls["A"].cycle
        moves = [(change_at, 0, 2, 7), (change_at + 300, 2, 0, 7), (change_at + 600, 0, 2, 5), (change_at + 900, 2, 0, 9)]

        class Driver(OnlineController):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.starts = {t: [] for t in plan.tls}
                self.last = {}

            def on_step(self, conn, t, telemetry):
                for at, give, take, seconds in moves:
                    if t == at:
                        for tid in ("A", "D"):
                            self.plan = apply_call(self.plan, ShiftGreen(tls=tid, give_to=give, take_from=take, seconds=seconds), self.scenario, self.topology, self.rules)
                            self.pending[tid] = True
                if self.pending:
                    self._apply_pending(conn, telemetry)
                for tid in plan.tls:
                    phase = conn.trafficlight.getPhase(tid)
                    if phase == 0 and self.last.get(tid) not in (None, 0):
                        self.starts[tid].append(t)
                    self.last[tid] = phase

        driver = Driver(plan, corridor, corridor_topo, rules)
        run(corridor, plan, tmp_path, hook=driver, end=1800)
        assert not driver.pending
        for tid, starts in driver.starts.items():
            assert len({t % cycle for t in starts}) == 1, f"{tid} drifted: {starts}"
            assert {b - a for a, b in zip(starts, starts[1:])} == {cycle}
        for tid in ("A", "D"):
            assert driver.running[tid] == driver.plan.tls[tid], "the final decision should be what is running"

    def overflow_table(self, plan, receiver_queue=20.0, donor_queue=1.0):
        return {
            t: [
                {"residual": 6.0 if i == 0 else 0.0, "queue": receiver_queue if i == 0 else donor_queue, "idle_pct": 90.0 if i else 5.0, "stage": i}
                for i in range(len(tp.stages))
            ]
            for t, tp in plan.tls.items()
        }

    def test_rule_shift_targets_overflow(self, corridor_plan, corridor_topo, rules):
        calls = rule_shifts(corridor_plan, corridor_plan, self.overflow_table(corridor_plan), corridor_topo, rules)
        assert len(calls) == len(corridor_plan.tls)
        assert all(c.give_to == 0 and c.take_from != 0 for c in calls)

    def test_no_shift_without_overflow(self, corridor_plan, corridor_topo, rules):
        table = {t: [{"residual": 0.1, "queue": 0.0, "idle_pct": 90.0, "stage": i} for i in range(len(tp.stages))] for t, tp in corridor_plan.tls.items()}
        assert rule_shifts(corridor_plan, corridor_plan, table, corridor_topo, rules) == []

    def test_a_busy_stage_is_not_robbed_for_a_small_overflow(self, corridor_plan, corridor_topo, rules):
        """The original failure: a minor stage overflowed and took green from the main street."""
        table = self.overflow_table(corridor_plan, receiver_queue=4.0, donor_queue=15.0)
        assert rule_shifts(corridor_plan, corridor_plan, table, corridor_topo, rules) == []

    def test_repeated_shifts_stay_inside_the_bound(self, corridor, corridor_plan, corridor_topo, rules):
        table = self.overflow_table(corridor_plan)
        plan = corridor_plan
        for _ in range(12):
            for call in rule_shifts(plan, corridor_plan, table, corridor_topo, rules):
                plan = apply_call(plan, call, corridor, corridor_topo, rules)
        for tid in plan.tls:
            assert within_bound(plan, corridor_plan, tid)
        assert plan.signature() != corridor_plan.signature()

    def test_calm_signal_returns_to_its_tuned_plan(self, corridor, corridor_plan, corridor_topo, rules):
        moved = apply_call(corridor_plan, ShiftGreen(tls="A", give_to=0, take_from=2, seconds=8), corridor, corridor_topo, rules)
        table = {t: [{"residual": 0.0, "queue": 1.0, "idle_pct": 60.0, "stage": i} for i in range(len(tp.stages))] for t, tp in corridor_plan.tls.items()}
        plan = moved
        for _ in range(3):
            for call in relax_shifts(plan, corridor_plan, table):
                plan = apply_call(plan, call, corridor, corridor_topo, rules)
        assert plan.signature() == corridor_plan.signature()

    def test_llm_request_beyond_the_bound_is_refused(self, corridor, corridor_plan, corridor_topo, rules):
        reply = json.dumps({"diagnosis": "x", "calls": [{"tool": "shift_green", "tls": "A", "give_to": 2, "take_from": 0, "seconds": 15}]})
        controller = OnlineController(corridor_plan, corridor, corridor_topo, rules, client=ScriptedClient([reply]))
        controller._window = type("W", (), {"table": lambda self: {t: [{"residual": 3.0, "queue": 9.0, "idle_pct": 50.0, "stage": i} for i in range(len(tp.stages))] for t, tp in corridor_plan.tls.items()}, "reset": lambda self: None})()
        controller._decide(300, None)
        assert controller.plan.signature() == corridor_plan.signature()
        assert any("bound" in e for e in controller.log[0]["errors"])

    def test_online_plans_stay_safe_through_a_full_run(self, single, single_plan, single_topo, rules, tmp_path):
        from signal_agent.safety import validate_plan

        controller = OnlineController(single_plan, single, single_topo, rules, interval=120, last_decision=1800)
        run(single, single_plan, tmp_path, hook=controller, end=1800)
        assert controller.log
        assert validate_plan(controller.plan, single_topo, rules, single_plan) == []


class TestCustomInput:
    def test_user_supplied_network_works_with_plan_extraction(self, single, rules):
        from signal_agent.scenarios import custom_scenario

        scenario = custom_scenario(single.net, single.routes, end=300)
        plan = plan_from_net(scenario.net, rules)
        assert "C" in plan.tls and plan.tls["C"].cycle == 90


def _weights():
    from signal_agent.config import ObjectiveWeights

    return ObjectiveWeights()
