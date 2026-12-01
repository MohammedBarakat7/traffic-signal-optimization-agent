# Project Walkthrough: What We Built, How, and Why

This explains the Traffic Signal Optimization Agent from start to finish: what the project is about, each step taken to get there, and the reason behind each one. Exact figures live in [`results/report/report.md`](../results/report/report.md).

## What the project is about

Most traffic signals run timings that were set once and then left alone. When those timings no longer fit the traffic, cars sit at red lights while the cross street is empty. That costs people time, wastes fuel and adds idling pollution. Cities have too many intersections to keep tuning them by hand.

Our proposal for *AI Agents for Engineers* (Fall 2026, Team Young-hees) set out to automate that tuning. Give an agent a road network and traffic demand. It uses **Llama 3** as its decision-maker and **SUMO**, an open-source traffic simulator, as its test bench. It proposes timing changes, tests each one in simulation, keeps what works, and produces two things: a signal plan ready to load, and a before-and-after report.

The central engineering question became: **how do you get useful work out of a language model that sometimes makes things up, in a setting where a wrong answer could be dangerous?** Our answer is the design of the whole system. The model proposes, and the simulator decides.

## The results in brief

These compare the selected plan with the default fixed plan, on 20 random traffic seeds that were never used during tuning.

| Network | Default | Agent plan | Change | Sensor-based actuated control |
|---|---|---|---|---|
| Single intersection | 54.3 s | 36.1 s | −33.6% | 36.3 s (no significant difference) |
| 4-signal corridor | 92.7 s | 56.3 s | −39.3% | 55.1 s (actuated slightly better) |
| 3×3 grid | 74.3 s | 64.1 s | −13.7% | 52.4 s (actuated clearly better) |

All values are mean delay per vehicle. Delay improved on all 60 seed comparisons. Idling CO2 fell 21% to 50%, as estimated by SUMO's emissions model.

---

## Step by step

### Step 1: Turn the proposal into a checklist

**What we did.** We read the proposal and listed what "done" meant: a closed loop, typed tool calls, safety limits including pedestrian time, scaling to a corridor and grid, repeat runs with different seeds, stress tests, before-and-after trajectory and queue plots, plain-language summaries, exported `.add.xml` files and presentation materials. The proposal also left three questions open, and promised pilot tests to settle them.

**Why.** The proposal is the contract. Writing it as a checklist kept scope frozen, which the proposal itself named as a risk.

### Step 2: Set up the tools

**What we did.** We put SUMO 1.28 and its Python interfaces in a project-local environment, and downloaded Llama 3 8B through Ollama to run locally.

**Why.** A local environment means the project doesn't depend on anything else on the machine. Running the model locally costs nothing per call and keeps every run on our own hardware. The cost is speed: on this laptop's CPU, Llama 3 generates about 4 tokens per second, and that shaped many later choices.

### Step 3: Design the plan so unsafe states can't be written

**What we did.** A signal plan in our code stores only the **green stages**. Yellow and all-red intervals are always derived from the change between stages.

**Why.** This is the most important design decision in the project. If the model could write raw signal states, every safety check would have to catch every possible mistake. Instead, whole categories of mistake can't be expressed at all. Prevention is stronger than detection.

### Step 4: Build the safety validator

**What we did.** One function checks each plan against the user's rules: minimum and maximum green, cycle limits, yellow and all-red times, offsets, that no movement is starved of green, and that all signals share a cycle. It also enforces pedestrian time: a 7 s walk, plus crossing distance at 1.07 m/s (3.5 ft/s). Stages must keep the network's original sets of movements. It runs before every simulation.

**Why.** Prevention covers most errors, and this catches the rest, including hand-edited files. One honest limit: pedestrians are not simulated. This is a timing constraint only.

### Step 5: Freeze three test networks

**What we did.** We generated a single intersection, a 4-signal corridor with uneven spacing, and a 3×3 grid. Traffic arrives randomly, with a 30-minute peak inside a one-hour demand period, then 15 minutes to drain. We calibrated demand so the default plan actually struggles. Our first grid was too lightly loaded to be a real test, so we raised its demand.

**Why.** Rising difficulty shows where the approach stops working. Freezing networks early stops anyone, even accidentally, from changing the test until the agent looks good. Uneven corridor spacing means no single trivial offset works.

### Step 6: Build the telemetry engine

**What we did.** While SUMO runs, we measure queues, *residual queues* (vehicles still waiting when green ended), idle green, spillback risk and idling emissions. Delay includes time waiting to enter the network.

**Why.** A model can't reason from "delay is high." It needs to know which stage is short of green and which has green to spare. Counting entry delay stops a plan from looking good by hiding its queue outside the network.

### Step 7: Define honest comparisons

**What we did.** We compare against the default plan, Webster's textbook formula and SUMO's sensor-based actuated control. All use identical yellow and all-red times.

