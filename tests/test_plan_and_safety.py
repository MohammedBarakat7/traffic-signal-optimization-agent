"""Signal plan rendering, the safety validator, and .add.xml round trips."""

from __future__ import annotations

import pytest

from signal_agent.baselines import actuated_plan, webster_cycle, webster_plan
from signal_agent.config import Rules, SeedPolicy
from signal_agent.plan import NetworkPlan, Stage, plan_from_net, read_topology, repair_greens, set_tls_cycle
from signal_agent.safety import UnsafePlanError, assert_safe, validate_plan
from signal_agent.scenarios import SCENARIOS, build_scenario
from signal_agent.verify import parse_add_xml


def rules_broken(plan, topo, rules, reference=None):
    return {v.rule for v in validate_plan(plan, topo, rules, reference)}


def with_stage_green(plan, tid, index, green):
    tp = plan.tls[tid]
    stages = list(tp.stages)
    stages[index] = Stage(state=stages[index].state, green=green)
    return plan.model_copy(update={"tls": {**plan.tls, tid: tp.model_copy(update={"stages": stages})}})


class TestRendering:
    def test_green_to_red_gets_yellow_then_all_red(self, single_plan):
        phases = single_plan.tls["C"].phases()
        for current, following in zip(phases, phases[1:]):
            for a, b in zip(current.state, following.state):
                if a in "Gg" and b == "r":
                    pytest.fail(f"a link went green to red without yellow: {current.state} -> {following.state}")
                if a == "y":
                    assert b in "yr", "yellow may only be followed by yellow or red"

    def test_wraparound_transition_is_also_safe(self, single_plan):
        phases = single_plan.tls["C"].phases()
        for a, b in zip(phases[-1].state, phases[0].state):
            assert not (a in "Gg" and b == "r")

    def test_yellow_duration_matches_rules(self, single_plan, rules):
        yellows = [p for p in single_plan.tls["C"].phases() if "y" in p.state]
        assert yellows
        assert all(p.duration == rules.yellow for p in yellows)

    def test_cycle_equals_sum_of_rendered_phases(self, single_plan):
        tp = single_plan.tls["C"]
        assert tp.cycle == sum(p.duration for p in tp.phases())

    def test_stage_reorder_rederives_transitions(self, single_plan):
        tp = single_plan.tls["C"]
        swapped = tp.model_copy(update={"stages": [tp.stages[i] for i in (1, 0, 3, 2)]})
        phases = swapped.phases()
        for current, following in zip(phases, phases[1:] + phases[:1]):
            assert not any(a in "Gg" and b == "r" for a, b in zip(current.state, following.state))


class TestValidator:
    @pytest.mark.parametrize("name", SCENARIOS)
    def test_default_plans_are_valid(self, name, build_dir, rules):
        scenario = build_scenario(name, build_dir=build_dir)
        plan = plan_from_net(scenario.net, rules)
        assert validate_plan(plan, read_topology(scenario.net), rules, plan) == []

    def test_rejects_short_green(self, single_plan, single_topo, rules):
        assert "min_green" in rules_broken(with_stage_green(single_plan, "C", 0, 2), single_topo, rules)

    def test_rejects_long_green(self, single_plan, single_topo, rules):
        assert "max_green" in rules_broken(with_stage_green(single_plan, "C", 0, 200), single_topo, rules)

    def test_rejects_cycle_out_of_range(self, single_plan, single_topo, rules):
        strict = rules.model_copy(update={"max_cycle": 60})
        assert "cycle" in rules_broken(single_plan, single_topo, strict)

    def test_rejects_short_yellow(self, single_plan, single_topo, rules):
        tp = single_plan.tls["C"].model_copy(update={"yellow": 1})
        bad = single_plan.model_copy(update={"tls": {"C": tp}})
        assert "yellow" in rules_broken(bad, single_topo, rules)

    def test_rejects_missing_all_red(self, single_plan, single_topo, rules):
        tp = single_plan.tls["C"].model_copy(update={"all_red": 0})
        bad = single_plan.model_copy(update={"tls": {"C": tp}})
        assert "all_red" in rules_broken(bad, single_topo, rules)

    def test_rejects_starving_a_movement(self, single_plan, single_topo, rules):
        tp = single_plan.tls["C"].model_copy(update={"stages": single_plan.tls["C"].stages[:2]})
        bad = single_plan.model_copy(update={"tls": {"C": tp}})
        assert "starvation" in rules_broken(bad, single_topo, rules)

    def test_rejects_invented_movement_combination(self, single_plan, single_topo, rules):
        """A state that gives conflicting approaches green together must never pass."""
        tp = single_plan.tls["C"]
        n = len(tp.stages[0].state)
        stages = list(tp.stages)
        stages[0] = Stage(state="G" * n, green=stages[0].green)
        bad = single_plan.model_copy(update={"tls": {"C": tp.model_copy(update={"stages": stages})}})
        assert "movement_set" in rules_broken(bad, single_topo, rules, single_plan)

    def test_rejects_yellow_inside_a_stage(self, single_plan, single_topo, rules):
        tp = single_plan.tls["C"]
        stages = list(tp.stages)
        stages[0] = Stage(state=stages[0].state.replace("G", "y"), green=stages[0].green)
        bad = single_plan.model_copy(update={"tls": {"C": tp.model_copy(update={"stages": stages})}})
        assert "state_chars" in rules_broken(bad, single_topo, rules)

    def test_rejects_wrong_link_count(self, single_plan, single_topo, rules):
        tp = single_plan.tls["C"]
        stages = [Stage(state=s.state + "r", green=s.green) for s in tp.stages]
        bad = single_plan.model_copy(update={"tls": {"C": tp.model_copy(update={"stages": stages})}})
        assert "state_length" in rules_broken(bad, single_topo, rules)

    def test_rejects_missing_signal(self, corridor_plan, corridor_topo, rules):
        bad = corridor_plan.model_copy(update={"tls": {"A": corridor_plan.tls["A"]}})
        assert "coverage" in rules_broken(bad, corridor_topo, rules)

    def test_rejects_mismatched_cycles_when_coordinated(self, corridor_plan, corridor_topo, rules):
        tp = set_tls_cycle(corridor_plan.tls["A"], corridor_topo["A"], 100, rules)
        bad = corridor_plan.model_copy(update={"tls": {**corridor_plan.tls, "A": tp}})
        assert "common_cycle" in rules_broken(bad, corridor_topo, rules)

    def test_assert_safe_raises(self, single_plan, single_topo, rules):
        with pytest.raises(UnsafePlanError):
            assert_safe(with_stage_green(single_plan, "C", 0, 1), single_topo, rules)


