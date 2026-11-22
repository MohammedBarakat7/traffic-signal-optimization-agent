# Traffic Signal Optimization Agent: Performance Report

All numbers come from held-out random seeds that no optimizer saw during tuning.

## Key findings

1. The agent cut delay against the default fixed plan on every network: single intersection 54.3 to 36.1 s (-33.6%, better on 20/20 seeds); 4-signal corridor 92.7 to 56.3 s (-39.3%, better on 20/20 seeds); 3×3 grid 74.3 to 64.1 s (-13.7%, better on 20/20 seeds).
2. SUMO's sensor-based actuated control remains the benchmark to beat. Agent plan vs actuated: single intersection 36.1 vs 36.3 s (no significant difference); 4-signal corridor 56.3 vs 55.1 s (actuated lower); 3×3 grid 64.1 vs 52.4 s (actuated lower). The agent's plans are fixed-time and need no detectors, which is their practical advantage.
3. Llama 3's value depends on the network. Holdout delay: single intersection: 36.1 s alone vs 44.7 s for rules; 4-signal corridor: 65.8 s alone vs 56.3 s for rules; 3×3 grid: 68.6 s alone vs 64.1 s for rules. Selected methods: single intersection, Llama 3 alone; 4-signal corridor, Rule heuristics; 3×3 grid, Rule heuristics. The Llama 3 figures here are from its first run. See the table of all runs below.
4. Llama 3 alone made 0 green_wave or set_offset calls across 6 corridor and grid runs, although the prompt listed green_wave as untried. It kept moving green at one signal, which is what the telemetry table points to, and it did not discover coordination on its own.
5. Much of the gain comes from the closed loop itself. In the corridor pilot, random valid moves kept only when the simulator confirmed them reached 63.9 to 79.2 s, against 56.3 s for rules and 92.7 s for the default plan. The range across seeds is the cost of not reasoning about telemetry.
6. Webster's textbook formula was worse than the default plan on the single intersection and 3×3 grid, because near capacity it prescribes very long cycles.
7. The starting plan matters. On the corridor, the rule policy started from the default plan reached 52.1 s of delay, lower than the selected plan's 56.3 s and lower than actuated control, but it left the slowest origin at 90.6 s rather than 75.6 s, so the selected plan was kept.
8. Live re-timing by Llama 3 gave no reliable gain: traffic spike -1.7 s (5/6 seeds better); lane blockage +3.9 s (5/6 seeds better); normal traffic -1.0 s (5/6 seeds better). None is statistically significant. A live change cannot be tested first, and one blockage seed got much worse, so we do not recommend it on this evidence.
9. The safety layers held. 224 Llama 3 replies were refused before simulation in the final runs, for being malformed, infeasible, or repeats. No plan on any holdout run caused a mean teleport count above 0.0.

## Limits of this evidence

- All traffic is simulated on synthetic networks. Nothing is calibrated to a real city, so these percentages are not a forecast for real roads.
- Pedestrians and cyclists are not simulated. Pedestrian time is enforced as a timing constraint only.
- CO2 and fuel figures are SUMO model estimates. Idling CO2 is sampled every 5 seconds.
- Each fixed-time plan is tuned to one demand pattern, using 24 candidate plans. A larger budget could change the ranking of methods.
- Llama 3 8B ran on a laptop CPU, which limits how many repeated LLM runs were practical.
- The rule for excluding plans that hurt the slowest origin was added after seeing the grid holdout result. It lowered the reported grid gain.

## Plain-language summaries

**Single intersection.** The new plan at a single intersection improved traffic flow. Vehicles now wait an average of 36.1 seconds, down from 54.3 seconds. The number of vehicles queuing at signals decreased from 22.7 to 14.4. The plan also reduced CO2 emissions by 13.7%, from 623 kg to 537 kg. Idling emissions decreased from 159 kg to 101 kg. The slowest origin's delay was reduced from 77.5 seconds to 43.3 seconds. *(Selected method: Llama 3 alone. Text source: llama3, numbers verified.)*

**4-signal corridor.** Network: 4-signal corridor. Average delay fell from 92.7 to 56.3 seconds per vehicle, a change of -39.3 percent. Vehicles queued at signals averaged 50.2 before and 24.7 after. Total CO2 went from 1174 to 994 kg, a change of -15.4 percent. CO2 from idling went from 346 to 172 kg. The slowest origin's delay went from 143.1 to 75.6 seconds. For comparison, sensor-based actuated signals had 55.1 seconds of delay. The new plan's delay is 2.2 percent higher than actuated signals. *(Selected method: Rule heuristics. Text source: template.)*

