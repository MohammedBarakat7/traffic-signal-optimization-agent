"""Statistics, the report's number guard, numeric-optimizer encoding, and the verifier."""

from __future__ import annotations

import json

import numpy as np
import pytest

from signal_agent.experiments import choose_plan, paired_stats
from signal_agent.optimizer import METHODS, PlanCodec, _spsa, run_numeric
from signal_agent.report import audit_exchange, parse_prompt_tables, scenario_facts, verify_numbers
from signal_agent.safety import validate_plan
from signal_agent.verify import parse_add_xml
from tests.test_tools_and_agent import StubEvaluator


class TestPairedStats:
    def test_detects_a_real_paired_improvement(self):
        rng = np.random.default_rng(0)
        base = rng.normal(100, 20, 20)
        result = paired_stats(list(base), list(base - 10 + rng.normal(0, 1, 20)))
        assert result["diff"] == pytest.approx(-10, abs=1)
        assert result["ci95"][1] < 0
        assert result["p_wilcoxon"] < 0.01
        assert result["b_better_seeds"] == 20

    def test_no_change_is_not_significant(self):
        rng = np.random.default_rng(1)
        a = rng.normal(100, 5, 20)
        b = a + rng.normal(0, 5, 20)
        result = paired_stats(list(a), list(b))
        assert result["ci95"][0] < 0 < result["ci95"][1]
        assert result["p_wilcoxon"] > 0.05

    def test_identical_plans_do_not_crash(self):
        assert paired_stats([1.0, 2.0, 3.0], [1.0, 2.0, 3.0])["p_wilcoxon"] == 1.0

    def test_percent_is_relative_to_the_first_plan(self):
        assert paired_stats([100.0, 100.0], [80.0, 80.0])["pct"] == pytest.approx(-20)


class TestChoosePlan:
    def test_lowest_score_wins_when_all_are_fair(self):
        assert choose_plan({"a": 60.0, "b": 55.0}, {"a": 80.0, "b": 80.0}, 80.0) == ("b", [])

    def test_plan_that_hurts_the_slowest_origin_is_excluded(self):
        best, excluded = choose_plan({"llama": 61.0, "rule": 64.0}, {"llama": 89.0, "rule": 82.0}, 82.0)
        assert best == "rule" and excluded == ["llama"]

    def test_small_rise_within_tolerance_is_allowed(self):
        assert choose_plan({"a": 60.0}, {"a": 84.0}, 82.0) == ("a", [])

    def test_if_all_fail_the_fairest_is_chosen(self):
        best, excluded = choose_plan({"a": 60.0, "b": 70.0}, {"a": 95.0, "b": 90.0}, 80.0)
        assert best == "b" and set(excluded) == {"a", "b"}


class TestNumberGuard:
    FACTS = "Average delay fell from 92.6 to 61.3 seconds, a change of -33.8 percent. CO2 went from 1,196 to 950 kg."

    def test_accepts_numbers_from_the_facts(self):
        assert verify_numbers("Delay fell from 92.6 to 61.3 seconds. CO2 fell to 950 kg.", self.FACTS) == []

    def test_catches_an_invented_number(self):
        assert verify_numbers("Delay fell by 45 percent.", self.FACTS) == ["45"]

    def test_catches_a_changed_number(self):
        assert verify_numbers("Delay fell to 61.8 seconds.", self.FACTS) == ["61.8"]

    def test_handles_trailing_punctuation_and_commas(self):
        assert verify_numbers("CO2 started at 1,196.", self.FACTS) == []


PROMPT = """Current best score 70.4.

Signal C (offset 0s). stage | movement | green | spare | queue | residual | idle% | need
0 | E+W through | 36 | 24 | 19.2 | 7.5 | 18 | NEEDS GREEN
1 | N+S through | 36 | 15 | 2.1 | 0.0 | 94 | -
2 | N+S left | 6 | 1 | 0.0 | 0.0 | 100 | -
"""


class TestLlmAudit:
    def shift(self, give_to=0, take_from=1, seconds=5, tls="C", diagnosis="C stage 0 has residual 7.5."):
        return json.dumps({"diagnosis": diagnosis, "calls": [
            {"tool": "shift_green", "tls": tls, "give_to": give_to, "take_from": take_from, "seconds": seconds},
        ]})

    def test_recovers_the_table_from_the_prompt(self):
        table = parse_prompt_tables(PROMPT)["C"]
        assert table[0]["needs_green"] and table[0]["residual"] == 7.5 and table[1]["spare"] == 15

    def test_good_decision_passes_every_check(self):
        a = audit_exchange(PROMPT, self.shift())
        assert a["parsed"] and a["known_signal"] and a["needy_receiver"] and a["feasible"] and a["grounded"]

    def test_backwards_shift_is_caught(self):
        assert audit_exchange(PROMPT, self.shift(give_to=1, take_from=0))["needy_receiver"] is False

    def test_request_above_spare_is_caught(self):
        assert audit_exchange(PROMPT, self.shift(take_from=2, seconds=5))["feasible"] is False

    def test_invented_figure_is_caught(self):
        assert audit_exchange(PROMPT, self.shift(diagnosis="C stage 0 has residual 3.7."))["grounded"] is False

    def test_a_real_figure_on_the_wrong_stage_is_caught(self):
        assert audit_exchange(PROMPT, self.shift(diagnosis="C stage 2 has residual 7.5."))["grounded"] is False

    def test_spare_claims_are_checked_too(self):
        assert audit_exchange(PROMPT, self.shift(diagnosis="C stage 1 has spare 15."))["grounded"] is True
        assert audit_exchange(PROMPT, self.shift(diagnosis="C stage 1 has spare 27."))["grounded"] is False

    def test_each_figure_is_counted(self):
        a = audit_exchange(PROMPT, self.shift(diagnosis="C stage 0 has residual 7.5; stage 1 has spare 27."))
        assert a["grounded"] is False and a["claims_total"] == 2 and a["claims_right"] == 1

    def test_diagnosis_without_claims_is_not_scored(self):
        assert audit_exchange(PROMPT, self.shift(diagnosis="C stage 0 needs time from stage 1."))["grounded"] is None

    def test_signal_not_shown_is_flagged(self):
        assert audit_exchange(PROMPT, self.shift(tls="Z"))["known_signal"] is False

    def test_garbage_is_not_parsed(self):
        assert audit_exchange(PROMPT, "{not json")["parsed"] is False