**Why.** Beating only a bad default proves little. Adding actuated control was a deliberate choice to face a tough benchmark, and in the first smoke test it was far ahead of the default. It stayed in, even though it makes our results look less impressive.

### Step 8: Separate the random seeds

**What we did.** Three separate sets: 5 training seeds steer the search, 5 validation seeds pick the plan, and 20 holdout seeds produce every reported number. The code refuses any overlap.

**Why.** An optimizer can overfit to specific traffic, just as a model overfits to training data. Results on unseen seeds are the only ones worth trusting. All plans run on the same seeds, so we can compare seed by seed.

### Step 9: Give the model typed tools

**What we did.** Six tools are the only way to change a plan: `shift_green`, `set_cycle`, `set_offset`, `set_phase_order`, `green_wave` and `finish`. Ollama's constrained output forces valid JSON whose signal names come from the real network. Invalid requests go back to the model with a reason, and it retries at a higher temperature.

**Why.** The proposal called for typed tool calls, and early tests showed why. Asked to name a signal, Llama 3 wrote a made-up web address. After we constrained the output, that error became impossible.

### Step 10: Write the closed loop and improve the prompt

**What we did.** Simulate, summarize telemetry, ask the model, validate, simulate again, and keep the change only if it passes the gate: the score improves, with no more teleports, spillback or stranded vehicles, and the slowest origin no more than 10% worse. Early tests exposed two prompt problems that we fixed.

- The model diagnosed that a stage needed green, then took green *away* from it. Renaming the fields to `give_to` and `take_from` fixed the direction.
- It kept picking stages with no spare time, and repeated itself on retries. We added a `spare` column, raised temperature on retries and listed untried tools.

After those fixes, a 5-trial test had all 5 moves accepted.

**Why.** The gate is what lets us use a fallible model at all. The first prompt fix is a good general lesson: when a model keeps making the same mistake, the interface is often at fault.

### Step 11: Build controls to measure the model's value

**What we did.** The same loop, budget and gate run with hand-written rules, random valid moves and numeric optimizers. Later we added Llama 3 with no fallback at all.

**Why.** Without a control, you can't say whether the LLM helped. Our first test run of the rule policy exposed a flaw: it wasted its budget, which would have flattered Llama 3. We rewrote it to be a fair opponent, even though that made Llama look worse.

### Step 12: Write the tests

**What we did.** A pytest suite covers plan rendering, every validator rule, the model misbehaving (bad JSON, invented signals, unsafe requests, repeats, outages), real SUMO runs, live control and the statistics.

**Why.** The proposal assigned a test role for edge cases and accuracy. Tests also found real errors, including wrong assumptions of ours. One test assumed more main-street green always helps. In fact, taking 10 s from the cross street pushed it over capacity and raised delay from 75 s to 97 s. The simulator was right and the test was wrong.

### Step 13: Run the pilots to answer the open questions

**What we did.** Small tests on the corridor, 24 candidate plans each.

| Open question | What we found | Decision |
|---|---|---|
| Which optimizer? | Random search (70.1 s) beat SPSA, Powell, Nelder-Mead and differential evolution, which spend most of 24 tries just getting started | Use random search as the numeric stand-in |
| How to balance metrics? | Our initial 0.25 weight on the slowest origin lost to 0 on both measures | Use weight 0, with the gate protecting that origin |
| How often should Llama step in? | Too close to call between every step and only when stuck | Test all options in full |

SPSA first scored zero, which looked like a weak method. It was actually our bug, a step size that slammed into its bounds. After the fix it gained 20%.

**Why.** The proposal promised this. It also stops design guesses from hardening into assumptions, as with the 0.25 weight.

### Step 14: Run the full evaluation

**What we did.** Each method got 24 candidate plans on each network, over many hours of computing. Each network's best plan was selected on validation seeds, then measured once on the 20 holdout seeds.

**Why.** This is the main experiment. Keeping selection and measurement apart keeps the numbers honest.

### Step 15: Fix what the results revealed

**What we did.** Three problems surfaced.

1. **A fair-looking gate could drift.** On the grid, the lowest-delay plan made the slowest origin worse on all 20 seeds, because small allowed rises added up. We added a selection rule excluding plans over 5% worse than the default for that origin. This cut our grid gain from 17.3% to 13.7%. We kept it and disclosed that it came after seeing the result.
2. **Fallbacks hid the model.** Rules were quietly rescuing up to 11 of 24 Llama trials. We ran Llama 3 alone to see its real contribution.
3. **The starting plan matters.** On the corridor, starting from the default instead of Webster reached 52.1 s, better than actuated, but left the slowest origin at 90.6 s rather than 75.6 s. By our own rule it does not qualify, so we kept the fairer plan and reported the trade-off.

**Why.** Each of these made a headline number less flattering, or added a caveat. Each also made the conclusions more accurate.

### Step 16: Stress test, and debug live control

