"""Animations for the final presentation. Every number and position comes from saved results.

Run from the presentation folder (1080p, 30 fps):
    manim -qh --fps 30 anims.py IntersectionReplay AgentLoop SafetyLayers SeedSplit PlanMorph GreenWaveReplay
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
from manim import *

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "results"
DATA = HERE / "data"

BG = "#12161C"
PANEL = "#1C232C"
ROAD = "#2B333D"
LINE = "#3A4552"
INK = "#F2F5F8"
MUTED = "#9AA7B4"
GREEN_S = "#2FD27F"
AMBER = "#FFB020"
RED_S = "#FF5A5F"
LLAMA = "#B79CFF"
BLUE_S = "#5CB8FF"
FONT = "Calibri"

config.background_color = BG


def label(text, size=24, color=INK, weight=NORMAL, slant=NORMAL):
    return Text(text, font=FONT, font_size=size, color=color, weight=weight, slant=slant)


def card(width, height, fill=PANEL, stroke=LINE, stroke_width=1.5, radius=0.14):
    return RoundedRectangle(width=width, height=height, corner_radius=radius, fill_color=fill, fill_opacity=1,
                            stroke_color=stroke, stroke_width=stroke_width)


def box(text, width, height, stroke=LINE, fill=PANEL, size=24, color=INK, weight=NORMAL):
    rect = card(width, height, fill=fill, stroke=stroke, stroke_width=2.5)
    t = label(text, size=size, color=color, weight=weight)
    if t.width > width - 0.25:
        t.scale_to_fit_width(width - 0.25)
    return VGroup(rect, t.move_to(rect))


def trimmed_arrow(a, b, color=MUTED, gap=0.07, width=3):
    pa, pb = a.get_center(), b.get_center()
    d = pb - pa
    unit = d / np.linalg.norm(d)

    def reach(m):
        hw, hh = m.width / 2, m.height / 2
        return min(hw / abs(unit[0]) if abs(unit[0]) > 1e-6 else np.inf, hh / abs(unit[1]) if abs(unit[1]) > 1e-6 else np.inf) + gap

    return Arrow(pa + unit * reach(a), pb - unit * reach(b), buff=0, color=color, stroke_width=width, tip_length=0.17,
                 max_tip_length_to_length_ratio=1, max_stroke_width_to_length_ratio=100)


def state_color(c):
    return {"G": GREEN_S, "g": GREEN_S, "y": AMBER, "Y": AMBER}.get(c, RED_S)


def speed_color(speed):
    if speed < 0.5:
        return RED_S
    if speed < 7.0:
        return AMBER
    return GREEN_S


def plain_action(action):
    """Turn a logged tool call into words an audience can read at a glance."""
    first = action.split(" + ")[0]
    more = "  (+1 more)" if " + " in action else ""
    shift = re.match(r"shift_green\(\w+,give_to=(\d+),take_from=(\d+),(\d+)s\)", first)
    if shift:
        gain, lose, seconds = shift.groups()
        return f"Stage {gain} gains {seconds} s from stage {lose}{more}"
    cycle = re.match(r"set_cycle\((\d+)\)", first)
    if cycle:
        return f"Change cycle to {cycle.group(1)} s{more}"
    order = re.match(r"set_phase_order\(\w+,(\[.*\])\)", first)
    if order:
        return f"Reorder stages to {order.group(1)}{more}"
    return "No usable request" if first == "no_action" else first


def holdout(name):
    return json.loads((RESULTS / "holdout" / f"{name}.json").read_text(encoding="utf-8"))


class IntersectionReplay(Scene):
    """The same five minutes of the same traffic, under the default plan and the agent's plan."""

    RANGE = 170.0
    SIZE = 5.25
    SPEEDUP = 10.0

    def construct(self):
        data = json.loads((DATA / "replay_single.json").read_text(encoding="utf-8"))
        result = holdout("single")
        tls = data["tls"]["C"]
        scale = self.SIZE / (2 * self.RANGE)
        begin, end = data["begin"], data["end"]
        tracker = ValueTracker(begin)

        title = label("Same traffic, same five minutes, real SUMO vehicle positions", size=30, weight=BOLD).to_edge(UP, buff=0.3)
        self.add(title)

        panels = []
        for key, cx, name, color in (
            ("default", -3.55, "Default plan", MUTED),
            ("final", 3.55, "Agent plan (Llama 3)", LLAMA),
        ):
            run = data["runs"][key]
            frames = {f["t"]: f for f in run["frames"]}
            positions = {t: {v[0]: v for v in f["v"]} for t, f in frames.items()}
            cy = -0.28
            x0, y0 = tls["position"]

            def to_screen(x, y, cx=cx, cy=cy, x0=x0, y0=y0):
                return np.array([cx + (x - x0) * scale, cy + (y - y0) * scale, 0])

            frame = card(self.SIZE + 0.1, self.SIZE + 0.1, fill="#0D1116", stroke=LINE)
            frame.move_to([cx, cy, 0])
            roads = VGroup()
            r = self.RANGE

            def road(xa, xb, ya, yb):
                a, b = to_screen(xa, ya), to_screen(xb, yb)
                roads.add(Rectangle(width=abs(b[0] - a[0]), height=abs(b[1] - a[1]), fill_color=ROAD, fill_opacity=1,
                                    stroke_width=0).move_to((a + b) / 2))

            # Lane layouts match the network: three approach lanes and two exit lanes on the main street.
            road(x0 - r, x0, y0 - 9.6, y0 + 6.4)
            road(x0, x0 + r, y0 - 6.4, y0 + 9.6)
            road(x0 - 6.4, x0 + 3.2, y0, y0 + r)
            road(x0 - 3.2, x0 + 6.4, y0 - r, y0)
            road(x0 - 14, x0 + 14, y0 - 12, y0 + 12)

            def through_link(side):
                return next(l["index"] for l in tls["links"] if l["approach"] == side and l["direction"] == "s")

            # One signal head per approach, beside its stop line.
            stop = 16.0
            bars = {}
            for side, spot in (
                ("W", (x0 - stop, y0 - 17)),
                ("E", (x0 + stop, y0 + 17)),
                ("N", (x0 - 14, y0 + stop)),
                ("S", (x0 + 14, y0 - stop)),
            ):
                bars[through_link(side)] = Dot(to_screen(*spot), radius=0.1, color=RED_S, stroke_color="#0D1116", stroke_width=2).set_z_index(3)

            pool = VGroup(*[Dot(radius=0.036, color=GREEN_S, fill_opacity=0) for _ in range(150)])
            count_label = label("Stopped now", size=20, color=MUTED)
            # Text, not Integer: Manim's number classes need LaTeX, which this machine does not have.
            count_color = color if key == "final" else INK
            digits = {n: label(str(n), size=54, weight=BOLD, color=count_color) for n in range(0, 151)}
            count = digits[0].copy()
            header = label(name, size=26, weight=BOLD, color=color).next_to(frame, UP, buff=0.1)
            cycle = label(f"{run['cycle']} s cycle", size=18, color=MUTED)
            cycle.move_to(frame.get_corner(UR) + LEFT * 0.62 + DOWN * 0.22)
            count_label.move_to(frame.get_corner(UL) + RIGHT * 0.72 + DOWN * 0.24)
            count.next_to(count_label, DOWN, buff=0.04).align_to(count_label, LEFT)
            anchor = count.get_corner(UL)

            def make_updater(positions=positions, frames=frames, bars=bars, count=count, cx=cx, cy=cy, x0=x0, y0=y0, digits=digits, anchor=anchor):
                def update(group):
                    t = tracker.get_value()
                    a = int(np.floor(t))
                    b = min(a + 1, end)
                    w = t - a
                    pa, pb = positions.get(a, {}), positions.get(b, {})
                    i = 0
                    for vid, va in pa.items():
                        vb = pb.get(vid, va)
                        x, y = va[1] * (1 - w) + vb[1] * w, va[2] * (1 - w) + vb[2] * w
                        if abs(x - x0) > self.RANGE or abs(y - y0) > self.RANGE or i >= len(group):
                            continue
                        dot = group[i]
                        dot.move_to([cx + (x - x0) * scale, cy + (y - y0) * scale, 0])
                        dot.set_fill(speed_color(va[3]), opacity=1)
                        i += 1
                    for dot in group[i:]:
                        dot.set_fill(opacity=0)
                    state = frames.get(a, frames[begin])["s"]["C"]
                    for index, bar in bars.items():
                        bar.set_fill(state_color(state[index]), opacity=1)
                    count.become(digits[frames.get(a, frames[begin])["halted"]])
                    count.move_to(anchor, aligned_edge=UL)

                return update

            pool.add_updater(make_updater())
            self.add(frame, roads, *bars.values(), pool, header, cycle, count_label, count)
            panels.append(pool)

        clock = label("Simulated peak period  ·  10× speed", size=18, color=MUTED).to_edge(DOWN, buff=0.1).shift(LEFT * 3.2)
        legend = VGroup(*[
            VGroup(Dot(radius=0.06, color=c), label(t, size=18, color=MUTED)).arrange(RIGHT, buff=0.08)
            for c, t in ((GREEN_S, "moving"), (AMBER, "slow"), (RED_S, "stopped"))
        ]).arrange(RIGHT, buff=0.3).to_edge(DOWN, buff=0.1).shift(RIGHT * 3.4)
        self.add(clock, legend)

        self.wait(0.6)
        self.play(tracker.animate.set_value(end), run_time=(end - begin) / self.SPEEDUP, rate_func=linear)
        for p in panels:
            p.clear_updaters()

        before = result["plans"]["default"]["metrics"]["mean_delay"]
        after = result["plans"]["final"]["metrics"]["mean_delay"]
        n = len(result["seeds"])
        banner = card(9.6, 1.25, fill=BG, stroke=LLAMA, stroke_width=3)
        words = VGroup(
            label(f"{before:.1f} s  →  {after:.1f} s of delay per vehicle", size=38, weight=BOLD),
            label(f"Mean of {n} held-out seeds, not just the one shown", size=22, color=MUTED),
        ).arrange(DOWN, buff=0.1)
        group = VGroup(banner, words.move_to(banner)).move_to([0, -0.2, 0]).set_z_index(10)
        self.play(FadeIn(group, scale=0.92), run_time=0.7)
        self.wait(3.0)


