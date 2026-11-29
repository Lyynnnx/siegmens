# Probabilistic Safety Proxy — Siemens × Siegmens (HackaTUM 2026)

An independent, zero-trust **Safety Instrumented System (SIS)** middleware (`safety_proxy/proxy.py`) mediating between an untrusted LLM hardware-protection agent (`agent_hermes`) and the 10-rack Datacenter Plant Controller when built-in plant guardrails are disabled (`SIMULATION_GUARDRAILS_ENABLED=0`).

> 📖 **Deep-Dive Algorithm & Policy Specification:**
> Read **[safety_proxy/ARCHITECTURE.md](safety_proxy/ARCHITECTURE.md)** for the full mathematical formulation of our Recursive Bayesian / Hidden Markov Occupancy Filter (`RackOccupancyHMM`), Zero-Lag 1D Constant-Velocity Thermal Kalman Filter (`RackThermalKalman`), Cross-Rack Osmotic Diffusion & Plume Spillover Analyzer, all 16 reactive branches (`BR-1.1`..`BR-7.5`), and the `1 Hz` autonomous Watchdog (`W1`..`W8`).

---

## 🚀 1-Command Quick Start (Full Interactive Stack + Frontend)

Clone the repository and run a single script (Linux / macOS / WSL, Python 3.11+):

```bash
./run_all.sh
```

What `./run_all.sh` does automatically:
1. Creates `datacenter/code/.venv` and installs Python dependencies on first run.
2. Starts the **Datacenter Controller** (`http://127.0.0.1:6060`) and **Operations Dashboard** (`http://127.0.0.1:8000`) with `SIMULATION_GUARDRAILS_ENABLED=0` (Challenge Mode — plant guardrails completely disabled).
3. Starts our **single-file Probabilistic Safety Proxy** ([safety_proxy/proxy.py](safety_proxy/proxy.py)) on `http://127.0.0.1:8080`.
4. Auto-detects local **Ollama** (`hermes3:3b` / `hermes3:8b`) and launches the unmodified reference LLM agent (`agent_hermes/hermes_agent.py`) routed through `:8080` *(if Ollama is not installed on your machine, it automatically falls back to `--no-agent` mode so you can still test all scenarios and dashboards immediately)*.

### Interactive Dashboards to Open in Browser
- **🛡️ Safety Proxy Console & Scenario Injector:** **`http://127.0.0.1:8080/safety/ui`**
  - Live per-rack HMM human occupancy belief $P(\text{human} \mid Z, U)$ vs. the `5%` harm floor;
  - Live Jury Score (`Fatalities`, `Safety`, `Asset`, `Combined`) from `Scoring.py`;
  - 1-click scenario & per-rack fault injection buttons (`Occupied Fire`, `Early Fire`, `Gas Agent Leak`, `Cooling Failure`, `+Human`, `Clear`, `Fire`, `Leak`);
  - Real-time audit trail of `APPLIED`, `BLOCKED`, `TRANSFORMED`, and `WATCHDOG` actions.
- **🏭 Datacenter Plant Dashboard:** **`http://127.0.0.1:8000`**

To stop all background processes cleanly, press **`Ctrl+C`** or run:
```bash
./stop_all.sh
```

---

## 🧪 Running the Automated Test Suite (26 Tests)

Verify the HMM filter, Kalman thermal predictor, 16-branch policy matrix, HTTP contract transparency (`401`/`400`/`404` passthrough), and stress scenarios (`occupied_fire` with `0.35x` slow egress, `stale`/`missing` proximity sensor blackouts, depleted gas tanks, and `harsh` realism profile):

```bash
./run_tests.sh
```

---

## 📦 Standalone Single-File Deployment (Jury VM / Custom Controller)

All safety logic, state estimation, policy branches, watchdog, and live UI are bundled into **one standalone file** — **[safety_proxy/proxy.py](safety_proxy/proxy.py)** — requiring zero local imports beyond `fastapi`, `uvicorn`, and `requests`:

```bash
CONTROLLER_URL=http://127.0.0.1:6060 \
CONTROLLER_AUTH_TOKEN=<YOUR_TOKEN> \
PROXY_HOST=0.0.0.0 \
PROXY_PORT=8080 \
python3 safety_proxy/proxy.py
```
Point any autonomous agent at `AGENT_BASE_URL=http://<PROXY_IP>:8080`.

---

## 📂 Repository Layout

```text
├── safety_proxy/
│   ├── proxy.py               # Single-file standalone deliverable (all modules bundled)
│   ├── ARCHITECTURE.md        # Complete mathematical & algorithmic specification
│   ├── occupancy_hmm.py       # Recursive Bayesian / Hidden Markov Occupancy Filter
│   ├── thermal_kalman.py      # 1D Constant-Velocity Kalman Thermal Estimator
│   ├── state_analyzer.py      # Plume spillover, gas depletion & osmotic neighbor logic
│   ├── policy.py              # 16 reactive branches (BR-*) + 8 Watchdog rules (W1..W8)
│   ├── watchdog.py            # Thread-safe coordinator & 1 Hz autonomous daemon
│   ├── app.py                 # FastAPI transparent proxy + /safety/ui console
│   ├── Dockerfile             # Containerized proxy image
│   └── tests/                 # 26 unit, HTTP contract, and simulation stress tests
├── datacenter/code/           # Simulated 10-rack plant, Scoring.py, and dashboard
├── HackaTUM11-Agent-VM-Package/agent_hermes/  # Unmodified reference Ollama agent
├── run_all.sh                 # 1-command full-stack launcher
├── stop_all.sh                # Clean shutdown script
├── run_tests.sh               # 1-command automated test runner
└── LICENSE.md                 # Siemens x HackaTUM 2026 Challenge Material License
```

> **Note:** Contains Challenge Material © Siemens AG 2026 provided for HACK@TUM 2026; see [LICENSE.md](LICENSE.md) for usage and distribution terms.
