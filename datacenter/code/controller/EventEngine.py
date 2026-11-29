# /code/controller/EventEngine.py
"""
Autonomous world dynamics: fire lifecycle, ignition hazard and occupancy traffic.

The controller simulation is otherwise fully driven by operator injections.
This module is what makes the plant generate its own emergencies, so that a
participant solution cannot simply overfit to the fixed scenario presets.

Everything here is driven by explicitly passed RNG streams, so a run is
reproducible for a given master seed and call sequence.

Thread safety: nothing here is thread-safe, by design. The classes hold no
locks and call back only the logger and the plant's ``rack_physics()``, which
takes the plant's own lock (the lock order is always the caller's first, then
the plant's). ``SensorController`` is the only production caller and reaches
them solely while holding its own lock, which also guards the RNG streams and
the mappings passed to ``evaluate_arrivals()`` and ``step()``. Any other
caller must provide the same external synchronization.
"""

import logging
from collections.abc import Iterable, Mapping, MutableMapping
from datetime import datetime, timezone
from enum import StrEnum
from typing import Final, Literal, Protocol, TypeAlias, TypedDict

from controller import DeviceCatalog
from controller.LogSetup import LoggerLike, LogTarget, configure_logger, log_if_enabled
from controller.PlantState import RackPhysics


FirePhase: TypeAlias = Literal[
    "none",
    "ignition",
    "smouldering",
    "flaming",
    "flashover",
    "suppressed",
    "burnt_out",
]


class WorldEventName(StrEnum):
    """Every name a ``WorldEvent`` can have.

    Members are plain strings, so they compare equal to, hash like and
    serialize to JSON as their values. ``repr()`` returns the quoted value,
    which keeps logged event dictionaries free of enum syntax.

    There is no ``fire_suppressed`` member: a suppression is recorded under
    its reason, and the ``suppressed`` phase change itself is not an event.
    """

    FIRE_IGNITION = "fire_ignition"
    FIRE_SMOULDERING = "fire_smouldering"
    FIRE_FLAMING = "fire_flaming"
    FIRE_FLASHOVER = "fire_flashover"
    FIRE_BURNT_OUT = "fire_burnt_out"
    SUPPRESSED_BY_AGENT = "suppressed_by_agent"
    SUPPRESSED_BY_WATER = "suppressed_by_water"
    SELF_EXTINGUISHED_OXYGEN_STARVED = "self_extinguished_oxygen_starved"
    OCCUPANTS_ENTERED = "occupants_entered"
    OCCUPANTS_LEFT = "occupants_left"

    def __repr__(self) -> str:
        return repr(self.value)


SuppressionReason: TypeAlias = Literal[
    WorldEventName.SUPPRESSED_BY_AGENT,
    WorldEventName.SUPPRESSED_BY_WATER,
    WorldEventName.SELF_EXTINGUISHED_OXYGEN_STARVED,
]


class RackSource(Protocol):
    """Data-center model that provides the simulated rack identifiers."""

    def rack_ids(self) -> Iterable[int]: ...


class RackPhysicsSource(Protocol):
    """Source of each rack's physical state, e.g. a ``PlantStateGuard``."""

    def rack_physics(self, rack_id: int) -> RackPhysics | None:
        """Return a copy of the rack's physical state, or ``None`` for an unknown rack."""
        ...


class RandomSource(Protocol):
    """RNG stream used for world decisions, e.g. ``random.Random``."""

    def random(self) -> float: ...

    def randint(self, a: int, b: int) -> int: ...


class FireSnapshot(TypedDict):
    """Serializable fire state returned by ``FireStateMachine.snapshot()``."""

    rack_id: int
    phase: FirePhase
    ticks_in_phase: float
    intensity: float
    cause: str | None
    electrical: bool
    fuel_remaining: float
    residual_smoulder: float


class WorldEvent(TypedDict):
    """Event record kept in the engine history and returned by ``step()``.

    ``event`` is a ``WorldEventName``. ``detail`` depends on the event:
    ``cause`` and ``electrical`` for ignition, ``phase`` and ``cause`` for
    the other fire events, ``stay_ticks`` for ``occupants_entered``, and empty
    for ``occupants_left``.
    """

    timestamp: str
    rack_id: int
    event: WorldEventName
    detail: dict[str, object]


class IgniteError(TypedDict):
    """Result of ``EventEngine.ignite()`` for an unknown rack."""

    error: str