class TestFacts:
    def test_facts_state_direction_against_actuated_honestly(self):
        def stat(a, b):
            return {"mean_a": a, "mean_b": b, "diff": b - a, "pct": 100 * (b - a) / a}

        block = {k: stat(100.0, 80.0) for k in ("mean_delay", "mean_queue", "co2_kg", "idle_co2_kg", "worst_origin_delay")}
        data = {
            "final_vs": {"default": block, "actuated": {"mean_delay": stat(60.0, 80.0)}},
            "plans": {"actuated": {"metrics": {"mean_delay": 60.0}}},
        }
        facts = scenario_facts("corridor", data, "hybrid")
        assert "33.3 percent higher than actuated" in facts


class TestCodec:
    def test_every_point_in_the_box_decodes_to_a_safe_plan(self, corridor_plan, corridor_topo, rules):
        codec = PlanCodec(corridor_plan, corridor_topo, rules)
        rng = np.random.default_rng(0)
        for _ in range(200):
            plan = codec.decode(rng.random(codec.dim))
            assert validate_plan(plan, corridor_topo, rules, corridor_plan) == []

    def test_extremes_decode_safely(self, corridor_plan, corridor_topo, rules):
        codec = PlanCodec(corridor_plan, corridor_topo, rules)
        for value in (0.0, 1.0):
            plan = codec.decode(np.full(codec.dim, value))
            assert validate_plan(plan, corridor_topo, rules, corridor_plan) == []

    def test_encode_decode_keeps_cycle_and_greens_close(self, corridor_plan, corridor_topo, rules):
        codec = PlanCodec(corridor_plan, corridor_topo, rules)
        decoded = codec.decode(codec.encode(corridor_plan))
        for tid, tp in corridor_plan.tls.items():
            assert decoded.tls[tid].cycle == tp.cycle
            for a, b in zip(decoded.tls[tid].stages, tp.stages):
                assert abs(a.green - b.green) <= 2

    def test_single_signal_has_no_offset_dimension(self, single_plan, single_topo, rules):
        assert PlanCodec(single_plan, single_topo, rules).dim == 1 + len(single_plan.tls["C"].stages)


class TestNumericMethods:
    @pytest.mark.parametrize("method", METHODS)
    def test_respects_budget_and_never_gets_worse(self, method, single, single_plan, settings):
        counter = {"n": 0}

        def score(plan):
            counter["n"] += 1
            return 100.0 + abs(next(iter(plan.tls.values())).cycle - 70) * 0.2

        result = run_numeric(method, single, single_plan, settings, 12, 0, StubEvaluator(score))
        assert len(result.history) <= 12
        assert result.best_score <= result.start_score

    def test_unknown_method_rejected(self, single, single_plan, settings):
        with pytest.raises(ValueError):
            run_numeric("magic", single, single_plan, settings, 3)


class TestSpsa:
    def test_steps_stay_small_when_score_differences_are_large(self):
        points = []

        def f(x):
            points.append(x.copy())
            return 1000.0 * float(np.sum((x - 0.5) ** 2))

        _spsa(f, np.full(6, 0.4), np.random.default_rng(0), 6)
        assert all(np.max(np.abs(p - 0.4)) < 0.3 for p in points)

    def test_descends_a_simple_bowl(self):
        values = []

        def f(x):
            values.append(float(np.sum((x - 0.5) ** 2)))
            return values[-1]

        _spsa(f, np.full(6, 0.2), np.random.default_rng(1), 40)
        start = 6 * 0.3**2
        assert np.mean(values[-6:]) < start * 0.8


class TestParse:
    def test_parser_detects_a_hand_edited_unsafe_file(self, single_plan, single_topo, rules, tmp_path):
        path = single_plan.to_add_xml(tmp_path / "s.add.xml")
        state = single_plan.tls["C"].stages[0].state
        text = path.read_text().replace(f'duration="31" state="{state}"', f'duration="2" state="{state}"')
        path.write_text(text)
        parsed = parse_add_xml(path, single_plan)
        assert any(v.rule == "min_green" for v in validate_plan(parsed, single_topo, rules, single_plan))