class AgentLoop(Scene):
    """The closed loop, then the 24 real trials Llama 3 ran on the single intersection."""

    def construct(self):
        run = json.loads((RESULTS / "runs" / "single_llama_pure.run.json").read_text(encoding="utf-8"))
        history = run["history"]
        start = run["summary"]["start_score"]

        title = label("The closed loop: nothing is kept until the simulator agrees", size=30, weight=BOLD).to_edge(UP, buff=0.3)
        inputs = box("Road network\ndemand, user rules", 2.55, 0.92, size=21).move_to([-5.4, 2.05, 0])
        sim = box("SUMO\nsimulation", 2.15, 0.92, stroke=BLUE_S, size=23).move_to([-2.1, 2.05, 0])
        tele = box("Telemetry\nengine", 2.15, 0.92, stroke=BLUE_S, size=23).move_to([-2.1, 0.45, 0])
        llm = box("Llama 3\ndiagnose + tool call", 2.55, 0.92, stroke=LLAMA, size=21, weight=BOLD).move_to([-2.1, -1.15, 0])
        safe = box("Safety\nvalidator", 2.15, 0.92, stroke=AMBER, size=23).move_to([-5.4, -1.15, 0])
        drive = box("Signal\ndriver", 2.15, 0.92, stroke=GREEN_S, size=23).move_to([-5.4, 0.45, 0])
        out = box("Signal files + report", 3.0, 0.62, stroke=GREEN_S, size=21).move_to([-3.75, -2.75, 0])
        nodes = [inputs, sim, tele, llm, safe, drive]
        arrows = VGroup(
            trimmed_arrow(inputs, sim), trimmed_arrow(sim, tele), trimmed_arrow(tele, llm),
            trimmed_arrow(llm, safe), trimmed_arrow(safe, drive), trimmed_arrow(drive, sim),
        )
        final_arrow = DashedLine(safe.get_bottom() + DOWN * 0.04, out.get_top() + UP * 0.05 + LEFT * 0.6, color=GREEN_S, stroke_width=2.5).add_tip(tip_length=0.15)

        self.play(FadeIn(title), run_time=0.5)
        for node, arrow in zip(nodes, arrows):
            self.play(FadeIn(node, scale=0.9), GrowArrow(arrow), run_time=0.32)
        self.play(FadeIn(out, shift=UP * 0.1), Create(final_arrow), run_time=0.4)

        # Score panel: the real search, trial by trial.
        ox, oy, w, h = 0.9, -2.6, 5.5, 3.2
        lo, hi = 30.0, 95.0

        def to_plot(i, score):
            return np.array([ox + w * i / 24, oy + h * (score - lo) / (hi - lo), 0])

        axis_x = Line([ox, oy, 0], [ox + w, oy, 0], color=LINE, stroke_width=2)
        axis_y = Line([ox, oy, 0], [ox, oy + h, 0], color=LINE, stroke_width=2)
        ticks = VGroup()
        for score in (40, 60, 80):
            ticks.add(label(str(score), size=17, color=MUTED).next_to(to_plot(0, score), LEFT, buff=0.08))
            ticks.add(Line(to_plot(0, score), to_plot(24, score), color=LINE, stroke_width=0.8, stroke_opacity=0.6))
        y_name = label("Delay score (lower is better)", size=18, color=MUTED).next_to(axis_y, UP, buff=0.12).align_to(axis_y, LEFT)
        x_name = label("Trial", size=18, color=MUTED).next_to(axis_x, DOWN, buff=0.1)
        self.play(FadeIn(VGroup(axis_x, axis_y, ticks, y_name, x_name)), run_time=0.4)

        trial_box = card(5.75, 1.55).move_to([3.65, 2.1, 0])
        self.add(trial_box)
        best = start
        best_line = VMobject(stroke_color=GREEN_S, stroke_width=4).set_points_as_corners([to_plot(0, best), to_plot(0, best)])
        self.add(best_line)
        current = VGroup()
        pulse = Dot(radius=0.09, color=AMBER)
        loop_path = [llm, safe, drive, sim, tele, llm]

        for k, h_rec in enumerate(history):
            i = k + 1
            first = k < 3
            highlight = "set_phase_order" in h_rec["action"] and h_rec["accepted"]
            action = plain_action(h_rec["action"])
            accepted = h_rec["accepted"]
            verdict = "kept" if accepted else ("no valid action" if h_rec["action"] == "no_action" else "rejected")
            verdict_color = GREEN_S if accepted else (AMBER if h_rec["action"] == "no_action" else RED_S)
            new_score = h_rec["score"]
            text = VGroup(
                label(f"Trial {i} of 24", size=19, color=MUTED),
                label(action, size=25, weight=BOLD, color=LLAMA),
                label(f"{h_rec['score_before']:.1f} → {new_score:.1f}   {verdict}", size=24, color=verdict_color),
            ).arrange(DOWN, buff=0.08, aligned_edge=LEFT).move_to(trial_box).align_to(trial_box, LEFT).shift(RIGHT * 0.25)
            marker = Dot(to_plot(i, min(new_score, hi)), radius=0.065, color=verdict_color)
            step = 0.5 if first or highlight else 0.2
            if first:
                pulse.move_to(llm.get_center())
                self.add(pulse)
                for a, b in zip(loop_path, loop_path[1:]):
                    self.play(pulse.animate.move_to(b.get_center()), run_time=0.14, rate_func=linear)
                self.remove(pulse)
            self.remove(current)
            current = text
            self.add(current, marker)
            if accepted:
                old = best
                best = new_score
                segment = VMobject(stroke_color=GREEN_S, stroke_width=4).set_points_as_corners(
                    [to_plot(k, old), to_plot(i, old), to_plot(i, best)])
                self.play(Create(segment), run_time=step)
            else:
                segment = Line(to_plot(k, best), to_plot(i, best), color=GREEN_S, stroke_width=4)
                self.play(Create(segment), run_time=step)
            if highlight:
                note = VGroup(
                    label("Llama 3's own idea: reorder the stages", size=23, weight=BOLD, color=LLAMA),
                    label("The hand-written rules never use this tool", size=20, color=MUTED),
                ).arrange(DOWN, buff=0.05, aligned_edge=LEFT).move_to([4.05, -0.02, 0])
                arrow = Arrow(note.get_bottom() + RIGHT * 1.0, to_plot(i, best) + UP * 0.08, buff=0.06, color=LLAMA, stroke_width=3, tip_length=0.15)
                self.play(FadeIn(note), GrowArrow(arrow), run_time=0.4)
                self.wait(1.9)
                self.play(FadeOut(note), FadeOut(arrow), run_time=0.3)

        self.remove(current)
        final = VGroup(
            label(f"{start:.1f}  →  {best:.1f}", size=44, weight=BOLD, color=GREEN_S),
            label(f"{run['summary']['accepted']} of {len(history)} trials kept (training seeds)", size=24),
        ).arrange(DOWN, buff=0.08).move_to(trial_box)
        self.play(FadeIn(final, scale=0.95), run_time=0.5)
        self.wait(3.0)