class TestPedestrianRule:
    def test_through_stage_minimum_covers_walk_and_clearance(self, single_plan, single_topo, rules):
        topo = single_topo["C"]
        for stage in single_plan.tls["C"].stages:
            if topo.stage_is_through(stage.state):
                crossing = topo.ped_crossing_m(stage.state, rules.lane_width)
                needed = rules.ped_walk + crossing / rules.ped_speed
                assert topo.min_green(stage.state, rules) + rules.yellow + rules.all_red >= needed

    def test_crossing_the_wider_road_takes_longer(self, single_plan, single_topo, rules):
        topo = single_topo["C"]
        by_label = {topo.stage_label(s.state): topo.min_green(s.state, rules) for s in single_plan.tls["C"].stages}
        # North-south traffic runs while pedestrians cross the wider east-west road.
        assert by_label["N+S through"] > by_label["E+W through"]

    def test_left_stage_uses_left_minimum(self, single_plan, single_topo, rules):
        topo = single_topo["C"]
        lefts = [s for s in single_plan.tls["C"].stages if not topo.stage_is_through(s.state)]
        assert lefts
        assert all(topo.min_green(s.state, rules) == rules.min_green_left for s in lefts)


class TestRepairGreens:
    def test_hits_target_within_bounds(self):
        out = repair_greens([40.0, 5.0, 40.0], [10, 5, 10], [90, 90, 90], 70)
        assert sum(out) == 70
        assert all(lo <= g <= 90 for g, lo in zip(out, [10, 5, 10]))

    def test_impossible_target_raises(self):
        with pytest.raises(ValueError):
            repair_greens([1.0, 1.0], [30, 30], [90, 90], 40)

    @pytest.mark.parametrize("target", [40, 63, 100, 150])
    def test_many_targets(self, target):
        out = repair_greens([1.0, 7.0, 3.0, 2.0], [5, 5, 18, 5], [90] * 4, target)
        assert sum(out) == target


class TestBaselines:
    def test_webster_formula(self):
        assert webster_cycle(16, 0.5) == pytest.approx((1.5 * 16 + 5) / 0.5)

    def test_webster_gives_busier_stage_more_green(self, single_plan, single_topo, rules):
        topo = single_topo["C"]
        flows = {l.in_lane: 100.0 for l in topo.links}
        stage = single_plan.tls["C"].stages[0]
        for lane in topo.stage_lanes(stage.state):
            flows[lane] = 900.0
        plan = webster_plan(single_plan, flows, single_topo, rules)
        assert validate_plan(plan, single_topo, rules, single_plan) == []
        greens = [s.green for s in plan.tls["C"].stages]
        assert greens[0] == max(greens)

    def test_actuated_plan_valid_and_writes_actuated_program(self, single_plan, single_topo, rules, tmp_path):
        plan = actuated_plan(single_plan, single_topo, rules)
        assert validate_plan(plan, single_topo, rules, single_plan) == []
        assert 'type="actuated"' in plan.to_add_xml(tmp_path / "a.add.xml").read_text()


class TestRoundTrip:
    def test_add_xml_round_trip(self, corridor_plan, tmp_path):
        tid = "B"
        plan = corridor_plan.model_copy(update={
            "tls": {**corridor_plan.tls, tid: corridor_plan.tls[tid].model_copy(update={"offset": 17})},
        })
        path = plan.to_add_xml(tmp_path / "x.add.xml")
        parsed = parse_add_xml(path, plan)
        for t in plan.tls:
            assert [s.model_dump() for s in parsed.tls[t].stages] == [s.model_dump() for s in plan.tls[t].stages]
            assert parsed.tls[t].offset == plan.tls[t].offset

    def test_json_round_trip_keeps_signature(self, corridor_plan, tmp_path):
        path = corridor_plan.to_json(tmp_path / "p.json")
        assert NetworkPlan.from_json(path).signature() == corridor_plan.signature()

    def test_signature_changes_with_content(self, single_plan):
        assert with_stage_green(single_plan, "C", 0, 30).signature() != single_plan.signature()


class TestConfig:
    def test_overlapping_seed_sets_rejected(self):
        with pytest.raises(ValueError):
            SeedPolicy(train=[1, 2], validation=[2, 3], holdout=[4])

    def test_default_seed_sets_disjoint(self):
        s = SeedPolicy()
        assert not set(s.train) & set(s.holdout) and not set(s.validation) & set(s.holdout)

    def test_bad_cycle_range_rejected(self):
        with pytest.raises(ValueError):
            Rules(min_cycle=100, max_cycle=90)
