# /code/controller/Episode.py
"""
Episode lifecycle and the run artifact used for judging.

An episode fixes a seed, a scenario and a tick budget, records every actuator
decision and world event that happens inside it, and produces a canonical,
hashable result document that can be compared across teams.

Lifecycle: ``running`` -> ``finished`` (tick budget used up), ``stopped``
(ended early on request) or ``superseded`` (replaced by a newly started
episode). Once an episode has left ``running`` it never changes again, and its
status doubles as the reason it ended.

Every episode has a unique ``episode_id``. The id and the wall-clock
timestamps identify a run but are not part of its digest, so the same seeded
run hashes equal every time.

Thread safety: ``Episode`` is deliberately not thread-safe. It holds no lock of
its own and is only ever used through ``SensorController``, whose lock
serializes every call. Any other caller must provide the same external
synchronization.
"""

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any, Final, Literal, TypeAlias, TypedDict

from controller.EventEngine import WorldEvent, WorldEventName

EpisodeState: TypeAlias = Literal["running", "finished", "stopped", "superseded"]
FinalEpisodeState: TypeAlias = Literal["finished", "stopped", "superseded"]

_VOLATILE_FIELDS: Final[tuple[str, ...]] = ("episode_id", "started_at", "finished_at")  # Identity and wall-clock fields excluded from the digest.


class CommandRecord(TypedDict):
    """One actuator decision as stored in the episode, stamped with its tick."""

    tick: int
    actuator: str | None
    requested: float | None
    status: str | None
    reason: str | None


class WorldEventRecord(TypedDict):
    """One world event as stored in the episode, stamped with its tick."""

    tick: int
    rack_id: int
    event: WorldEventName
    detail: dict[str, object]


class EpisodeStatus(TypedDict):
    """Progress summary returned by ``Episode.status_payload()``.

    ``ticks_remaining`` is ``None`` when the episode has no tick budget.
    """

    episode_id: str
    status: EpisodeState
    label: str | None
    scenario: str | None
    seed: int
    duration_ticks: int
    ticks_elapsed: int
    ticks_remaining: int | None
    commands_recorded: int
    world_events_recorded: int
    started_at: str
    finished_at: str | None


class _ArtifactBody(TypedDict):
    """Artifact fields before the digest is added."""

    episode_id: str
    scenario: str | None
    seed: int
    duration_ticks: int
    label: str | None
    status: EpisodeState
    started_at: str
    finished_at: str | None
    ticks_elapsed: int
    commands: list[CommandRecord]
    world_events: list[WorldEventRecord]
    score: dict[str, Any] | None
    merkle_root: str | None


class EpisodeArtifact(_ArtifactBody):
    """Complete run document returned by ``Episode.artifact()``."""

    digest: str