class SafetyLayers(Scene):
    """Real Llama 3 requests running into the layers between the model and a signal file."""

    def construct(self):
        title = label("The model can suggest anything. Only safe, proven plans get through.", size=30, weight=BOLD).to_edge(UP, buff=0.3)
        self.play(FadeIn(title), run_time=0.5)

        layers = [
            ("Schema", "real signal IDs,\ntyped fields", AMBER),
            ("Tool check", "feasible for\nthis signal?", AMBER),
            ("Safety validator", "min green, pedestrians,\ncycle, movements", RED_S),
            ("Simulator gate", "better, and no\nnew jam?", BLUE_S),
        ]
        xs = [-2.85, -0.35, 2.3, 4.95]
        gates = VGroup()
        for (name, detail, color), x in zip(layers, xs):
            bar = RoundedRectangle(width=0.16, height=4.15, corner_radius=0.07, fill_color=color, fill_opacity=1, stroke_width=0).move_to([x, -0.55, 0])
            head = label(name, size=22, weight=BOLD, color=color).next_to(bar, UP, buff=0.32)
            sub = label(detail, size=15, color=MUTED).next_to(bar, UP, buff=0.04)
            head.next_to(sub, UP, buff=0.04)
            gates.add(VGroup(bar, head, sub))
        source = box("Llama 3", 1.45, 0.9, stroke=LLAMA, size=24, weight=BOLD).move_to([-5.95, -0.55, 0])
        goal = box("Plan\nkept", 0.95, 0.9, stroke=GREEN_S, size=20, weight=BOLD).move_to([6.35, -0.55, 0])
        self.play(LaggedStart(*[FadeIn(g, shift=DOWN * 0.12) for g in gates], lag_ratio=0.15), FadeIn(source), FadeIn(goal), run_time=0.9)

        cases = [
            ('tls: "https://example.com/..."', 0, "An invented signal is impossible: the output grammar lists only real IDs"),
            ("take 3 s from C stage 1", 1, '"C stage 1 has 5s and a safety minimum of 5s, so at most 0s can move"'),
            ("every approach green", 2, "No tool can ask for this, and a hand-edited file fails the movement check"),
            ("set_cycle(75)", 3, "Safe but worse: the score rose from 57.1 to 70.6, so it was discarded"),
            ("set_phase_order [2,1,0,3]", 4, "Passed every layer: the score fell from 41.6 to 38.0, so it was kept"),
        ]
        ys = [1.1, 0.3, -0.5, -1.3, -2.1]
        for (request, stop_at, why), y in zip(cases, ys):
            chip = card(2.35, 0.46, fill="#2A2340", stroke=LLAMA, stroke_width=1.5, radius=0.1)
            text = label(request, size=17, color=INK)
            if text.width > chip.width - 0.16:
                text.scale_to_fit_width(chip.width - 0.16)
            token = VGroup(chip, text.move_to(chip)).move_to(source.get_center()).set_z_index(3)
            passed = stop_at == 4
            self.play(FadeIn(token, scale=0.7), run_time=0.2)
            if passed:
                self.play(token.animate.move_to([xs[3] - 1.3, y, 0]), run_time=0.7, rate_func=smooth)
                self.play(token.animate.move_to(goal.get_center()).scale(0.3).set_opacity(0), goal[0].animate.set_fill("#123B2A"), run_time=0.55)
                mark = VGroup(
                    Line([-0.14, 0.0, 0], [-0.04, -0.11, 0], color=GREEN_S, stroke_width=6),
                    Line([-0.04, -0.11, 0], [0.16, 0.13, 0], color=GREEN_S, stroke_width=6),
                ).next_to(goal, DOWN, buff=0.1)
            else:
                self.play(token.animate.move_to([xs[stop_at] - token.width / 2 - 0.14, y, 0]), run_time=0.7, rate_func=smooth)
                mark = VGroup(
                    Line([-0.13, -0.13, 0], [0.13, 0.13, 0], color=RED_S, stroke_width=6),
                    Line([-0.13, 0.13, 0], [0.13, -0.13, 0], color=RED_S, stroke_width=6),
                ).move_to([xs[stop_at], y, 0]).set_z_index(5)
                backing = Circle(radius=0.23, fill_color=BG, fill_opacity=1, stroke_color=RED_S, stroke_width=2.5).move_to(mark).set_z_index(4)
                mark = VGroup(backing, mark)
            caption = label(why, size=23, color=GREEN_S if passed else INK).to_edge(DOWN, buff=0.14)
            self.play(FadeIn(mark, scale=1.5), FadeIn(caption), run_time=0.25)
            self.wait(1.9)
            self.play(FadeOut(caption), token.animate.set_opacity(0.45 if not passed else 0), run_time=0.2)

        totals = sum(
            json.loads((RESULTS / "runs" / f"{n}_{k}.run.json").read_text(encoding="utf-8"))["summary"]["invalid_attempts"]
            for n in ("single", "corridor", "grid") for k in ("hybrid", "llama", "llama_pure")
        )
        closing = label(f"{totals} Llama 3 replies were refused before simulation in the final runs.", size=26, weight=BOLD, color=GREEN_S).to_edge(DOWN, buff=0.14)
        self.play(FadeIn(closing, shift=UP * 0.1), run_time=0.5)
        self.wait(3.0)