**What we did.** We tested ±20% demand, a 10-minute surge and a stalled car at a stop line. An upstream stall barely affected capacity because drivers merged around it, so we moved it to the stop line. We also built a live controller that re-times signals during a run.

Live control looked terrible at first, doubling delay, and the pattern suggested a bug. There were two separate causes.

- **A real bug.** A pending change corrupted a timing calculation and shifted the signal's offset, wrecking coordination. Our earlier test had missed it, so we added a stronger one.
- **A policy flaw.** Even with the bug fixed, the rule took main-street green during a quiet spell and was then caught by a surge. We limited changes to within 10 s of the tuned plan, with a return to the plan once calm. That made it safe, but also almost inactive.

Live Llama 3 then looked excellent on 3 seeds: 64.7 s to 55.8 s under the spike. That seemed too good, so we ran 6 paired seeds with normal traffic added. The gain vanished: −1.7 s under the spike, +3.9 s under the blockage and −1.0 s in normal traffic, none significant. One blockage seed lost over 23 s.

**Why.** We expanded the test because the result was surprising and the sample small. If we had stopped at 3 seeds, we would have reported a gain that isn't there. Our conclusion is that live re-timing isn't recommended on this evidence.

### Step 17: Repeat the Llama 3 runs

**What we did.** Llama 3 alone ran twice more on each network with new model seeds. It's the project's central question, and one run per network wasn't enough.

| Network | Rules | Llama 3 alone, 3 runs | Result |
|---|---|---|---|
| Single intersection | 44.7 s | 36.1, 41.6, 42.5 s | All 3 beat the rules, and the selected run was the luckiest |
| 4-signal corridor | 56.3 s | 65.8, 75.3, 70.0 s | All 3 lose |
| 3×3 grid | 64.1 s | 68.6, 68.6, 68.6 s | All 3 lose, with 12 to 16 of 24 trials producing no valid request |

The logs explain the pattern. Across all 6 corridor and grid runs, Llama 3 never called `green_wave` or `set_offset`, although the prompt listed `green_wave` as untried. A green wave was the rules' first kept corridor move. The model does what the telemetry table points to, moving green at one signal, and it did not work out coordination by itself.

This also corrected our own story. Trial 20 of the first run reordered the stages, and we first thought that tool explained Llama's win. It contributed 3.6 of 27.9 points in that run and nothing in the other two, so we dropped the claim.

**Why.** A single good run can be luck. These replicates measure variation only, and we didn't use them to pick a plan, so holdout results remain clean.

### Step 18: Audit the model's reasoning

**What we did.** We checked all 798 recorded Llama 3 replies, from the pilots, final runs and repeat runs, against the exact table each one saw. Our first audit scored nearly 100%, but it only checked that a number appeared *somewhere* in the prompt. A stricter check of each "stage N has residual X" claim against that exact row gave **53%** per figure, and in only **25%** of replies were all figures correct. We confirmed this by hand. One reply claimed a residual of 6.9 where the table said 0.1.

**Why.** This is one of the most important findings. The model's explanations read well and are often wrong, and yet its moves can still help, because every move gets tested. So a model's reasoning can't count as evidence. It also shows why our own checks needed checking.

### Step 19: Verify the deliverables independently

**What we did.** We replayed each exported `.add.xml` with plain SUMO, with none of our code, on 3 seeds per network. All 9 matched the pipeline's delay. The validator also re-checked the files as parsed from disk.

**Why.** This confirms the file you receive behaves as reported, and that the numbers don't depend on a quirk of our own pipeline.

### Step 20: Build the report and presentation

**What we did.** Reports and figures are generated from saved results, so numbers can't drift from the data. Llama 3 can write the plain-language summaries, but a summary is used only if every number in it appears in the supplied facts. The deck's key animations use real SUMO vehicle positions and real agent decisions.

**Why.** Copying numbers by hand is how errors reach slides. And showing the real replay is more convincing than any illustration, because the audience can see the queues shrink.

---

## What we learned

1. **The closed loop matters most.** In the corridor pilot, even random valid moves kept only when the simulator agreed cut delay substantially, though unreliably.
2. **Design out failures where you can.** Not being able to express an unsafe plan beats trying to catch one.
3. **Treat model explanations as unverified.** Test what it does, not what it says.
4. **Use real controls, and repeat runs.** Together they showed that Llama's value depends on the problem, that its best result was partly luck, and that much of the gain belongs to the loop.
5. **Be most suspicious of good news.** The 3-seed live result, the near-perfect first audit and the 17.3% grid gain all shrank under scrutiny.

## Where to find everything

| What | Where |
|---|---|
| Final presentation | `presentation/Traffic_Signal_Optimization_Agent.pptx` |
| Performance report | `results/report/report.html` and `report.md` |
| Signal plans, one per network | `results/signal_plans/*.add.xml` |
| Design details | `docs/DESIGN.md` |
| Every Llama 3 exchange | `results/llm_transcripts/` |
| Code and tests | `signal_agent/`, `tests/` |