**3×3 grid.** The new traffic plan improved traffic flow in a 3x3 grid network. Vehicles experienced shorter delays, from an average of 74.3 seconds to 64.1 seconds, a 13.7% reduction. The number of vehicles queuing at signals decreased from 53.6 to 42.2. The plan also reduced CO2 emissions, with a total decrease of 3.5% and a significant reduction in idling emissions from 370 to 291 kg. *(Selected method: Rule heuristics. Text source: llama3, numbers verified.)*

## Delay by plan

![Mean delay by plan and network](figures/delay_comparison.png)


### Single intersection

| Plan | Delay (s) | P95 delay (s) | Slowest origin (s) | Mean queue | CO2 (kg) | Idle CO2 (kg) | Trips | Teleports | Cycle (s) |
|---|---|---|---|---|---|---|---|---|---|
| Default fixed | 54.3 | 147.2 | 77.5 | 22.7 | 623 | 159 | 2826 | 0.0 | 90 |
| Webster fixed | 69.5 | 255.8 | 163.7 | 30.4 | 678 | 213 | 2826 | 0.0 | 150 |
| Numeric optimizer | 44.6 | 109.6 | 57.1 | 17.8 | 577 | 125 | 2826 | 0.0 | 86 |
| Rule heuristics | 44.7 | 96.5 | 51.7 | 18.5 | 575 | 131 | 2826 | 0.0 | 115 |
| Llama 3 alone ★ | 36.1 | 75.7 | 43.3 | 14.4 | 537 | 101 | 2826 | 0.0 | 102 |
| Llama 3 + rule fallback | 40.5 | 102.6 | 63.4 | 16.4 | 558 | 115 | 2826 | 0.0 | 96 |
| Hybrid (rules + Llama 3) | 40.2 | 95.4 | 49.0 | 16.3 | 553 | 115 | 2826 | 0.0 | 112 |
| Gap-actuated (SUMO) | 36.3 | 82.8 | 40.0 | 14.2 | 540 | 101 | 2826 | 0.0 | varies |

Agent plan vs default fixed:

| Metric | Default fixed | Agent plan | Change | 95% CI of difference | Wilcoxon p | Seeds improved |
|---|---|---|---|---|---|---|
| Mean delay | 54.3 s/veh | 36.1 s/veh | -33.6% | [-23.7, -13.6] | <0.001 | 20/20 |
| 95th percentile delay | 147.2 s/veh | 75.7 s/veh | -48.6% | [-97.5, -49.2] | <0.001 | 20/20 |
| Mean travel time | 112.1 s | 93.9 s | -16.2% | [-23.5, -13.5] | <0.001 | 20/20 |
| Mean queued vehicles | 22.7 veh | 14.4 veh | -36.7% | [-10.8, -6.3] | <0.001 | 20/20 |
| Slowest origin delay | 77.5 s/veh | 43.3 s/veh | -44.2% | [-46.6, -24.0] | <0.001 | 20/20 |
| Total CO2 | 622.7 kg | 537.3 kg | -13.7% | [-110.6, -64.2] | <0.001 | 20/20 |
| Idling CO2 | 159.1 kg | 100.8 kg | -36.7% | [-74.7, -44.4] | <0.001 | 20/20 |
| Fuel | 201.9 kg | 174.2 kg | -13.7% | [-35.9, -20.8] | <0.001 | 20/20 |

### 4-signal corridor

| Plan | Delay (s) | P95 delay (s) | Slowest origin (s) | Mean queue | CO2 (kg) | Idle CO2 (kg) | Trips | Teleports | Cycle (s) |
|---|---|---|---|---|---|---|---|---|---|
| Default fixed | 92.7 | 201.2 | 143.1 | 50.2 | 1174 | 346 | 3321 | 0.0 | 90 |
| Webster fixed | 83.0 | 158.3 | 138.8 | 46.5 | 1097 | 323 | 3321 | 0.0 | 150 |
| Numeric optimizer | 68.4 | 136.6 | 86.0 | 36.6 | 1017 | 255 | 3321 | 0.0 | 147 |
| Rule heuristics ★ | 56.3 | 116.1 | 75.6 | 24.7 | 994 | 172 | 3321 | 0.0 | 90 |
| Llama 3 alone | 65.8 | 123.4 | 82.4 | 34.8 | 1008 | 242 | 3321 | 0.0 | 120 |
| Llama 3 + rule fallback | 65.7 | 122.8 | 84.2 | 34.3 | 1011 | 238 | 3321 | 0.0 | 115 |
| Hybrid (rules + Llama 3) | 56.3 | 116.1 | 75.6 | 24.7 | 994 | 172 | 3321 | 0.0 | 90 |
| Gap-actuated (SUMO) | 55.1 | 120.5 | 74.0 | 23.6 | 985 | 164 | 3321 | 0.0 | varies |

