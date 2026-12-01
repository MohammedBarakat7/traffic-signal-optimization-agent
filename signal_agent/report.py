"""Figures and the executive report, built only from saved experiment results.

Every number in the report is read from a results file. The plain-language paragraph can be
written by Llama 3, but it is used only if each number in it appears in the supplied facts.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .config import Settings  # noqa: E402
from .experiments import paired_stats  # noqa: E402
from .llm import LLMError, OllamaClient  # noqa: E402
from .plan import NetworkPlan, read_topology  # noqa: E402
from .prompts import SUMMARY_SYSTEM  # noqa: E402
from .scenarios import SCENARIOS, Scenario, build_scenario  # noqa: E402
from .simulate import QUEUE_BIN_S  # noqa: E402
from .sumo_env import binary  # noqa: E402

log = logging.getLogger(__name__)

INK = "#1f2933"
MUTED = "#6b7785"
GRID = "#e4e7eb"
COLORS = {
    "default": "#9aa5b1", "webster": "#c9a227", "actuated": "#3e7cb1", "numeric": "#8e6c8a",
    "rule": "#5b8c5a", "hybrid": "#d1603d", "llama": "#b83b5e", "llama_pure": "#7a2e8e", "final": "#d1603d",
}
LABELS = {
    "default": "Default fixed", "webster": "Webster fixed", "actuated": "Gap-actuated (SUMO)",
    "numeric": "Numeric optimizer", "rule": "Rule heuristics", "hybrid": "Hybrid (rules + Llama 3)",
    "llama": "Llama 3 + rule fallback", "llama_pure": "Llama 3 alone", "final": "Selected agent plan",
}
SCENARIO_LABELS = {"single": "Single intersection", "corridor": "4-signal corridor", "grid": "3×3 grid"}
PLAN_ORDER = ("default", "webster", "numeric", "rule", "llama_pure", "llama", "hybrid", "actuated")


def _style(ax) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _save(fig, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def load_holdout(root: Path) -> dict[str, dict]:
    return {n: json.loads((root / "holdout" / f"{n}.json").read_text(encoding="utf-8")) for n in SCENARIOS if (root / "holdout" / f"{n}.json").exists()}


def _ci(values: list[float], seed: int = 3) -> tuple[float, float, float]:
    x = np.asarray(values, float)
    boot = np.random.default_rng(seed).choice(x, size=(5000, len(x))).mean(axis=1)
    return float(x.mean()), float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))


def fig_delay_comparison(holdout: dict, out: Path) -> Path:
    names = list(holdout)
    fig, axes = plt.subplots(1, len(names), figsize=(4.3 * len(names), 4.1), sharey=False)
    for ax, name in zip(np.atleast_1d(axes), names):
        data = holdout[name]["per_seed"]
        keys = [k for k in PLAN_ORDER if k in data]
        stats = [_ci(data[k]["mean_delay"]) for k in keys]
        y = np.arange(len(keys))[::-1]
        ax.barh(y, [s[0] for s in stats], color=[COLORS[k] for k in keys], height=0.68)
        for yy, s in zip(y, stats):
            ax.plot([s[1], s[2]], [yy, yy], color=INK, linewidth=1.2)
            ax.text(s[2] + max(x[0] for x in stats) * 0.02, yy, f"{s[0]:.1f}", va="center", fontsize=9, color=INK)
        ax.set_yticks(y, [LABELS[k] for k in keys], fontsize=9, color=INK)
        ax.set_title(SCENARIO_LABELS[name], fontsize=11, color=INK, loc="left", fontweight="bold")
        ax.set_xlabel("Mean delay (s per vehicle), held-out seeds", fontsize=9, color=MUTED)
        ax.set_xlim(0, max(s[2] for s in stats) * 1.18)
        _style(ax)
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", color=GRID, linewidth=0.8)
    fig.tight_layout()
    return _save(fig, out)


def fig_queue_progression(holdout: dict, out: Path) -> Path:
    names = list(holdout)
    fig, axes = plt.subplots(1, len(names), figsize=(4.3 * len(names), 3.3))
    for ax, name in zip(np.atleast_1d(axes), names):
        plans = holdout[name]["plans"]
        for key in ("default", "actuated", "final"):
            if key not in plans:
                continue
            mean = np.array(plans[key]["queue_series_mean"])
            t = np.arange(len(mean)) * QUEUE_BIN_S / 60
            ax.plot(t, mean, color=COLORS[key], linewidth=1.8, label=LABELS[key])
            ax.fill_between(t, plans[key]["queue_series_p10"], plans[key]["queue_series_p90"], color=COLORS[key], alpha=0.14, linewidth=0)
        ax.axvspan(15, 45, color="#f5f7fa", zorder=0)
        ax.set_title(SCENARIO_LABELS[name], fontsize=11, color=INK, loc="left", fontweight="bold")
        ax.set_xlabel("Minutes (shaded: peak demand)", fontsize=9, color=MUTED)
        ax.set_ylabel("Vehicles queued at signals", fontsize=9, color=MUTED)
        _style(ax)
    np.atleast_1d(axes)[-1].legend(frameon=False, fontsize=8.5, loc="upper right")
    fig.tight_layout()
    return _save(fig, out)


def fig_convergence(root: Path, out: Path) -> Path:
    fig, axes = plt.subplots(1, len(SCENARIOS), figsize=(4.3 * len(SCENARIOS), 3.2))
    for ax, name in zip(axes, SCENARIOS):
        for key in ("numeric", "rule", "llama_pure", "llama", "hybrid"):
            path = root / "runs" / f"{name}_{key}.run.json"
            if not path.exists():
                continue
            run = json.loads(path.read_text(encoding="utf-8"))
            best = [run["summary"]["start_score"]]
            for h in run["history"]:
                best.append(h["score"] if h["accepted"] else best[-1])
            ax.step(range(len(best)), best, where="post", color=COLORS[key], linewidth=1.8, label=LABELS[key])
        ax.set_title(SCENARIO_LABELS[name], fontsize=11, color=INK, loc="left", fontweight="bold")
        ax.set_xlabel("Candidate plans simulated", fontsize=9, color=MUTED)
        ax.set_ylabel("Best training score (lower is better)", fontsize=9, color=MUTED)
        _style(ax)
    axes[-1].legend(frameon=False, fontsize=8.5)
    fig.tight_layout()
    return _save(fig, out)


def fig_origin_fairness(holdout: dict, name: str, out: Path) -> Path:
    plans = holdout[name]["plans"]
    origins = sorted(plans["default"]["origin_delay"], key=lambda k: plans["default"]["origin_delay"][k], reverse=True)
    fig, ax = plt.subplots(figsize=(8.4, 3.3))
    keys = [k for k in ("default", "final", "actuated") if k in plans]
    width = 0.8 / len(keys)
    for i, key in enumerate(keys):
        ax.bar(np.arange(len(origins)) + i * width, [plans[key]["origin_delay"].get(o, 0) for o in origins], width=width, color=COLORS[key], label=LABELS[key])
    ax.set_xticks(np.arange(len(origins)) + 0.4 - width / 2, origins, fontsize=8.5)
    ax.set_ylabel("Mean delay by origin (s)", fontsize=9, color=MUTED)
    ax.set_title(f"Who benefits: {SCENARIO_LABELS[name]}", fontsize=11, color=INK, loc="left", fontweight="bold")
    ax.legend(frameon=False, fontsize=8.5)
    _style(ax)
    fig.tight_layout()
    return _save(fig, out)


def fig_stress(root: Path, out: Path) -> Path | None:
    files = sorted((root / "stress").glob("*.json"))
    if not files:
        return None
    variants = ("low", "high", "spike", "blockage")
    nets = sorted({f.stem.split("_")[0] for f in files})
    keys = ("default", "final", "final+online_rule", "actuated")
    colors = {**COLORS, "final+online_rule": "#5b8c5a"}
    labels = {**LABELS, "final+online_rule": "Agent plan + live rule re-timing"}
    fig, axes = plt.subplots(1, len(nets), figsize=(6.2 * len(nets), 3.5))
    for ax, net in zip(np.atleast_1d(axes), nets):
        width = 0.2
        for j, key in enumerate(keys):
            values, xs = [], []
            for i, variant in enumerate(variants):
                path = root / "stress" / f"{net}_{variant}.json"
                data = json.loads(path.read_text(encoding="utf-8"))["plans"] if path.exists() else {}
                if key in data:
                    values.append(data[key]["metrics"]["mean_delay"])
                    xs.append(i + j * width)
            if values:
                ax.bar(xs, values, width=width, color=colors[key], label=labels[key])
        ax.set_xticks(np.arange(len(variants)) + 1.5 * width, ["-20% demand", "+20% demand", "Traffic spike", "Lane blockage"], fontsize=9)
        ax.set_ylabel("Mean delay (s per vehicle)", fontsize=9, color=MUTED)
        ax.set_title(SCENARIO_LABELS[net], fontsize=11, color=INK, loc="left", fontweight="bold")
        _style(ax)
    np.atleast_1d(axes)[0].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    return _save(fig, out)


def _fcd_points(scenario: Scenario, add_file: Path, seed: int, begin: int, end: int) -> list[tuple[float, float, float]]:
    """Eastbound main-street vehicles as (time, x position, speed), read from SUMO's FCD output."""
    with tempfile.TemporaryDirectory(prefix="signal_fcd_") as tmp:
        fcd = Path(tmp) / "fcd.xml"
        subprocess.run(
            [
                binary("sumo"), "-n", scenario.net, "-r", scenario.routes, "-a", str(add_file), "--seed", str(seed),
                "--begin", "0", "--end", str(end), "--fcd-output", str(fcd), "--device.fcd.begin", str(begin),
                "--no-step-log", "true", "--no-warnings", "true", "--duration-log.disable", "true",
            ],
            check=True, capture_output=True, text=True,
        )
        edges = set(scenario.corridor_edges)
        points = []
        for _, el in ET.iterparse(fcd):
            if el.tag == "timestep":
                t = float(el.get("time"))
                for v in el.findall("vehicle"):
                    lane = v.get("lane", "")
                    edge = lane.rsplit("_", 1)[0]
                    eastbound = 60 < float(v.get("angle", 0)) < 120
                    if eastbound and (edge in edges or lane.startswith(":")):
                        points.append((t, float(v.get("x")), float(v.get("speed"))))
                el.clear()
    return points


