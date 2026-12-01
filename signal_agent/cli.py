"""Command line interface. Run `python -m signal_agent --help`."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .config import Settings, load_settings


def _configure_logging(log_file: str | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S", handlers=handlers, force=True)


def cmd_optimize(args: argparse.Namespace, settings: Settings) -> None:
    """Run the agent on a road network and demand file supplied by the user."""
    from .agent import optimize
    from .experiments import make_policy, warm_start
    from .plan import NetworkPlan, read_topology
    from .safety import assert_safe
    from .scenarios import build_scenario, custom_scenario
    from .simulate import Evaluator

    if args.net:
        if not args.routes:
            raise SystemExit("--net needs --routes")
        scenario = custom_scenario(args.net, args.routes)
    else:
        scenario = build_scenario(args.scenario, build_dir=settings.build_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    evaluator = Evaluator(scenario, settings.objective, settings.workers)
    start, plans = warm_start(scenario, settings, evaluator)
    policy = make_policy(args.policy, settings, out / "llm_transcript.jsonl")
    result = optimize(scenario, start, policy, settings, args.budget, evaluator, plans["default"])
    assert_safe(result.best_plan, read_topology(scenario.net), settings.rules, plans["default"])
    result.best_plan.to_add_xml(out / "signals.add.xml")
    result.save(out)
    base = evaluator.evaluate(plans["default"], settings.seeds.validation)
    final = evaluator.evaluate(result.best_plan, settings.seeds.validation)
    actuated = evaluator.evaluate(plans["actuated"], settings.seeds.validation)
    comparison = {
        name: {k: round(ev.metrics[k], 1) for k in ("mean_delay", "mean_queue", "co2_kg", "idle_co2_kg", "worst_origin_delay")}
        for name, ev in (("default", base), ("agent", final), ("actuated", actuated))
    }
    (out / "comparison.json").write_text(json.dumps(comparison, indent=1), encoding="utf-8")
    print(json.dumps(comparison, indent=1))
    print(f"Signal plan: {out / 'signals.add.xml'}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="signal_agent", description="Traffic Signal Optimization Agent: Llama 3 + SUMO")
    parser.add_argument("--config", help="YAML file of rules and settings", default=None)
    parser.add_argument("--log", help="also write logs to this file", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("optimize", help="optimize signals for a bundled scenario or your own network")
    p.add_argument("--scenario", default="corridor", choices=["single", "corridor", "grid"])
    p.add_argument("--net", help="your .net.xml")
    p.add_argument("--routes", help="your .rou.xml")
    p.add_argument("--policy", default="hybrid", choices=["hybrid", "llama", "llama_pure", "rule", "random"])
    p.add_argument("--budget", type=int, default=24)
    p.add_argument("--out", default="results/custom")

    sub.add_parser("pilot", help="run the pilot tests behind the design decisions")
    p = sub.add_parser("full", help="optimize all scenarios, select plans, and evaluate on holdout seeds")
    p.add_argument("--no-llm", action="store_true", help="skip the Llama 3 policies")
    p = sub.add_parser("stress", help="run edge-case stress tests")
    p.add_argument("--no-llm", action="store_true")
    sub.add_parser("replicates", help="repeat Llama 3 alone with other model seeds")
    sub.add_parser("online-extended", help="test live Llama 3 on more seeds, including normal traffic")
    p = sub.add_parser("models", help="run other LLMs in Llama 3's place, for comparison")
    p.add_argument("--models", nargs="+", default=None, help="Ollama model names, e.g. qwen3:8b")
    sub.add_parser("report", help="build figures and the final report")
    sub.add_parser("verify", help="replay exported .add.xml files with plain SUMO and check the results")
    p = sub.add_parser("all", help="run every step in order")
    p.add_argument("--no-llm", action="store_true")

    args = parser.parse_args(argv)
    _configure_logging(args.log)
    settings = load_settings(args.config)

    from . import experiments as ex

    if args.command == "optimize":
        cmd_optimize(args, settings)
    if args.command in ("pilot", "all"):
        ex.run_pilot(settings)
    if args.command in ("full", "all"):
        policies = ("rule",) if args.no_llm else ("rule", "hybrid", "llama", "llama_pure")
        ex.run_optimize(settings, policies=policies)
        ex.run_select(settings)
        ex.run_holdout(settings)
        ex.run_start_sensitivity(settings)
    if args.command in ("stress", "all"):
        ex.run_stress(settings, include_llm=not args.no_llm)
    if args.command == "online-extended" or (args.command == "all" and not args.no_llm):
        ex.run_online_extended(settings)
    if args.command == "replicates" or (args.command == "all" and not args.no_llm):
        ex.run_replicates(settings)
    if args.command == "models":
        ex.run_model_comparison(settings, tuple(args.models) if args.models else ex.COMPARISON_MODELS)
    if args.command in ("verify", "all"):
        from .verify import verify_exports

        verify_exports(settings)
    if args.command in ("report", "all"):
        from .report import build_report

        build_report(settings)


if __name__ == "__main__":
    main()