Agent plan vs default fixed:

| Metric | Default fixed | Agent plan | Change | 95% CI of difference | Wilcoxon p | Seeds improved |
|---|---|---|---|---|---|---|
| Mean delay | 92.7 s/veh | 56.3 s/veh | -39.3% | [-38.6, -34.6] | <0.001 | 20/20 |
| 95th percentile delay | 201.2 s/veh | 116.1 s/veh | -42.3% | [-97.7, -74.9] | <0.001 | 20/20 |
| Mean travel time | 179.2 s | 142.7 s | -20.4% | [-38.6, -34.6] | <0.001 | 20/20 |
| Mean queued vehicles | 50.2 veh | 24.7 veh | -50.8% | [-26.8, -24.4] | <0.001 | 20/20 |
| Slowest origin delay | 143.1 s/veh | 75.6 s/veh | -47.2% | [-73.0, -62.3] | <0.001 | 20/20 |
| Total CO2 | 1174.3 kg | 993.7 kg | -15.4% | [-193.2, -169.4] | <0.001 | 20/20 |
| Idling CO2 | 345.9 kg | 171.8 kg | -50.3% | [-182.6, -166.7] | <0.001 | 20/20 |
| Fuel | 380.7 kg | 322.2 kg | -15.4% | [-62.6, -54.9] | <0.001 | 20/20 |

### 3×3 grid

| Plan | Delay (s) | P95 delay (s) | Slowest origin (s) | Mean queue | CO2 (kg) | Idle CO2 (kg) | Trips | Teleports | Cycle (s) |
|---|---|---|---|---|---|---|---|---|---|
| Default fixed | 74.3 | 116.3 | 82.1 | 53.6 | 1616 | 370 | 4556 | 0.0 | 90 |
| Webster fixed | 93.2 | 162.9 | 120.1 | 70.2 | 1759 | 485 | 4556 | 0.0 | 115 |
| Numeric optimizer | 70.6 | 130.7 | 86.2 | 47.1 | 1608 | 326 | 4556 | 0.0 | 76 |
| Rule heuristics ★ | 64.1 | 112.8 | 81.8 | 42.2 | 1560 | 291 | 4556 | 0.0 | 80 |
| Llama 3 alone | 68.6 | 119.8 | 86.3 | 46.6 | 1589 | 322 | 4556 | 0.0 | 75 |
| Llama 3 + rule fallback | 61.4 | 112.7 | 89.2 | 39.1 | 1542 | 270 | 4556 | 0.0 | 75 |
| Hybrid (rules + Llama 3) | 64.7 | 112.9 | 85.7 | 42.1 | 1568 | 291 | 4556 | 0.0 | 80 |
| Gap-actuated (SUMO) | 52.4 | 100.4 | 64.1 | 30.0 | 1482 | 207 | 4556 | 0.0 | varies |

Agent plan vs default fixed:

| Metric | Default fixed | Agent plan | Change | 95% CI of difference | Wilcoxon p | Seeds improved |
|---|---|---|---|---|---|---|
| Mean delay | 74.3 s/veh | 64.1 s/veh | -13.7% | [-10.6, -9.7] | <0.001 | 20/20 |
| 95th percentile delay | 116.3 s/veh | 112.8 s/veh | -3.0% | [-4.4, -2.5] | <0.001 | 19/20 |
| Mean travel time | 175.6 s | 165.4 s | -5.8% | [-10.6, -9.7] | <0.001 | 20/20 |
| Mean queued vehicles | 53.6 veh | 42.2 veh | -21.3% | [-11.8, -11.0] | <0.001 | 20/20 |
| Slowest origin delay | 82.1 s/veh | 81.8 s/veh | -0.4% | [-1.3, +0.6] | 0.784 | 9/20 |
| Total CO2 | 1615.9 kg | 1559.5 kg | -3.5% | [-60.0, -52.6] | <0.001 | 20/20 |
| Idling CO2 | 370.1 kg | 291.2 kg | -21.3% | [-81.6, -76.3] | <0.001 | 20/20 |
| Fuel | 523.8 kg | 505.6 kg | -3.5% | [-19.5, -17.0] | <0.001 | 20/20 |

