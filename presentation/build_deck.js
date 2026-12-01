// Builds the final presentation. Every number comes from data/deck_data.json (see gather_data.py).
// Videos go in as posters named VIDEO_<scene>; embed_videos.ps1 swaps them for the MP4s using PowerPoint.
const fs = require("fs");
const path = require("path");
const pptxgen = require("pptxgenjs");
const React = require("react");
const ReactDOMServer = require("react-dom/server");
const sharp = require("sharp");
const fa = require("react-icons/fa");
const { applyTheme } = require(process.env.PPTX_SKILL + "/scripts/apply_theme.js");

const D = JSON.parse(fs.readFileSync(path.join(__dirname, "data", "deck_data.json"), "utf8"));
const NAMES = ["single", "corridor", "grid"];
const LABEL = { single: "Single intersection", corridor: "4-signal corridor", grid: "3×3 grid" };

const THEME = {
  name: "Night Signal",
  headFontFace: "Calibri",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "F2F5F8", lt1: "12161C", dk2: "9AA7B4", lt2: "1C232C",
    accent1: "2FD27F", accent2: "FFB020", accent3: "FF5A5F",
    accent4: "B79CFF", accent5: "5CB8FF", accent6: "17A88F",
    hlink: "5CB8FF", folHlink: "B79CFF",
  },
};
const HEX = { ink: "F2F5F8", muted: "9AA7B4", bg: "12161C", panel: "1C232C", line: "3A4552", green: "2FD27F", amber: "FFB020",
  red: "FF5A5F", llama: "B79CFF", blue: "5CB8FF", teal: "17A88F", code: "0D1116", grey: "6B7785" };

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "Traffic Signal Optimization Agent";
pres.author = "Team Young-hees";
pres.company = "AI Agents for Engineers, Fall 2026";
const C = pres.SchemeColor;

const signalDots = [0, 1, 2].map((i) => ({
  ellipse: { x: 12.17 + i * 0.2, y: 0.36, w: 0.13, h: 0.13, fill: { color: [HEX.red, HEX.amber, HEX.green][i] }, line: { type: "none" } },
}));
pres.defineSlideMaster({
  title: "TITLE",
  background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.7, y: 1.75, w: 6.1, h: 2.1, fontSize: 46, bold: true, color: C.text1, valign: "top", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.7, y: 3.95, w: 6.0, h: 0.85, fontSize: 21, color: C.accent1, valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background1 },
  margin: [0.5, 0.55, 0.5, 0.55],
  objects: [
    ...signalDots,
    { placeholder: { options: { name: "eyebrow", type: "body", x: 0.6, y: 0.3, w: 8, h: 0.28, fontSize: 12, bold: true, color: C.accent1, charSpacing: 1.5, margin: 0 }, text: "" } },
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.58, w: 12.15, h: 0.72, fontSize: 30, bold: true, color: C.text1, valign: "top", align: "left", margin: 0 }, text: "" } },
  ],
  slideNumber: { x: 12.25, y: 7.05, w: 0.5, h: 0.28, fontSize: 10, color: C.text2, align: "right" },
});
pres.defineSlideMaster({
  title: "CLOSING",
  background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.9, y: 1.55, w: 11.5, h: 2.2, fontSize: 40, bold: true, color: C.text1, valign: "middle", align: "left", margin: 0 }, text: "" } },
  ],
});

// ---------- helpers ----------
let section = null;
function startSection(title) { pres.addSection({ title }); section = title; }
function content(eyebrow, title, notes) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(eyebrow.toUpperCase(), { placeholder: "eyebrow" });
  s.addText(title, { placeholder: "title" });
  if (notes) s.addNotes(notes);
  return s;
}
function text(s, runs, o) {
  s.addText(runs, Object.assign({ isTextBox: true, fontSize: 15, color: C.text1, valign: "top", margin: 0 }, o));
}
function card(s, x, y, w, h, color, name) {
  s.addShape(pres.ShapeType.roundRect, { x, y, w, h, rectRadius: 0.09, fill: { color: color || C.background2 }, line: { type: "none" }, objectName: name || "Card" });
}
function video(s, scene, x, y, w, alt) {
  s.addImage({ path: path.join(__dirname, "assets", `poster_${scene}.png`), x, y, w, h: (w * 9) / 16, objectName: `VIDEO_${scene}`, altText: alt });
}
const iconCache = {};
async function icon(name, color) {
  const key = name + color;
  if (!iconCache[key]) {
    const svg = ReactDOMServer.renderToStaticMarkup(React.createElement(fa[name], { color: "#" + color, size: 256 }));
    const png = await sharp(Buffer.from(svg)).resize(256, 256).png().toBuffer();
    iconCache[key] = "image/png;base64," + png.toString("base64");
  }
  return iconCache[key];
}
async function iconBadge(s, name, x, y, d, color) {
  s.addShape(pres.ShapeType.ellipse, { x, y, w: d, h: d, fill: { color, transparency: 82 }, line: { type: "none" }, objectName: "Icon background" });
  const pad = d * 0.26;
  s.addImage({ data: await icon(name, color), x: x + pad, y: y + pad, w: d - 2 * pad, h: d - 2 * pad, altText: `${name} icon`, objectName: "Icon" });
}
const chartBase = () => ({
  catAxisLabelFontFace: "+mn-lt", valAxisLabelFontFace: "+mn-lt", dataLabelFontFace: "+mn-lt", titleFontFace: "+mn-lt", legendFontFace: "+mn-lt",
  catAxisLabelColor: HEX.muted, valAxisLabelColor: HEX.muted, dataLabelColor: HEX.ink, legendColor: HEX.ink, titleColor: HEX.ink,
  catAxisLabelFontSize: 13, valAxisLabelFontSize: 12, dataLabelFontSize: 12, legendFontSize: 13, titleFontSize: 15,
  valGridLine: { color: HEX.line, size: 0.75 }, catGridLine: { style: "none" }, catAxisLineShow: true, valAxisLineShow: false,
});
const th = (t, o) => ({ text: t, options: Object.assign({ bold: true, color: HEX.ink, fill: { color: "2B333D" } }, o) });
const tableOpts = (o) => Object.assign({ fontFace: "Calibri", fontSize: 14, color: HEX.ink, border: { type: "solid", pt: 0.5, color: HEX.line }, valign: "middle", margin: [3, 7, 3, 7] }, o);
const m = (name, plan) => D.scenarios[name].plans[plan].metrics;
const f1 = (v) => Number(v).toFixed(1);
const f0 = (v) => Number(v).toFixed(0);
const pct = (v) => `${v > 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}%`;
const fv = (name, ref, metric) => D.scenarios[name].final_vs[ref][metric];
const methodWord = { rule: "rule heuristics", llama_pure: "Llama 3 alone", llama: "Llama 3 with fallback", hybrid: "hybrid", numeric: "random search" };

