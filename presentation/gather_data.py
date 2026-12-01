"""Collect every number the deck shows into data/deck_data.json, and draw non-native figures.

Run from the project root with the project's Python:
    .venv/Scripts/python presentation/gather_data.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import sumolib  # noqa: E402

from signal_agent.config import Settings  # noqa: E402
from signal_agent.experiments import paired_stats  # noqa: E402
from signal_agent.plan import NetworkPlan, read_topology  # noqa: E402
from signal_agent.report import llm_quality  # noqa: E402
from signal_agent.scenarios import build_scenario  # noqa: E402

RESULTS = ROOT / "results"
OUT = ROOT / "presentation" / "data"
ASSETS = ROOT / "presentation" / "assets"
NAMES = ("single", "corridor", "grid")
TITLES = {"single": "Single intersection", "corridor": "4-signal corridor", "grid": "3×3 grid"}

BG, PANEL, LINE, INK, MUTED = "#12161C", "#1C232C", "#3A4552", "#F2F5F8", "#9AA7B4"
GREEN, AMBER, RED, LLAMA, BLUE, TEAL = "#2FD27F", "#FFB020", "#FF5A5F", "#B79CFF", "#5CB8FF", "#17A88F"
METHOD_COLOR = {"default": MUTED, "webster": AMBER, "actuated": BLUE, "numeric": "#FFB020", "rule": TEAL, "llama_pure": LLAMA, "llama": "#8E74D9", "hybrid": RED, "final": GREEN}
METHOD_NAME = {"default": "Default", "webster": "Webster", "actuated": "Actuated", "numeric": "Random search", "rule": "Rules", "llama_pure": "Llama 3 alone", "llama": "Llama 3 + fallback", "hybrid": "Hybrid", "final": "Selected"}


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def style(ax):
    ax.set_facecolor(BG)
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(LINE)
    ax.tick_params(colors=MUTED, labelsize=11)
    ax.grid(axis="y", color=LINE, linewidth=0.6, alpha=0.6)
    ax.set_axisbelow(True)


def save(fig, name):
    ASSETS.mkdir(parents=True, exist_ok=True)
    fig.savefig(ASSETS / name, dpi=200, bbox_inches="tight", facecolor=BG, pad_inches=0.08)
    plt.close(fig)


def fig_networks(settings: Settings):
    fig, axes = plt.subplots(1, 3, figsize=(13.2, 4.2), gridspec_kw={"width_ratios": [1, 1.75, 1.15]})
    for ax, name in zip(axes, NAMES):
        scenario = build_scenario(name, build_dir=str(ROOT / "build"))
        net = sumolib.net.readNet(scenario.net)
        for edge in net.getEdges():
            shape = np.array(edge.getShape())
            lanes = edge.getLaneNumber()
            ax.plot(shape[:, 0], shape[:, 1], color="#46525F", linewidth=0.9 + lanes * 0.9, solid_capstyle="butt", zorder=1)
        for tid, topo in read_topology(scenario.net).items():
            x, y = topo.position
            ax.scatter([x], [y], s=120, color=GREEN, edgecolor=BG, linewidth=1.5, zorder=3)
            if name != "grid":
                ax.annotate(tid, (x, y), textcoords="offset points", xytext=(9, 9), color=INK, fontsize=12, fontweight="bold")
        ax.set_aspect("equal")
        ax.axis("off")
    save(fig, "networks.png")


def fig_seed_slopes(holdout: dict):
    fig, axes = plt.subplots(1, 3, figsize=(11.4, 4.3))
    for ax, name in zip(axes, NAMES):
        data = holdout[name]["per_seed"]
        a, b = np.array(data["default"]["mean_delay"]), np.array(data["final"]["mean_delay"])
        for x, y in zip(a, b):
            ax.plot([0, 1], [x, y], color=GREEN if y < x else RED, alpha=0.55, linewidth=1.5)
            ax.scatter([0, 1], [x, y], s=16, color=[MUTED, GREEN if y < x else RED], zorder=3)
        ax.plot([0, 1], [a.mean(), b.mean()], color=INK, linewidth=3.5, zorder=4)
        ax.text(-0.06, a.mean(), f"{a.mean():.1f}", color=INK, ha="right", va="center", fontsize=14, fontweight="bold")
        ax.text(1.06, b.mean(), f"{b.mean():.1f}", color=INK, ha="left", va="center", fontsize=14, fontweight="bold")
        ax.set_xlim(-0.42, 1.42)
        ax.set_xticks([0, 1], ["Default", "Agent"], color=INK, fontsize=12)
        ax.set_title(TITLES[name], color=INK, fontsize=14, fontweight="bold", loc="left")
        ax.set_ylim(0, None)
        style(ax)
    axes[0].set_ylabel("Mean delay on each seed (s per vehicle)", color=MUTED, fontsize=11)
    fig.tight_layout()
    save(fig, "seed_slopes.png")


def fig_convergence():
    fig, axes = plt.subplots(1, 3, figsize=(12.4, 3.9))
    for ax, name in zip(axes, NAMES):
        for key in ("numeric", "rule", "llama_pure", "llama", "hybrid"):
            run = read(RESULTS / "runs" / f"{name}_{key}.run.json")
            if not run:
                continue
            best = [run["summary"]["start_score"]]
            for h in run["history"]:
                best.append(h["score"] if h["accepted"] else best[-1])
            ax.step(range(len(best)), best, where="post", color=METHOD_COLOR[key], linewidth=2.4, label=METHOD_NAME[key])
        ax.set_title(TITLES[name], color=INK, fontsize=14, fontweight="bold", loc="left")
        ax.set_xlabel("Candidate plans simulated", color=MUTED, fontsize=11)
        style(ax)
    axes[0].set_ylabel("Best training score (lower is better)", color=MUTED, fontsize=11)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.legend(handles, labels, loc="lower center", ncol=5, frameon=False, fontsize=11.5, labelcolor=INK)
    save(fig, "convergence.png")


def fig_tradeoff(selection: dict):
    """The grid's selection decision, on the validation seeds where it was actually made."""
    chosen = selection["grid"]
    scores, slowest = chosen["validation_scores"], chosen["validation_slowest_origin"]
    limit = slowest["default"] * 1.05
    fig, ax = plt.subplots(figsize=(8.0, 5.5))
    ax.axhspan(limit, 95, color=RED, alpha=0.08, linewidth=0)
    ax.axhline(limit, color=RED, linewidth=1.5, linestyle="--")
    ax.text(77.6, limit + 0.25, "Excluded: over 5% worse than the default", color=RED, ha="right", fontsize=12.5)
    nudges = {
        "default": (-12, 10), "numeric": (12, -4), "rule": (-14, -6),
        "hybrid": (-14, -4), "llama": (12, 8), "llama_pure": (-4, -22),
    }
    for key in ("default", "numeric", "rule", "hybrid", "llama", "llama_pure"):
        selected = key == chosen["method"]
        excluded = key in chosen["excluded_for_slowest_origin"]
        ax.scatter(scores[key], slowest[key], s=260 if selected else 120, color=METHOD_COLOR[key], edgecolor=INK if selected else "none", linewidth=2.5, zorder=3)
        name = METHOD_NAME[key] + (" (selected)" if selected else " (excluded)" if excluded else "")
        ha = "right" if nudges[key][0] < 0 else "left"
        ax.annotate(name, (scores[key], slowest[key]), textcoords="offset points", xytext=nudges[key], color=INK if selected or excluded else MUTED, fontsize=12.5, fontweight="bold" if selected or excluded else "normal", ha=ha)
    ax.set_xlabel("Mean delay on validation seeds (s per vehicle)", color=MUTED, fontsize=12.5)
    ax.set_ylabel("Slowest origin's delay (s)", color=MUTED, fontsize=12.5)
    ax.set_xlim(52, 78)
    ax.set_ylim(78, 92)
    ax.text(77.6, 78.4, f"Webster is off this chart: {scores['webster']:.1f} s, {slowest['webster']:.1f} s", color=MUTED, ha="right", fontsize=11.5)
    style(ax)
    ax.grid(axis="x", color=LINE, linewidth=0.6, alpha=0.6)
    fig.tight_layout()
    save(fig, "tradeoff.png")


