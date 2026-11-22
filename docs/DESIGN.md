# Design

How the Traffic Signal Optimization Agent works and why it is built this way. Results live in
[`results/report/report.md`](../results/report/report.md).

## Architecture

This is the loop from the project proposal. Each box is one module.

```
[ Network & Demand Inputs ] --> [ SUMO Simulation ] --> [ Telemetry Engine ]
  scenarios.py                    simulate.py             simulate.py
        |                              ^                       |
        |                              | updated plan          v
        |                     [ Signal Driver ] <-- [ Llama 3 Optimization Agent ]
        |                       plan.py, online.py    agent.py, policies.py, prompts.py, llm.py
        |                              |                       |
        v                              v                       v
   User rules  ------------->  [ Safety Validator ]    [ Typed Tool Calls ]
   config.py                     safety.py               tools.py
                                       |
                                       v
                         [ Final XMLs & Report ]
                           verify.py, report.py
```

### One optimization trial

1. Simulate the current best plan on the training seeds (`simulate.Evaluator`).
2. Turn telemetry into a compact table (`prompts.telemetry_digest`). Each stage shows its green
   time, spare seconds above its safety minimum, queue, residual queue and idle share.
3. A policy proposes tool calls. The Llama 3 policy gets JSON constrained by a schema built from
   this network's real signal IDs.
4. Pydantic parses the calls, `tools.apply_call` applies them, and `safety.validate_plan` checks
   the result. Failures go back to the model as a readable message, and it retries.
5. Simulate the candidate on the same seeds, so the comparison is paired.
6. `agent.gate_check` keeps the candidate only if the score improves and it adds no teleports,
   spillback, worse slowest-origin delay, or vehicles stuck waiting to enter.

## Safety by construction

Three independent layers stand between the LLM and a signal file.

| Layer | What it stops |
|---|---|
| **Plan model** (`plan.py`) | A plan stores only green stages. Yellow and all-red are always derived from the transition between stages, so nothing can write an unsafe change interval. |
| **Tool interface** (`tools.py`) | Tools change durations, order and offsets. No tool can edit which movements run together, so conflicting greens cannot be requested. |
| **Validator** (`safety.py`) | Checks min and max green, cycle range, yellow, all-red, pedestrian time, offset range, starvation, common cycle, and that each stage's movements match the network's original set. It runs before every simulation and again on the exported file. |

**Pedestrian minimum.** A through stage's green plus its change interval must fit the walk time
plus the crossing distance divided by clearance speed: 7 s walk and 1.07 m/s (3.5 ft/s), crossing
the widest perpendicular leg. Pedestrians are not simulated, so this is enforced as a timing
constraint only.

## Decision policies

All policies share one action space, evaluation budget, seed set and acceptance gate.

| Policy | Role |
|---|---|
| `llama` | Llama 3 chooses every action, and rules step in if it fails to give a usable one |
| `llama_pure` | Llama 3 alone: a failed trial is simply lost. This measures the model on its own |
| `hybrid` | Rule heuristics run until 3 straight rejections, then Llama 3 steps in |
| `rule` | Hand-written heuristics, no LLM. This is the control that measures what the LLM adds |
| `random` | Random valid tool calls, the lower-bound control |
| numeric | SPSA, Nelder-Mead, Powell, differential evolution or random search over a continuous encoding |

## Comparison plans

| Plan | Why it is included |
|---|---|
| Default fixed | The "before" plan: netconvert's 90 s program |
| Webster fixed | The classic textbook method, computed from measured lane flows |
| SUMO gap-actuated | Sensor-based control. A strong benchmark, and the one that matters most in practice |

All plans use the same 3 s yellow and 1 s all-red, so timing differences are not an artifact of
clearance times.

## Measurement

- **Three disjoint seed sets.** Training (5 seeds) steers the search, validation (5) selects the
  deployable plan, and holdout (20) produces every reported number. `SeedPolicy` refuses overlap.
- **Delay counts everything.** Delay is SUMO's `timeLoss` plus `departDelay`, so vehicles queued
  outside the network are counted. Unfinished trips and vehicles that never entered are penalized.
- **Paired statistics.** Plans run on the same seeds. Reports give the mean difference, a bootstrap
  95% CI, a Wilcoxon signed-rank p-value, and how many seeds improved.
- **Objective.** `mean delay + teleport, unfinished and spillback penalties`. The pilot tested a
  weight on the slowest origin and found 0 best. The acceptance gate still protects that origin by
  refusing any step that raises its delay more than 10%.
- **Spillback** is the share of lane samples with the queue at 75% or more of lane storage.
- **Idling CO2** is sampled every 5 s from vehicles below 0.1 m/s, so it is an estimate. Total CO2
  comes from SUMO's per-trip emissions device.

## Scenarios (frozen)

| Scenario | Layout | Demand character |
|---|---|---|
| `single` | One 4-leg intersection | Heavy eastbound main street, near capacity at peak |
| `corridor` | 4 signals, uneven 240 to 360 m spacing | Heavy through traffic, cross streets at every signal |
| `grid` | 3×3 network, 300 m blocks | Heavier central row and column |

Arrivals are Poisson. Demand lasts one hour with a 30-minute peak at 1.15× and shoulders at
0.75×, then 15 minutes to drain.

Stress variants: ±20% demand, a 10-minute 60% surge on the busiest approach, and a stalled vehicle
blocking a stop-line lane for 15 minutes.

## Live control

`online.py` re-times signals during a simulation through TraCI. Every 5 minutes it reads the
window's telemetry and shifts green between stages. Changes pass the validator and keep the cycle
length, so the signal's clock does not drift and coordination holds. Tests assert this for
coordinated signals in every phase of their cycle.

Live moves cannot be checked in a simulator first, so the layer is limited: no stage may move more
than 10 s from the tuned plan, a stage may borrow only from one with less than half its queue, and
signals return to the tuned plan once calm. An unbounded first version took main-street green during
a quiet period and was then caught by a surge, roughly doubling delay.

## Reproducibility

- Each pipeline step saves its output and skips itself if the output exists.
- Every Llama 3 exchange is saved in `results/llm_transcripts/`. `ReplayClient` can re-serve a
  recorded transcript without the model.
- `verify.py` replays exported files with plain `sumo`, with no agent code, and compares the delay.

## Choosing the final plan

The method with the lowest validation score wins, provided its slowest-origin delay is no more than
5% above the default plan's. That guard exists because the per-step gate allows small rises to add
up: the grid's best-delay plan made the slowest origin worse on all 20 holdout seeds. The rule was
added after seeing that result, and it makes the reported grid delay worse (64.1 s rather than 61.4 s).

## Known limits

- The per-step acceptance gate compares a candidate with the current best, not the original plan.
  The final selection guards against the resulting drift, but the search itself can still drift.

- Simulated traffic only, on synthetic networks. Nothing here is calibrated to a real city.
- Pedestrians and cyclists are not simulated, and transit priority is not modelled.
- SUMO emission figures are model estimates, not measurements.
- Fixed-time plans are tuned to one demand pattern. The stress tests show how far that stretches.
- Llama 3 8B was run on a laptop CPU, with few repeated LLM runs because each takes a long time.