## Queue progression

![Queue length over time](figures/queue_progression.png)


## Time-space trajectories

![Corridor time-space diagrams](figures/trajectories.png)


## Who benefits

![Delay by origin](figures/origin_fairness.png)


## What Llama 3 adds

Holdout mean delay by decision method.

| Network | Rules (s) | Llama 3 alone, run 1 (s) | Llama 3 alone, all runs (s) | Llama 3 + fallback (s) | Hybrid (s) | Numeric (s) | Run 1 vs rules |
|---|---|---|---|---|---|---|---|
| Single intersection | 44.7 | 36.1 | 36.1 to 42.5 (mean 40.0, n=3) | 40.5 | 40.2 | 44.6 | -8.6 s, p=<0.001 |
| 4-signal corridor | 56.3 | 65.8 | 65.8 to 75.3 (mean 70.3, n=3) | 65.7 | 56.3 | 68.4 | +9.5 s, p=<0.001 |
| 3×3 grid | 64.1 | 68.6 | 68.6 on all 3 | 61.4 | 64.7 | 70.6 | +4.5 s, p=<0.001 |

## How the agent searched

![Convergence](figures/convergence.png)


| Network | Method | Start score | Best score | Gain | Accepted | LLM moves accepted | Score gain from LLM | Score gain from rules | Trials with no usable LLM action | Invalid replies | LLM time |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Single intersection | Numeric optimizer (random-search) | 64.4 | 46.8 | 27.4% | 2/24 | 0 | 0.0 | 0.0 | 0 | 0 | 0 min |
| Single intersection | Rule heuristics | 64.4 | 43.1 | 33.0% | 6/24 | 0 | 0.0 | 21.2 | 0 | 0 | 0 min |
| Single intersection | Llama 3 alone | 64.4 | 36.5 | 43.4% | 8/24 | 8 | 27.9 | 0.0 | 2 | 23 | 20 min |
| Single intersection | Llama 3 + rule fallback | 64.4 | 40.3 | 37.5% | 6/24 | 4 | 19.0 | 5.2 | 3 | 23 | 18 min |
| Single intersection | Hybrid (rules + Llama 3) | 64.4 | 38.1 | 40.8% | 10/24 | 2 | 4.3 | 21.9 | 0 | 2 | 3 min |
| 4-signal corridor | Numeric optimizer (random-search) | 86.8 | 69.4 | 20.0% | 4/24 | 0 | 0.0 | 0.0 | 0 | 0 | 0 min |
| 4-signal corridor | Rule heuristics | 86.8 | 56.3 | 35.1% | 9/24 | 0 | 0.0 | 30.4 | 0 | 0 | 0 min |
| 4-signal corridor | Llama 3 alone | 86.8 | 66.4 | 23.4% | 5/24 | 5 | 20.3 | 0.0 | 4 | 30 | 22 min |
| 4-signal corridor | Llama 3 + rule fallback | 86.8 | 68.1 | 21.5% | 6/24 | 2 | 8.5 | 10.1 | 7 | 37 | 25 min |
| 4-signal corridor | Hybrid (rules + Llama 3) | 86.8 | 56.3 | 35.1% | 9/24 | 0 | 0.0 | 30.4 | 2 | 6 | 3 min |
| 3×3 grid | Numeric optimizer (random-search) | 74.4 | 69.3 | 6.8% | 2/24 | 0 | 0.0 | 0.0 | 0 | 0 | 0 min |
| 3×3 grid | Rule heuristics | 74.4 | 64.0 | 13.9% | 7/24 | 0 | 0.0 | 10.3 | 0 | 0 | 0 min |
| 3×3 grid | Llama 3 alone | 74.4 | 68.5 | 8.0% | 5/24 | 5 | 5.9 | 0.0 | 13 | 49 | 23 min |
| 3×3 grid | Llama 3 + rule fallback | 74.4 | 61.9 | 16.8% | 11/24 | 7 | 8.6 | 3.9 | 11 | 47 | 24 min |
| 3×3 grid | Hybrid (rules + Llama 3) | 74.4 | 64.7 | 13.0% | 10/24 | 3 | 0.9 | 8.8 | 1 | 7 | 5 min |