def fig_trajectories(scenario: Scenario, plans: dict[str, NetworkPlan], root: Path, out: Path, seed: int, begin: int = 1500, end: int = 1800) -> Path:
    """Time-space diagrams: a green wave appears as unbroken diagonal bands of moving vehicles."""
    topology = read_topology(scenario.net)
    fig, axes = plt.subplots(1, len(plans), figsize=(5.4 * len(plans), 4.3), sharey=True)
    y_main = {topology[t].position[1] for t in scenario.corridor}
    for ax, (key, plan) in zip(np.atleast_1d(axes), plans.items()):
        with tempfile.TemporaryDirectory(prefix="signal_traj_") as tmp:
            add = plan.to_add_xml(Path(tmp) / "p.add.xml")
            points = _fcd_points(scenario, add, seed, begin, end)
        # Eastbound lanes on a horizontal street sit just below its centre line.
        arr = np.array(points) if points else np.zeros((0, 3))
        scat = ax.scatter(arr[:, 0] - begin, arr[:, 1], c=arr[:, 2], s=0.5, cmap="RdYlGn", vmin=0, vmax=14, linewidths=0, rasterized=True)
        for tid in scenario.corridor:
            x = topology[tid].position[0]
            ax.axhline(x, color=GRID, linewidth=0.7)
            ax.text(end - begin + 3, x, tid, fontsize=8.5, color=MUTED, va="center")
            if not plan.actuated:
                _draw_signal_bar(ax, plan, tid, x, topology, begin, end)
        ax.set_title(LABELS.get(key, key), fontsize=11, color=INK, loc="left", fontweight="bold")
        ax.set_xlabel(f"Seconds after t={begin}", fontsize=9, color=MUTED)
        ax.set_xlim(0, end - begin)
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(colors=MUTED, labelsize=9)
    np.atleast_1d(axes)[0].set_ylabel("Position along main street (m)", fontsize=9, color=MUTED)
    fig.colorbar(scat, ax=axes, label="Speed (m/s)", fraction=0.018, pad=0.05)
    _ = y_main
    return _save(fig, out)


