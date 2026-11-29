# Siemens x hack@TUM 11 - Quick start

> **Challenge use only:** Do not use the agent or simulated data center in a
> real production environment or connect either to real equipment. See the
> [license](LICENSE.md).

## 1. Import and connect the VMs

1. Import and start the supplied Agent and Datacenter appliances in VirtualBox.
   Allocate 12 GB RAM and up to 32 GB virtual disk to the Agent VM, and
   8 GB RAM and 16 GB virtual disk to the Datacenter VM. The Agent uses
   CPU-only inference; host swapping can make it slow.
2. Configure networking so the Agent VM can reach the Datacenter VM. The
   default per-VM NAT settings do not provide a shared network. Use a shared
   Internal Network or NAT Network, or design your own routed architecture.
   Participants are responsible for networking and any intermediate
   components. Without connectivity, the setup will not work.
3. Find the Datacenter VM's shared-network address with `ip -br addr`. For a
   shared Internal Network, addresses can also be configured with the
   graphical network manager. See [VirtualBox networking](README.md#virtualbox-networking)
   for examples and routing considerations.

## 2. Start the Datacenter

1. On the Datacenter VM, open a terminal and navigate to the directory
   containing its `.venv`. Hidden files and directories are shown by `ls -la`.
   Activate the virtual environment:

   ```bash
   source .venv/bin/activate
   ```

   Use `python3`, not `python`, on both VMs.
2. Navigate to the installed `datacenter/code/local-deploy` directory. Start
   the Datacenter bound to its shared-network address, replacing the
   placeholder:

   ```bash
   ./start.sh --controller-host <datacenter-address>
   cat .env
   ```

   The script creates `CONTROLLER_AUTH_TOKEN` in `.env` if no token is
   configured. Copy its value securely for the Agent; do not commit it.
   The default controller port is `6060`. The startup output also shows the
   dashboard address. On the Datacenter VM, Firefox can be opened from
   QTerminal with `firefox &`.

## 3. Start the Agent

1. On the Agent VM, start the Ollama shell script in
   `/home/hackatum/Desktop`; it runs `hermes3:8b` locally.
2. In a terminal, navigate to the directory containing the Agent's `.venv`
   and activate it:

   ```bash
   source .venv/bin/activate
   ```

3. Navigate to `agent_hermes/local-deploy`. If `.env` does not exist, run
   `cp .env.example .env`. Edit the hidden `.env` file and set:

   ```text
   AGENT_BASE_URL=http://<datacenter-address>:6060
   AGENT_TOKEN=<the Datacenter CONTROLLER_AUTH_TOKEN>
   OLLAMA_HOST=http://127.0.0.1:11434
   OLLAMA_MODEL=hermes3:8b
   ```

   Use the configured controller port if it differs from `6060`. The address
   must be reachable from the Agent VM; `localhost` is not the Datacenter.
4. Verify connectivity and start the agent:

   ```bash
   curl http://<datacenter-address>:6060/health
   ./start.sh
   ```

   On either VM, use `./status.sh` or `./stop.sh` from its `local-deploy`
   directory to check or stop the corresponding processes.

## 4. Adjust simulation speed if needed

CPU inference can take time. If the simulation advances too quickly, stop the
Datacenter and restart it with a lower positive tick rate, for example:

```bash
SIMULATION_TICK_HZ=0.5 ./start.sh --controller-host <datacenter-address>
```

The local-deploy default is one tick per second. If `SIMULATION_TICK_HZ` is
set in the Datacenter's `.env`, update that value instead. A value of `0`
disables automatic ticks.

For detailed setup, the challenge constraints, API and networking options,
see the [full README](README.md).
