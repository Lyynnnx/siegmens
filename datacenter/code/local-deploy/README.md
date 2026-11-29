# local-deploy

> **Challenge use only:** Do not use the simulated data center or agent in
> any real production environment or connect them to real equipment. See the
> [challenge material license](../../../LICENSE.md).

Run the controller and the dashboard directly on this machine, without
Docker. This is the quickest way to evaluate changes locally: no containers,
no compose file, no `team_id.txt`. For the full multi-container deployment
(sensor containers, the `10.<team>.0.0/16` network), use
[`../docker-deploy/`](../docker-deploy/) instead; see the main
[README](../../../README.md) for both paths and the authentication model.

## What these scripts do

| Script | Purpose |
|---|---|
| `start.ps1` / `start.sh` | Install missing dependencies, create/reuse a token, start the controller and the dashboard as background processes, wait for both to answer, print a summary with the URLs to open. |
| `status.ps1` / `status.sh` | Report whether each process is running (PID) and reachable (HTTP), print the URLs to open, and list the current run's log files. Makes no changes. |
| `stop.ps1` / `stop.sh` | Stop both processes by their recorded PID. Safe to run if one or both are already stopped. Logs are kept. |
| `ensure_env.py` | Create `local-deploy/.env` with a random `CONTROLLER_AUTH_TOKEN` the first time, or validate an existing one. Called automatically by `start.*`; also runnable on its own. |

Everything these scripts create — `.env`, `*.pid`, `logs/` — is local to this
folder, git-ignored, and excluded from the Docker build context (see
`../.dockerignore`).

### Sensors and actuators are not spawned as separate processes

This deliberately starts only the controller and the dashboard:

- **Actuators never have their own process**, in Docker or locally: there is
  no actuator container at all. They are purely virtual state inside the
  controller, driven by `POST /actuator/<name>/command`.
- **Sensors *can* run as separate per-device HTTP processes** — that's what
  `../sensor_app.py` and `../docker-deploy/` are for (one container per
  sensor of the default types: `temperature`, `smoke`, `oxygen`, `proximity`,
  80 containers by default, 200 with `SENSOR_CONTAINER_TYPES=all`). These
  scripts don't start any of them. Every sensor instead stays a virtual
  device inside the controller (`controller/Discovery.py`'s documented
  fallback for unreachable sensor nodes), which is sufficient for ticking,
  evaluating, scoring and the dashboard — i.e. everything these scripts are
  for. If you need the actual per-sensor REST API (`GET /sensor/<type>/read`
  reachable as its own HTTP service, fault injection against a specific
  container, etc.), use `../docker-deploy/` instead.

## Usage

```powershell
# Windows PowerShell
cd datacenter/code/local-deploy
./start.ps1
./status.ps1
./stop.ps1
```

```bash
# Linux / macOS
cd datacenter/code/local-deploy
./start.sh
./status.sh
./stop.sh
```

### Log level

```powershell
./start.ps1 -LogLevel WARN      # DEBUG | INFO (default) | WARN | ERROR | CRITICAL
```

```bash
./start.sh --log-level WARN     # DEBUG | INFO (default) | WARN | ERROR | CRITICAL
```

`DEBUG` shows the per-tick `[World]` decision-trace logs (ignition rolls,
occupancy rolls, fire-phase decisions), which otherwise dominate the
controller log at 1 Hz; `INFO` (the default) and above never show them. The
structured world events themselves (ignitions, phase changes, arrivals) are
always available via `GET /simulation/events` and the dashboard regardless
of this level -- `CONTROLLER_LOG_LEVEL` only controls the console/file
trace, not what is recorded. The flag/parameter takes priority over the
environment variable if both are given.
This level only affects the world/simulation log (`controller.out.log`);
the HTTP access log is a fully independent stream controlled by
`CONTROLLER_ACCESS_LOG_LEVEL` (default `WARN`, so it stays off unless you
raise it) and lands in `controller.err.log` — raising `-LogLevel` to see
more `[World]` detail never floods you with HTTP GET/POST lines too.
The controller's guardrail audit log is written to the same run folder as
`controller.out.log`/`controller.err.log` as `controller.guardrail.log`.

### Challenge mode

```powershell
./start.ps1 -ChallengeMode off   # on (default) | off
```

```bash
./start.sh --challenge-mode off  # on (default) | off
```

Default **on**: disables the controller's own life-safety guardrails
(GR-01..GR-13, via `SIMULATION_GUARDRAILS_ENABLED=0`), so a command that
would normally be blocked has its real consequence in the simulation instead
of being intercepted — see
[`factory_model.md` §7.2](../../../docs/specification/factory_model.md) for
why. `off` leaves the floor enabled. Always logged, both to the console and
in the final summary banner. `stop.ps1`/`stop.sh` accept the same flag for
symmetry, but it has no effect there — stopping does not change a running
controller's guardrail state.

