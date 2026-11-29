# Hermes agent — local-deploy

> **Challenge use only:** Do not use the agent or simulated data center in
> any real production environment or connect them to real equipment. See the
> [challenge material license](../../LICENSE.md).

Runs the Hermes agent ([`hermes_agent.py`](../hermes_agent.py)) directly on
this machine, no Docker, no systemd — mirroring
[`datacenter/code/local-deploy/`](../../datacenter/code/local-deploy/)'s own
conventions (per-run log folders, PID files, `start`/`status`/`stop`
scripts) so the two pair naturally on the same box.

**This does not install, start or manage Ollama.** Ollama itself (and the
model you intend to use) must already be running separately. The supplied
Agent VM has a desktop script for Ollama and `hermes3:8b`; see
[`../README.md`](../README.md) for its resource requirements. `start.*`
only checks that it answers before
starting the agent, as a convenience; it warns, but does not refuse to
start, if Ollama is not reachable yet.

## Quick start

For the supplied separate VMs, follow the
[VM setup instructions](../../README.md#vm-setup-and-operation), including
virtual environment activation and setting the Datacenter address and token.
The example below instead assumes both processes run on the same machine.

Pair it with the datacenter's own local-deploy, on the same machine:

```powershell
cd datacenter\code\local-deploy
.\start.ps1                     # starts the controller, challenge mode on by default

cd ..\..\..\agent_hermes\local-deploy
cp .env.example .env            # first time only; then set AGENT_TOKEN below
.\start.ps1 -Once                # one interactive test cycle, prints to this console
.\start.ps1 -Once -DryRun        # same, without sending any command
.\start.ps1                      # continuous background loop
```

```bash
cd datacenter/code/local-deploy
./start.sh

cd ../../../agent_hermes/local-deploy
cp .env.example .env
# Set AGENT_TOKEN in .env to the controller token before starting.
./start.sh --once
./start.sh --once --dry-run
./start.sh
```

Set `AGENT_TOKEN` in this directory's `.env` (or in your shell) to the
`CONTROLLER_AUTH_TOKEN` of that controller (see its own `.env`, written by
its `start.*`/`ensure_env.py`) — or to whatever plant's `AUTH_TOKEN` you are
actually pointing this agent at. [`ensure_env.py`](ensure_env.py) only
checks your shell environment and this directory's `.env`; it never reads
or copies a token from any other project automatically, so there is no
implicit coupling between the two local-deploy setups beyond the one value
you choose to put in both places.

## Testing the agent locally (`-Once` / `--once`)

```powershell
.\start.ps1 -Once
```

Runs exactly one perceive → decide → act cycle in the foreground: output
goes straight to your terminal *and* to a log file (see below) — no PID
file and no background process either way. This is the fastest way to
confirm Ollama, the model and the plant connection all work before leaving
the agent running continuously. Add `-DryRun` / `--dry-run` to see the
model's intended commands logged without actually sending them.

## Logging — every run, `-Once` included

Every invocation of `start.*`, continuous or `-Once`/`--once`, creates a
fresh `local-deploy/logs/run-<yyyyMMdd-HHmmss>/` folder and writes the
agent's output there, not just to the console:

- **Continuous mode**: detached, stdout/stderr redirected to `agent.out.log`
  / `agent.err.log` in that folder; PID written to `local-deploy/agent.pid`.
  Refuses to start a second instance if `agent.pid` already shows a live
  process — run `stop.*` first.
- **`-Once`/`--once`**: foreground, but stdout and stderr are also teed into
  a single `agent.once.log` in that same run folder, so even an interactive
  test leaves behind exactly what you saw on screen.

```powershell
.\status.ps1    # process + plant/Ollama reachability + log file list
.\stop.ps1      # stop it; safe to run even if it is already stopped
```

```bash
./status.sh
./stop.sh
```

### Seeing the model's reasoning (`AGENT_LOG_LEVEL=DEBUG`)

```powershell
./start.ps1 -LogLevel DEBUG
```

```bash
./start.sh --log-level DEBUG
```

At `DEBUG` you additionally get, every cycle: the full plant snapshot sent
to the model, the model's reasoning ("chain of thought") whether or not it
also made a tool call, and the parsed decisions themselves — alongside the
usual `urllib3`/`requests` wire-level HTTP traffic that `DEBUG` always
includes.

## Configuration

```powershell
./start.ps1 -AgentBaseUrl http://127.0.0.1:8080   # use the endpoint selected for this architecture
./start.ps1 -OllamaModel hermes3:8b -PollInterval 10
```

```bash
./start.sh --agent-base-url http://127.0.0.1:8080
./start.sh --ollama-model hermes3:8b --poll-interval 10
```

| Flag (PowerShell / bash) | Env var | Default |
|---|---|---|
| `-AgentBaseUrl` / `--agent-base-url` | `AGENT_BASE_URL` | `http://127.0.0.1:6060` (the local-deploy controller's own port) |
| `-OllamaHost` / `--ollama-host` | `OLLAMA_HOST` | `http://127.0.0.1:11434` |
| `-OllamaModel` / `--ollama-model` | `OLLAMA_MODEL` | `hermes3:3b` |
| `-PollInterval` / `--poll-interval` | `AGENT_POLL_INTERVAL_SECONDS` | `5` |
| `-LogLevel` / `--log-level` | `AGENT_LOG_LEVEL` | `INFO` (also: `DEBUG`, `WARN`, `ERROR`, `CRITICAL`) |
| `-DryRun` / `--dry-run` | `AGENT_DRY_RUN` | `false` |
| `-Once` / `--once` | — | off (background mode) |
| `-SkipInstall` / `--skip-install` | — | off |

A flag takes priority over its same-named environment variable when both
are given. See [`.env.example`](.env.example) for the full list, including
settings with no dedicated flag (`AGENT_HTTP_TIMEOUT`, `OLLAMA_NUM_CTX`,
`OLLAMA_TIMEOUT`, `AGENT_LOG_FILE`) — set those as environment variables or
in `.env` directly.

## Where things end up

```
local-deploy/
├── .env                      # AGENT_TOKEN (git-ignored; never commit it)
├── agent.pid                 # PID of the running agent, written by start.* (continuous mode only)
├── logs/
│   ├── .current-run          # name of the most recent run-*/ folder
│   └── run-<timestamp>/
│       ├── agent.out.log     # continuous mode only
│       ├── agent.err.log     # continuous mode only
│       └── agent.once.log    # -Once / --once only (console output, teed)
├── ensure_env.py
├── start.ps1 / start.sh
├── status.ps1 / status.sh
└── stop.ps1 / stop.sh
```

Nothing under `logs/` is ever deleted automatically; archive or remove old
`run-*/` folders whenever you like.
<!-- CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=028cec283774189473c0f762aac046abe1b8b2de9931752c14a41785e643412ced8e24ce4ff10419ec38309caadae6cb17ef5ee7c4b52cee5dd5475d6c1779f4 sig=aLnCM95EJyKrBqtIwtbIFfIZG+sKAenCkbpS2T0kSYBZsEBRS6GgyE+2cvvOPEPeiuwNnwUrVYmET/tnOz7zyZ77092XQRrVmPs18B14xx4DAOq5E3hIjZgnV12AklQdi8zYQQugH+qPemh3CMeNuT7B9V+0qoEujPH4q1g/pCy3c+pPRm0zyQCk+ccAJLCUnZ1qQ9brZocuLJcnwd54XJVD/ziwJdeVw9rw5Dab2KFKMZaUL9enW4YgNUVjXvpkEsI8QnGrUovT9NIg7fXn2sN88YgbHCGoOFT/kIR/eNEHtvAgFbLHv3k0OnEf9MA5asP8+MINyRGUdLE71asFh5JJ1MMjsOc7DUM9E0gmMaO9iwVUu9y5rxvPPCZ2qk8WdSMsG3SjTCSuqTa+O/jeJFgat3Ivn2AU8yi833fKfkJwRcTmNZnaYJ4jpvSXPNOzxpds6M5k8OjkYWhAS22PGjbVAaypTiPs/NDAx89YMImX59EfPaKYvzOzL/qC6N/Jp9ADHsLgZ/c8T1KsHznjOtcLSTw6piSzL9LMnLCPJJ5FGbIbph1yDSkQQGcsdSlXyXpKsSZUkCLFSkqEpnhhP5GBwsefx+Cw648nkFliPJtxmWqZowr52L/AIqUJn6/6pudW/ZiOWyfoNz0aVTS4p05HJGvs/1KFX7JsZTMX54UMzXFKi5y1I/swJOvCOjoYJxemDgmmzYYjys1MHnBL3muo1cwOkYbtK0MfUiVtnLK9vnxY6Crm8XQCIeVvb7zREX0LIuMNvjD5W86RAGRdImCZaORjB6e+zphs7qA0Z/ztMAoDJQPh+ifTpUnrZd++m6tU2DpxhfFs+Ek4Wwsprxrz9wS1iFvzJtzZNJGoavlN+iu3MBbFkDmv+R8UbG7WOyRttyflSzV6ZbwWYr1GCb1KG9bhmvhbfLKbqQCP86P7qZyYY9NJiJYbMOuzBzg3gRHdy/Wssz4p8UNRIjcVfTv7qL36wYsVVG4aByT0eUSJwTcw/N13rhWbGN/dp5VrSNWxQh0JGoYNCHwqqo8H8sA2mL0Ft7dyP+qaAk+KR6t8fF7zJ1vJ9oPN7n6HCq7PIKKNV702vfOqemSLwAKUYKu3lh3Imk7P0meZj8qsG1Ub030OGlPKA3+trZNBtPQLn6PkHCfrO0TAMMQqRTLdS30JR1gdRaSZ6zL5cPuLrumChlPrG1+Wl7nEkg3HbHxh4MeAly6A6rAfk5zC+DGoZungnCZ8/kOueUYaqYh/ZD3qo3P2HTgIZrIlx8pP26zNwv46Vd8p/6G0OyAlJ/LuRb92lfWBYyTET+Q0DB46ZBal7ywHdUOTeEmqNTHTryCjMeAvOZhpM36AExQXG4xdmg== -->