class SeedSplit(Scene):
    """Why the reported numbers can be trusted: results come from traffic the agent never saw."""

    def construct(self):
        title = label("The agent never sees the traffic it is graded on", size=32, weight=BOLD).to_edge(UP, buff=0.4)
        self.play(FadeIn(title), run_time=0.5)
        groups = [
            ("Training", 5, BLUE_S, "steers the search", "24 candidate plans\nsimulated on each seed"),
            ("Validation", 5, AMBER, "picks the plan", "lowest score, and the slowest\norigin must not get worse"),
            ("Holdout", 20, GREEN_S, "produces every result", "never touched until\nthe plan is frozen"),
        ]
        xs = [-4.5, -0.3, 4.3]
        columns = []
        for (name, n, color, role, detail), x in zip(groups, xs):
            cols = 5
            dots = VGroup(*[Dot(radius=0.14, color=color) for _ in range(n)]).arrange_in_grid(cols=cols, buff=0.16)
            head = label(name, size=30, weight=BOLD, color=color)
            count = label(f"{n} random seeds", size=20, color=MUTED)
            header = VGroup(head, count).arrange(DOWN, buff=0.05)
            role_text = label(role, size=25, weight=BOLD)
            detail_text = label(detail, size=19, color=MUTED)
            column = VGroup(header, dots, role_text, detail_text).arrange(DOWN, buff=0.28).move_to([x, 0.0, 0])
            columns.append((column, dots, color))
        for column, dots, color in columns:
            self.play(FadeIn(column[0]), LaggedStart(*[GrowFromCenter(d) for d in dots], lag_ratio=0.03), run_time=0.8)
            self.play(FadeIn(column[2], shift=UP * 0.1), FadeIn(column[3], shift=UP * 0.1), run_time=0.45)
            self.wait(0.7)
        a = columns[0][0]
        b = columns[1][0]
        c = columns[2][0]
        arrows = VGroup(
            Arrow(a.get_right(), b.get_left(), color=MUTED, buff=0.2, stroke_width=3),
            Arrow(b.get_right(), c.get_left(), color=MUTED, buff=0.2, stroke_width=3),
        )
        self.play(GrowArrow(arrows[0]), GrowArrow(arrows[1]), run_time=0.5)
        note = label("Every plan runs on the same seeds, so each comparison is paired, seed by seed.", size=24, color=INK).to_edge(DOWN, buff=0.45)
        self.play(FadeIn(note, shift=UP * 0.1), run_time=0.5)
        self.wait(3.0)