async function build() {
  // ===== 1. Title =====
  startSection("Overview");
  {
    const s = pres.addSlide({ masterName: "TITLE", sectionTitle: section });
    s.addImage({ path: path.join(__dirname, "data", "timespace_final.png"), x: 7.2, y: 0, w: 6.133, h: 7.5, sizing: { type: "cover", w: 6.133, h: 7.5 }, altText: "Time-space diagram of real simulated vehicles traveling along the corridor under the agent's plan", objectName: "Time-space image" });
    [0, 1, 2].forEach((i) => s.addShape(pres.ShapeType.ellipse, { x: 0.7 + i * 0.42, y: 1.05, w: 0.3, h: 0.3, fill: { color: [HEX.red, HEX.amber, HEX.green][i] }, line: { type: "none" }, objectName: "Signal light" }));
    s.addText("Traffic Signal Optimization Agent", { placeholder: "title" });
    s.addText("Llama 3 and SUMO, in a closed loop", { placeholder: "body" });
    text(s, [{ text: "Team Young-hees", options: { bold: true, breakLine: true } }, { text: "Olek, Mohammed, Shravan, Audrey, Alejandro", options: { color: C.text2, breakLine: true } }, { text: "AI Agents for Engineers, Fall 2026", options: { color: C.text2 } }], { x: 0.7, y: 5.05, w: 6.1, h: 1.1, fontSize: 17 });
    s.addNotes("We built an agent that tunes traffic signals by pairing a local language model with a traffic simulator. The image is real: each dot is a simulated car traveling along our corridor under the plan the agent produced.");
  }

  // ===== 2. Answer up front =====
  {
    const s = content("The short version", "Delay fell on every network, and the simulator is why it can be trusted",
      "Headline first. On traffic the agent never saw, delay fell by these amounts compared with the default fixed plan. Sensor-based actuated control is still the benchmark: it matches or beats us on two networks. Our plans need no detectors. The deeper finding is that the closed loop, not the model's reasoning, is what makes this work.");
    NAMES.forEach((n, i) => {
      const x = 0.6 + i * 4.13, st = fv(n, "default", "mean_delay"), act = fv(n, "actuated", "mean_delay");
      card(s, x, 1.5, 3.9, 3.0);
      text(s, LABEL[n], { x: x + 0.28, y: 1.68, w: 3.4, h: 0.32, fontSize: 16, bold: true, color: C.text2 });
      text(s, pct(st.pct), { x: x + 0.28, y: 2.0, w: 3.4, h: 1.05, fontSize: 60, bold: true, color: C.accent1 });
      text(s, `${f1(st.mean_a)} s → ${f1(st.mean_b)} s of delay per vehicle`, { x: x + 0.28, y: 3.12, w: 3.4, h: 0.32, fontSize: 15 });
      text(s, `Better on ${st.b_better_seeds} of ${st.n} held-out seeds`, { x: x + 0.28, y: 3.46, w: 3.4, h: 0.3, fontSize: 14, color: C.text2 });
      text(s, `Actuated control: ${f1(act.mean_a)} s`, { x: x + 0.28, y: 3.8, w: 3.4, h: 0.3, fontSize: 14, color: C.accent5 });
    });
    const items = [
      ["FaMicrochip", HEX.blue, "No sensors needed", "Plans are fixed-time files, so no detectors are required. Actuated control still leads on the grid."],
      ["FaRedoAlt", HEX.green, "The loop does the heavy lifting", "A change is kept only if the simulator proves it helps, whoever proposed it."],
      ["FaBrain", HEX.llama, "Llama 3 helps, unevenly", "Strongest on one intersection. Its written reasoning is often wrong, and its moves still get tested."],
    ];
    for (let i = 0; i < 3; i++) {
      const x = 0.6 + i * 4.13;
      await iconBadge(s, items[i][0], x, 4.85, 0.62, items[i][1]);
      text(s, items[i][2], { x: x + 0.76, y: 4.82, w: 3.1, h: 0.32, fontSize: 16, bold: true });
      text(s, items[i][3], { x: x + 0.76, y: 5.16, w: 3.12, h: 1.3, fontSize: 14, color: C.text2 });
    }
  }

  // ===== 3. Problem =====
  startSection("The problem");
  {
    const s = content("Why this matters", "Fixed signal timing wastes time and fuel, and hand-tuning can't scale",
      "Idling cars pollute and waste fuel, and congestion costs people time. Most of the pain comes from timings that were set once and left. City engineers cannot keep hundreds of intersections tuned by hand, so a low-risk simulated way to prove a new timing before touching a real signal has real value.");
    card(s, 0.6, 1.55, 5.1, 5.1);
    text(s, "Our goal", { x: 0.95, y: 1.85, w: 4.4, h: 0.35, fontSize: 16, bold: true, color: C.accent1 });
    text(s, "Give an agent a road network and traffic demand. Get back a safe, ready-to-use signal plan and proof that it works.", { x: 0.95, y: 2.25, w: 4.4, h: 2.3, fontSize: 25, bold: true });
    text(s, "Tested only in simulation, on traffic it never saw during tuning.", { x: 0.95, y: 5.15, w: 4.4, h: 0.9, fontSize: 16, color: C.text2 });
    const rows = [
      ["FaCar", HEX.green, "Commuters and communities", "Bear the lost time, fuel costs and poorer air from idling traffic."],
      ["FaDraftingCompass", HEX.blue, "Urban and transport planners", "Need a low-risk way to prove a timing strategy before building it."],
      ["FaCity", HEX.amber, "City engineers and DOTs", "Cannot manually keep hundreds of intersections optimized."],
    ];
    for (let i = 0; i < 3; i++) {
      const y = 1.6 + i * 1.72;
      await iconBadge(s, rows[i][0], 6.2, y + 0.08, 1.0, rows[i][1]);
      text(s, rows[i][2], { x: 7.45, y: y + 0.08, w: 5.3, h: 0.4, fontSize: 21, bold: true });
      text(s, rows[i][3], { x: 7.45, y: y + 0.52, w: 5.25, h: 0.8, fontSize: 16, color: C.text2 });
    }
  }

  // ===== 4. Inputs and outputs =====
  {
    const s = content("What we built", "The agent takes a road layout and returns verified signal files",
      "Inputs are standard SUMO files plus a rules file with the safety limits. The agent can change four things: green durations, stage order, cycle length and offsets. Outputs are additional files SUMO can load directly and a before-and-after report.");
    const cols = [
      [0.6, 3.55, "In", HEX.blue, "FaFileImport", [["Road network", ".net.xml"], ["Traffic demand", ".rou.xml"], ["Safety rules", "min green, cycle limits, pedestrian time"]]],
      [4.9, 3.55, "The agent adjusts", HEX.llama, "FaSlidersH", [["Green durations", "how long each stage runs"], ["Stage order", "which stage goes first"], ["Cycle length", "shared by all signals"], ["Offsets", "when each signal starts"]]],
      [9.2, 3.55, "Out", HEX.green, "FaFileExport", [["Signal plans", ".add.xml, ready for SUMO"], ["Performance report", "before and after, with statistics"], ["Decision record", "every model reply, saved"]]],
    ];
    for (const [x, w, head, color, ic, list] of cols) {
      card(s, x, 1.55, w, 5.1);
      await iconBadge(s, ic, x + 0.28, 1.8, 0.62, color);
      text(s, head, { x: x + 1.02, y: 1.9, w: w - 1.2, h: 0.42, fontSize: 22, bold: true, color });
      list.forEach(([a, b], i) => {
        const gap = list.length === 4 ? 0.98 : 1.28;
        text(s, a, { x: x + 0.28, y: 2.72 + i * gap, w: w - 0.5, h: 0.34, fontSize: 18, bold: true });
        text(s, b, { x: x + 0.28, y: 3.06 + i * gap, w: w - 0.5, h: 0.6, fontSize: 14.5, color: C.text2 });
      });
    }
    [4.27, 8.57].forEach((x) => s.addShape(pres.ShapeType.chevron, { x, y: 3.85, w: 0.5, h: 0.5, fill: { color: HEX.line }, line: { type: "none" }, objectName: "Arrow" }));
  }

  // ===== 5. Loop =====
  startSection("How the agent works");
  {
    const s = content("The closed loop", "Every change is tested in simulation before it is kept",
      "This follows our proposal's architecture. The agent simulates, reads telemetry, proposes a change, passes it through safety checks, and simulates again. The right side is a real run: Llama 3 on the single intersection, 24 trials. Red dots were rejected. Watch trial 20, where it reorders the stages, a tool our hand-written rules never use. Two repeat runs tried this tool too, without getting a gain from it, so treat this as one good idea and not a pattern.");
    video(s, "AgentLoop", 1.25, 1.32, 10.83, "Animation of the closed loop with the 24 real trials Llama 3 ran on the single intersection");
  }

  // ===== 6. Prompt =====
  {
    const ex = D.exchange;
    const s = content("Inside one decision", "What Llama 3 actually reads, and what it writes back",
      "This is a real exchange, unedited. We pre-digest telemetry into a small table because the model runs on a laptop CPU and small models need clear signals. Residual is how many vehicles were still queued when green ended. Spare is how much green can safely be given away. The model replies in JSON constrained by a schema listing only real signal IDs.");
    const lines = ex.user.split("\n");
    const start = lines.findIndex((l) => l.startsWith("Signal C"));
    const table = lines.slice(start, start + 5);
    card(s, 0.6, 1.5, 7.55, 3.05, HEX.code);
    text(s, "PROMPT: TELEMETRY TABLE (TRIAL 20)", { x: 0.85, y: 1.64, w: 7, h: 0.28, fontSize: 12, bold: true, color: C.accent5, charSpacing: 1 });
    const header = ["stage", "movement", "green", "spare", "queue", "residual", "idle %"];
    const rows = table.slice(1).map((l) => l.split("|").map((c) => c.trim()).slice(0, 7));
    s.addTable([header.map((h) => th(h, { fontSize: 13, fill: { color: "1C232C" }, color: HEX.muted })), ...rows.map((r) => r.map((c) => ({ text: c, options: { fontSize: 14 } })))],
      tableOpts({ x: 0.85, y: 2.0, w: 7.05, colW: [0.7, 1.75, 0.8, 0.8, 0.8, 1.1, 1.1], rowH: 0.42, fill: { color: HEX.code }, border: { type: "none" } }));
    const recent = lines.filter((l) => l.startsWith("- ")).slice(-2);
    card(s, 0.6, 4.72, 7.55, 1.95, HEX.code);
    text(s, "PROMPT: WHAT IT ALREADY TRIED", { x: 0.85, y: 4.86, w: 7, h: 0.28, fontSize: 12, bold: true, color: C.accent5, charSpacing: 1 });
    text(s, recent.map((l, i) => ({ text: l.slice(2), options: { breakLine: i < recent.length - 1 } })), { x: 0.85, y: 5.2, w: 7.1, h: 0.75, fontSize: 13, fontFace: "Courier New", color: C.text2 });
    text(s, "Each rejection is fed back, so the model can change course.", { x: 0.85, y: 6.08, w: 7.05, h: 0.35, fontSize: 14 });
    const reply = JSON.parse(ex.reply);
    card(s, 8.4, 1.5, 4.35, 3.05, "221D33");
    text(s, "LLAMA 3'S REPLY", { x: 8.65, y: 1.64, w: 3.9, h: 0.28, fontSize: 12, bold: true, color: C.accent4, charSpacing: 1 });
    text(s, `"${reply.diagnosis}"`, { x: 8.65, y: 2.0, w: 3.9, h: 0.75, fontSize: 16, italic: true });
    text(s, [{ text: `tool: ${reply.calls[0].tool}`, options: { breakLine: true } }, { text: `tls: ${reply.calls[0].tls}`, options: { breakLine: true } }, { text: `order: [${reply.calls[0].order.join(", ")}]` }], { x: 8.65, y: 2.95, w: 3.9, h: 1.2, fontSize: 15, fontFace: "Courier New", color: C.accent4 });
    await iconBadge(s, "FaCheck", 8.4, 4.86, 0.55, HEX.green);
    text(s, "The simulator's verdict", { x: 9.1, y: 4.8, w: 3.6, h: 0.32, fontSize: 16, bold: true });
    text(s, "Score 41.6 → 38.0. Kept.", { x: 9.1, y: 5.12, w: 3.6, h: 0.32, fontSize: 16, color: C.accent1 });
    text(s, `Median reply: ${f0(D.quality.median_latency_s)} s and ${f0(D.quality.median_output_tokens)} tokens on a laptop CPU.`, { x: 8.4, y: 5.68, w: 4.35, h: 0.75, fontSize: 14, color: C.text2 });
  }

  // ===== 7. Tools =====
  {
    const s = content("Typed tool calls", "Six typed tools are the only way to change a plan",
      "We deliberately narrowed what the model can do. These six tools can change timing, but no tool can change which movements run together. That means a conflicting green cannot even be requested. Yellow and all-red are never written by anyone: they are derived from the transition between stages.");
    const tools = [
      ["shift_green", "FaExchangeAlt", HEX.green, "Move green seconds from one stage to another. The cycle stays the same."],
      ["set_cycle", "FaClock", HEX.blue, "Change every signal's cycle length. Greens scale proportionally."],
      ["set_offset", "FaStopwatch", HEX.amber, "Shift when one signal's cycle starts."],
      ["set_phase_order", "FaRandom", HEX.llama, "Reorder a signal's stages. Change intervals are re-derived."],
      ["green_wave", "FaWater", HEX.teal, "Set main-street offsets so platoons meet consecutive greens."],
      ["finish", "FaFlagCheckered", HEX.muted, "Stop and keep the best plan. Refused in the first half of the budget."],
    ];
    for (let i = 0; i < tools.length; i++) {
      const x = 0.6 + (i % 3) * 4.13, y = 1.5 + Math.floor(i / 3) * 2.05;
      card(s, x, y, 3.9, 1.85);
      await iconBadge(s, tools[i][1], x + 0.22, y + 0.22, 0.55, tools[i][2]);
      text(s, tools[i][0], { x: x + 0.9, y: y + 0.33, w: 2.9, h: 0.35, fontSize: 18, bold: true, fontFace: "Courier New" });
      text(s, tools[i][3], { x: x + 0.25, y: y + 0.9, w: 3.45, h: 0.85, fontSize: 14.5, color: C.text2 });
    }
    await iconBadge(s, "FaBan", 0.6, 5.72, 0.75, HEX.red);
    text(s, "What no tool can do", { x: 1.55, y: 5.68, w: 10.9, h: 0.38, fontSize: 19, bold: true, color: C.accent3 });
    text(s, "Change which movements run together, or write a yellow or all-red interval. Those stay out of the model's reach by design.", { x: 1.55, y: 6.08, w: 10.9, h: 0.6, fontSize: 15.5 });
  }

  // ===== 8. Safety =====
  {
    const s = content("Safety by construction", "Four layers stand between the model and a signal file",
      "These are real requests. An invented signal cannot even be generated, because the output grammar lists only real IDs. A request for more time than a stage can spare is refused with a message the model can act on. A request that passes every safety rule still has to win in the simulator. The pedestrian minimum, a 7-second walk plus crossing distance at 1.07 meters per second, is enforced as a timing constraint.");
    video(s, "SafetyLayers", 1.25, 1.32, 10.83, "Animation of real Llama 3 requests being stopped by the schema, tool check, safety validator and simulator gate");
  }

  // ===== 9. Networks =====
  startSection("How we tested it");
  {
    const s = content("Frozen test networks", "Three networks of rising difficulty, frozen before any tuning",
      "We froze the networks and demand early, as the proposal planned. Arrivals are random, so each seed draws different traffic. The hour has a 30-minute peak, then 15 minutes for queues to drain. Our stress tests add demand errors, a surge and a blocked lane.");
    s.addImage({ path: path.join(__dirname, "assets", "networks.png"), x: 0.6, y: 1.42, w: 12.13, h: 3.52, sizing: { type: "contain", w: 12.13, h: 3.52 }, altText: "Road layouts of the single intersection, the four-signal corridor and the three-by-three grid", objectName: "Network layouts" });
    const rows = [
      ["single", 0.6, 3.05, "Heavy main street, close to capacity at peak"],
      ["corridor", 3.9, 5.05, "Uneven 240 to 360 m spacing, so no single offset fits all pairs"],
      ["grid", 9.2, 3.53, "Busier central row and column"],
    ];
    rows.forEach(([n, x, w, note]) => {
      text(s, LABEL[n], { x, y: 5.0, w, h: 0.35, fontSize: 18, bold: true });
      text(s, `${D.scenarios[n].signals} signal${D.scenarios[n].signals > 1 ? "s" : ""}  ·  ${f0(D.scenarios[n].demand_vph)} vehicles per hour`, { x, y: 5.36, w, h: 0.3, fontSize: 14.5, color: C.accent1 });
      text(s, note, { x, y: 5.68, w, h: 0.62, fontSize: 14.5, color: C.text2 });
    });
    text(s, "Line width shows lanes. Green dots are signals.", { x: 0.6, y: 6.6, w: 8, h: 0.28, fontSize: 12, color: C.text2 });
  }

  // ===== 10. Method =====
  {
    const s = content("Experiment design", "Reported numbers come from traffic the agent never saw",
      "Three separate sets of random seeds. Training steers the search, validation picks the plan, and holdout produces every number in this talk. We compare against three plans, including actuated control, which is a far tougher benchmark than the default plan alone. Delay includes time spent waiting to enter the network, so hidden queues cannot flatter a plan.");
    video(s, "SeedSplit", 0.5, 1.38, 8.2, "Animation showing training, validation and holdout seed sets");
    const refs = [
      ["Default fixed", "The before plan: 90 s, as generated", HEX.muted],
      ["Webster fixed", "The textbook formula, from measured flows", HEX.amber],
      ["SUMO gap-actuated", "Sensor-based: the toughest benchmark", HEX.blue],
    ];
    text(s, "Compared against", { x: 8.95, y: 1.5, w: 3.8, h: 0.35, fontSize: 18, bold: true });
    refs.forEach(([a, b, color], i) => {
      const y = 1.95 + i * 0.98;
      card(s, 8.95, y, 3.8, 0.87);
      text(s, a, { x: 9.15, y: y + 0.09, w: 3.45, h: 0.3, fontSize: 16, bold: true, color });
      text(s, b, { x: 9.15, y: y + 0.41, w: 3.45, h: 0.35, fontSize: 13, color: C.text2 });
    });
    text(s, "All plans share the same 3 s yellow and 1 s all-red.", { x: 8.95, y: 4.93, w: 3.8, h: 0.55, fontSize: 13.5, color: C.text2 });
    text(s, "Delay counts vehicles queued outside the network too.", { x: 8.95, y: 5.5, w: 3.8, h: 0.55, fontSize: 13.5, color: C.text2 });
  }

  // ===== 11. Pilot optimizer =====
  {
    const groups = {};
    D.pilot.forEach((r) => { (groups[r.policy] = groups[r.policy] || []).push(r.validation_delay); });
    const names = { "random-search": "Random search", spsa: "SPSA", "nelder-mead": "Nelder-Mead", powell: "Powell", de: "Differential evolution", rule: "Rule heuristics", random: "Random tool calls", llama: "Llama 3 + fallback", hybrid: "Hybrid" };
    const rows = Object.entries(groups).map(([k, v]) => [names[k], v.reduce((a, b) => a + b, 0) / v.length]).sort((a, b) => b[1] - a[1]);
    const s = content("Pilot test 1", "With only 24 tries, simple search beat classic optimizers",
      "Our proposal asked which optimization method to use. Each simulated plan is expensive, so we gave every method 24 candidates. Classic optimizers spent most of that budget just getting started: differential evolution's starting population alone used it up. Random search won among numeric methods and went into the final comparison. The rule heuristics and Llama 3, which use telemetry to choose moves, did better still.");
    s.addChart(pres.charts.BAR, [{ name: "Validation delay", labels: rows.map((r) => r[0]), values: rows.map((r) => Number(r[1].toFixed(1))) }], Object.assign(chartBase(), {
      x: 0.5, y: 1.4, w: 8.2, h: 5.4, barDir: "bar", chartColors: rows.map((r) => (["Rule heuristics", "Llama 3 + fallback", "Hybrid"].includes(r[0]) ? HEX.green : r[0] === "Random search" ? HEX.amber : HEX.grey)), invertedColors: [HEX.grey],
      showValue: true, dataLabelFormatCode: "0.0", dataLabelPosition: "outEnd", showLegend: false, showTitle: true, title: "Corridor: mean delay on validation seeds, in seconds", valAxisMinVal: 0, valAxisHidden: true, valGridLine: { style: "none" }, barGapWidthPct: 35,
    }));
    card(s, 8.95, 1.55, 3.8, 5.1);
    text(s, "Decision", { x: 9.2, y: 1.75, w: 3.3, h: 0.32, fontSize: 15, bold: true, color: C.accent1 });
    text(s, "Random search stands in for numeric optimizers", { x: 9.2, y: 2.08, w: 3.3, h: 1.05, fontSize: 21, bold: true });
    text(s, "Why the others struggled", { x: 9.2, y: 3.3, w: 3.3, h: 0.32, fontSize: 15, bold: true, color: C.accent2 });
    text(s, "Nelder-Mead and differential evolution use most of 24 tries just building their starting points in about 20 dimensions.", { x: 9.2, y: 3.62, w: 3.3, h: 1.45, fontSize: 14.5, color: C.text2 });
    text(s, "Bigger lesson", { x: 9.2, y: 5.1, w: 3.3, h: 0.32, fontSize: 15, bold: true, color: C.accent5 });
    text(s, "Methods that read telemetry beat methods that only read the score.", { x: 9.2, y: 5.42, w: 3.3, h: 1.05, fontSize: 14.5, color: C.text2 });
  }

  // ===== 12. Pilot decisions =====
  {
    const b = D.balance;
    const s = content("Pilot test 2", "The pilots settled the proposal's other two open questions",
      "How should we balance metrics? We tested weights on the slowest origin. A weight of 0.25 was worse on both measures than 0, so we removed it and let the acceptance gate protect the slowest origin. Should Llama guide every step, or only when stuck? The pilot was too close to call, so we ran both, plus Llama with no safety net, in the full evaluation.");
    card(s, 0.6, 1.55, 6.0, 5.1);
    await iconBadge(s, "FaBalanceScale", 0.85, 1.78, 0.6, HEX.amber);
    text(s, "How should metrics be balanced?", { x: 1.6, y: 1.87, w: 4.85, h: 0.42, fontSize: 19, bold: true });
    s.addTable([[th("Weight on slowest origin"), th("Mean delay", { align: "right" }), th("Slowest origin", { align: "right" })],
      ...b.map((r) => [String(r.worst_origin_weight), { text: `${f1(r.validation_delay)} s`, options: { align: "right" } }, { text: `${f1(r.validation_worst_origin)} s`, options: { align: "right" } }])],
      tableOpts({ x: 0.85, y: 2.55, w: 5.5, colW: [2.5, 1.45, 1.55], rowH: 0.42, fill: { color: HEX.panel } }));
    text(s, "Decision", { x: 0.85, y: 4.45, w: 5.5, h: 0.32, fontSize: 15, bold: true, color: C.accent1 });
    text(s, "Use weight 0. The 0.25 we picked up front lost on both measures. A separate gate still protects the slowest origin.", { x: 0.85, y: 4.78, w: 5.5, h: 1.45, fontSize: 17 });
    card(s, 6.8, 1.55, 5.95, 5.1);
    await iconBadge(s, "FaBrain", 7.05, 1.78, 0.6, HEX.llama);
    text(s, "Should Llama 3 guide every step?", { x: 7.8, y: 1.87, w: 4.8, h: 0.42, fontSize: 19, bold: true });
    const groups = {};
    D.pilot.forEach((r) => { (groups[r.policy] = groups[r.policy] || []).push(r.validation_delay); });
    const avg = (k) => groups[k].reduce((a, c) => a + c, 0) / groups[k].length;
    s.addTable([[th("Corridor pilot"), th("Validation delay", { align: "right" })],
      ["Rules only", { text: `${f1(avg("rule"))} s`, options: { align: "right" } }],
      ["Llama 3 at every step (2 runs)", { text: `${f1(avg("llama"))} s`, options: { align: "right" } }],
      ["Llama 3 only when stuck", { text: `${f1(avg("hybrid"))} s`, options: { align: "right" } }]],
      tableOpts({ x: 7.05, y: 2.55, w: 5.45, colW: [3.65, 1.8], rowH: 0.42, fill: { color: HEX.panel } }));
    text(s, "Decision", { x: 7.05, y: 4.45, w: 5.4, h: 0.32, fontSize: 15, bold: true, color: C.accent1 });
    text(s, "Too close to call, so test them all. We also added Llama 3 with no fallback, because fallbacks were hiding what the model did alone.", { x: 7.05, y: 4.78, w: 5.4, h: 1.45, fontSize: 17 });
  }

  // ===== 13. Main results =====
  startSection("Results");
  {
    const s = content("Main result", "Beat both fixed baselines everywhere, near actuated on two networks",
      "All of these use 20 held-out seeds. Lower is better. Webster's formula did worse than the default on two networks: near capacity it prescribes very long cycles. Against actuated control, we tie on the single intersection, are slightly behind on the corridor, and clearly behind on the grid.");
    const series = [["Default fixed", "default"], ["Webster fixed", "webster"], ["Agent plan", "final"], ["Gap-actuated", "actuated"]];
    s.addChart(pres.charts.BAR, series.map(([name, key]) => ({ name, labels: NAMES.map((n) => LABEL[n]), values: NAMES.map((n) => Number(m(n, key).mean_delay.toFixed(1))) })), Object.assign(chartBase(), {
      x: 0.5, y: 1.42, w: 8.75, h: 5.4, barDir: "col", barGrouping: "clustered", chartColors: [HEX.grey, HEX.amber, HEX.green, HEX.blue], showValue: true, dataLabelFormatCode: "0.0", dataLabelPosition: "outEnd",
      showLegend: true, legendPos: "b", showTitle: true, title: "Mean delay per vehicle, in seconds (20 held-out seeds)", valAxisHidden: true, valGridLine: { style: "none" }, valAxisMinVal: 0, barGapWidthPct: 55,
    }));
    NAMES.forEach((n, i) => {
      const y = 1.55 + i * 1.72, a = fv(n, "actuated", "mean_delay");
      const tie = a.p_wilcoxon >= 0.05;
      card(s, 9.45, y, 3.3, 1.55);
      text(s, LABEL[n], { x: 9.65, y: y + 0.12, w: 2.95, h: 0.28, fontSize: 14, bold: true, color: C.text2 });
      text(s, `${pct(a.pct)} vs actuated`, { x: 9.65, y: y + 0.42, w: 2.95, h: 0.45, fontSize: 22, bold: true, color: tie ? C.accent1 : a.pct < 5 ? C.accent2 : C.accent3 });
      text(s, tie ? `No significant difference (p=${a.p_wilcoxon.toFixed(2)})` : `Significant. Actuated is better on ${a.n - a.b_better_seeds} of ${a.n} seeds`, { x: 9.65, y: y + 0.9, w: 2.95, h: 0.55, fontSize: 13, color: C.text2 });
    });
  }

  // ===== 14-16. Replays =====
  {
    const s = content("Seeing it", "The same traffic under both plans: long queues shrink",
      "Real SUMO vehicle positions, not an illustration. Both sides have the same seed and arrivals for five minutes of the peak, at ten times speed. On the left the main street's queue keeps growing. The number shown at the end is the mean of all 20 held-out seeds, not this one run.");
    video(s, "IntersectionReplay", 1.25, 1.32, 10.83, "Side-by-side replay of real simulated vehicles at the single intersection under the default plan and the agent plan");
  }
  {
    const s = content("What changed", "The agent gave the main street more green, then staggered the signals",
      "Each row is one signal's timing. The default gives every signal the same even split, all starting together. The agent's plan gives more green to the main street and starts each signal later by the time a car takes to arrive. That is a green wave. It came from the rule policy's green_wave tool, then was refined by simulation.");
    video(s, "PlanMorph", 1.25, 1.32, 10.83, "Animation of corridor signal timing changing from the default plan to the agent plan, forming a green wave");
  }
  {
    const s = content("Seeing it", "On the corridor, solid queues break into moving platoons",
      "Each line is a real eastbound car, drawn from SUMO output. Time runs left to right, and position along the street runs upward. Red bands are stopped queues. Under the default plan, queues sit at each signal, and at signal D they barely clear. Under the agent's plan, cars move through in diagonal platoons. The white line follows a typical car on each side.");
    video(s, "GreenWaveReplay", 1.25, 1.32, 10.83, "Time-space diagrams of real simulated cars on the corridor under the default plan and the agent plan");
  }

  // ===== 17. Queues =====
  {
    const qs = NAMES.map((n) => fv(n, "default", "mean_queue"));
    const s = content("Over the full hour", "Queues stay lower through the peak, and clear sooner",
      "The peak runs from minute 15 to minute 45. The default plan's queues grow through the peak and take longer to drain. The agent's plans hold them lower. Actuated control is lower again on the grid, consistent with the delay results.");
    NAMES.forEach((n, i) => {
      const x = 0.45 + i * 4.18;
      const series = [["Default", "default"], ["Agent", "final"], ["Actuated", "actuated"]].map(([name, key]) => {
        const q = D.scenarios[n].plans[key].queue;
        return { name, labels: q.map((_, t) => (t % 15 === 0 ? String(t) : "")), values: q.map((v) => Number(v.toFixed(1))) };
      });
      s.addChart(pres.charts.LINE, series, Object.assign(chartBase(), {
        x, y: 1.42, w: 4.25, h: 4.2, chartColors: [HEX.grey, HEX.green, HEX.blue], lineSize: 2.25, lineDataSymbol: "none", showLegend: i === 1, legendPos: "b", showTitle: true, title: LABEL[n],
        catAxisLabelFontSize: 12, catAxisLabelFrequency: 15, valAxisMinVal: 0, showCatAxisTitle: true, catAxisTitle: "Minutes", catAxisTitleColor: HEX.muted, catAxisTitleFontSize: 12, catAxisTitleFontFace: "+mn-lt",
      }));
      text(s, `${pct(qs[i].pct)}`, { x: x + 0.25, y: 5.68, w: 3.8, h: 0.55, fontSize: 30, bold: true, color: C.accent1 });
      text(s, `Mean vehicles queued: ${f1(qs[i].mean_a)} → ${f1(qs[i].mean_b)}`, { x: x + 0.25, y: 6.24, w: 3.8, h: 0.32, fontSize: 14.5, color: C.text2 });
    });
  }

  // ===== 18. Seeds + emissions =====
  {
    const s = content("How consistent is it?", "Every held-out seed improved, and idling emissions fell the most",
      "Each thin line is one random seed, the same traffic under both plans. Green means the agent's plan was better. All of them are green on all three networks. On the right, total CO2 falls modestly because cars still have to travel, but CO2 from idling falls much further. These are SUMO's model estimates, not measurements.");
    s.addImage({ path: path.join(__dirname, "assets", "seed_slopes.png"), x: 0.5, y: 1.42, w: 8.75, h: 3.3, sizing: { type: "contain", w: 8.75, h: 3.3 }, altText: "Slope charts showing delay falling from default to agent plan on each of 20 seeds, per network", objectName: "Per-seed slopes" });
    text(s, "Each line is one seed. White is the mean.", { x: 0.6, y: 4.78, w: 8.5, h: 0.28, fontSize: 12.5, color: C.text2 });
    s.addTable([[th("Against default"), th("Idling CO2", { align: "right" }), th("Total CO2", { align: "right" }), th("Fuel", { align: "right" })],
      ...NAMES.map((n) => [LABEL[n], { text: pct(fv(n, "default", "idle_co2_kg").pct), options: { align: "right", bold: true, color: HEX.green } }, { text: pct(fv(n, "default", "co2_kg").pct), options: { align: "right" } }, { text: pct(fv(n, "default", "fuel_kg").pct), options: { align: "right" } }])],
      tableOpts({ x: 0.6, y: 5.15, w: 8.55, colW: [3.75, 1.6, 1.6, 1.6], rowH: 0.4, fill: { color: HEX.panel } }));
    const totalSeeds = NAMES.reduce((a, n) => a + fv(n, "default", "mean_delay").n, 0);
    const better = NAMES.reduce((a, n) => a + fv(n, "default", "mean_delay").b_better_seeds, 0);
    card(s, 9.45, 1.55, 3.3, 5.2);
    text(s, `${better}/${totalSeeds}`, { x: 9.7, y: 1.8, w: 2.85, h: 0.95, fontSize: 52, bold: true, color: C.accent1 });
    text(s, "seed comparisons improved", { x: 9.7, y: 2.75, w: 2.85, h: 0.6, fontSize: 16 });
    text(s, `${pct(fv("corridor", "default", "idle_co2_kg").pct)}`, { x: 9.7, y: 3.7, w: 2.85, h: 0.75, fontSize: 40, bold: true, color: C.accent1 });
    text(s, "idling CO2 on the corridor", { x: 9.7, y: 4.45, w: 2.85, h: 0.4, fontSize: 16 });
    text(s, "Emissions are SUMO model estimates.", { x: 9.7, y: 5.45, w: 2.85, h: 0.7, fontSize: 14, color: C.text2 });
  }

  // ===== 19. Slowest origin =====
  {
    const sel = D.selection.grid;
    const s = content("No new jams", "The lowest-delay grid plan hurt one origin, so we changed the rule",
      "The ringed dot is the plan we selected. On the grid, the plan with the lowest delay made the slowest origin worse on all 20 seeds. Each search step could raise that origin's delay by up to 10 percent, and small rises added up. So we added a final check against the original plan. It made our grid headline worse, from 17.3 to 13.7 percent. We kept it, because the proposal's goal was no new jams elsewhere.");
    s.addImage({ path: path.join(__dirname, "assets", "tradeoff.png"), x: 0.5, y: 1.42, w: 7.7, h: 5.3, sizing: { type: "contain", w: 7.7, h: 5.3 }, altText: "Scatter plot of mean delay against slowest origin delay for each grid plan on validation seeds, with the exclusion limit marked", objectName: "Delay vs slowest origin" });
    const g = D.scenarios.grid.plans;
    card(s, 8.45, 1.55, 4.3, 5.15);
    await iconBadge(s, "FaExclamationTriangle", 8.68, 1.75, 0.6, HEX.amber);
    text(s, "What went wrong", { x: 9.42, y: 1.88, w: 3.2, h: 0.35, fontSize: 18, bold: true, color: C.accent2 });
    text(s, `The best-delay plan (${f1(g.llama.metrics.mean_delay)} s on holdout) raised the slowest origin from ${f1(g.default.metrics.worst_origin_delay)} to ${f1(g.llama.metrics.worst_origin_delay)} s on all 20 seeds. Each step may add up to 10%, and small rises added up.`, { x: 8.7, y: 2.5, w: 3.85, h: 1.65, fontSize: 14.5 });
    text(s, "The fix", { x: 8.7, y: 4.2, w: 3.85, h: 0.32, fontSize: 16, bold: true, color: C.accent1 });
    text(s, `Exclude plans over 5% worse than the default for that origin. Rules were selected: ${f1(g.final.metrics.mean_delay)} s, slowest origin ${f1(g.final.metrics.worst_origin_delay)} s.`, { x: 8.7, y: 4.52, w: 3.85, h: 1.05, fontSize: 14.5 });
    text(s, "We added this after seeing the result, and it lowered our reported gain.", { x: 8.7, y: 5.68, w: 3.85, h: 0.8, fontSize: 13.5, color: C.text2 });
  }

  // ===== 20. Llama value =====
  startSection("What Llama 3 adds");
  {
    const reps = D.replicates || {};
    const s = content("The central question", D.llamaTitle || "Llama 3's value depends on the network",
      "This is the core question for an AI agents course. We repeated Llama 3 alone with new model seeds. On the single intersection all three runs beat the rules, though the run we selected was the luckiest. On the corridor and grid all three lost. The logs show why: in six runs it never once tried to coordinate signals, even though the prompt listed green_wave as untried. It kept doing what the telemetry table suggests, moving green at one signal. Green marks the lowest delay on each network, though the grid's lowest-delay plan was excluded for hurting the slowest origin.");
    const header = ["Network", "Rules", "Llama 3 alone, run 1", "Llama 3 alone, all runs", "Llama 3 + fallback", "Hybrid", "Random search"].map((h, i) => th(h, { align: i ? "right" : "left", fontSize: 13.5 }));
    const rows = NAMES.map((n) => {
      const v = { rule: m(n, "rule").mean_delay, llama_pure: m(n, "llama_pure").mean_delay, llama: m(n, "llama").mean_delay, hybrid: m(n, "hybrid").mean_delay, numeric: m(n, "numeric").mean_delay };
      const best = Math.min(...Object.values(v));
      const cell = (k) => ({ text: f1(v[k]), options: { align: "right", bold: v[k] === best, color: v[k] === best ? HEX.green : HEX.ink } });
      const all = [v.llama_pure, ...(reps[n] || []).map((r) => r.holdout_delay)];
      const low = f1(Math.min(...all)), high = f1(Math.max(...all));
      const span = low === high ? `${low} on all ${all.length}` : `${low} to ${high} (n=${all.length})`;
      return [LABEL[n], cell("rule"), cell("llama_pure"), { text: span, options: { align: "right", color: HEX.llama } }, cell("llama"), cell("hybrid"), cell("numeric")];
    });
    s.addTable([header, ...rows], tableOpts({ x: 0.6, y: 1.5, w: 12.15, colW: [2.35, 0.9, 1.95, 2.6, 1.8, 0.95, 1.6], rowH: 0.5, fill: { color: HEX.panel } }));
    text(s, "Mean delay in seconds on 20 held-out seeds.", { x: 0.6, y: 3.55, w: 8, h: 0.28, fontSize: 12.5, color: C.text2 });
    const pts = D.llamaPoints || [];
    for (let i = 0; i < pts.length; i++) {
      const x = 0.6 + i * 4.13;
      card(s, x, 3.95, 3.9, 2.75);
      await iconBadge(s, pts[i][0], x + 0.22, 4.15, 0.55, pts[i][1]);
      text(s, pts[i][2], { x: x + 0.9, y: 4.17, w: 2.85, h: 0.55, fontSize: 16.5, bold: true });
      text(s, pts[i][3], { x: x + 0.25, y: 4.82, w: 3.42, h: 1.8, fontSize: 14.5, color: C.text2 });
    }
  }

  // ===== 21. Audit =====
  {
    const q = D.quality;
    const s = content("Checking the model's work", "Llama 3's explanations are often wrong, so the simulator decides",
      `We audited all ${D.quality.exchanges} recorded exchanges against the exact table the model was shown. The format is reliable because the grammar forces it. Choosing the right stage is usually right. But it asks for more green than a stage can spare in ${f0(100 - D.quality.feasible[0])}% of shift requests, only ${f0(D.quality.figures[0])}% of the figures it quotes match the right row, and only ${f0(D.quality.grounded[0])}% of replies get every figure right. In one reply it wrote that a stage had a residual of 6.9 when the table said 0.1. Its explanation cannot be used as evidence. Only the simulator's result can.`);
    const rows = [
      ["Valid, parseable tool call", q.parsed], ["Targets a signal it was shown", q.known_signal], ["Gives green to the worst-residual stage", q.needy_receiver],
      ["Requests no more than the spare time", q.feasible], ["Each figure quoted matches the right row", q.figures], ["Every figure in the reply is correct", q.grounded],
    ].reverse();
    s.addChart(pres.charts.BAR, [{ name: "Pass rate", labels: rows.map((r) => r[0]), values: rows.map((r) => Number(r[1][0].toFixed(1))) }], Object.assign(chartBase(), {
      x: 0.5, y: 1.42, w: 7.9, h: 5.3, barDir: "bar", chartColors: rows.map((r) => (r[1][0] >= 80 ? HEX.green : r[1][0] >= 50 ? HEX.amber : HEX.red)), invertedColors: [HEX.grey], showValue: true, dataLabelFormatCode: '0"%"', dataLabelPosition: "outEnd", showLegend: false,
      showTitle: true, title: `Audit of ${q.exchanges} Llama 3 replies against the prompt each one saw`, valAxisMinVal: 0, valAxisMaxVal: 115, valAxisHidden: true, valGridLine: { style: "none" }, barGapWidthPct: 40, catAxisLabelColor: HEX.ink,
    }));
    card(s, 8.6, 1.55, 4.15, 2.6, "221D33");
    text(s, "A REAL DIAGNOSIS", { x: 8.85, y: 1.72, w: 3.7, h: 0.28, fontSize: 12, bold: true, color: C.accent4, charSpacing: 1 });
    text(s, '"D stage 0 has residual 6.9; stage 2 has spare 29."', { x: 8.85, y: 2.04, w: 3.7, h: 0.85, fontSize: 17, italic: true });
    text(s, "The table said: stage 0 residual 0.1. The 29 s of spare belonged to stage 0.", { x: 8.85, y: 3.0, w: 3.7, h: 0.95, fontSize: 14.5, color: C.accent3 });
    card(s, 8.6, 4.3, 4.15, 2.4);
    text(s, "So what?", { x: 8.85, y: 4.46, w: 3.7, h: 0.32, fontSize: 16, bold: true, color: C.accent1 });
    text(s, "A plausible explanation is not evidence. The model's moves can still help, because each one is tested. Never ship one on the strength of its reasoning.", { x: 8.85, y: 4.82, w: 3.7, h: 1.75, fontSize: 15 });
  }

  // ===== 22. Stress =====
  startSection("Robustness");
  {
    const s = content("Stress tests", "The plans held up under demand errors, a surge and a blocked lane",
      "Plans were not tuned for these conditions. Plus or minus 20 percent demand tests what happens when the forecast is wrong. The spike is a 10-minute 60 percent surge on the busiest approach, and the blockage is a stalled vehicle at a stop line for 15 minutes. Default-plan delay swings widely on the corridor, while the agent's plan stays much steadier. Actuated control adapts best, as you would expect from sensors.");
    const variants = [["low", "−20% demand"], ["high", "+20% demand"], ["spike", "Traffic spike"], ["blockage", "Lane blockage"]];
    ["corridor", "grid"].forEach((net, i) => {
      const series = [["Default", "default"], ["Agent plan", "final"], ["Actuated", "actuated"]].map(([name, key]) => ({
        name, labels: variants.map((v) => v[1]), values: variants.map((v) => Number((D.stress[`${net}_${v[0]}`][key].delay).toFixed(1))),
      }));
      s.addChart(pres.charts.BAR, series, Object.assign(chartBase(), {
        x: 0.45 + i * 6.25, y: 1.42, w: 6.2, h: 4.35, barDir: "col", barGrouping: "clustered", chartColors: [HEX.grey, HEX.green, HEX.blue], showValue: true, dataLabelFormatCode: "0", dataLabelPosition: "outEnd", dataLabelFontSize: 11,
        showLegend: true, legendPos: "b", showTitle: true, title: `${LABEL[net]}: mean delay in seconds`, valAxisHidden: true, valGridLine: { style: "none" }, valAxisMinVal: 0, barGapWidthPct: 45, catAxisLabelFontSize: 12,
      }));
    });
    const delays = (net, key) => variants.map((v) => D.stress[`${net}_${v[0]}`][key].delay);
    const range = (net, key) => { const d = delays(net, key); return Math.max(...d) - Math.min(...d); };
    card(s, 0.6, 5.88, 12.15, 0.85);
    text(s, [{ text: "Steadier under surprise. ", options: { bold: true, color: C.accent1 } }, { text: `Across these four conditions on the corridor, delay ranged over ${f0(range("corridor", "default"))} s under the default plan, ${f0(range("corridor", "final"))} s under the agent's plan, and ${f0(range("corridor", "actuated"))} s under actuated control.` }], { x: 0.85, y: 6.04, w: 11.7, h: 0.55, fontSize: 15.5 });
  }

  // ===== 23. Live =====
  {
    const ext = D.onlineExtended || null;
    const s = content("Live control", D.liveTitle || "Live re-timing through TraCI",
      D.liveNotes || "Live control.");
    if (ext) {
      const rows = Object.entries(ext).map(([name, v]) => [name, { text: f1(v.stats.mean_a), options: { align: "right" } }, { text: f1(v.stats.mean_b), options: { align: "right", bold: true, color: v.stats.diff < 0 ? HEX.green : HEX.red } }, { text: `${v.stats.diff > 0 ? "+" : "−"}${Math.abs(v.stats.diff).toFixed(1)} s`, options: { align: "right" } }, { text: `${v.stats.b_better_seeds}/${v.stats.n}`, options: { align: "right" } }]);
      s.addTable([[th("Corridor traffic"), th("Agent plan alone", { align: "right" }), th("With live Llama 3", { align: "right" }), th("Change", { align: "right" }), th("Seeds better", { align: "right" })], ...rows],
        tableOpts({ x: 0.6, y: 1.5, w: 7.65, colW: [2.25, 1.55, 1.65, 1.0, 1.2], rowH: 0.5, fill: { color: HEX.panel } }));
      text(s, "Mean delay in seconds, on the same 6 held-out seeds.", { x: 0.6, y: 3.6, w: 7.6, h: 0.28, fontSize: 12.5, color: C.text2 });
    }
    const points = D.livePoints || [];
    for (let i = 0; i < points.length; i++) {
      const y = 4.0 + i * 0.92;
      await iconBadge(s, points[i][0], 0.6, y, 0.6, points[i][1]);
      text(s, points[i][2], { x: 1.38, y: y - 0.02, w: 6.9, h: 0.32, fontSize: 16, bold: true });
      text(s, points[i][3], { x: 1.38, y: y + 0.3, w: 6.9, h: 0.55, fontSize: 14, color: C.text2 });
    }
    card(s, 8.5, 1.55, 4.25, 5.15);
    text(s, "A live rule layer, by contrast", { x: 8.75, y: 1.75, w: 3.8, h: 0.35, fontSize: 18, bold: true, color: C.accent2 });
    const sp = D.stress.corridor_spike;
    text(s, "Unbounded first version", { x: 8.75, y: 2.25, w: 3.8, h: 0.3, fontSize: 15, bold: true });
    text(s, "It took main-street green during a quiet spell, then a surge hit. In one test delay doubled, from 67.9 s to 135.3 s.", { x: 8.75, y: 2.55, w: 3.8, h: 1.2, fontSize: 14.5, color: C.text2 });
    text(s, "Bounded version", { x: 8.75, y: 3.85, w: 3.8, h: 0.3, fontSize: 15, bold: true });
    text(s, `Stays within 10 s of the tuned plan and returns when calm. Safe, but almost never acts: ${f1(sp["final+online_rule"].delay)} s against ${f1(sp.final.delay)} s under the spike.`, { x: 8.75, y: 4.15, w: 3.8, h: 1.2, fontSize: 14.5, color: C.text2 });
    text(s, "A change that cannot be pre-tested must be tightly limited.", { x: 8.75, y: 5.5, w: 3.8, h: 0.95, fontSize: 16, bold: true });
  }

  // ===== 24. What testing caught =====
  {
    const s = content("Test specialist's view", "Scrutiny caught six problems that would have misled us",
      "This may be the most useful slide for anyone building agents. None of these crashed. Each produced numbers that looked plausible. We found them because results looked suspicious, or because we audited our own work. The SPSA bug would have wrongly dismissed a method. The straw-man rule policy would have flattered Llama 3. The offset bug made live control look terrible for the wrong reason.");
    const items = [
      ["A straw-man control", "Our rule policy wasted its budget on cycle changes, which would have flattered Llama 3. We rewrote it to be a fair opponent.", HEX.amber, "FaBalanceScale"],
      ["SPSA's step size", "Zero moves accepted looked like a weak method. It was our bug: each step slammed into the bounds. Fixed: 0% to 20% gain.", HEX.red, "FaBug"],
      ["Fallbacks hiding the model", "Rules silently rescued up to 11 of 24 trials. We added a no-fallback mode to see Llama 3 alone.", HEX.llama, "FaEyeSlash"],
      ["A gate that could drift", "Small allowed rises added up, and the slowest origin got worse on all 20 grid seeds. We added a check against the original plan.", HEX.amber, "FaChartLine"],
      ["Live changes broke the clock", "A timing bug shifted each signal's offset, wrecking coordination. Our test had missed it. Now tested in every phase of the cycle.", HEX.red, "FaClock"],
      ["An audit that was too kind", `Our first accuracy check scored nearly 100%. Comparing each figure with the exact table row gave ${f0(D.quality.figures[0])}%. We checked failures by hand.`, HEX.llama, "FaSearch"],
    ];
    for (let i = 0; i < items.length; i++) {
      const x = 0.6 + (i % 3) * 4.13, y = 1.5 + Math.floor(i / 3) * 2.68;
      card(s, x, y, 3.9, 2.5);
      await iconBadge(s, items[i][3], x + 0.22, y + 0.2, 0.55, items[i][2]);
      text(s, items[i][0], { x: x + 0.9, y: y + 0.22, w: 2.85, h: 0.6, fontSize: 16.5, bold: true, valign: "middle" });
      text(s, items[i][1], { x: x + 0.25, y: y + 0.92, w: 3.42, h: 1.5, fontSize: 14, color: C.text2 });
    }
  }

  // ===== 25. Deliverables =====
  startSection("Wrap-up");
  {
    const v = D.verification || {};
    const passed = Object.values(v).filter((x) => x.verified).length;
    const replays = Object.values(v).flatMap((x) => x.replays || []);
    const s = content("The deliverable", "A packaged, verified, reproducible pipeline",
      "The 3-month deliverable from the proposal is complete. Exported signal files were replayed with plain SUMO, with none of our code involved, and matched the pipeline's delay. The safety validator ran again on the files as parsed from disk. Every Llama 3 exchange is saved, and every pipeline step skips itself when its output exists, so runs can resume.");
    const stats = [[D.testCount ? String(D.testCount) : "pytest", "automated tests passing", HEX.green], [`${passed}/${Object.keys(v).length || 3}`, "signal files passed verification", HEX.blue], [`${replays.filter((r) => r.match).length}/${replays.length || 9}`, "plain-SUMO replays matched", HEX.llama]];
    stats.forEach(([a, b, color], i) => {
      const x = 0.6 + i * 2.85;
      card(s, x, 1.55, 2.65, 2.2);
      text(s, a, { x: x + 0.22, y: 1.78, w: 2.25, h: 0.95, fontSize: 46, bold: true, color });
      text(s, b, { x: x + 0.22, y: 2.75, w: 2.25, h: 0.8, fontSize: 15, color: C.text2 });
    });
    card(s, 0.6, 3.95, 8.35, 2.75, HEX.code);
    text(s, "RUN IT ON YOUR OWN NETWORK", { x: 0.85, y: 4.1, w: 7.8, h: 0.28, fontSize: 12, bold: true, color: C.accent1, charSpacing: 1 });
    text(s, [
      { text: "python -m signal_agent optimize \\", options: { breakLine: true } },
      { text: "    --net my.net.xml --routes my.rou.xml \\", options: { breakLine: true } },
      { text: "    --policy hybrid --budget 24 --out results/mine", options: { breakLine: true } },
      { text: " ", options: { breakLine: true } },
      { text: "python -m signal_agent all", options: { breakLine: true, color: C.text2 } },
      { text: "python -m pytest tests", options: { color: C.text2 } },
    ], { x: 0.85, y: 4.45, w: 7.9, h: 2.1, fontSize: 15, fontFace: "Courier New" });
    const files = [["FaTrafficLight", "signal_plans/", "Verified .add.xml for each network"], ["FaFileAlt", "report/", "Performance report, HTML and Markdown"], ["FaComments", "llm_transcripts/", "Every prompt and reply"], ["FaCode", "signal_agent/", "Open-source package, MIT license"]];
    text(s, "In the repository", { x: 9.2, y: 1.55, w: 3.55, h: 0.35, fontSize: 18, bold: true });
    for (let i = 0; i < files.length; i++) {
      const y = 2.05 + i * 1.18;
      await iconBadge(s, files[i][0], 9.2, y, 0.52, HEX.green);
      text(s, files[i][1], { x: 9.85, y: y - 0.02, w: 2.95, h: 0.3, fontSize: 14, bold: true, fontFace: "Courier New" });
      text(s, files[i][2], { x: 9.85, y: y + 0.29, w: 2.9, h: 0.6, fontSize: 13.5, color: C.text2 });
    }
  }

  // ===== 26. Limits =====
  {
    const s = content("Being honest", "What this evidence does not show, and what we would do next",
      "These percentages are simulation results on synthetic networks. They are not a forecast for real roads. Pedestrians are a timing constraint, not simulated people. Next, we would calibrate to a real intersection's counts, tune actuated control itself rather than competing with it, and give the rule policy every tool so the comparison with Llama is cleaner.");
    const left = ["Simulated traffic on synthetic networks, not calibrated to any real city", "Pedestrians and cyclists are not simulated; pedestrian time is a constraint", "CO2 and fuel are SUMO model estimates", "Plans are tuned to one demand pattern, with only 24 candidates", "Few repeated LLM runs: Llama 3 ran on a laptop CPU", "Rules don't use every tool, so the control is not perfectly level"];
    const right = [["Calibrate to real counts", "Use one real intersection's detector data."], ["Tune actuated control", "Let the agent set actuated parameters, combining both strengths."], ["Level the comparison", "Give the rule policy every tool, and run more LLM repeats."], ["Fix the search gate", "Check against the original plan at every step, not just at the end."]];
    card(s, 0.6, 1.55, 6.0, 5.15);
    text(s, "Limits", { x: 0.85, y: 1.75, w: 5.5, h: 0.4, fontSize: 21, bold: true, color: C.accent2 });
    text(s, left.map((t, i) => ({ text: t, options: { bullet: true, breakLine: i < left.length - 1 } })), { x: 0.85, y: 2.25, w: 5.5, h: 4.3, fontSize: 15.5, paraSpaceAfter: 7 });
    text(s, "Next steps", { x: 7.0, y: 1.75, w: 5.7, h: 0.4, fontSize: 21, bold: true, color: C.accent1 });
    for (let i = 0; i < right.length; i++) {
      const y = 2.3 + i * 1.1;
      s.addShape(pres.ShapeType.ellipse, { x: 7.0, y, w: 0.5, h: 0.5, fill: { color: HEX.green, transparency: 80 }, line: { type: "none" }, objectName: "Step number background" });
      text(s, String(i + 1), { x: 7.0, y, w: 0.5, h: 0.5, fontSize: 16, bold: true, color: C.accent1, align: "center", valign: "middle" });
      text(s, right[i][0], { x: 7.68, y: y - 0.04, w: 5.05, h: 0.33, fontSize: 17, bold: true });
      text(s, right[i][1], { x: 7.68, y: y + 0.3, w: 5.05, h: 0.6, fontSize: 14.5, color: C.text2 });
    }
  }

  // ===== 27. Closing =====
  {
    const s = pres.addSlide({ masterName: "CLOSING", sectionTitle: section });
    [0, 1, 2].forEach((i) => s.addShape(pres.ShapeType.ellipse, { x: 0.9 + i * 0.42, y: 1.05, w: 0.3, h: 0.3, fill: { color: [HEX.red, HEX.amber, HEX.green][i] }, line: { type: "none" }, objectName: "Signal light" }));
    s.addText("Let the model propose. Let the simulator decide.", { placeholder: "title" });
    text(s, `Delay fell ${Math.abs(fv("grid", "default", "mean_delay").pct).toFixed(0)}% to ${Math.abs(fv("corridor", "default", "mean_delay").pct).toFixed(0)}% against the default plan on traffic the agent never saw, with safety enforced by design.`, { x: 0.9, y: 3.95, w: 10.8, h: 1.0, fontSize: 22, color: C.text2 });
    text(s, "Thank you. Questions?", { x: 0.9, y: 5.3, w: 10, h: 0.5, fontSize: 24, bold: true, color: C.accent1 });
    s.addNotes("The takeaway for building agents: a capable model is useful, and a test harness it cannot talk its way past is what makes that useful output safe to act on.");
  }

  // ===== Appendix =====
  startSection("Appendix");
  {
    const s = content("Appendix", "How each method's search progressed",
      "Backup. Best training score as the search proceeds, for each method and network.");
    s.addImage({ path: path.join(__dirname, "assets", "convergence.png"), x: 0.5, y: 1.5, w: 12.3, h: 4.6, sizing: { type: "contain", w: 12.3, h: 4.6 }, altText: "Best score against number of candidate plans for each method on each network", objectName: "Convergence" });
    text(s, "Each search stops at 24 candidates. Scores come from training seeds only.", { x: 0.6, y: 6.25, w: 12, h: 0.32, fontSize: 14, color: C.text2 });
  }
  {
    const s = content("Appendix", "Who benefits on the corridor: mean delay by where the trip starts",
      "Backup. Main-street origins W_A and E_D gain the most. Cross streets change far less.");
    const origins = Object.keys(D.scenarios.corridor.plans.default.origin).sort((a, b) => D.scenarios.corridor.plans.default.origin[b] - D.scenarios.corridor.plans.default.origin[a]);
    const series = [["Default", "default"], ["Agent plan", "final"], ["Actuated", "actuated"]].map(([name, key]) => ({ name, labels: origins, values: origins.map((o) => Number(D.scenarios.corridor.plans[key].origin[o].toFixed(1))) }));
    s.addChart(pres.charts.BAR, series, Object.assign(chartBase(), { x: 0.5, y: 1.42, w: 12.3, h: 5.35, barDir: "col", barGrouping: "clustered", chartColors: [HEX.grey, HEX.green, HEX.blue], showLegend: true, legendPos: "b", showTitle: true, title: "Mean delay in seconds, by origin edge", valAxisMinVal: 0, barGapWidthPct: 50 }));
  }
  for (const n of NAMES) {
    const s = content("Appendix", `Every plan on the ${LABEL[n].toLowerCase()}: full holdout numbers`, "Backup. All values are means across the 20 held-out seeds.");
    const order = [["default", "Default fixed"], ["webster", "Webster fixed"], ["numeric", "Random search"], ["rule", "Rule heuristics"], ["llama_pure", "Llama 3 alone"], ["llama", "Llama 3 + fallback"], ["hybrid", "Hybrid"], ["actuated", "Gap-actuated"]];
    const chosen = D.selection[n].method;
    const heads = ["Plan", "Delay (s)", "P95 delay (s)", "Slowest origin (s)", "Mean queue", "CO2 (kg)", "Idle CO2 (kg)", "Trips", "Teleports", "Cycle (s)"];
    const rows = order.map(([k, name]) => {
      const p = D.scenarios[n].plans[k], x = p.metrics, sel = k === chosen;
      const o = { align: "right", bold: sel, color: sel ? HEX.green : HEX.ink };
      return [{ text: name + (sel ? " (selected)" : ""), options: { bold: sel, color: sel ? HEX.green : HEX.ink } }, ...[f1(x.mean_delay), f1(x.p95_delay), f1(x.worst_origin_delay), f1(x.mean_queue), f0(x.co2_kg), f0(x.idle_co2_kg), f0(x.throughput), f1(x.teleports), p.cycle ? String(p.cycle) : "varies"].map((t) => ({ text: t, options: o }))];
    });
    s.addTable([heads.map((h, i) => th(h, { align: i ? "right" : "left", fontSize: 13 })), ...rows], tableOpts({ x: 0.6, y: 1.5, w: 12.15, colW: [3.25, 0.95, 1.05, 1.1, 0.95, 0.9, 1.0, 0.9, 1.0, 1.05], rowH: 0.52, fontSize: 14, fill: { color: HEX.panel } }));
  }

  // ===== 20b. Other models =====
  if (D.models) {
    const labels = Object.keys(D.models);
    const s = content("Appendix", D.modelsTitle || "We also tested two Qwen models in Llama 3's place",
      D.modelsNotes || "Same networks, prompt, tools, budget, safety checks and held-out seeds. Each model ran alone with no rule fallback, one run each, like Llama 3's first run.");
    const series = labels.map((label) => ({ name: label, labels: NAMES.map((n) => LABEL[n]), values: NAMES.map((n) => Number((D.models[label].delay[n] || 0).toFixed(1))) }));
    series.push({ name: "Rule heuristics", labels: NAMES.map((n) => LABEL[n]), values: NAMES.map((n) => Number(D.modelsRules[n].toFixed(1))) });
    s.addChart(pres.charts.BAR, series, Object.assign(chartBase(), {
      x: 0.5, y: 1.42, w: 7.7, h: 5.35, barDir: "col", barGrouping: "clustered", chartColors: [HEX.llama, HEX.blue, HEX.amber, HEX.grey], showValue: true, dataLabelFormatCode: "0.0", dataLabelPosition: "outEnd", dataLabelFontSize: 11,
      showLegend: true, legendPos: "b", showTitle: true, title: "Mean delay in seconds, 20 held-out seeds (lower is better)", valAxisHidden: true, valGridLine: { style: "none" }, valAxisMinVal: 0, barGapWidthPct: 40,
    }));
    const pctCell = (v) => ({ text: v == null ? "n/a" : `${v.toFixed(0)}%`, options: { align: "right" } });
    const rows = labels.map((label) => {
      const x = D.models[label];
      return [{ text: label, options: { bold: true } }, { text: `${x.accepted}/${x.trials}`, options: { align: "right" } }, pctCell(x.figures)];
    });
    s.addTable([[th("Model"), th("Moves kept", { align: "right" }), th("Figures read right", { align: "right" })], ...rows],
      tableOpts({ x: 8.4, y: 1.5, w: 4.35, colW: [1.65, 1.25, 1.45], rowH: 0.48, fontSize: 14, fill: { color: HEX.panel } }));
    text(s, D.modelsTakeaway || "", { x: 8.4, y: 3.65, w: 4.35, h: 2.35, fontSize: 15 });
    text(s, "One run per Qwen model. Llama 3 ran on a laptop CPU and the Qwen models on a GPU server. The test itself was identical.", { x: 8.4, y: 6.1, w: 4.35, h: 0.65, fontSize: 11.5, color: C.text2 });
  }

  const out = path.join(__dirname, "deck_base.pptx");
  await pres.writeFile({ fileName: out });
  await applyTheme(out, THEME);
  console.log("wrote", out);
}

build().catch((e) => { console.error(e); process.exit(1); });
