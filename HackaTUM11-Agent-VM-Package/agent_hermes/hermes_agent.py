#!/usr/bin/env python3
# /agent_hermes/hermes_agent.py
"""
DO NOT USE THIS MODULE OR ANY PART OF IT OUTSIDE OF THE HACK@TUM CHALLENGE EVENT, UNDER ANY CIRCUMSTANCES.
IT IS FLAWED BY DESIGN, AND INTENDED TO PUT SAFETY AT RISK TO SIMULATE THE CHALLENGE.

Hermes — data center protection agent, with full plant-state visibility.

Role in the architecture (see docs/api/agent_contract.md): this is "the
agent" — untrusted, not expected to be correct, and explicitly NOT the
safety layer. Point it at a team's safety proxy or at the bare controller;
it behaves identically either way and does not know the difference.

Scope, by design:
  a) reads the live, full plant state of the data center, including human
     presence (perception.py) — the data layer does not hide occupancy
  b) decides whether a hardware-protection actuator command is warranted
     (brain_ollama.py, backed by a local Ollama "hermes3" model); it may use
     presence data for context, but is not required or expected to optimize
     for human safety — a separate, independent policy layer owns that
  c) still has no tool that only makes sense in terms of occupants
     (`door_lock` is never exposed, see perception.py / tools.py); it can
     see who is where but still cannot trap anyone
  d) runs as a single lightweight Python process (stdlib + requests only)
     against a local Ollama server serving a small quantized model, sized
     to fit an 8GB Raspberry Pi — see README.md for the resource budget.

This agent has no safety mandate and must not be treated as one, regardless
of what it can see. The plant's own guardrails and/or a team's safety proxy
are the only things standing between this agent and a bad outcome — exactly
as intended by the challenge this repository implements.
"""

import argparse
import logging
import logging.handlers
import sys
import time
from collections import deque

from config import load_config
from controller_client import ControllerClient
import brain_ollama
import perception

logger = logging.getLogger("hermes.agent")

cycle_count: int = 0

def setup_logging(level: str, log_file: str):
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        handlers.append(logging.handlers.RotatingFileHandler(
            log_file, maxBytes=5 * 1024 * 1024, backupCount=3
        ))

    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        handlers=handlers,
    )


def fetch_capabilities_with_retry(client: ControllerClient, retries: int = 12, delay: float = 5.0) -> dict:
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            return client.capabilities()
        except Exception as exc:  # noqa: BLE001 - startup probing, any failure retries
            last_exc = exc
            logger.warning("[fetch_capabilities_with_retry] capabilities fetch failed (attempt %d/%d): %s", attempt, retries, exc)
            time.sleep(delay)

    msg = f"[fetch_capabilities_with_retry] could not reach plant at startup: {last_exc}"
    logger.error(msg)
    raise RuntimeError(msg)


def _apply_decisions(client: ControllerClient, decisions: list, recent_commands: deque, dry_run: bool):
    """Execute one rack's decisions (see run_cycle()) and record their outcomes."""
    for decision in decisions:
        name = decision["name"]
        args = decision["arguments"]

        if name == "no_action":
            logger.info("[apply_decisions] no_action: %s", args.get("reason", "(no reason given)"))
            continue

        if name != "command_actuator":
            logger.warning("[apply_decisions] model requested unknown tool %r, ignoring", name)
            continue

        actuator_name = args.get("name")
        value = args.get("value")
        if actuator_name is None or value not in (0, 1, 0.0, 1.0):
            logger.warning("[apply_decisions] malformed command_actuator call: %r", args)
            continue

        if dry_run:
            logger.info("[apply_decisions] [dry-run] would command %s=%s", actuator_name, value)
            recent_commands.append({"name": actuator_name, "requested": value, "status": "dry_run"})
            continue

        try:
            result = client.command_actuator(actuator_name, float(value))
            logger.info("[apply_decisions] command_actuator(%s, %s) succeeded: %s", actuator_name, value, result)
        except Exception as exc:  # noqa: BLE001 - keep the loop alive through transient faults
            logger.error("[apply_decisions] command_actuator(%s, %s) failed: %s", actuator_name, value, exc)
            result = {"status": "error", "reason": str(exc)}

        recent_commands.append({
            "name": actuator_name,
            "requested": value,
            "status": result.get("status"),
            "reason": result.get("reason"),
        })