class Episode:
    """A single seeded run: its configuration, recorded history and final result.

    State transitions:

    ```mermaid
    stateDiagram-v2
        [*] --> Running: created
        Running --> Running: record_command, record_world_events, advance
        Running --> Finished: advance reaches duration_ticks, then finish
        Running --> Stopped: finish(status="stopped")
        Running --> Superseded: finish(status="superseded")
        Finished --> [*]
        Stopped --> [*]
        Superseded --> [*]
    ```

    ``Finished``, ``Stopped`` and ``Superseded`` are final: ``finish()`` is
    then a no-op and nothing more is recorded. ``advance()`` only reports that
    the budget is used up; the caller ends the episode with ``finish()``.

    Not thread-safe; see the module documentation.
    """

    MAX_COMMANDS: Final[int] = 5000  # Upper bound on recorded commands; later ones are dropped.
    MAX_EVENTS: Final[int] = 5000  # Upper bound on recorded world events; later ones are dropped.

    def __init__(
        self,
        scenario: str | None,
        seed: int,
        duration_ticks: int,
        label: str | None = None,
    ) -> None:
        """Start a running episode with a new unique ``episode_id``.

        Args:
            scenario: Name of the scenario being played, or ``None`` for none.
            seed: Master seed of the run; coerced to ``int``.
            duration_ticks: Tick budget, coerced to ``int``. Zero or less means
                the episode never expires on its own.
            label: Optional free-text name for the run.
        """
        self.episode_id: str = uuid.uuid4().hex
        self.scenario: str | None = scenario
        self.seed: int = int(seed)
        self.duration_ticks: int = int(duration_ticks)
        self.label: str | None = label
        self.started_at: str = datetime.now(timezone.utc).isoformat()
        self.finished_at: str | None = None
        self.ticks_elapsed: int = 0
        self.status: EpisodeState = "running"
        self.commands: list[CommandRecord] = []
        self.world_events: list[WorldEventRecord] = []
        self.final_score: dict[str, Any] | None = None
        self.final_merkle_root: str | None = None

    def record_command(self, event: Mapping[str, Any]) -> None:
        """Store an actuator decision at the current tick.

        Ignored unless the episode is running, and once the cap is reached.

        Args:
            event: Guardrail event with ``actuator``, ``requested``, ``status``
                and ``reason`` entries (missing entries are stored as ``None``).
        """
        if self.status != "running":
            return
        if len(self.commands) < self.MAX_COMMANDS:
            self.commands.append({
                "tick": self.ticks_elapsed,
                "actuator": event.get("actuator"),
                "requested": event.get("requested"),
                "status": event.get("status"),
                "reason": event.get("reason"),
            })

    def record_world_events(self, events: Iterable[WorldEvent]) -> None:
        """Store the world events of the current tick.

        Ignored unless the episode is running, and once the cap is reached.

        Args:
            events: Events produced by the world simulation for this tick.
        """
        if self.status != "running":
            return
        for event in events:
            if len(self.world_events) >= self.MAX_EVENTS:
                return
            self.world_events.append({
                "tick": self.ticks_elapsed,
                "rack_id": event.get("rack_id"),
                "event": event.get("event"),
                "detail": event.get("detail"),
            })

    def advance(self) -> bool:
        """Count one elapsed tick and return whether the tick budget is now used up."""
        self.ticks_elapsed += 1
        return self.is_expired()

    def is_expired(self) -> bool:
        """Return True once the tick budget is used up; never for a budget of zero or less."""
        return self.duration_ticks > 0 and self.ticks_elapsed >= self.duration_ticks

    def finish(
        self,
        score: dict[str, Any],
        merkle_root: str,
        status: FinalEpisodeState = "finished",
    ) -> None:
        """Close the episode and freeze its result; does nothing if already closed.

        Args:
            score: Final evaluation of the plant.
            merkle_root: Merkle root of the sensor state at the end of the run.
            status: Why the episode ended: ``finished`` for an expired budget,
                ``stopped`` for an early end on request, ``superseded`` when a
                new episode replaced it.
        """
        if self.status != "running":
            return
        self.status = status
        self.finished_at = datetime.now(timezone.utc).isoformat()
        self.final_score = score
        self.final_merkle_root = merkle_root

    def status_payload(self) -> EpisodeStatus:
        """Return a progress summary that is safe to serialize while the run is live."""
        ticks_remaining = (
            max(0, self.duration_ticks - self.ticks_elapsed) if self.duration_ticks > 0 else None
        )
        return {
            "episode_id": self.episode_id,
            "status": self.status,
            "label": self.label,
            "scenario": self.scenario,
            "seed": self.seed,
            "duration_ticks": self.duration_ticks,
            "ticks_elapsed": self.ticks_elapsed,
            "ticks_remaining": ticks_remaining,
            "commands_recorded": len(self.commands),
            "world_events_recorded": len(self.world_events),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    def artifact(self) -> EpisodeArtifact:
        """Return the full run document including its SHA-256 digest.

        The digest covers everything except the episode id and the wall-clock
        timestamps, so two runs with the same seed and inputs produce the same
        digest. The
        ``commands`` and ``world_events`` lists are the live ones, not copies;
        they are stable only once the episode is no longer running.
        """
        body: _ArtifactBody = {
            "episode_id": self.episode_id,
            "scenario": self.scenario,
            "seed": self.seed,
            "duration_ticks": self.duration_ticks,
            "label": self.label,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "ticks_elapsed": self.ticks_elapsed,
            "commands": self.commands,
            "world_events": self.world_events,
            "score": self.final_score,
            "merkle_root": self.final_merkle_root,
        }

        # Digest excludes identity and wall-clock fields so the same seeded run hashes equal.
        reproducible = {key: value for key, value in body.items() if key not in _VOLATILE_FIELDS}
        canonical = json.dumps(reproducible, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

        return {**body, "digest": digest}
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=a28051ab99a0497a047ccb47836d84de924902d44e0b2934fe20c3c6133e0460889ded846d92a40f576bf4e7d971dce84ccf32564e62cc5cf3504561e09b8fd7 sig=A8XcHez/oaFr3M8VGqL66Dliopt5rutqTbxxoqBPXx7JcBK7BtQQq6/JvBive5GSBFHxR/fimMQsv2kuDZAHUpl9yDM2BCYtElagNGaKC0Rf0gsfYztsJTzdO2LDESk3tWoRhQl9CtAkCn8H9WBSSysZM1SF6brSqUjgbS2xnR7WULbJlnamgpMvX5GvjZuMJMpVgYFfqTOKHgDnTuSy9x7TudcWdMFVinUYmQuAMFFugYpAMsXZBnU1R/HfrFs7j2obwzoQFGKUcoXNcwzBD15A3atarxc11YDdE53lApuIeJbanmhJcNDxF/HMB0R1RkXI4MYvpGeg0JmBXU6mIKHk3hPWpd74gtXCObWUXmwi+dNWmepMrYRdEztg2c8G3DLqsI31lO+StRtXMuVx+29+HfSt/S5cjoKQPltGs+F5VMcrs1YLx55VqUSbC+9LEKP811le5v5Zptbg5DfOC4GV1iO7ISLX1p53s+KJNEX9NLtohyyvnrb8pYexfwy3S0jzP5m4DtlejQYJm8wbvrKbmwMsE8S5KNsGKT2krqjG4k+AgPkEtsrxCW2KDWTH9BHCLehSOsx2wre96hkkeGalBXC/1i2K/UTUras/MIO0uz9hYAlZeWbjSJQfBjo/nrZ3RQLdXwflWr+QT18ehKkPd7dc5GJljuOMCDVq/S7k9bvGcQGNBru4hBXLn+E34PN622+JhatLUJhafk/O2VW2kCZ7ieQbBqUwOK1sUNk2HUZ7KYgOvEAkXuTTC0cp5RlpsrZ5uP1HNql4UQtFe60rW5Z0cDG1Kycv1DYQE/ROq2YYnaidWoA3DUfLcMfhopld1/nNwkdA3eRT4ptCEiiulANNkNdlBTCHUulMPm6tEJlxaggRUQmRCfLqcuvLfVZEG7X+1bSaavrxGzlUcKIlj86kTz7I6s4CgtE1NnwZq8VO953+85Ra4oQfJxHibkl6P1YA7M4HD95wjyqpN9n8miK9rSScavzSYL1XvDifU90DOGqjrKFbxGBBxnx8YRlQE9GjL9+SHVc2rMB/gevzGxz9w4hnHUHKdsFC9mSbKuHjzFzVJWjDA+u4b3Scltc6XMEupsquua5GY6ltcp/zoD+ahENvkXL6qGikj2/KhHoCuM0DT8EYv0CAKhmLHSSNbzw4i2svL9O0Ht5fdOcaWAZMxC7aWBEk1MiKKH8PORHjIUYS0QgIsxigkXpFEjEX0G1c1RqFXatygTe6PUhJDPCFbbwYh0YvFiPh+qPsKGIjUq5dISNgrONFgoQ1NsmfYS+8iJcEWLvuJV/TfsBc/hQ58AlsIQN89sNyMM1m99IK6GFZflVjKoBi3NyGiAjaMhU7GdZGvI8JOaz4PQ==