def phase_order_exchange() -> dict | None:
    """The real prompt and reply behind the agent's best idea on the single intersection."""
    path = RESULTS / "llm_transcripts" / "single_llama_pure.jsonl"
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if "set_phase_order" in record["reply"] and "[2, 1, 0, 3]" in record["reply"].replace("[2,1,0,3]", "[2, 1, 0, 3]"):
            return {"user": record["user"], "reply": record["reply"], "latency_s": record["latency_s"]}
    return None


def main():
    settings = Settings()
    holdout = {n: read(RESULTS / "holdout" / f"{n}.json") for n in NAMES}
    OUT.mkdir(parents=True, exist_ok=True)
    selection = read(RESULTS / "signal_plans" / "selection.json")
    deck: dict = {"selection": selection, "scenarios": {}}
    for name, data in holdout.items():
        scenario = build_scenario(name, build_dir=str(ROOT / "build"))
        final = NetworkPlan.from_json(RESULTS / "signal_plans" / f"{name}.plan.json")
        per_seed = data["per_seed"]
        deck["scenarios"][name] = {
            "title": TITLES[name],
            "signals": len(final.tls),
            "demand_vph": scenario.meta["demand_vph"],
            "cycle": next(iter(final.tls.values())).cycle,
            "plans": {k: {"metrics": p["metrics"], "cycle": p["cycle"], "queue": p["queue_series_mean"], "origin": p["origin_delay"]} for k, p in data["plans"].items()},
            "final_vs": data["final_vs"],
            "llama_vs_rule": paired_stats(per_seed["rule"]["mean_delay"], per_seed["llama_pure"]["mean_delay"]),
            "n_seeds": len(data["seeds"]),
        }
    deck["runs"] = {
        n: {k: read(RESULTS / "runs" / f"{n}_{k}.run.json")["summary"] for k in ("numeric", "rule", "hybrid", "llama", "llama_pure") if (RESULTS / "runs" / f"{n}_{k}.run.json").exists()}
        for n in NAMES
    }
    deck["pilot"] = read(RESULTS / "pilot" / "summary.json")
    deck["balance"] = read(RESULTS / "pilot" / "balance.json")
    deck["sensitivity"] = read(RESULTS / "holdout" / "corridor_start_sensitivity.json")
    deck["replicates"] = read(RESULTS / "replicates" / "summary.json")
    models = read(RESULTS / "models" / "summary.json")
    if models:
        from signal_agent.report import audit_transcripts

        # Llama 3's first run used model seed 0, like the comparison runs, so it is the fair counterpart.
        llama = {}
        for n in NAMES:
            run = read(RESULTS / "runs" / f"{n}_llama_pure.run.json")["summary"]
            llama[n] = {"holdout_delay": deck["scenarios"][n]["plans"]["llama_pure"]["metrics"]["mean_delay"], "accepted": run["accepted"], "no_action": run["no_action"]}
        entries = {"Llama 3 8B": (llama, [RESULTS / "llm_transcripts" / f"{n}_llama_pure.jsonl" for n in NAMES], "laptop CPU")}
        names = {"qwen3:8b": "Qwen3 8B", "qwen3.5:9b": "Qwen3.5 9B"}
        for model, per_net in models.items():
            folder = RESULTS / "models" / model.replace(":", "_")
            entries[names.get(model, model)] = (per_net, [folder / f"{n}.jsonl" for n in NAMES if n in per_net], "eagle GPU")
        deck["models"] = {}
        for label, (per_net, files, hardware) in entries.items():
            audit = audit_transcripts([f for f in files if f.exists()])
            deck["models"][label] = {
                "delay": {n: per_net[n]["holdout_delay"] for n in NAMES if n in per_net},
                "accepted": sum(per_net[n]["accepted"] for n in NAMES if n in per_net),
                "no_action": sum(per_net[n]["no_action"] for n in NAMES if n in per_net),
                "trials": 24 * sum(1 for n in NAMES if n in per_net),
                "feasible": audit["feasible"][0] if audit else None,
                "figures": audit["figures"][0] if audit else None,
                "needy": audit["needy_receiver"][0] if audit else None,
                "hardware": hardware,
            }
        deck["modelsRules"] = {n: deck["scenarios"][n]["plans"]["rule"]["metrics"]["mean_delay"] for n in NAMES}
        # The slide claims even Llama 3's worst repeat run beat every other model, so check it here.
        worst_llama = {n: max([llama[n]["holdout_delay"]] + [r["holdout_delay"] for r in deck["replicates"][n]]) for n in NAMES}
        others = [label for label in deck["models"] if label != "Llama 3 8B"]
        assert all(deck["models"][o]["delay"][n] > worst_llama[n] for o in others for n in NAMES), "model slide claim no longer holds"
        q8 = deck["models"].get("Qwen3 8B")
        deck["modelsTitle"] = "Llama 3 beat both Qwen models on every network"
        assert all(deck["models"][o]["figures"] > deck["models"]["Llama 3 8B"]["figures"] for o in others), "model slide claim no longer holds"
        deck["modelsTakeaway"] = (
            "Both Qwen models read the telemetry table more accurately than Llama 3, yet kept far fewer changes: "
            "they mostly re-proposed moves the simulator had already rejected. Reading the numbers right did not mean deciding well. "
            "Even Llama 3's worst repeat run beat them on every network."
        )
        deck["modelsNotes"] = (
            "To show the result is not specific to Llama 3, we swapped in Qwen3 8B and Qwen3.5 9B, running on a GPU server, eagle. "
            "Everything else was identical: networks, prompt, tools, budget, safety checks and the 20 held-out seeds, with no rule fallback and the same model seed as Llama's first run. "
            "Llama 3 was best on every network, and its worst repeat run still beat both Qwens. Most Qwen refusals were repeats of moves already rejected. "
            "One run per Qwen model, so treat the gap as indicative. The rules still beat every model on the corridor and grid."
        )
    deck["verification"] = read(RESULTS / "signal_plans" / "verification.json")
    deck["quality"] = llm_quality(RESULTS)
    deck["exchange"] = phase_order_exchange()
    deck["stress"] = {}
    for path in sorted((RESULTS / "stress").glob("*.json")):
        plans = read(path)["plans"]
        deck["stress"][path.stem] = {
            k: {"delay": p["metrics"]["mean_delay"], "per_seed": p["per_seed_delay"], "decisions": p.get("decisions", [])} for k, p in plans.items()
        }
    extended = read(RESULTS / "stress" / "online_llama_extended.json.final")
    deck["onlineExtended"] = extended
    if extended:
        spike, block, normal = extended["Traffic spike"]["stats"], extended["Lane blockage"]["stats"], extended["Normal traffic"]["stats"]
        worst = block["diff"] * block["n"]  # the other seeds improved, so one seed lost at least this much
        deck["liveTitle"] = "Live Llama 3 re-timing gave small, unreliable gains and one bad miss"
        deck["liveNotes"] = (
            "A first run on three seeds looked great under the spike. That is why we expanded to six paired seeds and added normal traffic. "
            "The gain did not hold: no condition shows a significant change. Five of six seeds improve in each condition, but under the blockage one seed got much worse, enough to raise the mean. "
            "A live change cannot be simulated first, so a bad one simply happens. The rule layer on the right shows the same lesson from another angle."
        )
        deck["livePoints"] = [
            ["FaSearch", BLUE[1:], "Three seeds looked great. Six did not", f"Spike: the first run showed 64.7 to 55.8 s on 3 seeds. On 6 paired seeds the change was {spike['diff']:+.1f} s, within noise.".replace("-1", "−1")],
            ["FaExclamationTriangle", RED[1:], "A bad live move can cost a lot", f"Blockage: {block['b_better_seeds']} of {block['n']} seeds improved, yet the mean rose {block['diff']:.1f} s: one seed lost over {worst:.0f} s."],
            ["FaEquals", MUTED[1:], "No significant effect anywhere", f"Normal traffic: {normal['diff']:+.1f} s. All three p-values are {normal['p_wilcoxon']:.2f}. We do not recommend live re-timing yet.".replace("-1", "−1")],
        ]
    # The Llama 3 slide's claims are computed from every recorded Llama-alone run.
    runs_by_net = {
        n: [read(RESULTS / "runs" / f"{n}_llama_pure.run.json")] + [read(RESULTS / "replicates" / f"{n}_llama_pure_s{s}.run.json") for s in (1, 2)]
        for n in NAMES
    }
    delays = {n: [deck["scenarios"][n]["plans"]["llama_pure"]["metrics"]["mean_delay"]] + [r["holdout_delay"] for r in deck["replicates"][n]] for n in NAMES}
    rules = {n: deck["scenarios"][n]["plans"]["rule"]["metrics"]["mean_delay"] for n in NAMES}
    coordination_calls = sum(
        1 for n in ("corridor", "grid") for run in runs_by_net[n] for h in run["history"]
        if "green_wave" in h["action"] or "set_offset" in h["action"]
    )
    grid_idle = [run["summary"]["no_action"] for run in runs_by_net["grid"]]
    assert all(d < rules["single"] for d in delays["single"]), "Llama slide claim no longer holds"
    assert all(d > rules["corridor"] for d in delays["corridor"]) and all(d > rules["grid"] for d in delays["grid"]), "Llama slide claim no longer holds"
    assert coordination_calls == 0, "Llama slide claim no longer holds"
    deck["llamaTitle"] = "Llama 3 alone won on one signal, lost where coordination mattered"
    deck["llamaPoints"] = [
        ["FaBullseye", LLAMA[1:], "Good at a single signal", f"All 3 runs beat the rules ({min(delays['single']):.1f} to {max(delays['single']):.1f} s against {rules['single']:.1f} s). The selected plan came from the luckiest run."],
        ["FaWater", AMBER[1:], "It never tried to coordinate", "In 6 runs on the corridor and grid, it never called green_wave or set_offset, though the prompt listed green_wave as untried. That was the rules' first kept corridor move."],
        ["FaHourglassHalf", RED[1:], "Often no usable action", f"On the grid, {min(grid_idle)} to {max(grid_idle)} of 24 trials ended with no valid request. All 3 runs reached the same {delays['grid'][0]:.1f} s, behind the rules' {rules['grid']:.1f} s."],
    ]
    count = OUT / "test_count.txt"
    if count.exists():
        deck["testCount"] = int(count.read_text().strip())
    (OUT / "deck_data.json").write_text(json.dumps(deck, indent=1), encoding="utf-8")

    fig_networks(settings)
    fig_seed_slopes(holdout)
    fig_convergence()
    fig_tradeoff(selection)
    print("figures and deck_data.json written")


if __name__ == "__main__":
    main()
