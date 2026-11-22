"""Typed tool calls and agent decision handling, using a scripted LLM and a stub simulator.

The focus is how the system behaves when the model misbehaves: malformed JSON, hallucinated
signals, unsafe requests, repeated actions, early stops, and outages.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from signal_agent.agent import gate_check, optimize
from signal_agent.config import Gate, LLMConfig
from signal_agent.llm import LLMError, ReplayClient, ScriptedClient, prompt_key
from signal_agent.policies import Context, HybridPolicy, LlamaPolicy, RandomPolicy, RulePolicy
from signal_agent.prompts import SYSTEM_PROMPT, telemetry_digest
from signal_agent.safety import validate_plan
from signal_agent.simulate import Evaluation, objective
from signal_agent.tools import (
    AgentDecision, Finish, GreenWave, SetCycle, SetOffset, SetPhaseOrder, ShiftGreen, ToolError,
    apply_call, decision_schema, describe,
)


def metrics(**over):
    base = {
        "vehicles": 1000.0, "completed": 1000.0, "unfinished": 0.0, "mean_delay": 50.0, "p95_delay": 90.0,
        "mean_wait": 30.0, "mean_travel": 100.0, "co2_kg": 500.0, "fuel_kg": 160.0, "teleports": 0.0,
        "collisions": 0.0, "insertion_backlog": 0.0, "mean_queue": 20.0, "max_queue": 60.0, "spillback_pct": 0.0,
        "idle_co2_kg": 100.0, "throughput": 1000.0, "worst_origin_delay": 70.0,
    }
    return base | over


def stage_rows(plan):
    return {
        t: [{"stage": i, "queue": 8.0 - i, "queue_max": 10, "residual": 5.0 if i == 0 else 0.0, "idle_pct": 10.0 if i == 0 else 90.0} for i in range(len(tp.stages))]
        for t, tp in plan.tls.items()
    }


def fake_eval(plan, score=100.0, **over):
    return Evaluation(plan, [1], [], metrics(**over), score, stage_rows(plan), {"W_C": 70.0, "E_C": 30.0}, {})


class StubEvaluator:
    """Scores plans from a function instead of running SUMO."""

    def __init__(self, score_fn):
        self.score_fn = score_fn
        self.sim_runs = 0
        self.seen = []

    def evaluate(self, plan, seeds, track_flow=False):
        self.sim_runs += len(seeds)
        self.seen.append(plan)
        return fake_eval(plan, self.score_fn(plan))


def make_ctx(plan, scenario, topo, rules, **over):
    values = dict(
        plan=plan, evaluation=fake_eval(plan), scenario=scenario, topology=topo, rules=rules, reference=plan,
        history=[], iteration=20, budget=24,
    )
    return Context(**(values | over))


def shift(tls="C", give_to=0, take_from=2, seconds=5):
    return {"tool": "shift_green", "tls": tls, "give_to": give_to, "take_from": take_from, "seconds": seconds}


def reply(*calls, diagnosis="test"):
    return json.dumps({"diagnosis": diagnosis, "calls": list(calls)})


class TestToolSchema:
    def test_valid_decision_parses_each_tool(self):
        decision = AgentDecision.model_validate({
            "diagnosis": "x",
            "calls": [{"tool": "set_cycle", "cycle": 80}, {"tool": "green_wave", "direction": "eastbound", "speed_mps": 11}],
        })
        assert isinstance(decision.calls[0], SetCycle)
        assert isinstance(decision.calls[1], GreenWave)

    @pytest.mark.parametrize("bad", [
        {"diagnosis": "x", "calls": []},
        {"diagnosis": "x", "calls": [{"tool": "drop_table"}]},
        {"diagnosis": "x", "calls": [{"tool": "shift_green", "tls": "C"}]},
        {"diagnosis": "x", "calls": [{"tool": "shift_green", "tls": "C", "give_to": 0, "take_from": 1, "seconds": 99}]},
        {"diagnosis": "x", "calls": [{"tool": "shift_green", "tls": "C", "give_to": -1, "take_from": 1, "seconds": 5}]},
        {"diagnosis": "x", "calls": [{"tool": "set_cycle", "cycle": "soon"}]},
        {"diagnosis": "x", "calls": [{"tool": "set_cycle", "cycle": 90, "secret": 1}]},
        {"diagnosis": "x", "calls": [{"tool": "green_wave", "direction": "north"}]},
    ])
    def test_malformed_calls_rejected(self, bad):
        with pytest.raises(ValidationError):
            AgentDecision.model_validate(bad)

    def test_schema_restricts_signals_to_the_network(self):
        text = json.dumps(decision_schema(["A", "B"]))
        assert '"enum": ["A", "B"]' in text


class TestApplyCall:
    def test_shift_keeps_cycle(self, single_plan, single, single_topo, rules):
        new = apply_call(single_plan, ShiftGreen(tls="C", give_to=0, take_from=2, seconds=5), single, single_topo, rules)
        assert new.tls["C"].cycle == single_plan.tls["C"].cycle
        assert new.tls["C"].stages[0].green == single_plan.tls["C"].stages[0].green + 5
        assert new.tls["C"].stages[2].green == single_plan.tls["C"].stages[2].green - 5

    def test_shift_does_not_mutate_the_original(self, single_plan, single, single_topo, rules):
        before = single_plan.signature()
        apply_call(single_plan, ShiftGreen(tls="C", give_to=0, take_from=2, seconds=5), single, single_topo, rules)
        assert single_plan.signature() == before

    def test_shift_below_safety_minimum_explains_the_limit(self, single_plan, single, single_topo, rules):
        with pytest.raises(ToolError, match="at most"):
            apply_call(single_plan, ShiftGreen(tls="C", give_to=0, take_from=1, seconds=20), single, single_topo, rules)

    @pytest.mark.parametrize("call", [
        ShiftGreen(tls="NOPE", give_to=0, take_from=1, seconds=1),
        ShiftGreen(tls="C", give_to=0, take_from=9, seconds=1),
        ShiftGreen(tls="C", give_to=1, take_from=1, seconds=1),
        SetCycle(cycle=500 if False else 299),
        SetOffset(tls="NOPE", offset=1),
        SetPhaseOrder(tls="C", order=[0, 0, 1, 2]),
        SetPhaseOrder(tls="C", order=[0, 1]),
        GreenWave(direction="eastbound"),
    ])
    def test_impossible_calls_raise_tool_error(self, call, single_plan, single, single_topo, rules):
        with pytest.raises(ToolError):
            apply_call(single_plan, call, single, single_topo, rules)

    def test_set_cycle_applies_to_all_and_stays_valid(self, corridor_plan, corridor, corridor_topo, rules):
        new = apply_call(corridor_plan, SetCycle(cycle=110), corridor, corridor_topo, rules)
        assert {tp.cycle for tp in new.tls.values()} == {110}
        assert validate_plan(new, corridor_topo, rules, corridor_plan) == []

    def test_cycle_too_short_for_safety_minimums_is_rejected(self, grid, rules):
        from signal_agent.plan import plan_from_net, read_topology
        plan = plan_from_net(grid.net, rules)
        with pytest.raises(ToolError):
            tight = rules.model_copy(update={"min_cycle": 20})
            apply_call(plan, SetCycle(cycle=30), grid, read_topology(grid.net), tight)

    def test_offset_wraps_into_cycle(self, corridor_plan, corridor, corridor_topo, rules):
        new = apply_call(corridor_plan, SetOffset(tls="A", offset=95), corridor, corridor_topo, rules)
        assert new.tls["A"].offset == 5

    def test_phase_order_keeps_movements(self, single_plan, single, single_topo, rules):
        new = apply_call(single_plan, SetPhaseOrder(tls="C", order=[1, 0, 2, 3]), single, single_topo, rules)
        assert new.tls["C"].stages[0].state == single_plan.tls["C"].stages[1].state
        assert validate_plan(new, single_topo, rules, single_plan) == []

    def test_green_wave_offsets_follow_distance_eastbound(self, corridor_plan, corridor, corridor_topo, rules):
        new = apply_call(corridor_plan, GreenWave(direction="eastbound", speed_mps=10), corridor, corridor_topo, rules)
        cycle = corridor_plan.tls["A"].cycle
        assert new.tls["A"].offset == 0
        assert new.tls["B"].offset == 32
        assert new.tls["C"].offset == 56
        assert new.tls["D"].offset == 92 % cycle

    def test_green_wave_westbound_reverses(self, corridor_plan, corridor, corridor_topo, rules):
        new = apply_call(corridor_plan, GreenWave(direction="westbound", speed_mps=10), corridor, corridor_topo, rules)
        assert new.tls["D"].offset == 0
        assert new.tls["C"].offset == 36

    def test_finish_changes_nothing(self, single_plan, single, single_topo, rules):
        assert apply_call(single_plan, Finish(), single, single_topo, rules).signature() == single_plan.signature()

    def test_describe_is_readable(self):
        assert describe(SetCycle(cycle=80)) == "set_cycle(80)"


class TestLlamaPolicy:
    def policy(self, replies, **kw):
        return LlamaPolicy(ScriptedClient(replies), LLMConfig(max_retries=2), **kw)

    def test_valid_reply_becomes_a_safe_candidate(self, single_plan, single, single_topo, rules):
        p = self.policy([reply(shift())]).propose(make_ctx(single_plan, single, single_topo, rules))
        assert p.source == "llama" and p.invalid_attempts == 0
        assert validate_plan(p.candidate, single_topo, rules, single_plan) == []

    def test_malformed_json_retries_with_feedback(self, single_plan, single, single_topo, rules):
        policy = self.policy(["{not json", reply(shift())])
        p = policy.propose(make_ctx(single_plan, single, single_topo, rules))
        assert p.source == "llama" and p.invalid_attempts == 1
        assert "INVALID" in policy.client.calls[1][1]

    def test_hallucinated_signal_is_fed_back(self, single_plan, single, single_topo, rules):
        policy = self.policy([reply(shift(tls="https://example.com")), reply(shift())])
        p = policy.propose(make_ctx(single_plan, single, single_topo, rules))
        assert p.source == "llama" and any("unknown signal" in e for e in p.errors)

    def test_unsafe_request_never_becomes_a_candidate(self, single_plan, single, single_topo, rules):
        unsafe = reply(shift(take_from=1, seconds=20))
        p = self.policy([unsafe, unsafe, unsafe]).propose(make_ctx(single_plan, single, single_topo, rules))
        assert p.source == "llama_fallback"
        assert validate_plan(p.candidate, single_topo, rules, single_plan) == []

    def test_outage_falls_back_without_crashing(self, single_plan, single, single_topo, rules):
        p = self.policy([LLMError("connection refused")]).propose(make_ctx(single_plan, single, single_topo, rules))
        assert p.source == "llama_fallback" and p.candidate is not None
        assert any("llm_error" in e for e in p.errors)

    def test_repeated_action_is_refused(self, single_plan, single, single_topo, rules):
        first = self.policy([reply(shift())]).propose(make_ctx(single_plan, single, single_topo, rules))
        ctx = make_ctx(single_plan, single, single_topo, rules, tried={first.candidate.signature()})
        policy = self.policy([reply(shift()), reply(shift(seconds=3))])
        p = policy.propose(ctx)
        assert "repeat" in p.errors and p.source == "llama"
        assert p.candidate.signature() != first.candidate.signature()

    def test_premature_finish_is_refused(self, single_plan, single, single_topo, rules):
        ctx = make_ctx(single_plan, single, single_topo, rules, iteration=2)
        policy = self.policy([reply({"tool": "finish", "reason": "done"}), reply(shift())])
        p = policy.propose(ctx)
        assert not p.finish and "premature_finish" in p.errors

    def test_late_finish_is_honoured(self, single_plan, single, single_topo, rules):
        p = self.policy([reply({"tool": "finish", "reason": "done"})]).propose(make_ctx(single_plan, single, single_topo, rules))
        assert p.finish

    def test_no_op_is_refused(self, single_plan, single, single_topo, rules):
        cycle = single_plan.tls["C"].cycle
        policy = self.policy([reply({"tool": "set_cycle", "cycle": cycle}), reply(shift())])
        p = policy.propose(make_ctx(single_plan, single, single_topo, rules))
        assert "no_op" in p.errors

    def test_pure_mode_returns_no_action_instead_of_rules(self, single_plan, single, single_topo, rules):
        unsafe = reply(shift(take_from=1, seconds=20))
        policy = LlamaPolicy(ScriptedClient([unsafe, unsafe, unsafe]), LLMConfig(max_retries=2), use_fallback=False)
        p = policy.propose(make_ctx(single_plan, single, single_topo, rules))
        assert p.candidate is None and p.action == "no_action" and not p.finish

    def test_retries_raise_temperature(self, single_plan, single, single_topo, rules):
        temps = []

        class Client(ScriptedClient):
            def chat(self, system, user, schema=None, seed=0, temperature=None):
                temps.append(temperature)
                return super().chat(system, user, schema, seed, temperature)

        policy = LlamaPolicy(Client(["bad", "bad", reply(shift())]), LLMConfig(max_retries=2, temperature=0.2))
        policy.propose(make_ctx(single_plan, single, single_topo, rules))
        assert temps == sorted(temps) and temps[0] < temps[-1]


class TestOtherPolicies:
    def test_rule_policy_targets_the_residual_stage(self, single_plan, single, single_topo, rules):
        ctx = make_ctx(single_plan, single, single_topo, rules, tried=set())
        seen = set()
        for _ in range(6):
            p = RulePolicy().propose(ctx)
            seen.add(p.action)
            ctx.tried.add(p.candidate.signature())
        assert any("give_to=0" in a for a in seen)

    def test_rule_policy_never_proposes_untried_duplicates(self, single_plan, single, single_topo, rules):
        ctx = make_ctx(single_plan, single, single_topo, rules, tried=set())
        signatures = []
        for _ in range(8):
            p = RulePolicy().propose(ctx)
            signatures.append(p.candidate.signature())
            ctx.tried.add(signatures[-1])
        assert len(set(signatures)) == len(signatures)

    def test_random_policy_only_produces_safe_plans(self, corridor_plan, corridor, corridor_topo, rules):
        policy = RandomPolicy(seed=3)
        for _ in range(40):
            p = policy.propose(make_ctx(corridor_plan, corridor, corridor_topo, rules))
            assert validate_plan(p.candidate, corridor_topo, rules, corridor_plan) == []

    def test_hybrid_uses_llm_only_after_stall(self, single_plan, single, single_topo, rules):
        client = ScriptedClient([reply(shift(seconds=3))])
        policy = HybridPolicy(LlamaPolicy(client, LLMConfig()), patience=3)
        assert policy.propose(make_ctx(single_plan, single, single_topo, rules, stall=2)).source == "rule"
        assert not client.calls
        assert policy.propose(make_ctx(single_plan, single, single_topo, rules, stall=3)).source == "llama"


class TestGate:
    def test_accepts_clean_improvement(self, single_plan):
        assert gate_check(fake_eval(single_plan, 90), fake_eval(single_plan, 100), Gate())[0]

    def test_rejects_noise_level_gain(self, single_plan):
        assert not gate_check(fake_eval(single_plan, 99.95), fake_eval(single_plan, 100), Gate())[0]

    @pytest.mark.parametrize("change,reason", [
        ({"teleports": 1.0}, "teleports"),
        ({"spillback_pct": 5.0}, "spillback"),
        ({"worst_origin_delay": 200.0}, "slowest origin"),
        ({"insertion_backlog": 3.0}, "enter"),
    ])
    def test_rejects_improvement_that_moves_the_jam(self, single_plan, change, reason):
        accepted, why = gate_check(fake_eval(single_plan, 80, **change), fake_eval(single_plan, 100), Gate())
        assert not accepted and reason in why


class TestObjective:
    def test_penalties_add_up(self, settings):
        w = settings.objective
        base = objective(metrics(worst_origin_delay=50.0), w)
        assert base == pytest.approx(50.0)
        assert objective(metrics(worst_origin_delay=90.0), w) == pytest.approx(50.0 + w.worst_origin * 40)
        assert objective(metrics(worst_origin_delay=50.0, teleports=10.0), w) == pytest.approx(50.0 + w.teleport_per_100 * 1.0)

    def test_vehicles_that_never_entered_are_penalized(self, settings):
        w = settings.objective
        assert objective(metrics(worst_origin_delay=50.0, insertion_backlog=100.0), w) > objective(metrics(worst_origin_delay=50.0), w)


class TestClosedLoop:
    def test_keeps_only_improvements_and_never_gets_worse(self, single_plan, single, settings, monkeypatch):
        scores = iter([100.0, 95.0, 97.0, 90.0, 91.0, 89.0, 95.0, 95.0, 95.0, 95.0])
        evaluator = StubEvaluator(lambda plan: next(scores))
        result = optimize(single, single_plan, RulePolicy(), settings, 6, evaluator, single_plan)
        assert result.best_score == 89.0
        assert result.best_score <= result.start_score
        running = result.start_score
        for h in result.history:
            if h["accepted"]:
                assert h["score"] < running
                running = h["score"]

    def test_every_simulated_plan_is_safe(self, corridor_plan, corridor, corridor_topo, settings):
        evaluator = StubEvaluator(lambda plan: 100.0)
        optimize(corridor, corridor_plan, RandomPolicy(1), settings, 12, evaluator, corridor_plan)
        assert len(evaluator.seen) > 1
        for plan in evaluator.seen:
            assert validate_plan(plan, corridor_topo, settings.rules, corridor_plan) == []

    def test_uses_only_training_seeds(self, single_plan, single, settings):
        seen = []

        class Spy(StubEvaluator):
            def evaluate(self, plan, seeds, track_flow=False):
                seen.append(tuple(seeds))
                return super().evaluate(plan, seeds)

        optimize(single, single_plan, RulePolicy(), settings, 3, Spy(lambda p: 100.0), single_plan)
        assert set(seen) == {tuple(settings.seeds.train)}
        assert not set(settings.seeds.train) & set(settings.seeds.holdout)

    def test_llm_outage_mid_run_still_finishes(self, single_plan, single, settings):
        client = ScriptedClient([reply(shift()), LLMError("down"), LLMError("down"), LLMError("down")])
        scores = iter([100.0, 95.0, 94.0, 93.0, 92.0])
        result = optimize(single, single_plan, LlamaPolicy(client, LLMConfig()), settings, 3, StubEvaluator(lambda p: next(scores)), single_plan)
        assert result.summary()["fallbacks"] >= 1 and result.best_score < result.start_score

    def test_no_action_uses_a_trial_without_simulating(self, single_plan, single, settings):
        bad = "{not json"
        client = ScriptedClient([bad, bad, bad, reply(shift())])
        evaluator = StubEvaluator(lambda p: 100.0 if evaluator.sim_runs <= 5 else 90.0)
        policy = LlamaPolicy(client, LLMConfig(max_retries=2), use_fallback=False)
        result = optimize(single, single_plan, policy, settings, 2, evaluator, single_plan)
        assert result.history[0]["reason"] == "no valid action"
        assert result.history[1]["accepted"]
        assert result.summary()["no_action"] == 1 and result.summary()["policy"] == "llama_pure"
        assert result.summary()["gain_by_source"] == {"llama": 10.0}

    def test_rejected_action_is_listed_in_the_next_prompt(self, single_plan, single, settings):
        client = ScriptedClient([reply(shift()), reply(shift(seconds=3))])
        scores = iter([100.0, 105.0, 99.0])
        optimize(single, single_plan, LlamaPolicy(client, LLMConfig()), settings, 2, StubEvaluator(lambda p: next(scores)), single_plan)
        assert "rejected" in client.calls[1][1]


class TestPrompt:
    def test_digest_reports_telemetry_and_marks_congestion(self, single_plan, single, single_topo, rules):
        text = telemetry_digest(single_plan, fake_eval(single_plan), single_topo, single, rules, [], 1, 24)
        assert "Signal C" in text and "NEEDS GREEN" in text and "spare" in text and "W_C" in text

    def test_digest_lists_only_the_worst_signals(self, corridor_plan, corridor, corridor_topo, rules):
        text = telemetry_digest(corridor_plan, fake_eval(corridor_plan), corridor_topo, corridor, rules, [], 1, 24)
        assert text.count("Signal ") == 2 and "Other signals" in text

    def test_system_prompt_defines_every_tool(self):
        for tool in ("shift_green", "set_cycle", "set_offset", "set_phase_order", "green_wave", "finish"):
            assert tool in SYSTEM_PROMPT


class TestReplay:
    def test_replay_reproduces_recorded_reply(self, tmp_path):
        path = tmp_path / "t.jsonl"
        path.write_text(json.dumps({"key": prompt_key("s", "u", 3), "reply": "hello"}) + "\n")
        assert ReplayClient(path).chat("s", "u", seed=3).text == "hello"

    def test_replay_refuses_unknown_prompt(self, tmp_path):
        path = tmp_path / "t.jsonl"
        path.write_text(json.dumps({"key": "x", "reply": "hello"}) + "\n")
        with pytest.raises(LLMError):
            ReplayClient(path).chat("s", "other")