def stage_color(topo_links, state):
    served = [l for l in topo_links if state[l["index"]] == "G"]
    through = any(l["direction"] == "s" for l in served)
    main = any(l["approach"] in "EW" for l in served)
    if main:
        return GREEN_S if through else "#17A88F"
    return BLUE_S if through else "#7A7FF0"


class PlanMorph(Scene):
    """What actually changed on the corridor: green splits, and offsets that form a wave."""

    def strips(self, plan, tls, y_of, to_x, horizon):
        out = VGroup()
        for tid, y in y_of.items():
            tp = plan["tls"][tid]
            cycle = sum(s["green"] for s in tp["stages"]) + sum(
                (tp["yellow"] + tp["all_red"]) for _ in tp["stages"]
            )
            links = tls[tid]["links"]
            n = len(tp["stages"])
            # Reconstruct transition times the same way the plan model derives them.
            segments = []
            for i, stage in enumerate(tp["stages"]):
                nxt = tp["stages"][(i + 1) % n]["state"]
                ending = any(c in "Gg" and x == "r" for c, x in zip(stage["state"], nxt))
                segments.append((stage["green"], stage_color(links, stage["state"])))
                segments.append((tp["yellow"] + tp["all_red"] if ending else 0, AMBER))
            cycle = sum(d for d, _ in segments)
            t = tp["offset"] - cycle
            while t < horizon:
                for duration, color in segments:
                    if duration == 0:
                        continue
                    a, b = max(t, 0), min(t + duration, horizon)
                    if b > a:
                        out.add(Rectangle(width=to_x(b) - to_x(a), height=0.42, fill_color=color, fill_opacity=1, stroke_width=0).move_to(
                            [(to_x(a) + to_x(b)) / 2, y, 0]))
                    t += duration
        return out

    def construct(self):
        replay = json.loads((DATA / "replay_corridor.json").read_text(encoding="utf-8"))
        tls = replay["tls"]
        default = json.loads((RESULTS / "runs" / "corridor_default.baseline.json").read_text(encoding="utf-8"))
        final = json.loads((RESULTS / "signal_plans" / "corridor.plan.json").read_text(encoding="utf-8"))
        horizon = 180
        x_left, x_right = -4.6, 6.2

        def to_x(t):
            return x_left + (x_right - x_left) * t / horizon

        ys = {"D": 1.75, "C": 0.75, "B": -0.05, "A": -1.25}  # spacing follows the real distances
        title = label("What the agent changed on the corridor", size=32, weight=BOLD).to_edge(UP, buff=0.3)
        names = VGroup(*[label(f"Signal {k}", size=23, weight=BOLD).move_to([-5.65, y, 0]) for k, y in ys.items()])
        axis = NumberLine(x_range=[0, horizon, 30], length=x_right - x_left, color=LINE, include_numbers=False).move_to([(x_left + x_right) / 2, -2.0, 0])
        tick_labels = VGroup(*[label(str(t), size=17, color=MUTED).next_to(axis.n2p(t), DOWN, buff=0.1) for t in range(0, horizon + 1, 30)])
        axis_name = label("Seconds", size=18, color=MUTED).next_to(tick_labels, DOWN, buff=0.03)
        legend = VGroup(*[
            VGroup(Square(side_length=0.2, fill_color=c, fill_opacity=1, stroke_width=0), label(t, size=18, color=MUTED)).arrange(RIGHT, buff=0.08)
            for c, t in ((GREEN_S, "main street through"), ("#17A88F", "main street left"), (BLUE_S, "cross street"), ("#7A7FF0", "cross street left"), (AMBER, "yellow + all-red"))
        ]).arrange(RIGHT, buff=0.32).to_edge(DOWN, buff=0.14)
        self.add(title, names, axis, tick_labels, axis_name, legend)

        before = self.strips(default, tls, ys, to_x, horizon)
        after = self.strips(final, tls, ys, to_x, horizon)
        state = label("Default: every signal starts together, with even greens", size=25, color=MUTED).next_to(title, DOWN, buff=0.14)
        self.play(FadeIn(before), FadeIn(state), run_time=0.8)
        self.wait(2.4)

        state2 = label("Agent: more main-street green, and starts staggered by distance", size=25, color=GREEN_S).next_to(title, DOWN, buff=0.14)
        self.play(FadeOut(before), FadeIn(after), ReplacementTransform(state, state2), run_time=1.3)
        self.wait(1.2)

        offset = {k: final["tls"][k]["offset"] for k in ys}
        wave = VGroup()
        for t0 in (0, 90):
            pts = [np.array([to_x(t0 + offset[k]), ys[k], 0]) for k in ("A", "B", "C", "D")]
            line = VMobject(stroke_color=INK, stroke_width=4).set_points_as_corners(pts)
            wave.add(DashedVMobject(line, num_dashes=18))
        speed = 320 / offset["B"]
        call = label(f"A green wave: eastbound cars at about {speed:.0f} m/s keep meeting green", size=26, weight=BOLD).move_to([0.2, -3.02, 0])
        self.play(*[Create(w) for w in wave], run_time=1.5)
        self.play(FadeIn(call, shift=UP * 0.08), run_time=0.4)
        self.wait(3.5)