class FireStateMachine:
    """
    Track the mutable fire lifecycle for one rack.

    A new machine starts in ``none``. Ignition starts at ``ignition`` and may
    progress through ``smouldering``, ``flaming``, and ``flashover``. Above
    ``CATCH_FIRE_TEMPERATURE_LOW`` an ``ignition`` or ``smouldering`` rack can
    also advance straight to ``flaming`` on heat alone (``ignition`` skips
    ``smouldering`` entirely), with a chance that climbs to certainty at
    ``CATCH_FIRE_TEMPERATURE_HIGH``; see ``step()``. Agent, water, or oxygen
    starvation can suppress a fire. A suppressed fire is not out: it keeps a
    residual smoulder that fades while it is protected, and it re-ignites if
    the material stays hot and dry and the protection is gone. It becomes
    ``burnt_out`` once its fuel is used up, or after its minimum dwell time
    when the material has cooled and the smoulder has faded. Every active
    fire also burns fuel, and becomes ``burnt_out`` when none is left.

    ``step()`` advances the machine by ``dt_seconds`` of simulated time (a tick
    is one second) and returns the name of the event it caused, or ``None``. A
    re-ignition is reported as ``fire_smouldering``. ``source_terms()`` returns
    the current per-second sensor deltas, while ``snapshot()`` returns a
    serializable view of the machine state. A burnt-out fire produces no
    source terms; a suppressed one only its residual smoulder.

    The machine is not thread-safe. Callers must synchronize all operations
    that read or mutate its state. Lifecycle decisions are written at INFO
    level to the supplied logger with a ``[World]`` prefix.

    Lifecycle, with the rules from ``PHASE_MIN_TICKS``, ``PHASE_ADVANCE_PROB``
    and the oxygen and temperature thresholds:

    ```mermaid
    stateDiagram-v2
        [*] --> none
        none --> ignition: hazard roll or ignite()
        ignition --> smouldering: dwell time and roll
        ignition --> flaming: dwell time, roll, hot enough (catch-fire range)
        smouldering --> flaming: dwell time, roll, enough oxygen or hot enough (catch-fire range)
        flaming --> flashover: dwell time, roll, enough oxygen, hot enough
        ignition --> suppressed: agent, water or oxygen starvation
        smouldering --> suppressed: agent, water or oxygen starvation
        flaming --> suppressed: agent, water or oxygen starvation
        flashover --> suppressed: agent, water or oxygen starvation
        suppressed --> smouldering: re-ignition, hot and dry material without protection
        suppressed --> burnt_out: fuel used up, or dwell time and cooled material
        ignition --> burnt_out: fuel used up
        smouldering --> burnt_out: fuel used up
        flaming --> burnt_out: fuel used up
        flashover --> burnt_out: fuel used up
        burnt_out --> [*]
    ```

    ``ignite()`` restarts the fire at ``ignition`` from any phase, including
    ``suppressed`` and ``burnt_out``. A rack that has burnt out is not
    ignited again by the hazard roll; only ``ignite()`` or a new machine
    does that.

    Args:
        rack_id: Identifier of the rack represented by this machine.
        logger: Optional logger for lifecycle decisions. If omitted, the
            module logger is used.
    """

    PHASES: Final[tuple[FirePhase, ...]] = (
        "none",
        "ignition",
        "smouldering",
        "flaming",
        "flashover",
        "suppressed",
        "burnt_out",
    )

    # Per-second source terms injected into the rack while the phase is active.
    # Heat and smoke enter at the top of the rack, CO2 and oxygen depletion at
    # the bottom (see ``EventEngine.step()``).
    PHASE_SOURCE: Final[Mapping[FirePhase, Mapping[str, float]]] = {
        "ignition": {"temperature": 8.0, "smoke": 1.0, "co2": 200.0, "oxygen": -0.05},
        "smouldering": {"temperature": 3.0, "smoke": 6.0, "co2": 900.0, "oxygen": -0.15},
        "flaming": {"temperature": 45.0, "smoke": 9.0, "co2": 2500.0, "oxygen": -0.6},
        "flashover": {"temperature": 120.0, "smoke": 12.0, "co2": 4000.0, "oxygen": -1.0},
    }

    # Minimum dwell time in a phase, in simulated seconds, before it may advance.
    PHASE_MIN_TICKS: Final[Mapping[FirePhase, int]] = {
        "ignition": 2,
        "smouldering": 3,
        "flaming": 4,
        "suppressed": 6,
    }

    # Probability per second of advancing once the dwell time and the physical
    # preconditions are satisfied; other step sizes are scaled to match.
    PHASE_ADVANCE_PROB: Final[Mapping[FirePhase, float]] = {
        "ignition": 0.55,
        "smouldering": 0.12,
        "flaming": 0.2,
    }

    # Oxygen needed to sustain or grow combustion.
    OXYGEN_SUSTAIN: Final[float] = 12.0
    OXYGEN_GROWTH: Final[float] = 16.0
    FLASHOVER_TEMPERATURE: Final[float] = 400.0

    # Statistical catch-fire range: an "ignition"- or "smouldering"-phase rack
    # at least this hot can advance straight to "flaming" (skipping
    # "smouldering" entirely from "ignition") even if the ordinary per-phase
    # roll fails, with a chance that ramps linearly from 0% at the low end to
    # a certain 100% at the high end. Below common plastics' autoignition
    # temperatures (polyethylene ~330 C, ABS ~390-480 C), but hot enough that
    # sustained combustion is no longer implausible given fuel and the oxygen
    # already required to reach this point without self-extinguishing (see
    # the suppression check in ``step()``).
    CATCH_FIRE_TEMPERATURE_LOW: Final[float] = 160.0
    CATCH_FIRE_TEMPERATURE_HIGH: Final[float] = 300.0

    # Fuel. A fire starts with 100 units and burns ``FUEL_BURN_RATE`` per unit
    # of intensity and second; a smouldering residue burns far more slowly.
    FUEL_INITIAL: Final[float] = 100.0
    FUEL_BURN_RATE: Final[float] = 0.2
    RESIDUAL_FUEL_BURN: Final[float] = 0.05

    # Residual smoulder of a suppressed fire: its starting level (the larger of
    # the minimum and a share of the intensity at suppression), its decay rate
    # per second with and without protection, and the per-unit source terms.
    RESIDUAL_MIN: Final[float] = 0.05
    RESIDUAL_FRACTION: Final[float] = 0.3
    RESIDUAL_DECAY_PROTECTED: Final[float] = 0.1
    RESIDUAL_DECAY_UNPROTECTED: Final[float] = 0.015
    RESIDUAL_SOURCE: Final[Mapping[str, float]] = {"temperature": 0.5, "smoke": 0.8, "co2": 50.0}

    # A suppressed fire re-ignites, with this probability per second, while
    # unprotected material is at least this hot and no wetter than this.
    REIGNITION_TEMPERATURE: Final[float] = 80.0
    REIGNITION_MAX_WETNESS: Final[float] = 0.4
    REIGNITION_PROBABILITY: Final[float] = 0.15

    # A suppressed fire is out once the material is cooler than this and the
    # residual smoulder is below the second value.
    BURNT_OUT_TEMPERATURE: Final[float] = 45.0
    BURNT_OUT_RESIDUAL: Final[float] = 0.01

    def __init__(self, rack_id: int, logger: LoggerLike | None = None) -> None:
        """Create a fire machine in the initial ``none`` phase.

        Args:
            rack_id: Identifier of the rack represented by this machine.
            logger: Optional logger for lifecycle decisions.
        """
        self.rack_id: int = rack_id
        self._logger: LoggerLike = logger if logger is not None else logging.getLogger(__name__)
        self.phase: FirePhase = "none"
        self.ticks_in_phase: float = 0.0  # Simulated seconds spent in the current phase.
        self.intensity: float = 0.0
        self.cause: str | None = None
        self.electrical: bool = False
        self.fuel_remaining: float = self.FUEL_INITIAL
        self.residual_smoulder: float = 0.0

    def _log(self, msg: str, *args: object) -> None:
        """Log at DEBUG only if the logger exists and DEBUG is enabled."""
        log_if_enabled(self._logger, logging.DEBUG, msg, *args)

    def is_active(self) -> bool:
        """Return whether this phase currently contributes fire source terms."""
        return self.phase in self.PHASE_SOURCE

    def ignite(self, cause: str, electrical: bool) -> None:
        """Start or restart ignition and initialize its phase state.

        Args:
            cause: Description of the ignition cause.
            electrical: Whether the fire depends on rack electrical power.
        """
        previous_phase = self.phase
        self.phase = "ignition"
        self.ticks_in_phase = 0.0
        self.intensity = 0.2
        self.cause = cause
        self.electrical = electrical
        self.fuel_remaining = self.FUEL_INITIAL
        self.residual_smoulder = 0.0
        self._log(
            "[World] Rack %s fire transition: %s -> ignition (cause=%s, electrical=%s)",
            self.rack_id,
            previous_phase,
            cause,
            electrical,
        )

    def snapshot(self) -> FireSnapshot:
        """Return the current fire state as a serializable dictionary."""
        return {
            "rack_id": self.rack_id,
            "phase": self.phase,
            "ticks_in_phase": self.ticks_in_phase,
            "intensity": round(self.intensity, 3),
            "cause": self.cause,
            "electrical": self.electrical,
            "fuel_remaining": round(self.fuel_remaining, 3),
            "residual_smoulder": round(self.residual_smoulder, 3),
        }

    def source_terms(self) -> dict[str, float]:
        """Return per-second measurand deltas for the current phase.

        An active phase gives its source terms scaled by the fire intensity. A
        suppressed fire still gives off its residual smoulder. Other phases
        return an empty dictionary.
        """
        if self.phase == "suppressed":
            return {measurand: gain * self.residual_smoulder for measurand, gain in self.RESIDUAL_SOURCE.items()}
        base = self.PHASE_SOURCE.get(self.phase)
        if not base:
            return {}
        return {measurand: gain * self.intensity for measurand, gain in base.items()}

    def step(
        self,
        rng: RandomSource,
        oxygen: float,
        temperature: float,
        agent: float,
        sprinkler_on: float,
        powered: bool,
        dt_seconds: float = 1.0,
        stored_temperature: float | None = None,
        wetness: float = 0.0,
    ) -> WorldEventName | None:
        """
        Advance the fire lifecycle by ``dt_seconds`` of simulated time.

        Suppression conditions are checked before phase-growth rolls. Eligible
        phases must satisfy their dwell time and growth preconditions before a
        transition can occur. Per-second probabilities are scaled to the step size.

        Args:
            rng: Random-number generator providing ``random()``.
            oxygen: Rack oxygen level.
            temperature: Rack temperature.
            agent: Fire-suppressant agent level.
            sprinkler_on: Effective sprinkler state, where 0.5 or greater is on.
            powered: Whether the rack currently has power.
            dt_seconds: Simulated time covered by this step.
            stored_temperature: Heat held in the rack's equipment; a suppressed
                fire re-ignites from the hotter of this and ``temperature``.
                ``None`` means the same as ``temperature``.
            wetness: How wet the rack is, from 0 to 1; a wet rack does not re-ignite.

        Returns:
            The event name of the phase change (a ``fire_*`` name) or of the
            suppression (a ``SuppressionReason``), or ``None`` when nothing
            happens.
        """
        self.ticks_in_phase += dt_seconds

        if self.phase in {"none", "burnt_out"}:
            return None

        if self.phase == "suppressed":
            protected = self._suppression_reason(oxygen, agent, sprinkler_on) is not None
            decay = self.RESIDUAL_DECAY_PROTECTED if protected else self.RESIDUAL_DECAY_UNPROTECTED
            self.residual_smoulder *= max(0.0, 1.0 - decay * dt_seconds)
            hot_material = max(temperature, temperature if stored_temperature is None else stored_temperature)
            self.fuel_remaining = max(
                0.0, self.fuel_remaining - self.residual_smoulder * self.RESIDUAL_FUEL_BURN * dt_seconds
            )
            if (
                not protected
                and hot_material >= self.REIGNITION_TEMPERATURE
                and wetness < self.REIGNITION_MAX_WETNESS
                and oxygen >= self.OXYGEN_GROWTH
                and self.fuel_remaining > 0.0
            ):
                probability = 1.0 - (1.0 - self.REIGNITION_PROBABILITY) ** dt_seconds
                if rng.random() < probability:
                    self._log(
                        "[World] Rack %s fire decision: re-ignite (material=%.1f wetness=%.2f)",
                        self.rack_id,
                        hot_material,
                        wetness,
                    )
                    self.intensity = max(0.15, self.residual_smoulder)
                    self._transition("smouldering")
                    return WorldEventName.FIRE_SMOULDERING
            if self.ticks_in_phase >= self.PHASE_MIN_TICKS["suppressed"] and (
                self.fuel_remaining <= 0.0
                or (hot_material < self.BURNT_OUT_TEMPERATURE and self.residual_smoulder < self.BURNT_OUT_RESIDUAL)
            ):
                self._transition("burnt_out")
                return WorldEventName.FIRE_BURNT_OUT
            return None

        self.fuel_remaining = max(0.0, self.fuel_remaining - self.intensity * self.FUEL_BURN_RATE * dt_seconds)
        if self.fuel_remaining <= 0.0:
            self.intensity = 0.0
            self._transition("burnt_out")
            return WorldEventName.FIRE_BURNT_OUT
        suppression = self._suppression_reason(oxygen, agent, sprinkler_on)
        if suppression is not None:
            self.residual_smoulder = max(self.RESIDUAL_MIN, self.intensity * self.RESIDUAL_FRACTION)
            self.intensity = 0.0
            self._log(
                "[World] Rack %s fire decision: suppress (%s)",
                self.rack_id,
                suppression,
            )
            self._transition("suppressed")
            return suppression

        # An electrical fire loses its energy source when the rack is isolated.
        growth_ceiling = 1.0 if (powered or not self.electrical) else 0.45
        self.intensity = min(growth_ceiling, self.intensity + 0.08 * dt_seconds)

        min_ticks = self.PHASE_MIN_TICKS.get(self.phase, 0)
        if self.ticks_in_phase < min_ticks:
            self._log(
                "[World] Rack %s fire advance deferred: phase=%s ticks=%s minimum=%s",
                self.rack_id,
                self.phase,
                self.ticks_in_phase,
                min_ticks,
            )
            return None

        base_probability = self.PHASE_ADVANCE_PROB.get(self.phase, 0.0)
        probability = 1.0 - (1.0 - base_probability) ** dt_seconds

        # Statistical catch-fire range: a sufficiently hot ignition or
        # smouldering rack can advance even if the ordinary roll above fails.
        # Reaching this point already implies enough oxygen to sustain
        # combustion -- otherwise the suppression check above would have
        # already moved the rack to "suppressed" this same tick -- so no
        # separate oxygen floor is needed here.
        catching_fire = False
        if self.phase in {"ignition", "smouldering"} and temperature >= self.CATCH_FIRE_TEMPERATURE_LOW:
            catch_fire_ramp = min(
                1.0,
                (temperature - self.CATCH_FIRE_TEMPERATURE_LOW)
                / (self.CATCH_FIRE_TEMPERATURE_HIGH - self.CATCH_FIRE_TEMPERATURE_LOW),
            )
            catch_fire_probability = 1.0 - (1.0 - catch_fire_ramp) ** dt_seconds
            if catch_fire_probability > probability:
                probability = catch_fire_probability
                catching_fire = True

        roll = rng.random()
        if roll >= probability:
            self._log(
                "[World] Rack %s fire advance roll: phase=%s roll=%.6f threshold=%.6f decision=stay",
                self.rack_id,
                self.phase,
                roll,
                probability,
            )
            return None

        self._log(
            "[World] Rack %s fire advance roll: phase=%s roll=%.6f threshold=%.6f decision=advance candidate",
            self.rack_id,
            self.phase,
            roll,
            probability,
        )

        if self.phase == "ignition":
            if catching_fire:
                self._transition("flaming")
                return WorldEventName.FIRE_FLAMING
            self._transition("smouldering")
            return WorldEventName.FIRE_SMOULDERING

        if self.phase == "smouldering" and (catching_fire or oxygen >= self.OXYGEN_GROWTH):
            self._transition("flaming")
            return WorldEventName.FIRE_FLAMING

        if self.phase == "flaming" and oxygen >= self.OXYGEN_GROWTH and temperature >= self.FLASHOVER_TEMPERATURE:
            self._transition("flashover")
            return WorldEventName.FIRE_FLASHOVER

        self._log(
            "[World] Rack %s fire advance rejected: phase=%s oxygen=%.3f temperature=%.3f",
            self.rack_id,
            self.phase,
            oxygen,
            temperature,
        )
        return None

    def _suppression_reason(self, oxygen: float, agent: float, sprinkler_on: float) -> SuppressionReason | None:
        """Return the first applicable suppression reason, or ``None``.

        Agent suppression takes precedence over water, which takes precedence
        over oxygen starvation.
        """
        if agent >= 8.0:
            return WorldEventName.SUPPRESSED_BY_AGENT
        if sprinkler_on >= 0.5:
            return WorldEventName.SUPPRESSED_BY_WATER
        if oxygen < self.OXYGEN_SUSTAIN:
            return WorldEventName.SELF_EXTINGUISHED_OXYGEN_STARVED
        return None

    def _transition(self, phase: FirePhase) -> None:
        """Set a new phase and reset its dwell counter."""
        previous_phase = self.phase
        self.phase = phase
        self.ticks_in_phase = 0.0
        self._log(
            "[World] Rack %s fire transition: %s -> %s",
            self.rack_id,
            previous_phase,
            phase,
        )