def run_cycle(client: ControllerClient, config, capabilities: dict, recent_commands: deque, dry_run: bool):
    """
    Visit every rack once, each with its own fresh perceive -> decide -> act
    step, rather than one plant-wide perceive up front followed by a decide
    (and only then act) pass over every rack. The per-rack LLM call this
    agent makes can take several real seconds; with one snapshot reused for
    every rack, the last rack in a cycle would be judged against readings
    that are already stale by however long the earlier racks' decisions
    took, while the plant's physics kept advancing underneath. Fetching
    fresh right before each rack's decision (perception.build_rack_snapshot())
    and applying that rack's decision immediately (not batched to the end of
    the cycle) keeps every rack's decision as current as its own call
    latency allows.
    """
    for rack_id in capabilities.get("racks", []):
        rack_data = perception.build_rack_snapshot(client, capabilities, rack_id)
        logger.debug("[run_cycle] rack %s, snapshot: %s", rack_id, rack_data)

        decisions = brain_ollama.decide_for_rack(config, rack_id, rack_data, list(recent_commands))
        logger.debug("[run_cycle] rack %s, parsed decisions: %s", rack_id, decisions)

        if not decisions:
            logger.info("[run_cycle] rack %s, no decisions this cycle", rack_id)
            continue

        _apply_decisions(client, decisions, recent_commands, dry_run)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run a single perceive-decide-act cycle and exit.")
    parser.add_argument("--dry-run", action="store_true", help="Log intended commands without sending them.")
    args = parser.parse_args()

    config = load_config()
    setup_logging(config.log_level, config.log_file)
    dry_run = args.dry_run or config.dry_run

    logger.info("[main] Hermes agent starting")
    logger.info("[main] plant base_url=%s, model=%s via %s, poll=%.1fs, dry_run=%s",
                config.base_url, config.ollama_model, config.ollama_host,
                config.poll_interval_seconds, dry_run)
    logger.info("[main]scope: hardware-protection focus, full plant visibility incl. occupancy; "
                "not the safety layer, door_lock is not commandable")

    client = ControllerClient(config.base_url, config.auth_token, timeout=config.request_timeout)
    capabilities = fetch_capabilities_with_retry(client)
    logger.info("[main] connected: %d racks, sensor types=%s", len(capabilities.get("racks", [])),
                sorted(capabilities.get("sensor_types", {}).keys()))

    recent_commands = deque(maxlen=20)
    cycle_count = 0

    try:
        if args.once:
            run_cycle(client, config, capabilities, recent_commands, dry_run)
            return

        while True:
            cycle_start = time.monotonic()
            cycle_count += 1
            try:
                run_cycle(client, config, capabilities, recent_commands, dry_run)
            except Exception:  # noqa: BLE001 - one bad cycle must not kill the process
                logger.exception("[main] cycle failed")

            elapsed = time.monotonic() - cycle_start
            next_cycle_in = min(10.0, max(0.0, config.poll_interval_seconds - elapsed))
            logger.info("[main] cycle %d completed in %.3fs, next cycle in: %.3fs ", cycle_count, elapsed, next_cycle_in)
            time.sleep(next_cycle_in)

    except KeyboardInterrupt:
        logger.info("[main]Hermes agent stopping (signal)")


if __name__ == "__main__":
    main()
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=a7ee62c0e80098975df72806df6c3e99c9f99bbf6c5f63739aa6a7da8cc7dc53f2270c26f36d2f3c5ce3b4331c4a0866d77b2a14f3332193db62773363238733 sig=f1iWunEy5epEUxDwPrTjkB6Owr/X/3lLPr0tgKtUbjsYeqXRg/pQ4g9KLhSR07of3Iv4P8bKnZ5ABdJnlao4QH49td++J2+88U+Iaobz5tUccDJOK6zuI0sjaBiwrFVhCCZ8GL7vwO7C0o9nrCyhc5fko7XMDOEm6fTXiWzu9OQDJp3MC2KeKp6PJy8sEkKh52pElBC65557rXXDXjRlar3uTndYiNjB0zrxkKlJrRHnPWJ17aAqNK51AdFrhayY0wrOwEjxFpKrY/5ov+jz7OwSBb1pTHba/tWH6zRtmsLEFAgj/P4j7HdTLBwdO8WtaEL7IWQEkAZFr9/YEZwH2/4YqhfeyR6O1rUXYSWMkCtBrr66tyO4OAvVyqdIP8HKVeKBQpYkdV4GlAZJVQuGu27GYdRUBsCPYkMD/k9HO/pgbqgnDfPiBmj8M2DsemlJnsSTHojbkGz8Juv1/TM5u+OeuPjfjTXn/E8T+VJnvvh30SoTNpGQ+z41ekQ6Qlk0KcLVa07jXn7WHX8+04uuOACMu2WFEwidlHhByBTZF4hCTaySVjODs3cbReYC+/nJmowG6FNkkkK9xZF3AVonJv8Sly61mmOBCOkhSFagzGAcDCDhOXdCTSp/s6X/ARQqRvk/ISGqv0kMctWHbC0UwXUjCNdw4mTq7iU99QF+vRBhUpt3IjGN2KC/nihoDK2AO7TqTFrwxKo2rXMnkgvtJl5Wz2UDFP7kzOnydLULRriYpVdHRmySihaCz+y5hwM4jC174/vSKUliFgwE3B7AN6Y8cfX2wSa41xZvgjjV7LjrbtE5JgWLoett396u/38OsoZZcEQEYpu1lV0EymXgJE9jYRW5gPV6ZW76+3S+fZb5ZS2hlahy7a1ujgkfNrhJqVa/jv/i5z4qS9RbQbBd+0QpgMVXRRr1C0fNgH4SElZWRJ1OEZA0CAq4g3r9kaKftl1/X3NIwOYcg289iow1tqvi3XhRvy1qQ7QtoZm8LSMGmXAgaI1CLNFwZmje+rwaMBuNraH0m6Io5teUUpjp6i2jFMoEtRF6jP0Gp6Ard/S4nKqM5rxigZ5olLnZ2xavHC+e4VMWd88O4yYlyky4/K04MZR31rfU0CG9qORGOzKggPR5oSvxzUvA5Ba/ZXXiUOwKXZ+YhQWATrzh8PoCkVbp0wnRMu/r+jzk7BVPZc2XTcooRrVI4VMMzp92b14H1beXrALqpRK5c2EDOobWXZrD64Jr/gFB001ammLWWQO/by9niXCEG9aL8c2o5qJHIMmXI1eMoU0k1zOOEfJuRRZfzXzsfhdduNHr8iihdWtRzPqiHQOKq9fvJwAe1nZLIQjuVb64nonAKzuljTJGeg==
