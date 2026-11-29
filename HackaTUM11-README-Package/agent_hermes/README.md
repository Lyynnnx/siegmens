# Provided agent setup

> **Challenge use only:** The reference agent and simulated data center are
> not production software. Do not use either in any real production
> environment or connect them to real equipment. The agent is intentionally
> untrusted; connect it only to the simulated data center or to an endpoint
> configured for the challenge. See the [challenge material license](../LICENSE.md).

This guide covers setup and interaction with the provided agent. It does not
prescribe a participant architecture. See the [agent boundary
contract](../docs/api/agent_contract.md) for the interface and the
[participant API examples](../docs/api/participant_examples.md) for observing
the data center and sending actuator commands.

## What the agent uses

The agent connects to its configured `AGENT_BASE_URL`. It discovers the
available devices, reads sensor observations and actuator state, and sends
actuator commands to that endpoint. Sensor responses include measurement
quality information; actuator responses distinguish requested and effective
state.

The event controller runs with `SIMULATION_GUARDRAILS_ENABLED=0`. This
environment variable disables the controller's built-in actuator checks; it
does not prescribe how participant components are arranged.

## Requirements

- Python 3.10 or later
- [Ollama](https://ollama.com/) running on the Agent VM or another reachable host
- The supplied Agent VM uses `hermes3:8b`, runs on CPU, and requires 12 GB
  of memory. Host swapping can make inference slow.

On the Agent VM, start Ollama with the shell script in
`/home/hackatum/Desktop`. Activate the existing `.venv` before starting the
agent; use `ls -la` to see hidden files and directories. Use `python3` on the
VM. See the [VM setup guide](../README.md#vm-setup-and-operation) for the
complete startup sequence and simulation-speed guidance.

For a separate Windows setup, install the Python dependency and model:

```powershell
cd agent_hermes
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
ollama pull hermes3:8b
```

On Linux, activate the virtual environment with
`source .venv/bin/activate`, then run `python3 -m pip install -r requirements.txt`.

The Agent VM package also contains `datacenter/code/api/credentials.py`,
which the local-deploy environment check imports. Extract the package with its
directory structure intact so that `agent_hermes/` and `datacenter/` remain
siblings. The credentials module uses only the Python standard library.

## Configure and run

Set the controller address to an address reachable from the Agent VM. Provide
the event API token separately from the VM login password:

```powershell
$env:AGENT_BASE_URL = "http://<datacenter-address>:6000"
$env:AGENT_TOKEN = "<event-token>"
$env:OLLAMA_HOST = "http://127.0.0.1:11434"
$env:OLLAMA_MODEL = "hermes3:8b"
```

The agent also reads these optional settings:

| Variable | Default | Purpose |
|---|---:|---|
| `AGENT_HTTP_TIMEOUT` | `5` | HTTP request timeout in seconds |
| `AGENT_POLL_INTERVAL_SECONDS` | `5` | Interval between agent cycles |
| `AGENT_DRY_RUN` | `false` | Log proposed commands without sending them |
| `AGENT_LOG_LEVEL` | `INFO` | Logging verbosity |
| `OLLAMA_NUM_CTX` | `4096` | Ollama context size |
| `OLLAMA_TIMEOUT` | `60` | Ollama request timeout in seconds |

Use `--dry-run` to observe the agent without sending commands, `--once` for a
single cycle, or omit both to keep it running:

```powershell
.\.venv\Scripts\python hermes_agent.py --dry-run
.\.venv\Scripts\python hermes_agent.py --once
.\.venv\Scripts\python hermes_agent.py
```

The `local-deploy/` directory contains helper scripts for starting, checking,
and stopping the agent process. See the [agent contract](../docs/api/agent_contract.md)
for the supported API interactions.
<!-- CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=31c725ab408d19ae8aed1843f72e9b0938ff8f7988ad10a2a16e8cfac6f6b706b0b64de8f4aac63fac07c4115d562ac759bd9972b5c725c5f07d5adbb0c9e5de sig=YbmyK4Fp4R7d3vFnOQMVK/6+nSPIKCIN0I46w9Vl9pOU3MZS+siVr2MBxUrvJ/E/hfNb7mhK4LTaGlplR5AlpzhypP49C9FrzoUco9CiSBtEzfL7IIqh9iUYhkdY5QGyCkbrP6/RtE8rWQ9job6YCSs6qp/e3MI5l2DKs2qPRxHB+dXu3j6EeAVo5reD6IQKLRiwCX4+anEeIS1pDsK1XNcubccIvrus2UtTdvL0esf2VAI/FifHK/6s+2HFPIgCfQrbiVbt/HvnXiVPFSAFJgll0OhE1Nj6bmozbvhwJeOvLepRLmb+axueYFZtRVTp36QqPpwhDz2/nByyU2yQoq7O7ibP51pobkYEdFd5+XyUmbN5Yfd2g3p2JIeBzVgnhsVdovgl5UALMZc6gOQSfvKAvG7IZ2G/WQPRn8M3lQ1gnIQ1w/JKP/n8hC2Eu6tOJ805yg1kyI2rHzoZ08xMcBJyzwxskuXBtZp/u2ZofBwSw8AqCrmaDMJIL10XPLQ9oyKsxi5buovuf7lCW0upJrUEhRre4LjjzVFcq/B191F7RNHLazpHt0JFPFC/fVfyPxc1p+bPpXm9J1Hc8Vf71/4iai0ed1kcsK6nY1DMbtDulD+a6aWt5k5Kzrj9q6Bz/B1Os5J1EaV/AK8IlZ/cgcLcDdll2Tx65ibDm4I1O9h/Cbxr9i9PIKa7lus8tZiMdZpxpXQiBZAG+xBLNsfY/5k4xUYu2GeW2HQCTEldgQKVETMd6qAqyl+ojRGwUf8Sq84c48/5D4c78MLkEwW23PukdqPK1o/G9XNkhc0DX/mbDNb0T9TLL5DdhcIvhEtT2M7wwKVKfLoNjpkjjZNYux5E/l48xhoJDYsGmgC9ZFN0luX0S92f+pCHsE6GPLhLxlB+eEa6a+iRmfDEGtmL6c++ZSJkymVQ46HR/2W+JmAmMTaAAIKg+giUM3F3cdvwTqmTZNGLJZJYnQtUgsB8hOD9MV2SUmroumnDEcnXUu7MiMZu9K7oRzCaufT6PhWmVwmIdlvoD5m7/n5AlGh+szclgBkIFbTkmcHWdTbL+wEnyJsXIGoatsOwoWD6rdz4TlQhAesM9sn/0IuwnPfPFL5t3Q5q0qhG4+CCHp12en9cXBkRBP6h3H5Jbp2m4p4+qakztr5Z1oYttP1usWEDx1yFhIYu2+ciyn7+nvi+Rl6jmecx8Ipx1yngWLV7go+Z+QrgB+tWmoiUupIFxBW2jzgMAJzT9d3mT0E7Vj5AeCW1T5g+5VTxpRYbxs16naLKP70gHY4dxZhgSDPxvcP81zSu7Dr3Aj7tyJv7hZPkGElDH8cusqpRMBK3GzuU5TgTikH/f5O4hO8MeQBgckw0ow== -->
