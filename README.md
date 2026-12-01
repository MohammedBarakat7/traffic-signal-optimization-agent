# Traffic Signal Optimization Agent

An agent that tunes traffic signal timing by pairing **Llama 3** with the **SUMO** traffic simulator in a closed loop. Give it a road network and traffic demand. It proposes timing changes through typed tools, tests each one in simulation, keeps only what works, and exports signal files plus a before-and-after report.

Final project for *AI Agents for Engineers*, Fall 2026, Team Young-hees.

## Results

Mean delay per vehicle on 20 held-out random seeds that were never used during tuning.

| Network | Default fixed | Agent plan | Change | Gap-actuated (sensors) |
|---|---|---|---|---|
| Single intersection | 54.3 s | 36.1 s | −33.6% | 36.3 s |
| 4-signal corridor | 92.7 s | 56.3 s | −39.3% | 55.1 s |
| 3×3 grid | 74.3 s | 64.1 s | −13.7% | 52.4 s |

These are simulation results on synthetic networks, not a forecast for real roads. See the [full report](results/report/report.md), including where the agent falls short.

## Quick start

Requires Python 3.10 or later. [Ollama](https://ollama.com) is needed only for the Llama 3 policies.

```bash
python -m venv .venv
```

```bash
.venv/Scripts/python -m pip install -e ".[dev]"
```

```bash
ollama pull llama3:8b
```

On Linux or macOS, use `.venv/bin/python`.

## Use it

Optimize your own network. `rule` needs no LLM, and `hybrid` or `llama` use Llama 3.

```bash
.venv/Scripts/python -m signal_agent optimize --net my.net.xml --routes my.rou.xml --policy hybrid --budget 24 --out results/mine
```

This writes `signals.add.xml`, which SUMO can load with `-a`, plus `comparison.json` and a full record of the run. Set your own limits with `--config configs/rules.example.yaml`, placed before `optimize`.

## Reproduce the results

Each step saves its output and skips itself if the output exists, so a run can be interrupted and resumed. Delete `results/` to start over.

| Command | What it does |
|---|---|
| `python -m signal_agent pilot` | Pilot tests behind the design decisions |
| `python -m signal_agent full` | Optimize all networks, select plans, evaluate on holdout seeds |
| `python -m signal_agent stress` | Demand errors, a traffic surge, a blocked lane |
| `python -m signal_agent online-extended` | Live Llama 3 re-timing on paired seeds |
| `python -m signal_agent replicates` | Repeat Llama 3 alone with other model seeds |
| `python -m signal_agent --config configs/eagle.yaml models` | Run Qwen3 8B and Qwen3.5 9B in Llama 3's place, through an SSH tunnel to a GPU machine |
| `python -m signal_agent verify` | Replay exported files with plain SUMO |
| `python -m signal_agent report` | Build figures and the report |
| `python -m signal_agent all` | All of the above, in order |

The full pipeline takes roughly half a day on a laptop CPU, mostly waiting for Llama 3. Add `--no-llm` to `full`, `stress` or `all` to skip it.

```bash
.venv/Scripts/python -m pytest tests
```

## How it works

```
Network & demand → SUMO simulation → Telemetry → Llama 3 → Safety validator → Signal driver ─┐
                         ▲                                                                   │
                         └───────────────────────── keep only if better ─────────────────────┘
                                                            │
                                                  Signal files and report
```

- **Plans can't express unsafe states.** A plan stores only green stages. Yellow and all-red are always derived.
- **Six typed tools** are the only way to change a plan, and none can change which movements run together.
- **A validator** checks every plan for minimum green, pedestrian time, cycle limits and more.
- **The simulator decides.** A change is kept only if it improves the score without creating a new jam.

| Module | Role |
|---|---|
| `scenarios.py` | Frozen networks and demand |
| `plan.py` | Plan model, topology, `.add.xml` output |
| `safety.py` | Safety validator |
| `simulate.py` | Headless SUMO runs and telemetry |
| `baselines.py` | Default, Webster and actuated plans |
| `tools.py` | Typed tool calls |
| `llm.py`, `prompts.py` | Ollama client and prompt templates |
| `policies.py`, `agent.py` | Decision policies and the closed loop |
| `optimizer.py` | Numeric optimizers |
| `online.py` | Live re-timing through TraCI |
| `experiments.py` | Experiment pipeline and statistics |
| `verify.py`, `report.py` | Independent checks and reporting |

## More

- [Project walkthrough](docs/PROJECT_WALKTHROUGH.md): what we did, step by step, and why
- [Design](docs/DESIGN.md): architecture, safety model, measurement and limits
- [Performance report](results/report/report.md)
- [Final presentation](presentation/Traffic_Signal_Optimization_Agent.pptx)

## License

MIT