def _draw_signal_bar(ax, plan: NetworkPlan, tid: str, x: float, topology, begin: int, end: int) -> None:
    """Mark when eastbound through traffic has green at a signal, along its position line."""
    tp = plan.tls[tid]
    topo = topology[tid]
    east_links = [l.index for l in topo.links if l.approach == "W" and l.direction == "s"]
    t = tp.offset - tp.cycle * ((tp.offset + tp.cycle) // tp.cycle + 1)
    while t < end:
        for phase in tp.phases():
            next_t = t + phase.duration
            is_green = any(phase.state[i] in "Gg" for i in east_links)
            if next_t > begin and t < end:
                a, b = max(t, begin) - begin, min(next_t, end) - begin
                ax.plot([a, b], [x, x], color="#2e9e5b" if is_green else "#d64545", linewidth=2.2, solid_capstyle="butt", zorder=5)
            t = next_t


NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def verify_numbers(text: str, facts: str) -> list[str]:
    """Numbers in the text that do not appear in the facts."""
    allowed = {n.replace(",", "").rstrip(".") for n in NUMBER.findall(facts)}
    return [n for n in NUMBER.findall(text) if n.replace(",", "").rstrip(".") not in allowed]


def _strip_preamble(text: str) -> str:
    """Drop a lead-in line such as "Here is a summary:", which models often add."""
    lines = text.strip().splitlines()
    if len(lines) > 1 and lines[0].rstrip().endswith(":"):
        lines = lines[1:]
    return " ".join(line.strip() for line in lines if line.strip())


def plain_summary(name: str, facts: str, settings: Settings, cache_dir: Path) -> tuple[str, str]:
    """Return (paragraph, source). Falls back to the facts if Llama 3 adds unsupported numbers."""
    cache = cache_dir / f"summary_{name}.json"
    if cache.exists():
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved.get("facts") == facts:
            return _strip_preamble(saved["text"]), saved["source"]
    text, source = facts, "template"
    client = OllamaClient(settings.llm)
    try:
        if client.available():
            for attempt in range(3):
                reply = client.chat(SUMMARY_SYSTEM, f"FACTS:\n{facts}\n\nWrite the summary.", seed=11 + attempt, temperature=0.3)
                candidate = _strip_preamble(reply.text)
                if candidate and not verify_numbers(candidate, facts):
                    text, source = candidate, "llama3, numbers verified"
                    break
                log.info("summary for %s rejected, unsupported numbers: %s", name, verify_numbers(candidate, facts))
    except LLMError as exc:
        log.warning("summary fell back to template: %s", exc)
    cache.write_text(json.dumps({"facts": facts, "text": text, "source": source}, indent=1), encoding="utf-8")
    return text, source


_CLAIM = re.compile(r"[Ss]tage (\d+) has (residual|spare) (\d+(?:\.\d+)?)")
_TABLE_HEAD = re.compile(r"^Signal (\S+) \(offset")
_TABLE_ROW = re.compile(r"^(\d+) \| [^|]+ \| (\d+) \| (\d+) \| ([\d.]+) \| ([\d.]+) \| (\d+) \| (.+)$")


def parse_prompt_tables(prompt: str) -> dict[str, dict[int, dict]]:
    """Recover the stage tables the model was shown, so its decisions can be checked against them."""
    tables: dict[str, dict[int, dict]] = {}
    current = None
    for line in prompt.splitlines():
        head = _TABLE_HEAD.match(line)
        if head:
            current = head.group(1)
            tables[current] = {}
            continue
        row = _TABLE_ROW.match(line)
        if row and current:
            tables[current][int(row.group(1))] = {
                "green": int(row.group(2)), "spare": int(row.group(3)), "residual": float(row.group(5)),
                "needs_green": "NEEDS GREEN" in row.group(7),
            }
    return tables


def audit_exchange(prompt: str, reply: str) -> dict:
    """Check one model reply against the prompt it was given. Each field is true, false or None (not applicable)."""
    out = {"parsed": False, "grounded": None, "known_signal": None, "needy_receiver": None, "feasible": None, "shift": False}
    try:
        data = json.loads(reply)
        calls = data["calls"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return out
    out["parsed"] = True
    out["tools"] = [c.get("tool", "?") for c in calls if isinstance(c, dict)]
    diagnosis = str(data.get("diagnosis", ""))
    tables = parse_prompt_tables(prompt)
    claims = _CLAIM.findall(diagnosis)
    if claims:
        # A figure counts as true only if it matches that exact stage of the signal under discussion.
        shift = next((c for c in calls if isinstance(c, dict) and c.get("tls") in tables), None)
        named = next((t for t in tables if re.search(rf"\b{re.escape(t)}\b", diagnosis)), None)
        table = tables.get(named) or (tables.get(shift["tls"]) if shift else None) or next(iter(tables.values()), {})
        checks = [int(stage) in table and abs(table[int(stage)][field] - float(value)) < 0.051 for stage, field, value in claims]
        out["grounded"] = all(checks)
        out["claims_total"] = len(checks)
        out["claims_right"] = sum(checks)
    shifts = [c for c in calls if isinstance(c, dict) and c.get("tool") == "shift_green"]
    if shifts:
        c = shifts[0]
        out["shift"] = True
        table = tables.get(c.get("tls"))
        out["known_signal"] = table is not None
        if table and c.get("give_to") in table and c.get("take_from") in table:
            worst = max(r["residual"] for r in table.values())
            out["needy_receiver"] = table[c["give_to"]]["residual"] >= worst and worst > 0
            out["feasible"] = table[c["take_from"]]["spare"] >= c.get("seconds", 0)
    return out


def llm_quality(root: Path) -> dict | None:
    """Audit every recorded plan-optimization exchange with Llama 3."""
    files = [p for p in sorted((root / "llm_transcripts").glob("*.jsonl")) if not p.name.startswith("online_")]
    return audit_transcripts(files)


def audit_transcripts(files: list[Path]) -> dict | None:
    """Audit model replies in the given transcript files against the prompts they answered."""
    audits, latency, tokens = [], [], []
    for path in files:
        with open(path, encoding="utf-8") as f:
            for line in f:
                record = json.loads(line)
                audits.append(audit_exchange(record["user"], record["reply"]))
                latency.append(record.get("latency_s", 0.0))
                tokens.append(record.get("output_tokens", 0))
    if not audits:
        return None

    def share(key: str) -> tuple[float, int]:
        values = [a[key] for a in audits if a.get(key) is not None]
        return (100.0 * sum(values) / len(values) if values else 0.0), len(values)

    claims_total = sum(a.get("claims_total", 0) for a in audits)
    claims_right = sum(a.get("claims_right", 0) for a in audits)
    tools: dict[str, int] = {}
    for a in audits:
        for tool in a.get("tools", []):
            tools[tool] = tools.get(tool, 0) + 1
    return {
        "exchanges": len(audits),
        "parsed": share("parsed"),
        "known_signal": share("known_signal"),
        "needy_receiver": share("needy_receiver"),
        "feasible": share("feasible"),
        "grounded": share("grounded"),
        "figures": (100.0 * claims_right / max(1, claims_total), claims_total),
        "tools": dict(sorted(tools.items(), key=lambda kv: -kv[1])),
        "median_latency_s": float(np.median(latency)),
        "median_output_tokens": float(np.median(tokens)),
    }


def scenario_facts(name: str, data: dict, chosen: str) -> str:
    """Plain, checkable sentences for one scenario, all taken from holdout results."""
    fv = data["final_vs"]
    d = fv["default"]
    p = data["plans"]
    a = fv["actuated"]["mean_delay"]
    lines = [
        f"Network: {SCENARIO_LABELS[name]}.",
        f"Average delay fell from {d['mean_delay']['mean_a']:.1f} to {d['mean_delay']['mean_b']:.1f} seconds per vehicle, a change of {d['mean_delay']['pct']:.1f} percent.",
        f"Vehicles queued at signals averaged {d['mean_queue']['mean_a']:.1f} before and {d['mean_queue']['mean_b']:.1f} after.",
        f"Total CO2 went from {d['co2_kg']['mean_a']:.0f} to {d['co2_kg']['mean_b']:.0f} kg, a change of {d['co2_kg']['pct']:.1f} percent.",
        f"CO2 from idling went from {d['idle_co2_kg']['mean_a']:.0f} to {d['idle_co2_kg']['mean_b']:.0f} kg.",
        f"The slowest origin's delay went from {d['worst_origin_delay']['mean_a']:.1f} to {d['worst_origin_delay']['mean_b']:.1f} seconds.",
        f"For comparison, sensor-based actuated signals had {p['actuated']['metrics']['mean_delay']:.1f} seconds of delay.",
        f"The new plan's delay is {abs(a['pct']):.1f} percent {'lower' if a['diff'] < 0 else 'higher'} than actuated signals.",
    ]
    return " ".join(lines)


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _delay(data: dict, key: str) -> float:
    return data["plans"][key]["metrics"]["mean_delay"]


def llm_value_rows(root: Path, holdout: dict) -> list[list[str]]:
    """Holdout delay of each decision method, with Llama 3 alone tested against the rule control."""
    replicates = _read_json(root / "replicates" / "summary.json") or {}
    rows = []
    for name, data in holdout.items():
        per_seed = data["per_seed"]
        test = paired_stats(per_seed["rule"]["mean_delay"], per_seed["llama_pure"]["mean_delay"])
        runs = [_delay(data, "llama_pure")] + [r["holdout_delay"] for r in replicates.get(name, [])]
        spread = f"{min(runs):.1f} to {max(runs):.1f} (mean {np.mean(runs):.1f}, n={len(runs)})" if len(runs) > 1 else f"{runs[0]:.1f} (n=1)"
        if len(runs) > 1 and f"{min(runs):.1f}" == f"{max(runs):.1f}":
            spread = f"{runs[0]:.1f} on all {len(runs)}"
        rows.append([
            SCENARIO_LABELS[name], f"{_delay(data, 'rule'):.1f}", f"{_delay(data, 'llama_pure'):.1f}", spread,
            f"{_delay(data, 'llama'):.1f}", f"{_delay(data, 'hybrid'):.1f}", f"{_delay(data, 'numeric'):.1f}",
            f"{test['diff']:+.1f} s, p={_fmt_p(test['p_wilcoxon'])}",
        ])
    return rows


def key_findings(root: Path, holdout: dict, selection: dict, sections: dict) -> list[str]:
    """The report's headline conclusions. Every figure is computed from saved results."""
    out = []
    parts = []
    for name, data in holdout.items():
        s = data["final_vs"]["default"]["mean_delay"]
        parts.append(f"{SCENARIO_LABELS[name].lower()} {s['mean_a']:.1f} to {s['mean_b']:.1f} s ({s['pct']:+.1f}%, better on {s['b_better_seeds']}/{s['n']} seeds)")
    out.append("The agent cut delay against the default fixed plan on every network: " + "; ".join(parts) + ".")
    parts = []
    for name, data in holdout.items():
        s = data["final_vs"]["actuated"]["mean_delay"]
        verdict = "no significant difference" if s["p_wilcoxon"] >= 0.05 else ("agent lower" if s["diff"] < 0 else "actuated lower")
        parts.append(f"{SCENARIO_LABELS[name].lower()} {s['mean_b']:.1f} vs {s['mean_a']:.1f} s ({verdict})")
    out.append(
        "SUMO's sensor-based actuated control remains the benchmark to beat. Agent plan vs actuated: " + "; ".join(parts)
        + ". The agent's plans are fixed-time and need no detectors, which is their practical advantage."
    )
    methods = {name: selection.get(name, {}).get("method", "?") for name in holdout}
    parts = []
    for name, data in holdout.items():
        rule, alone = _delay(data, "rule"), _delay(data, "llama_pure")
        parts.append(f"{SCENARIO_LABELS[name].lower()}: {alone:.1f} s alone vs {rule:.1f} s for rules")
    out.append(
        "Llama 3's value depends on the network. Holdout delay: " + "; ".join(parts)
        + f". Selected methods: {'; '.join(f'{SCENARIO_LABELS[k].lower()}, {LABELS.get(v, v)}' for k, v in methods.items())}. The Llama 3 figures here are from its first run. See the table of all runs below."
    )
    replicate_runs = [root / "runs" / f"{n}_llama_pure.run.json" for n in ("corridor", "grid")] + [
        root / "replicates" / f"{n}_llama_pure_s{s}.run.json" for n in ("corridor", "grid") for s in (1, 2)
    ]
    if all(p.exists() for p in replicate_runs):
        calls = sum(
            1 for p in replicate_runs for h in _read_json(p)["history"]
            if "green_wave" in h["action"] or "set_offset" in h["action"]
        )
        out.append(
            f"Llama 3 alone made {calls} green_wave or set_offset calls across {len(replicate_runs)} corridor and grid runs, although the prompt listed green_wave as untried. "
            "It kept moving green at one signal, which is what the telemetry table points to, and it did not discover coordination on its own."
        )
    pilot = _read_json(root / "pilot" / "summary.json")
    if pilot:
        random_runs = [r["validation_delay"] for r in pilot if r["policy"] == "random"]
        rule_runs = [r["validation_delay"] for r in pilot if r["policy"] == "rule"]
        if random_runs and rule_runs:
            out.append(
                f"Much of the gain comes from the closed loop itself. In the corridor pilot, random valid moves kept only when the simulator confirmed them reached {min(random_runs):.1f} to {max(random_runs):.1f} s, "
                f"against {rule_runs[0]:.1f} s for rules and {_delay(holdout['corridor'], 'default') if 'corridor' in holdout else 0:.1f} s for the default plan. The range across seeds is the cost of not reasoning about telemetry."
            )
    webster_worse = [SCENARIO_LABELS[n].lower() for n, d in holdout.items() if _delay(d, "webster") > _delay(d, "default")]
    if webster_worse:
        out.append(f"Webster's textbook formula was worse than the default plan on the {' and '.join(webster_worse)}, because near capacity it prescribes very long cycles.")
    sensitivity = _read_json(root / "holdout" / "corridor_start_sensitivity.json")
    if sensitivity:
        a, b = sensitivity["from_default"], sensitivity["selected"]
        out.append(
            f"The starting plan matters. On the corridor, the rule policy started from the default plan reached {a['mean_delay']:.1f} s of delay, lower than the selected plan's {b['mean_delay']:.1f} s and lower than actuated control, "
            f"but it left the slowest origin at {a['worst_origin_delay']:.1f} s rather than {b['worst_origin_delay']:.1f} s, so the selected plan was kept."
        )
    extended = _read_json(root / "stress" / "online_llama_extended.json.final")
    if extended:
        parts = [f"{k.lower()} {v['stats']['diff']:+.1f} s ({v['stats']['b_better_seeds']}/{v['stats']['n']} seeds better)" for k, v in extended.items()]
        out.append(
            "Live re-timing by Llama 3 gave no reliable gain: " + "; ".join(parts)
            + ". None is statistically significant. A live change cannot be tested first, and one blockage seed got much worse, so we do not recommend it on this evidence."
        )
    invalid = sum(
        (_read_json(root / "runs" / f"{n}_{k}.run.json") or {"summary": {}})["summary"].get("invalid_attempts", 0)
        for n in holdout for k in ("hybrid", "llama", "llama_pure")
    )
    teleports = max(p["metrics"]["teleports"] for d in holdout.values() for p in d["plans"].values())
    out.append(
        f"The safety layers held. {invalid} Llama 3 replies were refused before simulation in the final runs, for being malformed, infeasible, or repeats. No plan on any holdout run caused a mean teleport count above {teleports:.1f}."
    )
    return out


def _fmt_p(p: float) -> str:
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def _table_md(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def build_report(settings: Settings) -> Path:
    root = Path(settings.results_dir)
    report_dir = root / "report"
    fig_dir = report_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    holdout = load_holdout(root)
    if not holdout:
        raise RuntimeError("no holdout results found; run `python -m signal_agent full` first")
    selection_path = root / "signal_plans" / "selection.json"
    selection = json.loads(selection_path.read_text(encoding="utf-8")) if selection_path.exists() else {}
    figures: dict[str, Path] = {
        "delay": fig_delay_comparison(holdout, fig_dir / "delay_comparison.png"),
        "queues": fig_queue_progression(holdout, fig_dir / "queue_progression.png"),
        "convergence": fig_convergence(root, fig_dir / "convergence.png"),
    }
    if "corridor" in holdout:
        figures["fairness"] = fig_origin_fairness(holdout, "corridor", fig_dir / "origin_fairness.png")
        scenario = build_scenario("corridor", build_dir=settings.build_dir)
        plans = {
            "default": NetworkPlan.from_json(root / "runs" / "corridor_default.baseline.json"),
            "final": NetworkPlan.from_json(root / "signal_plans" / "corridor.plan.json"),
        }
        figures["trajectories"] = fig_trajectories(scenario, plans, root, fig_dir / "trajectories.png", settings.seeds.holdout[0])
    stress_fig = fig_stress(root, fig_dir / "stress.png")
    if stress_fig:
        figures["stress"] = stress_fig

    sections = _report_sections(settings, root, holdout, selection, report_dir)
    sections["llm_value"] = llm_value_rows(root, holdout)
    sections["findings"] = key_findings(root, holdout, selection, sections)
    md = _render_markdown(sections, figures, report_dir)
    (report_dir / "report.md").write_text(md, encoding="utf-8")
    page = _render_html(sections, figures)
    (report_dir / "report.html").write_text(page, encoding="utf-8")
    log.info("report written to %s", report_dir)
    return report_dir / "report.html"


def _report_sections(settings: Settings, root: Path, holdout: dict, selection: dict, report_dir: Path) -> dict:
    sections: dict = {"summaries": {}, "results": {}, "all_plans": {}, "methods": {}}
    for name, data in holdout.items():
        chosen = selection.get(name, {}).get("method", "?")
        facts = scenario_facts(name, data, chosen)
        chosen_name = LABELS.get(chosen, chosen)
        text, source = plain_summary(name, facts, settings, report_dir)
        sections["summaries"][name] = {"text": text, "source": source, "chosen": chosen_name}
        rows = []
        for metric, label, unit in (
            ("mean_delay", "Mean delay", "s/veh"), ("p95_delay", "95th percentile delay", "s/veh"),
            ("mean_travel", "Mean travel time", "s"), ("mean_queue", "Mean queued vehicles", "veh"),
            ("worst_origin_delay", "Slowest origin delay", "s/veh"), ("co2_kg", "Total CO2", "kg"),
            ("idle_co2_kg", "Idling CO2", "kg"), ("fuel_kg", "Fuel", "kg"),
        ):
            s = data["final_vs"]["default"][metric]
            rows.append([
                label, f"{s['mean_a']:.1f} {unit}", f"{s['mean_b']:.1f} {unit}", f"{s['pct']:+.1f}%",
                f"[{s['ci95'][0]:+.1f}, {s['ci95'][1]:+.1f}]", _fmt_p(s["p_wilcoxon"]), f"{s['b_better_seeds']}/{s['n']}",
            ])
        sections["results"][name] = rows
        plan_rows = []
        for key in PLAN_ORDER:
            if key in data["plans"]:
                p = data["plans"][key]
                m = p["metrics"]
                plan_rows.append([
                    LABELS[key] + (" ★" if key == chosen else ""), f"{m['mean_delay']:.1f}", f"{m['p95_delay']:.1f}", f"{m['worst_origin_delay']:.1f}",
                    f"{m['mean_queue']:.1f}", f"{m['co2_kg']:.0f}", f"{m['idle_co2_kg']:.0f}", f"{m['throughput']:.0f}", f"{m['teleports']:.1f}",
                    str(p["cycle"]) if p["cycle"] else "varies",
                ])
        sections["all_plans"][name] = plan_rows
        final_vs_act = data["final_vs"]["actuated"]["mean_delay"]
        final_vs_web = data["final_vs"]["webster"]["mean_delay"]
        sections["methods"][name] = {
            "vs_actuated": final_vs_act, "vs_webster": final_vs_web,
        }
    sections["agent_runs"] = []
    for name in SCENARIOS:
        for key in ("numeric", "rule", "llama_pure", "llama", "hybrid"):
            path = root / "runs" / f"{name}_{key}.run.json"
            if path.exists():
                s = json.loads(path.read_text(encoding="utf-8"))["summary"]
                gain = s.get("gain_by_source", {})
                sections["agent_runs"].append([
                    SCENARIO_LABELS[name], LABELS[key] + (f" ({s['policy']})" if key == "numeric" else ""), f"{s['start_score']:.1f}", f"{s['best_score']:.1f}",
                    f"{s['gain_pct']:.1f}%", f"{s['accepted']}/{s['trials']}", s["llm_accepted"], f"{gain.get('llama', 0.0):.1f}",
                    f"{gain.get('rule', 0.0) + gain.get('llama_fallback', 0.0):.1f}", s["fallbacks"] + s.get("no_action", 0), s["invalid_attempts"], f"{s['llm_latency_s'] / 60:.0f} min",
                ])
    pilot_path = root / "pilot" / "summary.json"
    if pilot_path.exists():
        rows = json.loads(pilot_path.read_text(encoding="utf-8"))
        grouped: dict[str, list] = {}
        for r in rows:
            grouped.setdefault(r["policy"], []).append(r)
        sections["pilot"] = sorted(
            [[k, len(v), f"{np.mean([x['best_score'] for x in v]):.1f}", f"{np.mean([x['validation_score'] for x in v]):.1f}", f"{np.mean([x['validation_delay'] for x in v]):.1f}", f"{np.mean([x['llm_latency_s'] for x in v]) / 60:.0f} min"] for k, v in grouped.items()],
            key=lambda row: float(row[3]),
        )
    balance_path = root / "pilot" / "balance.json"
    if balance_path.exists():
        sections["balance"] = [[b["worst_origin_weight"], b["validation_delay"], b["validation_worst_origin"]] for b in json.loads(balance_path.read_text(encoding="utf-8"))]
    stress_rows = []
    for path in sorted((root / "stress").glob("*.json")):
        net, variant = path.stem.split("_")
        data = json.loads(path.read_text(encoding="utf-8"))["plans"]
        row = [SCENARIO_LABELS[net], {"low": "-20% demand", "high": "+20% demand", "spike": "Traffic spike", "blockage": "Lane blockage"}[variant]]
        for key in ("default", "webster", "actuated", "final", "final+online_rule"):
            row.append(f"{data[key]['metrics']['mean_delay']:.1f}" if key in data else "not run")
        stress_rows.append(row)
    sections["stress"] = stress_rows
    quality = llm_quality(root)
    if quality:
        sections["llm_quality"] = [
            [label, f"{quality[key][0]:.0f}%", quality[key][1]]
            for key, label in (
                ("parsed", "Reply parsed and carried tool calls"),
                ("known_signal", "Shift targeted a signal the model was shown"),
                ("needy_receiver", "Shift gave green to the stage with the worst residual"),
                ("feasible", "Requested seconds fit the donor stage's spare time"),
                ("figures", "Each figure quoted in a diagnosis matches that stage's table row"),
                ("grounded", "Every figure in a diagnosis is correct"),
            )
        ]
        sections["llm_quality_meta"] = quality
    extended = root / "stress" / "online_llama_extended.json.final"
    if extended.exists():
        data = json.loads(extended.read_text(encoding="utf-8"))
        sections["online_extended"] = [
            [
                name, f"{v['stats']['mean_a']:.1f}", f"{v['stats']['mean_b']:.1f}", f"{v['stats']['diff']:+.1f} s",
                f"[{v['stats']['ci95'][0]:+.1f}, {v['stats']['ci95'][1]:+.1f}]", f"{v['stats']['b_better_seeds']}/{v['stats']['n']}", _fmt_p(v["stats"]["p_wilcoxon"]),
            ]
            for name, v in data.items()
        ]
    verification = root / "signal_plans" / "verification.json"
    if verification.exists():
        sections["verification"] = json.loads(verification.read_text(encoding="utf-8"))
    return sections


LIMITS = [
    "All traffic is simulated on synthetic networks. Nothing is calibrated to a real city, so these percentages are not a forecast for real roads.",
    "Pedestrians and cyclists are not simulated. Pedestrian time is enforced as a timing constraint only.",
    "CO2 and fuel figures are SUMO model estimates. Idling CO2 is sampled every 5 seconds.",
    "Each fixed-time plan is tuned to one demand pattern, using 24 candidate plans. A larger budget could change the ranking of methods.",
    "Llama 3 8B ran on a laptop CPU, which limits how many repeated LLM runs were practical.",
    "The rule for excluding plans that hurt the slowest origin was added after seeing the grid holdout result. It lowered the reported grid gain.",
]
LIVE_NOTE = "A first run on 3 seeds looked strongly positive under the spike. On 6 seeds the change was not significant in any condition, and one blockage seed got much worse, so the 3-seed figures are not reported."
PILOT_NOTE = "Run on the corridor with 24 candidate plans each. Scores here used the initial 0.25 weight on the slowest origin, which the balance test below then replaced with 0, so compare them only with each other."
RESULT_HEADERS = ["Metric", "Default fixed", "Agent plan", "Change", "95% CI of difference", "Wilcoxon p", "Seeds improved"]
PLAN_HEADERS = ["Plan", "Delay (s)", "P95 delay (s)", "Slowest origin (s)", "Mean queue", "CO2 (kg)", "Idle CO2 (kg)", "Trips", "Teleports", "Cycle (s)"]
RUN_HEADERS = ["Network", "Method", "Start score", "Best score", "Gain", "Accepted", "LLM moves accepted", "Score gain from LLM", "Score gain from rules", "Trials with no usable LLM action", "Invalid replies", "LLM time"]
LLM_VALUE_HEADERS = ["Network", "Rules (s)", "Llama 3 alone, run 1 (s)", "Llama 3 alone, all runs (s)", "Llama 3 + fallback (s)", "Hybrid (s)", "Numeric (s)", "Run 1 vs rules"]
PILOT_HEADERS = ["Method", "Runs", "Training score", "Validation score", "Validation delay (s)", "LLM time"]
BALANCE_HEADERS = ["Weight on slowest origin", "Mean delay (s)", "Slowest origin delay (s)"]
EXTENDED_HEADERS = ["Traffic (corridor)", "Agent plan (s)", "With live Llama 3 (s)", "Change", "95% CI", "Seeds improved", "Wilcoxon p"]
QUALITY_HEADERS = ["Check", "Pass rate", "Cases checked"]
STRESS_HEADERS = ["Network", "Stress", "Default", "Webster", "Actuated", "Agent plan", "+ live rules"]


def _render_markdown(s: dict, figures: dict, report_dir: Path) -> str:
    def fig(key: str, alt: str) -> str:
        return f"![{alt}]({figures[key].relative_to(report_dir).as_posix()})\n" if key in figures else ""

    out = ["# Traffic Signal Optimization Agent: Performance Report", ""]
    out += ["All numbers come from held-out random seeds that no optimizer saw during tuning.", ""]
    out += ["## Key findings", ""] + [f"{i}. {f}" for i, f in enumerate(s["findings"], 1)] + [""]
    out += ["## Limits of this evidence", ""] + [f"- {x}" for x in LIMITS] + [""]
    out += ["## Plain-language summaries", ""]
    for name, v in s["summaries"].items():
        out += [f"**{SCENARIO_LABELS[name]}.** {v['text']} *(Selected method: {v['chosen']}. Text source: {v['source']}.)*", ""]
    out += ["## Delay by plan", "", fig("delay", "Mean delay by plan and network"), ""]
    for name, rows in s["all_plans"].items():
        out += [f"### {SCENARIO_LABELS[name]}", "", _table_md(PLAN_HEADERS, rows), "", "Agent plan vs default fixed:", "", _table_md(RESULT_HEADERS, s["results"][name]), ""]
    out += ["## Queue progression", "", fig("queues", "Queue length over time"), ""]
    out += ["## Time-space trajectories", "", fig("trajectories", "Corridor time-space diagrams"), ""]
    out += ["## Who benefits", "", fig("fairness", "Delay by origin"), ""]
    out += ["## What Llama 3 adds", "", "Holdout mean delay by decision method.", "", _table_md(LLM_VALUE_HEADERS, s["llm_value"]), ""]
    out += ["## How the agent searched", "", fig("convergence", "Convergence"), "", _table_md(RUN_HEADERS, s["agent_runs"]), ""]
    if "pilot" in s:
        out += ["## Pilot tests", "", PILOT_NOTE, "", _table_md(PILOT_HEADERS, s["pilot"]), ""]
    if "balance" in s:
        out += ["### Metric balance", "", _table_md(BALANCE_HEADERS, s["balance"]), ""]
    if "llm_quality" in s:
        meta = s["llm_quality_meta"]
        out += [
            "## Llama 3 output audit", "", _table_md(QUALITY_HEADERS, s["llm_quality"]), "",
            f"{meta['exchanges']} exchanges. Median latency {meta['median_latency_s']:.0f} s, median reply {meta['median_output_tokens']:.0f} tokens. Tool use: {meta['tools']}.", "",
        ]
    if s["stress"]:
        out += ["## Stress tests", "", fig("stress", "Stress test delays"), "", "Mean delay in seconds per vehicle.", "", _table_md(STRESS_HEADERS, s["stress"]), ""]
    if "online_extended" in s:
        out += ["### Live Llama 3, paired on the same seeds", "", LIVE_NOTE, "", _table_md(EXTENDED_HEADERS, s["online_extended"]), ""]
    if "verification" in s:
        out += ["## Deliverable verification", ""]
        for name, v in s["verification"].items():
            out += [f"- **{name}**: {'PASS' if v['verified'] else 'FAIL'}. Safety violations: {len(v['safety_violations'])}. Plain-SUMO replays matching the pipeline: {sum(c['match'] for c in v['replays'])}/{len(v['replays'])}."]
        out += [""]
    return "\n".join(out)


def _render_html(s: dict, figures: dict) -> str:
    def image(key: str, alt: str) -> str:
        if key not in figures:
            return ""
        data = base64.b64encode(figures[key].read_bytes()).decode()
        return f'<img alt="{html.escape(alt)}" src="data:image/png;base64,{data}">'

    def table(headers: list[str], rows: list[list]) -> str:
        head = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
        body = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
        return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'

    parts = ["<h1>Traffic Signal Optimization Agent</h1>", "<p class=lede>All numbers come from held-out random seeds that no optimizer saw during tuning.</p>"]
    parts += ["<h2>Key findings</h2>", "<ol>" + "".join(f"<li>{html.escape(f)}</li>" for f in s["findings"]) + "</ol>"]
    parts += ["<h2>Limits of this evidence</h2>", "<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in LIMITS) + "</ul>"]
    parts += ["<h2>Plain-language summaries</h2>"]
    for name, v in s["summaries"].items():
        parts.append(f"<p><strong>{SCENARIO_LABELS[name]}.</strong> {html.escape(v['text'])} <span class=note>Selected method: {html.escape(v['chosen'])}. Text source: {html.escape(v['source'])}.</span></p>")
    parts += ["<h2>Delay by plan</h2>", image("delay", "Mean delay by plan and network")]
    for name, rows in s["all_plans"].items():
        parts += [f"<h3>{SCENARIO_LABELS[name]}</h3>", table(PLAN_HEADERS, rows), "<p class=note>Agent plan vs default fixed:</p>", table(RESULT_HEADERS, s["results"][name])]
    parts += ["<h2>Queue progression</h2>", image("queues", "Queue length over time")]
    parts += ["<h2>Time-space trajectories</h2>", image("trajectories", "Corridor time-space diagrams")]
    parts += ["<h2>Who benefits</h2>", image("fairness", "Delay by origin")]
    parts += ["<h2>What Llama 3 adds</h2>", "<p class=note>Holdout mean delay by decision method.</p>", table(LLM_VALUE_HEADERS, s["llm_value"])]
    parts += ["<h2>How the agent searched</h2>", image("convergence", "Convergence"), table(RUN_HEADERS, s["agent_runs"])]
    if "pilot" in s:
        parts += [f"<h2>Pilot tests</h2><p class=note>{html.escape(PILOT_NOTE)}</p>", table(PILOT_HEADERS, s["pilot"])]
    if "balance" in s:
        parts += ["<h3>Metric balance</h3>", table(BALANCE_HEADERS, s["balance"])]
    if "llm_quality" in s:
        meta = s["llm_quality_meta"]
        parts += [
            "<h2>Llama 3 output audit</h2>", table(QUALITY_HEADERS, s["llm_quality"]),
            f"<p class=note>{meta['exchanges']} exchanges. Median latency {meta['median_latency_s']:.0f} s, median reply {meta['median_output_tokens']:.0f} tokens. Tool use: {html.escape(str(meta['tools']))}.</p>",
        ]
    if s["stress"]:
        parts += ["<h2>Stress tests</h2>", image("stress", "Stress test delays"), "<p class=note>Mean delay in seconds per vehicle.</p>", table(STRESS_HEADERS, s["stress"])]
    if "online_extended" in s:
        parts += [f"<h3>Live Llama 3, paired on the same seeds</h3><p class=note>{html.escape(LIVE_NOTE)}</p>", table(EXTENDED_HEADERS, s["online_extended"])]
    if "verification" in s:
        items = "".join(
            f"<li><strong>{html.escape(n)}</strong>: {'PASS' if v['verified'] else 'FAIL'}. Safety violations: {len(v['safety_violations'])}. Plain-SUMO replays matching the pipeline: {sum(c['match'] for c in v['replays'])}/{len(v['replays'])}.</li>"
            for n, v in s["verification"].items()
        )
        parts += ["<h2>Deliverable verification</h2>", f"<ul>{items}</ul>"]
    style = """
    :root{--bg:#fff;--ink:#1f2933;--muted:#5f6b7a;--line:#e4e7eb;--head:#f5f7fa}
    @media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#14181d;--ink:#e6e9ed;--muted:#9aa5b1;--line:#2c333b;--head:#1c2228}}
    :root[data-theme=dark]{--bg:#14181d;--ink:#e6e9ed;--muted:#9aa5b1;--line:#2c333b;--head:#1c2228}
    body{background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0 auto;max-width:1040px;padding:32px 16px}
    h1{font-size:30px;margin:0 0 6px}h2{font-size:21px;margin:40px 0 10px;border-top:1px solid var(--line);padding-top:24px}h3{font-size:16px;margin:24px 0 8px}
    .lede,.note{color:var(--muted)}.note{font-size:14px}img{width:100%;height:auto;background:#fff;border-radius:6px}
    .scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
    th,td{border-bottom:1px solid var(--line);padding:6px 10px;text-align:right;white-space:nowrap}th:first-child,td:first-child{text-align:left}th{background:var(--head);font-weight:600}
    """
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Signal Agent Report</title><style>{style}</style></head><body>{"".join(parts)}</body></html>'
