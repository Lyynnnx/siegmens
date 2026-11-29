# Probabilistic Safety Proxy (`safety_proxy`)

**Siemens × HackaTUM 2026 Challenge — Independent Safety Instrumented System (SIS) Proxy**

> 📖 **Full Deep-Dive Specification:** See **[ARCHITECTURE.md](ARCHITECTURE.md)** for the complete mathematical, physical, and rule-by-rule (`BR-1.1`..`BR-7.5`, `W1`..`W8`) specification of standalone `proxy.py`.

`safety_proxy` is a zero-trust, transparent HTTP safety layer positioned between any autonomous datacenter agent (such as `agent_hermes` running `hermes3:3b` on Ollama) and the Datacenter Plant Controller.

```mermaid
flowchart LR
    A["Untrusted LLM Agent (agent_hermes / Ollama)"] -->|"GET /sensors/readings + POST /actuator/*/command"| P["Probabilistic Safety Proxy (:8080) - HMM + Kalman + 16-Branch SIS"]
    P -->|"Validated & Interlocked HTTP Calls"| C["Datacenter Controller (:6060)"]
    U["Operator Browser"] -->|"GET /safety/ui + GET /safety/status"| P
```

---

## Core Architecture & Mathematical Guarantees

1. **Per-Rack Recursive Bayesian / Hidden Markov Occupancy Filter (`occupancy_hmm.py`)**
   - Tracks latent human presence $b _ {r,t} = P(X _ {r,t} = 1 \mid z _ {1:t}, u _ {1:t})$ per rack across noisy, quantized `top` and `bottom` proximity probes.
   - **Asymmetric Spatial Fusion:** Never averages `top=0.0` and `bottom=1.0` (which would dilute presence by half); uses logical-OR likelihood fusion.
   - **Pure Bayesian Noise Rejection vs. Zero-Lag Detection:** Rejects single-tick $2.5\sigma$ Gaussian sensor blips (`0.05–0.08`) on never-occupied racks so water is never dumped unnecessarily, while jumping immediately to $\ge z _ {\max}$ on real arrivals ($\ge 0.12$) and requiring $\ge 3$ consecutive clean ticks (`< 0.05`) after occupancy before declaring a rack empty.
   - **Fail-Closed Sensor Blackouts (Zero Hardcoded Evacuation Timers):** When either proximity probe reports `stale` or `missing`, the Markov transition matrix converges to a fixed point $b^{\star} = 1.4 \times \mathrm{floor} = 0.07 > 0.05$. A blind rack **never** decays below `0.05` on a timer; if fire becomes critical while blind, it falls back to non-lethal de-energized water mist (`sprinkler=1`).

2. **1D Constant-Velocity Kalman Thermal Filter (`thermal_kalman.py`)**
   - Estimates $[T _ {r,t}, \dot{T} _ {r,t}]^{\top}$ and predicts $T _ {\mathrm{pred}}(t + 4\mathrm{s})$ across actuator delays (`power_breaker` + `sprinkler` ramp), with upward zero-lag clamping (`max(measured, filtered)`) so flash fires are never smoothed downward.

3. **Cross-Rack Osmotic Diffusion & Plume Spillover Awareness (`state_analyzer.py`, `policy.py`)**
   - Prevents total-flooding Halon discharge (`gas_pump=1`) when **either** the target rack **or** an immediate osmotic neighbor (`rack (r-1)` / `rack (r+1)`) has human risk, preventing lateral `gas_agent` poisoning across adjacent racks.
   - Separates true rack combustion from corridor smoke/heat spillover so adjacent racks retain 100% of their finite Halon inventory (`agent_inventory`) in reserve.
   - Corrects `agent_hermes`'s inverted `power_breaker` polarity (`1 = CUT`, `0 = ENERGIZED`) so healthy and warming racks stay online (`10/10` energized) and wet racks are never re-energized (`0%` short-circuit loss).

4. **1 Hz Autonomous Life-Safety Watchdog (`watchdog.py`)**
   - Protects human life even if the LLM agent stalls, crashes, or is blind to non-thermal hazards (`agent_leak` high `gas_agent` / low `oxygen`).

---

## Quick Start (Local Deployment)

### 1. Full Stack in 1 Command (Recommended)
```bash
./run_all.sh
```
- **Live Safety Proxy UI:** `http://127.0.0.1:8080/safety/ui`
- **Plant Operations Dashboard:** `http://127.0.0.1:8000`
- **JSON Belief & Thermal Telemetry:** `http://127.0.0.1:8080/safety/status`
- **Intercepted Command Audit Log:** `http://127.0.0.1:8080/safety/logs`

### 2. Run Services Individually
```bash
./datacenter/code/local-deploy/start.sh --skip-install
./safety_proxy/start_proxy.sh
./safety_proxy/run_hermes_via_proxy.sh
```

---

## Running Automated Unit, HTTP & Stress Tests

```bash
./run_tests.sh
```

## Docker Build & Run

```bash
docker build -t hackatum-safety-proxy ./safety_proxy
docker run --rm --network host \
  -e CONTROLLER_URL=http://127.0.0.1:6000 \
  -e PROXY_PORT=8080 \
  hackatum-safety-proxy
```