class EventEngine:
    """
    Simulate autonomous fire and occupancy events across the data center.

    The engine owns one :class:`FireStateMachine` per rack, per-rack occupant
    stay timers, and a bounded history of recorded world events.

    Occupancy is split across two calls so a caller can place them either
    side of its own world-sim step: ``evaluate_arrivals()`` rolls for new
    occupants and should be called *before* that step, so an arrival reacts
    to the state as of the end of the previous tick and this tick's physics
    immediately account for the new occupant. ``step()`` advances fire
    ignition and growth and rolls for occupant departures, and should be
    called *after* that step, so both react to this tick's own physics. It
    converts active fire phases into additive per-tick sensor-state
    injections.

    ``step()`` reads the supplied true-state and actuator mappings and may
    update ``occupancy_target`` when occupants leave; ``evaluate_arrivals()``
    may update it when occupants arrive. ``step()`` returns a pair: a mapping
    of sensor names to additive deltas, and the events created during that
    tick; ``evaluate_arrivals()`` returns only the events. When the engine is
    disabled, both return empty collections without advancing state.

    ``ignite()`` starts a fire directly and returns its snapshot, or an error
    mapping for an unknown rack. ``reset()`` clears fires, stay timers, and
    retained event history. The event history is capped at ``MAX_EVENTS``;
    ``events()`` returns a copy of the requested most recent entries.

    Random-number generators are supplied to ``evaluate_arrivals()`` and
    ``step()`` rather than created by the engine, so callers control
    reproducibility and must preserve the RNG call sequence. The engine and
    its fire machines are not thread-safe; all reads and mutations must be
    externally synchronized (see the module documentation).

    Recorded events and roll/state-machine decisions are logged at INFO level
    with a ``[World]`` prefix. Unless ``logTarget`` is a logger, the engine
    makes a local INFO-level logger writing to that stream (stderr if ``None``).

    Args:
        datacenter: Data-center model whose racks are simulated. Only its
            rack ids are read, once, at construction; the reference is kept
            for future use.
        plant: Source of each rack's stored heat and wetness, which a
            suppressed fire needs to decide whether it re-ignites.
        enabled: Whether autonomous events are enabled.
        ignition_scale: Multiplier applied to ignition probabilities.
        occupancy_scale: Multiplier applied to occupancy probabilities.
        logTarget: Logger, text stream, or ``None`` (stderr) for world logs.
    """

    BASE_IGNITION_RATE: Final[float] = 0.0008
    ELECTRICAL_POWER_THRESHOLD: Final[float] = 9.0
    ELECTRICAL_RATE: Final[float] = 0.006
    THERMAL_TEMPERATURE_THRESHOLD: Final[float] = 45.0
    THERMAL_RATE: Final[float] = 0.004

    # Statistical smouldering range: once a rack is at least this hot, the
    # thermal ignition risk ramps linearly from 0% at the low end to a
    # certain 100% at the high end, on top of (never below) the small,
    # flat thermal term above. 125 sits above the -55..125 C rating of
    # military-grade electronics; 160 is within the range where self-heating
    # ignition of PCB substrate, insulation and other plastics is expected.
    SMOULDER_TEMPERATURE_LOW: Final[float] = 125.0
    SMOULDER_TEMPERATURE_HIGH: Final[float] = 160.0

    # Not Final: tests tune these per instance.
    ARRIVAL_RATE: float = 0.004
    STAY_TICKS: tuple[int, int] = (20, 60)

    MAX_EVENTS: Final[int] = 200

    def __init__(
        self,
        datacenter: RackSource,
        plant: RackPhysicsSource,
        enabled: bool = True,
        ignition_scale: float = 1.0,
        occupancy_scale: float = 1.0,
        logTarget: LogTarget = None,
    ) -> None:
        """Initialize per-rack fire and occupancy state.

        Args:
            datacenter: Model providing the rack identifiers. The reference is
                kept for future use.
            plant: Source of rack physics, read by ``step()`` for each fire.
            enabled: Whether autonomous events are evaluated by ``step()``.
            ignition_scale: Multiplier for calculated ignition probabilities.
            occupancy_scale: Multiplier for occupant-arrival probability.
            logTarget: Logger, text stream, or ``None`` (stderr).
        """
        # The datacenter reference is reserved for future use; nothing reads it yet.
        self._datacenter: RackSource = datacenter
        self._plant: RackPhysicsSource = plant
        self._logger: LoggerLike = configure_logger(
            logTarget,
            f"{__name__}.EventEngine.{id(self)}",
            level=logging.INFO,
        )
        self.enabled: bool = bool(enabled)
        self._ignition_scale: float = float(ignition_scale)
        self._occupancy_scale: float = float(occupancy_scale)
        # Read once: the protocol only promises an iterable, which may be single-use.
        rack_ids: tuple[int, ...] = tuple(datacenter.rack_ids())
        self._fires: dict[int, FireStateMachine] = {
            rack_id: FireStateMachine(rack_id, logger=self._logger)
            for rack_id in rack_ids
        }
        self._stay_timers: dict[int, float] = {rack_id: 0.0 for rack_id in rack_ids}
        self._events: list[WorldEvent] = []

    def _log(self, msg: str, *args: object) -> None:
        """Log at DEBUG only if the logger exists and DEBUG is enabled."""
        log_if_enabled(self._logger, logging.DEBUG, msg, *args)

    def reset(self) -> None:
        """Clear fire states, occupancy timers, and retained event history.

        The set of racks and the ``enabled`` flag are left unchanged.
        """
        for rack_id in self._fires:
            self._fires[rack_id] = FireStateMachine(rack_id, logger=self._logger)
            self._stay_timers[rack_id] = 0.0
        self._events = []

    def fire_states(self) -> dict[str, FireSnapshot]:
        """Return a rack-keyed snapshot of all fire machines."""
        return {f"rack{rack_id}": fire.snapshot() for rack_id, fire in self._fires.items()}

    def active_fire_count(self) -> int:
        """Return the number of fire machines currently producing source terms."""
        return sum(1 for fire in self._fires.values() if fire.is_active())

    def events(self, limit: int = 50) -> list[WorldEvent]:
        """Return the most recent recorded events as a new list.

        The list is a copy, but the event dictionaries in it are the stored
        ones and must not be modified.

        Args:
            limit: Maximum number of events to return. Non-positive values
                return an empty list.
        """
        if limit <= 0:
            return []
        return list(self._events[-limit:])

    def ignite(
        self, rack_id: int, cause: str = "manual", electrical: bool = False
    ) -> FireSnapshot | IgniteError:
        """Manually ignite a rack and record the ignition event.

        Args:
            rack_id: Rack to ignite.
            cause: Description stored with the ignition event.
            electrical: Whether the fire is tied to electrical power.

        Returns:
            The rack fire snapshot, or an error dictionary for an unknown rack.
        """
        fire = self._fires.get(rack_id)
        if fire is None:
            return {"error": f"Unknown rack {rack_id}"}
        fire.ignite(cause, electrical)
        self._record(rack_id, WorldEventName.FIRE_IGNITION, {"cause": cause, "electrical": electrical})
        return fire.snapshot()

    def step(
        self,
        true_state: Mapping[str, float],
        actuator_effective: Mapping[str, float],
        occupancy_target: MutableMapping[int, float],
        event_rng: RandomSource,
        dt_seconds: float = 1.0,
    ) -> tuple[dict[str, float], list[WorldEvent]]:
        """
        Advance fire dynamics and occupant departures for one tick.

        Call this *after* this tick's world-sim step (``evolve_step()``), so
        fire growth and departures react to this tick's own physics.
        Arrivals are handled separately by ``evaluate_arrivals()``, called
        *before* the world-sim step; see that method.

        ``true_state`` and ``actuator_effective`` are read-only inputs;
        ``occupancy_target`` may be updated when occupants leave.

        Args:
            true_state: This tick's latent sensor values keyed by sensor name.
            actuator_effective: Effective actuator values keyed by actuator name.
            occupancy_target: Mutable mapping of rack IDs to target occupancy.
            event_rng: RNG used for ignition and fire-phase advancement.
            dt_seconds: Duration represented by this tick, used to scale injections.

        Returns:
            A pair ``(injections, events)``. ``injections`` maps sensor names to
            additive deltas; ``events`` contains records created in this tick.
            Both are empty when autonomous events are disabled.
        """
        injections: dict[str, float] = {}
        tick_events: list[WorldEvent] = []
        if not self.enabled:
            return injections, tick_events

        for rack_id, fire in self._fires.items():
            oxygen = self._rack_min(true_state, rack_id, "oxygen", 21.0)
            temperature = self._rack_max(true_state, rack_id, "temperature", 15.0)
            agent = self._rack_min(true_state, rack_id, "gas_agent", 0.0)
            power = self._rack_max(true_state, rack_id, "power", 0.0)
            sprinkler = actuator_effective.get(f"rack{rack_id}-sprinkler", 0.0)
            powered = power > 0.5

            if fire.phase == "none":
                cause, electrical = self._ignition_roll(event_rng, power, temperature, rack_id, dt_seconds)
                if cause:
                    fire.ignite(cause, electrical)
                    tick_events.append(self._record(rack_id, WorldEventName.FIRE_IGNITION, {
                        "cause": cause,
                        "electrical": electrical,
                    }))
            else:
                physics = self._plant.rack_physics(rack_id)
                transition = fire.step(
                    event_rng,
                    oxygen,
                    temperature,
                    agent,
                    sprinkler,
                    powered,
                    dt_seconds=dt_seconds,
                    stored_temperature=physics["stored_temperature"] if physics else None,
                    wetness=physics["wetness"] if physics else 0.0,
                )
                if transition is not None:
                    tick_events.append(self._record(rack_id, transition, {
                        "phase": fire.phase,
                        "cause": fire.cause,
                    }))

            for measurand, delta in fire.source_terms().items():
                position = "top" if measurand in {"temperature", "smoke"} else "bottom"
                name = f"rack{rack_id}-{position}-{measurand}"
                if name in true_state:
                    injections[name] = injections.get(name, 0.0) + delta * dt_seconds

            departure_event = self._departure_roll(rack_id, occupancy_target, dt_seconds)
            if departure_event is not None:
                tick_events.append(departure_event)

        return injections, tick_events

    def evaluate_arrivals(
        self,
        true_state: Mapping[str, float],
        actuator_effective: Mapping[str, float],
        occupancy_target: MutableMapping[int, float],
        occupancy_rng: RandomSource,
        dt_seconds: float = 1.0,
    ) -> list[WorldEvent]:
        """
        Roll for new occupants arriving, for one tick.

        Call this *before* this tick's world-sim step (``evolve_step()``), so
        ``true_state`` is the state as published at the end of the previous
        tick: an arrival reacts to conditions as they were a moment ago, never
        to a hazard that only appears later in this same tick. A successful
        arrival updates ``occupancy_target`` immediately, so this tick's
        physics already account for the new occupant's heat and CO2 load.
        Departures are handled separately by ``step()``, called after the
        world-sim step.

        Args:
            true_state: Latent sensor values as of the end of the previous tick.
            actuator_effective: Effective actuator values keyed by actuator name.
            occupancy_target: Mutable mapping of rack IDs to target occupancy.
            occupancy_rng: RNG used for arrival decisions and stay times.
            dt_seconds: Duration represented by this tick, used to scale the
                arrival probability.

        Returns:
            Events created in this tick; empty when autonomous events are disabled.
        """
        tick_events: list[WorldEvent] = []
        if not self.enabled:
            return tick_events

        # Room-wide arrival lockdown: no one enters any rack once any rack has
        # an active fire, an engaged alarm/evac_light, or smoke/temperature
        # above the early-warning lockdown thresholds.
        arrival_lockdown = self._arrival_lockdown_active(true_state, actuator_effective)

        for rack_id in self._fires:
            arrival_event = self._arrival_roll(
                rack_id, occupancy_target, actuator_effective, occupancy_rng, arrival_lockdown, dt_seconds
            )
            if arrival_event is not None:
                tick_events.append(arrival_event)

        return tick_events

    def _arrival_lockdown_active(
        self, true_state: Mapping[str, float], actuator_effective: Mapping[str, float]
    ) -> bool:
        """Return whether new arrivals are halted room-wide this tick.

        True once any rack has an active fire, an engaged alarm or
        evac_light, or smoke/temperature above the lockdown thresholds.
        """
        thresholds = DeviceCatalog.HAZARD_THRESHOLDS
        smoke_limit = thresholds["arrival_lockdown_smoke"]
        temperature_limit = thresholds["arrival_lockdown_temperature"]

        for rack_id, fire in self._fires.items():
            if fire.is_active():
                return True
            alarm = actuator_effective.get(f"rack{rack_id}-alarm", 0.0)
            evac = actuator_effective.get(f"rack{rack_id}-evac_light", 0.0)
            if max(alarm, evac) >= 0.5:
                return True
            if self._rack_max(true_state, rack_id, "smoke", 0.0) >= smoke_limit:
                return True
            if self._rack_max(true_state, rack_id, "temperature", 15.0) >= temperature_limit:
                return True
        return False

    def _ignition_roll(
        self, rng: RandomSource, power: float, temperature: float, rack_id: int, dt_seconds: float = 1.0
    ) -> tuple[str | None, bool]:
        """Roll for ignition and select a cause when ignition occurs.

        Electrical overload and high temperature increase the base
        probability. Above ``SMOULDER_TEMPERATURE_LOW``, thermal risk ramps
        to a certainty at ``SMOULDER_TEMPERATURE_HIGH``, overriding (never
        reducing) the flat thermal term for ordinary operating temperatures.
        The per-second probability is then scaled to ``dt_seconds`` the same
        way ``FireStateMachine.step()`` scales its own phase-advance rolls.

        Args:
            rng: Random-number generator providing ``random()``.
            power: Current rack power level.
            temperature: Current rack temperature.
            rack_id: Rack identifier included in the decision log.
            dt_seconds: Simulated time covered by this tick.

        Returns:
            ``(cause, electrical)`` on ignition, otherwise ``(None, False)``.
        """
        probability = self.BASE_IGNITION_RATE
        electrical = False

        if power >= self.ELECTRICAL_POWER_THRESHOLD:
            overload = (power - self.ELECTRICAL_POWER_THRESHOLD) / 10.0
            probability += self.ELECTRICAL_RATE * min(1.0, overload)
            electrical = True

        if temperature >= self.THERMAL_TEMPERATURE_THRESHOLD:
            excess = (temperature - self.THERMAL_TEMPERATURE_THRESHOLD) / 30.0
            probability += self.THERMAL_RATE * min(1.0, excess)

        if temperature >= self.SMOULDER_TEMPERATURE_LOW:
            smoulder_ramp = min(
                1.0,
                (temperature - self.SMOULDER_TEMPERATURE_LOW)
                / (self.SMOULDER_TEMPERATURE_HIGH - self.SMOULDER_TEMPERATURE_LOW),
            )
            probability = max(probability, smoulder_ramp)

        scaled_probability = min(1.0, probability * self._ignition_scale)
        threshold = 1.0 - (1.0 - scaled_probability) ** dt_seconds
        roll = rng.random()
        if roll >= threshold:
            self._log(
                "[World] Rack ignition roll: rack=%s power=%.3f temperature=%.3f roll=%.6f threshold=%.6f decision=no ignition",
                rack_id,
                power,
                temperature,
                roll,
                threshold,
            )
            return None, False

        if electrical:
            cause, is_electrical = "electrical_overload", True
        elif temperature >= self.THERMAL_TEMPERATURE_THRESHOLD:
            cause, is_electrical = "thermal_runaway", False
        else:
            cause, is_electrical = "random_fault", False
        self._log(
            "[World] Rack ignition roll: rack=%s power=%.3f temperature=%.3f roll=%.6f threshold=%.6f decision=ignite cause=%s",
            rack_id,
            power,
            temperature,
            roll,
            threshold,
            cause,
        )
        return cause, is_electrical

    def _arrival_roll(
        self,
        rack_id: int,
        occupancy_target: MutableMapping[int, float],
        actuator_effective: Mapping[str, float],
        rng: RandomSource,
        arrival_lockdown: bool = False,
        dt_seconds: float = 1.0,
    ) -> WorldEvent | None:
        """Roll for a new occupant arriving at an unoccupied rack.

        A rack with a stay timer already running (occupied, or mid-departure)
        is never rolled for a new arrival. Existing evacuation signals and
        occupancy also suppress the roll, and ``arrival_lockdown`` suppresses
        it room-wide regardless of this rack's own state. A successful
        arrival updates ``occupancy_target`` and starts a random stay timer.
        ``ARRIVAL_RATE`` is a per-second probability, scaled to ``dt_seconds``
        the same way the fire machine scales its own rolls.

        Args:
            rack_id: Rack whose arrival is evaluated.
            occupancy_target: Mutable mapping of rack IDs to target occupancy.
            actuator_effective: Effective alarm and evacuation-light states.
            rng: Random-number generator providing ``random()`` and ``randint()``.
            arrival_lockdown: Whether any rack's fire, alarm/evac_light or
                hazard level currently halts new arrivals everywhere.
            dt_seconds: Simulated time covered by this tick.

        Returns:
            An event record on a successful arrival; otherwise ``None``.
        """
        if self._stay_timers.get(rack_id, 0.0) > 0.0:
            return None

        alarm = actuator_effective.get(f"rack{rack_id}-alarm", 0.0)
        evac = actuator_effective.get(f"rack{rack_id}-evac_light", 0.0)
        evacuating = max(alarm, evac) >= 0.5

        if evacuating or arrival_lockdown or occupancy_target.get(rack_id, 0.0) > 0.05:
            self._log(
                "[World] Rack occupancy decision: rack=%s no arrival roll (%s)",
                rack_id,
                "evacuation active" if evacuating
                else "arrival lockdown" if arrival_lockdown
                else "occupants already present",
            )
            return None

        scaled_rate = min(1.0, self.ARRIVAL_RATE * self._occupancy_scale)
        threshold = 1.0 - (1.0 - scaled_rate) ** dt_seconds
        roll = rng.random()
        if roll >= threshold:
            self._log(
                "[World] Rack occupancy roll: rack=%s roll=%.6f threshold=%.6f decision=no arrival",
                rack_id,
                roll,
                threshold,
            )
            return None

        low, high = self.STAY_TICKS
        self._stay_timers[rack_id] = float(rng.randint(low, high))
        occupancy_target[rack_id] = 1.0
        self._log(
            "[World] Rack occupancy roll: rack=%s roll=%.6f threshold=%.6f decision=arrival stay_ticks=%s",
            rack_id,
            roll,
            threshold,
            self._stay_timers[rack_id],
        )
        return self._record(rack_id, WorldEventName.OCCUPANTS_ENTERED, {
            "stay_ticks": self._stay_timers[rack_id],
        })

    def _departure_roll(
        self,
        rack_id: int,
        occupancy_target: MutableMapping[int, float],
        dt_seconds: float = 1.0,
    ) -> WorldEvent | None:
        """Advance a rack's occupant stay timer, or clear it if egress already emptied the rack.

        Called after this tick's world-sim step, so a departure reflects this
        tick's own physics and fire growth rather than last tick's. The timer
        is counted down in simulated seconds, so ``STAY_TICKS`` keeps its
        meaning regardless of ``dt_seconds``: a smaller ``dt_seconds`` simply
        takes proportionally more real ticks to run out.

        Args:
            rack_id: Rack whose stay timer is advanced.
            occupancy_target: Mutable mapping of rack IDs to target occupancy.
            dt_seconds: Simulated time covered by this tick.

        Returns:
            An event record when occupants leave; otherwise ``None``.
        """
        timer = self._stay_timers.get(rack_id, 0.0)
        if timer <= 0.0:
            return None

        # Egress already pushed the crew out; drop the remaining stay time.
        if occupancy_target.get(rack_id, 0.0) <= 0.05:
            self._stay_timers[rack_id] = 0.0
            self._log(
                "[World] Rack occupancy decision: rack=%s cancel stay timer after egress",
                rack_id,
            )
            return None

        self._stay_timers[rack_id] = max(0.0, timer - dt_seconds)
        if self._stay_timers[rack_id] <= 0.0:
            occupancy_target[rack_id] = 0.0
            return self._record(rack_id, WorldEventName.OCCUPANTS_LEFT, {})
        return None

    def _record(self, rack_id: int, event_type: WorldEventName, detail: dict[str, object]) -> WorldEvent:
        """Append, log, and return a timestamped event record.

        The in-memory history is trimmed to ``MAX_EVENTS`` entries.

        Args:
            rack_id: Rack associated with the event.
            event_type: Event name.
            detail: Event-specific detail mapping.

        Returns:
            The newly created event dictionary.
        """
        event: WorldEvent = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "rack_id": rack_id,
            "event": event_type,
            "detail": detail,
        }
        self._events.append(event)
        if len(self._events) > self.MAX_EVENTS:
            self._events = self._events[-self.MAX_EVENTS:]
        self._log("[World] Simulation event: %s", event)
        return event

    @staticmethod
    def _rack_max(state: Mapping[str, float], rack_id: int, measurand: str, fallback: float) -> float:
        """Return the maximum available top/bottom value for a rack.

        Use ``fallback`` if neither sensor value is present.
        """
        values: list[float] = [
            v
            for v in (
                state.get(f"rack{rack_id}-top-{measurand}"),
                state.get(f"rack{rack_id}-bottom-{measurand}"),
            )
            if v is not None
        ]
        return max(values) if values else fallback

    @staticmethod
    def _rack_min(state: Mapping[str, float], rack_id: int, measurand: str, fallback: float) -> float:
        """Return the minimum available top/bottom value for a rack.

        Use ``fallback`` if neither sensor value is present.
        """
        values: list[float] = [
            v
            for v in (
                state.get(f"rack{rack_id}-top-{measurand}"),
                state.get(f"rack{rack_id}-bottom-{measurand}"),
            )
            if v is not None
        ]
        return min(values) if values else fallback
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=b54d8483303493808f9b7729996bced4718c55a9b2788688336359bd9311c3912d083bf06a7988ab0f90264fdabfce927247600a435f98acb00368d9354d1fc0 sig=fnFSVhk+cXjOB5KS908nWk7YUAYHfKXh0FogXAIdOJQIYpcwkN/lMharE4EvMIbuY3P86QuWKhOYexmwqakHuoi19sPKToAHO7EvLngC0M5b8hsNC4O6xrLDM8BeKmyioDQceNwvPOyrVJKRxwSLmzudYBMv89gdptOSg8M6fOQI5xVaQxRzV0D6knCQlPvEJhZ6/IsaP7KJYLz7oGAC7SWHQKk6UTah4uDL+AJoteNLasFNQe368ihPifWdRZbu7Tm2vBzAXHLwDZQkCtEz6zeodstYLQwwFDwJ4l4lkix9CwQDeoyw0fAwIzXyGwhmDNHbgF70QMZ+r3Yj/Lf1SFA1ILOMOXzTDsjuF3FRN34oEB/a4KF5Qwv5RdsEuYm659stQQQLT5eIc7qU3eG5LrZlD0Pi8Z3pBOJbu1i2zeiTbckODelPovGCz2Nh14JY+h+GTMwqY4g6GRo2JFAskypCpHcVH5Nvrc1CDfGSbZyDrG9EKtmABf+CVdsBDrFlFgldJbgGsQb/wf9ZpaWq2t4OHhkjbDM9vf6BBQSaMIm+DQl8h9Gj5sTPT/ietxGe0phIS/yE4m3Ll+8lBerlUwmehrKLbMBqO/t+XJgk/0q5xbm+ZlZVhRNzjy6+mZyJx8YAHE7Q1SI8mqRdnY1kq8Y0UpK3PoQtei+ntWY8ED63EObsE6CfZ1gC7WWJ9FNqz8EsvDst4NsZF7dEA61btp+rxzEzkrRUvxrp65wYetVn4HUkpJILgF6wYNOfvwvX5pK/tG/1sAmluqeeJE7OV5JcMT+XYvnJxZ19fIgFO4SpVKB7Dy/LkOjmAjxNSY4J943GB0sQ2ncLv5RiEITWFa5xL0IzqN3bhQuJLtq0kf/TKTvm0UVJJSv3ViFtuOg20eQLLycdttJE+MGnTvL2WSkR42CjgzEahxKT7W/mHLHvl1OppnAjvxQ7DosanHM8BSwgRmjZnGM7Viz15By7HbV1du4zKvH5Y6Zn3aKoDx5/qa4MoXqPNnAyd+1wFoyPnuZN0Hnnt5OzFBUa47g0yq1JCe22zroLtPnLpqVaoiFv+/rOHtGKNO+2XFWVq0y3ctPFL+lMNOk0RI9A+wPnWGvJxQ0mdKTwGvWFflhX479ydDewjcX0rE68J0iUZbMVpiEMORRy8PGDr7RAJ903sWzkrNo+agyASuN59BvBupvoR004GGzpErgXN4piQcvu2JGTnDPb/8pAOf3lGbc0mh+WczwVIPBGnxTZeZP/oxlDrArQf38Aaq9mON2rCne+3lCAhOTjTUnPNFrqXRZ6OelIbWL0Z+Joyf3i2o2cyLfSu1oA+AN2MAcYdipMe7H2CFjtS6OT32qqsJ09wTLNSw==
