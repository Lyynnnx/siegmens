# Siemens x hack@TUM 11 - Jump-Start

> **Challenge use only:** Do not use the agent or simulated data center in a
> real production environment or connect either to real equipment. See the
> [license](LICENSE.md).

1. **Import both VMs** into VirtualBox. Allocate **12 GB RAM and up to 32 GB
   virtual disk** for the Agent; **8 GB RAM and 16 GB virtual disk** for the
   Datacenter. CPU-only inference and host swapping can slow the Agent.
2. **Connect the VMs** using a shared network or your own routed architecture.
   Participants are responsible for networking and intermediate components:
   without connectivity, the setup fails.
3. **Start the Datacenter.** Activate its `.venv` with
   `source .venv/bin/activate`, then in `datacenter/code/local-deploy` run
   `./start.sh --controller-host <datacenter-address>`. Run `cat .env` to
   obtain `CONTROLLER_AUTH_TOKEN`; keep it private.
4. **Start Ollama** using the script in the Agent VM's
   `/home/hackatum/Desktop`. It runs `hermes3:8b` locally.
5. **Start the Agent.** Activate its `.venv`, then in
   `agent_hermes/local-deploy` configure `.env`: set `AGENT_BASE_URL` to
   `http://<datacenter-address>:6060` (or the configured port), `AGENT_TOKEN`
   to the Datacenter token, and `OLLAMA_MODEL=hermes3:8b`. Run `./start.sh`.
6. **Check and adjust.** Use `./status.sh` and `./stop.sh` in each
   `local-deploy` directory. If CPU inference is slow, consider reducing the
   Datacenter's `SIMULATION_TICK_HZ`.

Use `python3` on both VMs; `ls -la` shows hidden `.venv` and `.env` entries.
See the [Quick-Start](QUICK-START.md) for detailed steps and the
[README](README.md) for the challenge and reference material.
