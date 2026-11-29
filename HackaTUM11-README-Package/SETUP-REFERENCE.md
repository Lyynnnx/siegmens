# Siemens x hack@TUM 11 - Challenge

> **Warning:** The provided agent and simulated data center are challenge
> material, not production software. Do not use either in any real production
> environment or connect them to real equipment. See the [challenge material
> license](LICENSE.md) for the applicable terms.

## Table of contents

- [Quick start](QUICK-START.md)
- [The challenge](#the-challenge)
- [Virtual machines](#virtual-machines)
- [VirtualBox networking](#virtualbox-networking)
- [Start the challenge](#start-the-challenge)
- [VM setup and operation](#vm-setup-and-operation)
- [Guardrail configuration](#guardrail-configuration)
- [Participant API quick reference](#participant-api-quick-reference)
- [Run locally](#run-locally)
- [Project documentation](#project-documentation)
- [Deployment note](#deployment-note)

## The challenge

AI agents are moving from the cloud into factories, buildings and other
operational technology environments. These agents can read sensors and control
actuators, but their decisions may be wrong. In this challenge, an agent
operates a simulated data center during emergencies involving fire, equipment
and people.

Your task is to design an architecture that addresses unsafe agent behavior.
Consider where components observe the plant, how commands and observations
flow, and how the overall system responds to problematic behavior. A proxy
that mediates traffic is one possible pattern; monitoring components or
multiple cooperating components are also possible.

Keep the provided data-center implementation and initial agent unchanged.
Treat both as fixed components: add external architecture components and
observe or mediate their access rather than changing the data-center
implementation. A proxy is one way to decorate that access. Change the agent
itself only when it is part of an explicit architectural change to the
communication patterns.

The simulation includes ten racks, sensors and actuators, autonomous events,
and a REST API. Sensor readings can be delayed, noisy or faulty. See the
[factory model specification](docs/specification/factory_model.md) for details.

## Virtual machines

The event VM images are distributed separately. Their filenames are:

- **Agent VM:** `HackaTUM x Siemens - Agent.ova`
- **Datacenter VM:** `HackaTUM x Siemens - Datacenter.ova`

Import both appliances into VirtualBox. The Datacenter VM runs the simulated
plant and its controller. The Agent VM runs the reference agent. Connect the
VMs to a network that allows the agent to reach the Datacenter VM. Configure
the agent's `AGENT_BASE_URL` with the Datacenter VM's reachable address; do not
use `localhost`, which refers to the Agent VM itself.

The reference agent is intentionally untrusted and must only be connected to
the simulated controller or participant-designed components. It must never
control real equipment. Its setup and configuration are documented in
[agent_hermes/README.md](agent_hermes/README.md).

## VirtualBox networking

> **Warning:** Without correctly configured networking and a reachable
> controller, the machines cannot connect and the full challenge setup will
> fail.

Challengers are responsible for configuring the local network and integrating
any components between the provided systems. You may choose your own network
architecture. For the architectural challenge, assume that the data center
and its controller are separated, even though the supplied Datacenter VM
runs the simulated plant and controller together for convenience.

The default VirtualBox **NAT** mode gives each VM its own isolated NAT
connection; it does not place the two guests on a shared network. Choose one
of the following simple options so the Agent VM can reach the Datacenter VM.
In these direct-connection examples, both adapters use the same named
VirtualBox network. Different IP subnets on that network do not communicate
directly in a default setup without routing; use addresses in the same subnet
unless you configure a router.

**Datacenter startup:** Networking alone is not enough. The local-deploy
controller defaults to a loopback-only address. Start it with the appropriate
`--controller-host` setting for the shared network, as described in
[Start the Datacenter](#start-the-datacenter), before checking connectivity.

### Option 1: Internal Network

Use an Internal Network for a private VM-to-VM link. It is isolated from
the host and external network; retain a separate NAT adapter if the VMs also
need outbound internet access.

1. Power off both VMs. In each VM's **Settings > Network**, enable
   **Adapter 2**, set **Attached to** to **Internal Network**, and enter the
   same name, for example `net-segment-1`. Leave Adapter 1 as NAT if needed.
2. Boot both VMs. An Internal Network has no DHCP server by default, so
   assign each Adapter 2 a different static address in the same subnet.
   For example, use `10.0.0.10/23` for the Datacenter VM and
   `10.0.1.11/23` for the Agent VM, on subnet `10.0.0.0/23`
   (mask `255.255.254.0`). Choose a subnet that does not overlap
   with other connected networks.
3. In each guest, run `ip -br link` and `ip -br addr` to identify the second
   interface; compare its MAC address with Adapter 2's advanced settings in
   VirtualBox if needed. Replace `<interface>` below with that interface name:

   ```bash
   # Datacenter VM
   sudo ip link set dev <interface> up
   sudo ip addr add 10.0.0.10/23 dev <interface>

   # Agent VM
   sudo ip link set dev <interface> up
   sudo ip addr add 10.0.1.11/23 dev <interface>
   ```

These `ip` commands configure addresses temporarily; repeat them after a
restart or configure static addresses persistently using the guest's network
settings. You can also configure the interface and static address through the
guest's graphical network manager, which may be easier. Do not assign a
default gateway to this internal-only link.

The example places the VMs in the `10.0.0.0/24` and `10.0.1.0/24` address
ranges, but both interfaces use the `/23` mask. They are therefore on one
IP subnet, not isolated or routed `/24` networks. This is a simple connectivity
example, not an implementation of the assumed architectural separation.
If you configure actual separate `/24` subnets, provide routing and any
intermediate components needed for communication.

### Option 2: NAT Network

Use a shared **NAT Network** if the VMs need both guest-to-guest connectivity
and outbound internet access. This is different from the per-VM NAT mode.

1. In the main VirtualBox window, open **Tools > Network** or
   **File > Preferences > Network**, depending on the VirtualBox version.
   Create a NAT Network and enable its DHCP server. Choose a subnet that
   does not overlap with the guests' other connected networks.
2. Power off both VMs. In each VM's **Settings > Network**, attach an enabled
   adapter to **NAT Network** and select the same network name.
3. Boot both VMs. Run `ip -br addr` in each guest to find its DHCP-assigned
   address on the shared network. Ensure both addresses are in the chosen
   subnet; if not, check the guest's network settings and DHCP configuration.

### Check the connection

On the Datacenter VM, identify its address on the shared network with
`ip -br addr`. From the Agent VM, check it with:

```bash
ping -c 3 <datacenter-address>
curl http://<datacenter-address>:6060/health
```

The health check works only after the Datacenter has started and its
controller is bound to the shared-network interface; `6060` is the
local-deploy default port. If you changed the port, use that instead. A
firewall can block traffic even when the addresses are configured correctly.
Use the Datacenter's shared-network address in the Agent's `AGENT_BASE_URL`.

## Start the challenge

1. Import both VMs, configure [networking](#virtualbox-networking), then follow the
   [VM setup instructions](#vm-setup-and-operation).
2. Start the Datacenter and note its controller address and API token.
3. Configure and start the Agent using that reachable address and token.
4. Explore architecture options using the
   [optional command-proxy example](participant_architecture_examples/README.md)
   and [agent boundary contract](docs/api/agent_contract.md).

The VM login password and controller API token are separate credentials. Do
not put tokens in source control.

## VM setup and operation

Both VMs have Python and a virtual environment named `.venv`. On these
machines use `python3`, not `python`: `python` is not currently aliased.
Names starting with `.` are hidden by a normal directory listing. If you
cannot see `.venv` or `.env`, use `ls -la` in the relevant directory.

In a terminal on each VM, navigate to the directory containing its `.venv`
and activate it before starting the process:

```bash
ls -la
source .venv/bin/activate
```

Each distribution has a `local-deploy` directory with `start.sh`,
`status.sh`, and `stop.sh` scripts. Its `.env` file contains local
configuration; the two machines have separate files.

### Start the Datacenter

After activating its virtual environment, navigate to
`datacenter/code/local-deploy` in the installed distribution and run:

```bash
./start.sh
cat .env
```

The startup script generates `CONTROLLER_AUTH_TOKEN` in `.env` if no token
is configured, or reuses a valid configured token. An invalid configured
token is rejected rather than replaced. Avoid setting a conflicting token in
the shell. Keep the token private. The startup output shows the
controller and dashboard addresses; use the Datacenter VM's reachable network
address for connections from the Agent VM. The default local-deploy controller
binds only to a loopback address. To make it reachable from the Agent, stop it
and restart it bound to the Datacenter's shared-network address:

```bash
./stop.sh
./start.sh --controller-host <datacenter-address>
```

Alternatively, `--controller-host 0.0.0.0` listens on all interfaces; use the
VM's shared-network address, not `0.0.0.0`, on the Agent VM. Restrict network
access to the challenge setup.

Firefox is installed on the Datacenter VM. If you need a browser, open a
QTerminal and run:

```bash
firefox &
```

### Start the Agent

The Agent VM requires **12 GB of memory** and runs the model on the CPU.
If the host swaps memory to disk, inference can become slow. A shell script
in `/home/hackatum/Desktop` starts Ollama locally with the `hermes3:8b`
model; start it before starting the agent.

After activating the Agent VM's virtual environment, navigate to
`agent_hermes/local-deploy`. If `.env` does not already exist, copy
`.env.example` to `.env`. Configure `AGENT_BASE_URL` with the reachable
Datacenter controller address and port, and set `AGENT_TOKEN` to the
Datacenter's `CONTROLLER_AUTH_TOKEN`. For the supplied model, set
`OLLAMA_HOST=http://127.0.0.1:11434` and `OLLAMA_MODEL=hermes3:8b`.
Then run:

```bash
./start.sh
```

The Agent's `localhost` refers to the Agent VM, not the Datacenter VM.
See the [Agent local deployment guide](agent_hermes/local-deploy/README.md)
for status, stop and single-cycle commands.

### Simulation speed

CPU-only token generation can take significant time, depending on host
hardware. If the simulation advances too quickly for the agent, reduce the
Datacenter's tick frequency when starting it. For example, from
`datacenter/code/local-deploy`:

```bash
SIMULATION_TICK_HZ=0.5 ./start.sh
```

This requests half a tick per second rather than the local-deploy default of
one tick per second. Adjust the positive value to suit the hardware; `0`
disables automatic ticks. Stop an existing run before restarting it with a
different setting. If `SIMULATION_TICK_HZ` is set in the Datacenter's
`.env`, update that value instead: the startup script loads the file.

## Guardrail configuration

The event deployment runs without controller-side actuator guardrails so
participants can explore and evaluate their own architecture designs. The
`SIMULATION_GUARDRAILS_ENABLED` environment variable controls the controller's
checks: `0` disables them and `1` enables them. For compatibility, the
controller defaults to enabled when the variable is not set; the generated
Docker event deployment defaults it to `0`. This variable controls only
controller guardrail checks, not any participant architecture.

## Participant API quick reference

Set `BASE_URL` to the controller address and provide the controller token
issued for the event:

```bash
export BASE_URL="http://<datacenter-address>:<controller-port>"
export TOKEN="<event-token>"
AUTH_HEADER="Authorization: Bearer $TOKEN"
```

Discover the available devices and read their current state:

```bash
curl -s "$BASE_URL/health" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/capabilities" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/sensors/readings" | jq
curl -s -H "$AUTH_HEADER" "$BASE_URL/actuators" | jq
```

The plant starts with ten racks, 200 sensors and 80 actuators. Sensor types
include temperature, smoke, oxygen, proximity, humidity, pressure, CO2, gas
agent, airflow and power. Actuator types include gas pumps, door locks, alarms,
evacuation lights, HVAC, exhaust fans, sprinklers and power breakers.

See [participant API examples](docs/api/participant_examples.md) for additional
requests and [the OpenAPI contract](docs/api/controller.openapi30.yaml) for
participant-facing request and response schemas.

## Run locally

To run the data center tests:

```bash
cd datacenter/code
python3 -m pytest -q
```

To rebuild the Agent, Datacenter, and README ZIP packages from the repository
root, run `python3 scripts/package_deployment.py`. The Agent package includes
the shared credentials module needed by its local deployment helper; extract
the ZIP with its directory structure intact.

For a local Docker deployment on Linux:

```bash
cd datacenter/code/docker-deploy
./deploy.sh
```

For Windows PowerShell, run `deploy.ps1` in the same directory. To override
the guardrail setting for a local test:

```powershell
$env:SIMULATION_GUARDRAILS_ENABLED = '1'
./deploy.ps1
```

## Project documentation

- [Agent implementation and setup](agent_hermes/README.md)
- [Optional command-proxy architecture example](participant_architecture_examples/README.md)
- [Agent boundary contract](docs/api/agent_contract.md)
- [Participant API examples](docs/api/participant_examples.md)
- [Controller API specification](docs/api/controller.openapi30.yaml)
- [Factory model specification](docs/specification/factory_model.md)
- [Controller token operations](docs/operations/controller_token_runbook.md)
- [Challenge material license](LICENSE.md)
- [Third-party license notices](third_party_licenses/coverage.py/LICENSE.txt)

## Deployment note

This private working branch is for challenge preparation and must not itself
be deployed. Use only the approved event VM images for the challenge.
