# Siemens x hack@TUM 11 - Challenge

> **Challenge use only:** The agent and simulated data center are not
> production software. Do not use either in real production environments or
> connect them to real equipment. See the [license](LICENSE.md).

## Table of contents

- [Jump-Start](JUMP-START.md) - shortest startup checklist
- [Quick-Start](QUICK-START.md) - detailed VM startup steps
- [The challenge](#the-challenge)
- [Virtual machines](#virtual-machines)
- [VirtualBox networking](#virtualbox-networking)
- [VM setup and operation](#vm-setup-and-operation)
- [Guardrail configuration](#guardrail-configuration)
- [Participant API quick reference](#participant-api-quick-reference)
- [Run locally](#run-locally)
- [Project documentation](#project-documentation)
- [Deployment note](#deployment-note)

## The challenge

Design an architecture that addresses unsafe AI agent behavior in a simulated
data center with emergencies involving fire, equipment and people. Decide how
components observe the plant, how commands and observations flow, and how
the system responds. A proxy, monitoring or cooperating components are
possible approaches.

Keep the provided data-center implementation and initial agent fixed. Decorate
or mediate access rather than changing the data center; change the agent only
as part of an explicit architectural change to communication patterns. The
simulation has ten racks, sensors, actuators, autonomous events and a REST API;
sensor readings may be delayed, noisy or faulty. See the
[factory model](docs/specification/factory_model.md).

## Virtual machines

| VM | Appliance | Memory | Virtual disk |
|---|---|---|---|
| Agent | `HackaTUM x Siemens - Agent.ova` | 12 GB | up to 32 GB |
| Datacenter | `HackaTUM x Siemens - Datacenter.ova` | 8 GB | 16 GB |

Import both into VirtualBox. The Datacenter VM runs the simulated plant and
controller; the Agent VM runs the intentionally untrusted reference agent.
The agent uses CPU-only Ollama with `hermes3:8b`; host swapping can slow
inference. See [agent setup](agent_hermes/README.md).

## VirtualBox networking

**Without a reachable controller, the full setup fails.** Participants are
responsible for local networking and intermediate components. Assume the
data center and controller are architecturally separate, although the
Datacenter VM combines them for convenience.

Default per-VM NAT isolates the guests. Use a shared named Internal Network
(static IPs by default), a shared NAT Network (DHCP and outbound internet), or
your own routed architecture. The included example uses `10.0.0.10/23` and
`10.0.1.11/23`: these are one `/23` subnet, not isolated `/24` subnets.
Separate IP subnets require routing. Configure addresses via the guest's
graphical network manager or `ip`; see the complete
[networking instructions](SETUP-REFERENCE.md#virtualbox-networking).

The controller defaults to loopback only. Start it bound to the Datacenter's
shared-network address, for example `./start.sh --controller-host
<datacenter-address>`, and use that address (not the Agent's `localhost`) in
`AGENT_BASE_URL`. Restrict access to the challenge network.

## VM setup and operation

Both VMs use `python3` and an existing `.venv`; use `ls -la` to see hidden
files and `source .venv/bin/activate` before starting. Each distribution has a
`local-deploy` directory with separate `.env`, `start.sh`, `status.sh` and
`stop.sh`. The Datacenter generates a token when none is configured; copy
`CONTROLLER_AUTH_TOKEN` from its `.env` into the Agent's `AGENT_TOKEN`, and
keep it private. VM login passwords and API tokens are separate.

Start the Agent VM's Ollama desktop script before starting the agent. The
Datacenter VM includes Firefox; run `firefox &` in QTerminal. If inference is
slow, reduce `SIMULATION_TICK_HZ` on the Datacenter; `0` disables automatic
ticks. See the [Quick-Start](QUICK-START.md) and
[complete setup reference](SETUP-REFERENCE.md#vm-setup-and-operation) for
commands, token handling, networking and simulation speed.

## Guardrail configuration

The event deployment runs without controller-side actuator guardrails.
`SIMULATION_GUARDRAILS_ENABLED=0` disables controller checks; `1` enables
them. The controller defaults to enabled when unset, while the generated
Docker event deployment defaults to `0`. It does not configure participant
components.

## Participant API quick reference

Use the Datacenter controller address and API token to check health, read
sensors and actuators, and issue commands. The plant starts with ten racks,
200 sensors and 80 actuators. Sensor types include temperature, smoke, oxygen,
proximity, humidity, pressure, CO2, gas agent, airflow and power. Actuator
types include gas pumps, door locks, alarms, evacuation lights, HVAC, exhaust
fans, sprinklers and power breakers.

See the [API examples](docs/api/participant_examples.md), the
[OpenAPI contract](docs/api/controller.openapi30.yaml), and the
[full quick reference](SETUP-REFERENCE.md#participant-api-quick-reference).

## Run locally

Local test, package build and Docker instructions are in
[Run locally](SETUP-REFERENCE.md#run-locally). The Agent package includes the
shared credentials module; retain the sibling `agent_hermes/` and
`datacenter/` directories when extracting it.

## Project documentation

- [Agent implementation and setup](agent_hermes/README.md)
- [Optional command-proxy example](participant_architecture_examples/README.md)
- [Agent boundary contract](docs/api/agent_contract.md)
- [Participant API examples](docs/api/participant_examples.md)
- [Controller API specification](docs/api/controller.openapi30.yaml)
- [Factory model specification](docs/specification/factory_model.md)
- [Controller token operations](docs/operations/controller_token_runbook.md)
- [Challenge material license](LICENSE.md)
- [Third-party license notices](third_party_licenses/coverage.py/LICENSE.txt)
- [Complete setup reference](SETUP-REFERENCE.md)

## Deployment note

The private working branch is for challenge preparation and must not itself
be deployed. Use only the approved event VM images for the challenge.