### Controller and dashboard host and port

```powershell
./start.ps1 -ControllerHost 0.0.0.0 -ControllerPort 7000
```

```bash
./start.sh --controller-host 0.0.0.0 --controller-port 7000
```

Default `127.2.0.0` / `6060` for the controller, `127.1.0.0` / `8000` for the
dashboard (`DASHBOARD_HOST`/`DASHBOARD_PORT`, env-var only, no CLI flag).
Each service's own Flask/uvicorn dev server now actually binds the host it
is given — this is also where the dashboard and this script's own health
check look for the controller. The two defaults are distinct specific
loopback addresses (not `0.0.0.0`/`127.0.0.1`) so the controller and
dashboard each own a separate address even though both are local-only; pass
`0.0.0.0` yourself (as in the example above) to accept every interface
instead. Do not use port 6000 for the controller: Chromium-based browsers
hard-block it (see the port note in each script's header comment).

### Already running?

Both scripts refuse to start a second instance: they check `controller.pid`
and `dashboard.pid` for a live process (as before), and now independently
check whether `CONTROLLER_HOST:CONTROLLER_PORT`/`DASHBOARD_HOST:DASHBOARD_PORT`
already has anything listening on it at all — including an earlier run this
script lost track of (for example a prior instance that was never stopped
through `stop.*`). In both cases it is a hard `exit 1` with a clear reason:
running `start.*` back-to-back without stopping the previous instance is
refused, not silently shadowed.

Other optional environment overrides, set before calling `start.*` (see the
header comment in each script for the full list):

```bash
SIMULATION_REALISM_PROFILE=harsh ./start.sh   # conservative | realistic | harsh
DASHBOARD_PORT=8080 ./start.sh                # default 8000
SIMULATION_TICK_HZ=0 ./start.sh               # 0 = tick only via POST /simulation/tick
SIMULATION_TIME_SCALE=1 ./start.sh            # default 5 (ticks per simulated second); 1 = pre-slowdown pace
```

## Where things end up

```
local-deploy/
├── .env                      # CONTROLLER_AUTH_TOKEN (generated once; git-ignored; never commit it)
├── controller.pid            # PID of the running controller, written by start.*
├── dashboard.pid             # PID of the running dashboard, written by start.*
└── logs/
    ├── .current-run           # points status.* at the most recent run-*/ folder
    ├── run-20260411-143200/    # one folder per start.* invocation (yyyyMMdd-HHmmss)
    │   ├── controller.out.log  # controller stdout (access/info/[World] logs per log level)
    │   ├── controller.err.log  # controller stderr (startup errors, tracebacks)
    │   ├── controller.guardrail.log  # JSONL guardrail audit log from controller commands
    │   ├── dashboard.out.log   # dashboard (uvicorn) stdout
    │   └── dashboard.err.log   # dashboard (uvicorn) stderr
    └── run-20260411-150112/    # ... one per run, nothing is ever auto-deleted
        └── ...
```

Every `start.*` creates a fresh `run-<timestamp>/` folder and never touches
older ones — delete or archive any `run-*/` folder whenever you like, there is
no cleanup or rotation logic to fight. `status.*` always reports on the most
recent run.

Tail the current run's controller log while the simulation runs:

```powershell
./status.ps1   # prints the exact path for this run
Get-Content -Wait local-deploy/logs/run-<timestamp>/controller.out.log
```

```bash
./status.sh   # prints the exact path for this run
tail -f local-deploy/logs/run-<timestamp>/controller.out.log
```

## Endpoints once running

| Service | URL | Auth |
|---|---|---|
| Controller | `http://127.2.0.0:6060` | `Authorization: Bearer <token from .env>` (except `/health`) |
| Dashboard  | `http://127.1.0.0:8000` | none of its own — anyone who can reach the port sees the controller state it fetches with its token |

```bash
TOKEN=$(grep CONTROLLER_AUTH_TOKEN local-deploy/.env | cut -d= -f2)
curl -s http://127.2.0.0:6060/health
curl -s -H "Authorization: Bearer $TOKEN" http://127.2.0.0:6060/capabilities | jq
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"seed": 42, "duration_ticks": 120}' http://127.2.0.0:6060/run/start | jq
curl -s -H "Authorization: Bearer $TOKEN" http://127.2.0.0:6060/evaluation/score | jq
```

## Notes and limitations

- **Controller port defaults to 6060, not Docker's 6000.** The Docker
  deployment always uses 6000 (started via `gunicorn`). This script instead
  runs `controlller_app.py`'s Flask dev server directly and defaults its
  `CONTROLLER_PORT` to 6060, because Chromium-based browsers (Chrome, Edge,
  Opera) hard-block any page's JavaScript from connecting to port 6000 at
  all (`net::ERR_UNSAFE_PORT`; historically an X11 port) — no CORS
  configuration can work around that, it's enforced by the browser itself.
  This would otherwise break the dashboard's "Controller connection" dialog.
  Override `CONTROLLER_PORT` if you need a different port; just not 6000.
- **Single worker, by design.** The simulated world is in-process state
  advanced by a background clock thread; `controlller_app.py` refuses to
  start with more than one worker. These scripts never ask for more than one.
- **Not for the competition network.** This is a plain HTTP dev server with
  no TLS, meant for local iteration only. Use `../docker-deploy/` for the real
  team network and sensor containers.
- **Restarting:** `start.*` refuses to start a service that already has a
  live PID; run `stop.*` first. If you edit `.env` (e.g. to set your own
  token) while the controller is already running, it keeps using the token
  it started with -- restart with `stop.*` then `start.*` to pick up the
  change. Both `KEY=value` and `KEY="value"` (quoted) lines in `.env` work;
  quotes are stripped before the value reaches the process.
- **Skipping the dependency check:** `./start.ps1 -SkipInstall` or
  `./start.sh --skip-install` (or `SKIP_INSTALL=1`) skip the
  flask/fastapi/uvicorn/requests import check if you already know they're
  installed.
<!-- CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=659a59db913e923304c44949260084be19f35a9f26187f961050bcdbe213f7ef7eafef89d7771e173c7e3b2c539ba8e0eaf7bd621481b74ad8d09d4f39b1396b sig=r/L1eu6Nudaw+IERQX2+csGj6W/8dIJgaSsPnYlbnSbsvn5vVBBj7yPk/BSvvZYn2RQMEDzM5S5ixiRtC3sdZfl10Qm4bAF/ex+cqlyjVF/AyRti7EyHjfmybvuJWWvF0wSyCd6lW6tdmPNgoAmRsZTLsY1vWw1mILpsSnmdw74080pS9Z5vLpIvKuMfDHbh6BqB/kkWxY+0K7KsqMpq60u15jjfngOn1EeDMfGs5iUg0RZt4DoY8W03juqdwwghSDbxey72neoCMWzAgrgGuc1bq4t+97I2A/397GQW8qprvLDbDN3HvU3Bpqql1B1DFXt2ollU+ijF+fnc/YL3iHnDKLG/Xf5ROMDlF2338GfZghzUb4isJamP3NEeGMLpF0zoFoU70SWN6Mt2AJ2nvUqfb3jofRAtHDnRcT8W0aoSz8JHEK+huqcmxCQBhf4w5TncTXAC4mSaR1sdDKydM6jxKfvAQRs/aGsLqY20wsfJlD/uAZp4QCRb8QrBpJ2Fg1WN3uUR5uSCZEiHbE8g8PISe5QZAE2yIYMZokW9LpCX+7ccwU46yXTJM1Q2m41ys1JKi7doHldPnSx4wdofesfvafXYqQznYN5nxnW7j1AvbJzVrcomKnRLIl2B9kfpRAH6iBSE24Xgm1kaKl7cgdCfFh+6j22w1UXfa9bi8qM+gpe8QcYgnCs+gV/mKkz+o/FHRnEKH/NhiOB9XCcdLN6vlWikaK7itX9HD+iNaEwAHnH9DY2nd+jqxnNO0beSiBQEwnyb/ftA1n3g6xvr0mUi7x1e6YXTpeoJBD6+lr37foGdxIbV9eKf9AMb4CvRsc0B5EcQSZ/6H1m2oDxtkcsT+lR2ZDLn5qYvQJNMK6nwQJQDSw4Tdwgqa+/YnFNDNYzBQ5HTUo6Hgfl0iygsqHVa1fJ8HnookDpXlsT+dGKj15OODmzwySTjkpTfxfLIpocFvD0EdVhJFBf3o5i6UNN1TfQyq7TuPdT5KHTBPiPBOwCel+T3YBtnEX4+OwrypMeBK56c/3E6OiHYx1oPaaH10GOlJJ9T7wXKGPjbgBEXQAh5hKCUuoB+ViyGiFaJX984FEoyqrDo/dfHbuLTiEigPX3/cQ1JUYL1aUmP9cVxWXjtLoFD4O3jv4/oePKR3YX6J8UNLII861EbzO3ezFyhvvSvhEWI2s0R+dYWX7yeGrS6OHGJC9lotjoEbcHf6d4ktXmHkDx3OFKkYHjTwWd2UHG6WQK+eTvZBLocVOo+SGzDf9F07mY+H7PQLhFwdqup8MiMj8kU9DRiXRsVMz6puwIzTFzFSjVjUctdVGMRDiamjymIDI9d0LbtHsUwMkXLEEhaVUltcmbBJtv63Q== -->