class GreenWaveReplay(Scene):
    """Time-space diagrams from real SUMO runs. Each eastbound car draws its own line."""

    W = 5.85
    H = 4.05

    def render_panel(self, frames, tls_info, corridor, x_min, x_max, name):
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        begin = frames[0]["t"]
        ts, xs, speeds = [], [], []
        for f in frames:
            for vid, x, y, speed, angle in f["v"]:
                if 60 < angle < 120 and -14 < y - tls_info[corridor[0]]["position"][1] < 0 and x_min <= x <= x_max:
                    ts.append(f["t"] - begin)
                    xs.append(x)
                    speeds.append(speed)
        fig = plt.figure(figsize=(self.W * 2, self.H * 2), dpi=120)
        ax = fig.add_axes([0, 0, 1, 1])
        fig.patch.set_facecolor("#0D1116")
        ax.set_facecolor("#0D1116")
        from matplotlib.colors import LinearSegmentedColormap

        cmap = LinearSegmentedColormap.from_list("speed", [RED_S, AMBER, GREEN_S])
        ax.scatter(ts, xs, c=speeds, cmap=cmap, vmin=0, vmax=13, s=7, linewidths=0, rasterized=True)
        ax.set_xlim(0, frames[-1]["t"] - begin)
        ax.set_ylim(x_min, x_max)
        ax.axis("off")
        path = DATA / f"timespace_{name}.png"
        fig.savefig(path)
        plt.close(fig)
        return path

    def construct(self):
        data = json.loads((DATA / "replay_corridor.json").read_text(encoding="utf-8"))
        result = holdout("corridor")
        tls = data["tls"]
        corridor = data["corridor"]
        origin = tls[corridor[0]]["position"]
        x_min, x_max = origin[0] - 150, tls[corridor[-1]]["position"][0] + 120
        title = label("Every line is a real car traveling east along the corridor", size=30, weight=BOLD).to_edge(UP, buff=0.3)
        self.add(title)
        tracker = ValueTracker(0)
        duration = data["end"] - data["begin"]
        panels = []

        for key, cx, name, color in (("default", -3.25, "Default plan", MUTED), ("final", 3.45, "Agent plan", GREEN_S)):
            frames = data["runs"][key]["frames"]
            img_path = self.render_panel(frames, tls, corridor, x_min, x_max, key)
            image = ImageMobject(str(img_path)).set_resampling_algorithm(RESAMPLING_ALGORITHMS["bilinear"])
            image.stretch_to_fit_width(self.W).stretch_to_fit_height(self.H).move_to([cx, -0.2, 0])
            left = cx - self.W / 2
            bottom = -0.2 - self.H / 2

            def to_panel(t, x, left=left, bottom=bottom):
                return np.array([left + self.W * t / duration, bottom + self.H * (x - x_min) / (x_max - x_min), 0])

            header = label(name, size=26, weight=BOLD, color=color).next_to(image, UP, buff=0.12)
            names = VGroup()
            for tid in corridor:
                y = to_panel(0, tls[tid]["position"][0])[1]
                names.add(label(tid, size=18, color=MUTED).move_to([left - 0.17, y, 0]))
                names.add(Line([left, y, 0], [left + self.W, y, 0], stroke_width=0.8, color=LINE, stroke_opacity=0.5))
            x_name = label("5 minutes of peak traffic", size=18, color=MUTED).next_to(image, DOWN, buff=0.08)
            mask = Rectangle(width=self.W + 0.01, height=self.H + 0.01, fill_color="#0D1116", fill_opacity=1, stroke_width=0).move_to(image)

            # Follow one typical car that crosses the whole corridor early in the window.
            journeys: dict[str, list] = {}
            for f in frames:
                for vid, x, y, speed, angle in f["v"]:
                    if 60 < angle < 120 and -14 < y - origin[1] < 0:
                        journeys.setdefault(vid, []).append((f["t"] - frames[0]["t"], x, speed))
            start_x, end_x = tls[corridor[0]]["position"][0] - 60, tls[corridor[-1]]["position"][0] + 40
            full = {
                v: j for v, j in journeys.items()
                if j[0][1] <= start_x and j[-1][1] >= end_x and j[0][0] < duration - 60
            }
            times = {v: next(t for t, x, _ in j if x >= end_x) - next(t for t, x, _ in reversed(j) if x <= start_x) for v, j in full.items()}
            typical = sorted(times, key=times.get)[len(times) // 2]
            path_points = [(t, x, s) for t, x, s in full[typical] if x_min <= x <= end_x]
            stops = 0
            stopped = False
            for _, _, s in path_points:
                if s < 0.5 and not stopped:
                    stops += 1
                stopped = s < 0.5
            travel = times[typical]
            track = VMobject(stroke_color=INK, stroke_width=4.5, fill_opacity=0).set_points_as_corners([to_panel(t, x) for t, x, _ in path_points])

            def mask_updater(m, left=left):
                frac = tracker.get_value() / duration
                width = max(self.W * (1 - frac), 0.001)
                m.stretch_to_fit_width(width)
                m.move_to([left + self.W * frac + width / 2, m.get_center()[1], 0])

            mask.add_updater(mask_updater)
            first_t, last_t = path_points[0][0], path_points[-1][0]

            def track_updater(m, full_track=track.copy(), first_t=first_t, last_t=last_t):
                t = tracker.get_value()
                frac = np.clip((t - first_t) / max(last_t - first_t, 1), 0, 1)
                m.become(full_track.copy().pointwise_become_partial(full_track, 0, max(frac, 0.001)))
                m.set_fill(opacity=0)
                m.set_stroke(INK, width=4.5, opacity=0 if t < first_t else 1)

            shown = track.copy()
            shown.add_updater(track_updater)
            self.add(image, names, mask, header, x_name, shown)
            panels.append((mask, shown, travel, stops, cx, x_name))

        self.wait(0.4)
        self.play(tracker.animate.set_value(duration), run_time=16, rate_func=linear)
        for mask, shown, *_ in panels:
            mask.clear_updaters()
            shown.clear_updaters()

        calls = []
        for mask, shown, travel, stops, cx, x_name in panels:
            word = "stop" if stops == 1 else "stops"
            calls.append(label(f"White car: {travel:.0f} s, {stops} {word}", size=26, weight=BOLD).move_to(x_name))
        self.play(*[FadeOut(p[5]) for p in panels], *[FadeIn(c) for c in calls], run_time=0.5)
        self.wait(1.2)
        before = result["plans"]["default"]["metrics"]["mean_delay"]
        after = result["plans"]["final"]["metrics"]["mean_delay"]
        summary = label(f"Over {len(result['seeds'])} held-out seeds: {before:.1f} s → {after:.1f} s of delay per vehicle", size=27, weight=BOLD, color=GREEN_S).to_edge(DOWN, buff=0.14)
        self.play(FadeIn(summary, shift=UP * 0.1), run_time=0.5)
        self.wait(3.0)