## Pilot tests

Run on the corridor with 24 candidate plans each. Scores here used the initial 0.25 weight on the slowest origin, which the balance test below then replaced with 0, so compare them only with each other.

| Method | Runs | Training score | Validation score | Validation delay (s) | LLM time |
|---|---|---|---|---|---|
| rule | 1 | 63.9 | 64.5 | 56.3 | 0 min |
| llama | 2 | 66.1 | 66.0 | 58.0 | 25 min |
| hybrid | 1 | 68.2 | 67.8 | 59.2 | 9 min |
| random-search | 2 | 74.2 | 75.5 | 70.1 | 0 min |
| random | 2 | 75.3 | 79.5 | 71.6 | 0 min |
| spsa | 2 | 84.9 | 87.4 | 78.5 | 0 min |
| powell | 1 | 92.1 | 97.9 | 87.0 | 0 min |
| nelder-mead | 1 | 96.7 | 100.6 | 89.0 | 0 min |
| de | 1 | 105.0 | 112.1 | 98.9 | 0 min |

### Metric balance

| Weight on slowest origin | Mean delay (s) | Slowest origin delay (s) |
|---|---|---|
| 0.0 | 53.67 | 91.51 |
| 0.25 | 59.36 | 93.29 |
| 0.5 | 63.54 | 86.85 |

## Llama 3 output audit

| Check | Pass rate | Cases checked |
|---|---|---|
| Reply parsed and carried tool calls | 100% | 798 |
| Shift targeted a signal the model was shown | 100% | 744 |
| Shift gave green to the stage with the worst residual | 87% | 697 |
| Requested seconds fit the donor stage's spare time | 57% | 697 |
| Each figure quoted in a diagnosis matches that stage's table row | 53% | 1415 |
| Every figure in a diagnosis is correct | 25% | 733 |

798 exchanges. Median latency 17 s, median reply 63 tokens. Tool use: {'shift_green': 748, 'set_cycle': 37, 'set_phase_order': 17, 'set_offset': 3}.

## Stress tests

![Stress test delays](figures/stress.png)


Mean delay in seconds per vehicle.

| Network | Stress | Default | Webster | Actuated | Agent plan | + live rules |
|---|---|---|---|---|---|---|
| 4-signal corridor | Lane blockage | 103.3 | 85.6 | 55.8 | 67.4 | 66.8 |
| 4-signal corridor | +20% demand | 152.0 | 106.2 | 60.4 | 65.8 | 65.7 |
| 4-signal corridor | -20% demand | 76.7 | 75.3 | 51.3 | 51.1 | 51.1 |
| 4-signal corridor | Traffic spike | 122.4 | 86.3 | 56.9 | 63.5 | 63.5 |
| 3×3 grid | Lane blockage | 76.8 | 94.0 | 53.0 | 65.7 | 65.2 |
| 3×3 grid | +20% demand | 79.3 | 103.4 | 55.5 | 68.6 | 68.6 |
| 3×3 grid | -20% demand | 71.1 | 86.8 | 50.2 | 60.7 | 60.7 |
| 3×3 grid | Traffic spike | 76.7 | 94.2 | 53.7 | 64.5 | 64.8 |

### Live Llama 3, paired on the same seeds

A first run on 3 seeds looked strongly positive under the spike. On 6 seeds the change was not significant in any condition, and one blockage seed got much worse, so the 3-seed figures are not reported.

| Traffic (corridor) | Agent plan (s) | With live Llama 3 (s) | Change | 95% CI | Seeds improved | Wilcoxon p |
|---|---|---|---|---|---|---|
| Traffic spike | 64.0 | 62.3 | -1.7 s | [-9.4, +11.2] | 5/6 | 0.438 |
| Lane blockage | 69.5 | 73.4 | +3.9 s | [-14.2, +37.2] | 5/6 | 0.438 |
| Normal traffic | 56.3 | 55.3 | -1.0 s | [-2.7, +1.8] | 5/6 | 0.438 |

## Deliverable verification

- **single**: PASS. Safety violations: 0. Plain-SUMO replays matching the pipeline: 3/3.
- **corridor**: PASS. Safety violations: 0. Plain-SUMO replays matching the pipeline: 3/3.
- **grid**: PASS. Safety violations: 0. Plain-SUMO replays matching the pipeline: 3/3.
