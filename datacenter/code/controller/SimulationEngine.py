# /code/controller/SimulationEngine.py
"""
Deterministic physics of the simulated plant: how sensor values influence each
other, relax toward their baselines, react to actuators, flow between racks and
are finally measured.

The engine holds no state. What its physics remembers from one step to the
next (rack workload, stored heat, wetness, damage, agent inventory, each
sensor's measurement chain, the baselines and four seeded random streams)
lives in a ``PlantState`` that those methods take as their first argument and
advance in place; see ``PlantState.py``. The true sensor state is owned by
``SensorController``, which passes it in. Given the same engine, the same
``PlantState`` and the same inputs, a method always gives the same result.

One time step, as computed by ``SimulationEngine.evolve_step()``:

```mermaid
flowchart LR
    P[advance rack physics] --> R[relax toward baseline, apply actuators and occupancy]
    R --> A[airflow between zones]
    A --> D[local diffusion of the same measurand]
    D --> N[next true state]
```

A causal update, ``propagate_update()``, spreads breadth-first from the changed
sensor to the sensors coupled to it, for at most ``max_depth`` hops. Each hop
scales the change by the coupling weight and the global decay, and effects
below ``min_effect`` are dropped.

A reading, ``measure_sensor()``, is the delayed true value passed through the
sensor's own response (time constant, bias, drift, resolution, detection
floor) and may be reported stale or missing; ``measurement_quality()`` says
which.

Thread safety: after construction the engine is read-only. The dependency
graphs are frozen, the class-level tables are read-only views and the realism
profile is immutable. It takes no lock, so there is nothing that could
deadlock. A method is safe to call from any thread as long as these stay with
the caller:

- The ``PlantState`` it is given is not used by another thread at the same
  time. ``PlantStateGuard`` guarantees this for a shared state.
- The mappings passed in (true state, actuator and occupancy values) are not
  changed by another thread during the call.
- A ``random.Random`` passed to ``measure_sensor()`` is advanced by the call,
  and ``Random.gauss`` is not safe for concurrent use. Use one generator from
  one thread at a time.
"""

import math
import random
from collections import deque
from collections.abc import ItemsView, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal, TypeAlias, TypeGuard, TypeVar

from controller import DeviceCatalog
from controller.DataCenterModel import DataCenter
from controller.DeviceCatalog import ActuatorType, SensorMeasurementModel, SensorPosition, SensorType
from controller.PlantState import MeasurementQuality, PlantState, RackPhysics

# A target sensor and the coupling weight towards it.
Edge: TypeAlias = tuple[str, float]


class DependencyMatrix:
    """
    Sparse weighted dependency graph between sensors.

    Represented as adjacency list:
    {sensor_name: ((neighbor_name, weight), ...)}

    The graph is built with ``add_dependency()`` and then made read-only with
    ``freeze()``. A frozen matrix never changes, so any number of threads can
    read it.
    """

    def __init__(self) -> None:
        self._building: dict[str, list[Edge]] = {}  # Edges while the graph is being built.
        self._frozen: Mapping[str, tuple[Edge, ...]] | None = None  # Set by ``freeze()``.

    def add_dependency(self, source: str, target: str, weight: float) -> None:
        """Add a directed edge; a self-edge is ignored.

        Raises:
            RuntimeError: The matrix is already frozen.
        """
        if self._frozen is not None:
            raise RuntimeError("DependencyMatrix is frozen")
        if source == target:
            return
        self._building.setdefault(source, []).append((target, float(weight)))

    def freeze(self) -> None:
        """Make the matrix read-only. Further ``add_dependency()`` calls fail."""
        self._frozen = MappingProxyType({source: tuple(edges) for source, edges in self._building.items()})
        self._building = {}

    def neighbors(self, source: str) -> tuple[Edge, ...]:
        """Return the outgoing edges of ``source``, in the order they were added."""
        return self._edges().get(source, ())

    def items(self) -> ItemsView[str, tuple[Edge, ...]]:
        """Return ``(source, edges)`` pairs, in the order the sources were first added."""
        return self._edges().items()

    def _edges(self) -> Mapping[str, tuple[Edge, ...]]:
        """Return the frozen edges, or an immutable copy while still building."""
        if self._frozen is not None:
            return self._frozen
        return {source: tuple(edges) for source, edges in self._building.items()}


ProfileName: TypeAlias = Literal["conservative", "realistic", "harsh"]


@dataclass(frozen=True)
class RealismProfile:
    """Multipliers that make the same physics easier or harder.

    Immutable, so one profile can be shared by every engine and thread.
    """

    noise_multiplier: float  # Scales measurement noise.
    latency_offset: int  # Added to every sensor's latency, in ticks.
    relaxation_multiplier: float  # Scales how fast values return to their baseline.
    airflow_multiplier: float  # Scales airflow between zones.
    diffusion_multiplier: float  # Scales diffusion between neighbouring sensors.
    actuator_gain_multiplier: float  # Scales how strongly actuators act.


_V = TypeVar("_V")

# Measurement behaviour used for a sensor type the catalog does not know.
_DEFAULT_MEASUREMENT: Final[SensorMeasurementModel] = {
    "response_seconds": 1.0,
    "resolution": 0.001,
    "detection_floor": None,
}

# Bounds used for a sensor type the catalog does not know.
_FALLBACK_BOUNDS: Final[tuple[float, float]] = (-1e12, 1e12)
# Effects used for an actuator type the catalog does not know.
_NO_EFFECTS: Final[Mapping[SensorType, float]] = MappingProxyType({})


def _by_type(table: Mapping[SensorType, _V], sensor_type: str, default: _V) -> _V:
    """Return ``table[sensor_type]``, or ``default`` if the type is not in the catalog."""
    if DeviceCatalog.is_sensor_type(sensor_type):
        return table.get(sensor_type, default)
    return default


class SimulationEngine:
    """
    Deterministic propagation engine for causal sensor effects.

    Read-only after construction; see the module documentation. The methods
    that need memory between steps take a ``PlantState`` from
    ``new_plant_state()`` as their first argument.

    Args:
        datacenter: Topology to simulate. It is read during construction and
            by ``new_plant_state()``.
        global_decay: Factor applied to a change at every hop of
            ``propagate_update()``.
        min_effect: Changes smaller than this are not propagated further.
        max_depth: Maximum number of hops a causal update travels.
        profile: Realism profile name. An unknown name falls back to
            ``"realistic"``.
    """

    # The class-level tables are read-only views, shared by every engine and
    # thread. They are keyed by sensor type, so look them up with ``_by_type``.
    DEFAULTS: Final[Mapping[SensorType, float]] = MappingProxyType(DeviceCatalog.sensor_defaults())

    BOUNDS: Final[Mapping[SensorType, tuple[float, float]]] = MappingProxyType(DeviceCatalog.sensor_bounds())

    SENSOR_NOISE_SIGMA: Final[Mapping[SensorType, float]] = MappingProxyType(DeviceCatalog.sensor_noise_sigma())

    SENSOR_LATENCY_STEPS: Final[Mapping[SensorType, int]] = MappingProxyType(DeviceCatalog.sensor_latency_steps())

    RELAXATION: Final[Mapping[SensorType, float]] = MappingProxyType(DeviceCatalog.sensor_relaxation())

    # Effect of each actuator type on each sensor type, per unit of effective state.
    ACTUATOR_EFFECT_GAIN: Final[Mapping[ActuatorType, Mapping[SensorType, float]]] = MappingProxyType({
        actuator: MappingProxyType(effects)
        for actuator, effects in DeviceCatalog.actuator_effect_gain().items()
    })

    PROFILE_PRESETS: Final[Mapping[ProfileName, RealismProfile]] = MappingProxyType({
        "conservative": RealismProfile(
            noise_multiplier=0.6,
            latency_offset=-1,
            relaxation_multiplier=0.9,
            airflow_multiplier=0.75,
            diffusion_multiplier=0.75,
            actuator_gain_multiplier=0.8,
        ),
        "realistic": RealismProfile(
            noise_multiplier=1.0,
            latency_offset=0,
            relaxation_multiplier=1.0,
            airflow_multiplier=1.0,
            diffusion_multiplier=1.0,
            actuator_gain_multiplier=1.0,
        ),
        "harsh": RealismProfile(
            noise_multiplier=1.7,
            latency_offset=1,
            relaxation_multiplier=1.15,
            airflow_multiplier=1.3,
            diffusion_multiplier=1.2,
            actuator_gain_multiplier=1.25,
        ),
    })

    # Sensor types that equalise by true gas-phase concentration difference
    # (osmotic-style pressure) rather than by settling or buoyant plume
    # behaviour. Smoke (a particulate suspension) and temperature are excluded:
    # their cross-rack mixing stays advection-dominated.
    OSMOTIC_SENSOR_TYPES: Final[frozenset[str]] = frozenset({"oxygen", "co2", "gas_agent"})

    # Bounds on how much forced airflow may damp (< 1) or free up (> 1) the
    # gradient-driven diffusion rate of an osmotic sensor type. 1.0 is neutral
    # and reproduces the plain diffusion_multiplier behaviour.
    OSMOTIC_MODULATION_MIN: Final[float] = 0.4
    OSMOTIC_MODULATION_MAX: Final[float] = 2.5

    def __init__(
        self,
        datacenter: DataCenter,
        global_decay: float = 0.75,
        min_effect: float = 0.05,
        max_depth: int = 2,
        profile: str = "realistic",
    ) -> None:
        # Read while building the graphs, and again by ``new_plant_state()``.
        self._datacenter: DataCenter = datacenter
        self._global_decay: Final[float] = global_decay
        self._min_effect: Final[float] = min_effect
        self._max_depth: Final[int] = max_depth
        self._profile: ProfileName = profile if self._is_profile_name(profile) else "realistic"
        self._profile_config: RealismProfile = self.PROFILE_PRESETS[self._profile]
        self._matrix: DependencyMatrix = DependencyMatrix()  # Causal coupling between sensors.
        self._diffusion_matrix: DependencyMatrix = DependencyMatrix()  # Same-measurand coupling only.
        self._airflow_edges: list[tuple[str, str, float]] = []
        if hasattr(self._datacenter, "airflow_edges"):
            self._airflow_edges = list(self._datacenter.airflow_edges())
        self._build_default_matrix()

    def new_plant_state(self, seed: int) -> PlantState:
        """Draw a new plant state from ``seed``: rack physics, baselines and sensor models.

        Each rack gets its own workload, intake temperature and cooling
        efficiency, and its sensors the baselines that follow from them. The
        same seed always gives the same state.
        """
        plant = PlantState(
            baselines={},
            racks={},
            sensors={},
            rng_workload=random.Random(seed + 5),
            rng_calibration=random.Random(seed + 6),
            rng_drift=random.Random(seed + 7),
            rng_sensor_faults=random.Random(seed + 8),
        )
        for rack in self._datacenter.racks:
            workload = plant.rng_workload.uniform(3.0, 7.0)
            intake = plant.rng_workload.uniform(20.0, 25.0)
            efficiency = plant.rng_workload.uniform(0.85, 1.15)
            exhaust = intake + workload * 2.0 / efficiency
            plant.racks[rack.rack_id] = {
                "nominal_load": workload,
                "workload": workload,
                "discharge": 0.0,
                "cooling_efficiency": efficiency,
                "stored_temperature": exhaust,
                "wetness": 0.0,
                "damage": 0.0,
                "agent_inventory": 100.0,
            }
            humidity = plant.rng_workload.uniform(40.0, 50.0)
            for sensor in rack.sensors:
                baseline = self.default_value_for_sensor(sensor.name)
                if sensor.sensor_type == "temperature":
                    baseline = exhaust if sensor.position == "top" else intake
                elif sensor.sensor_type == "power":
                    baseline = workload
                elif sensor.sensor_type == "humidity":
                    baseline = humidity
                plant.baselines[sensor.name] = round(baseline, 3)
        for name in sorted(plant.baselines):
            self._init_sensor_model(plant, name)
        return plant

    def baseline_for(self, plant: PlantState, sensor_name: str) -> float:
        """Return the baseline of a sensor: its seeded value, else the catalog nominal, else 0.0."""
        return plant.baselines.get(sensor_name, self.default_value_for_sensor(sensor_name))

    def _init_sensor_model(self, plant: PlantState, sensor_name: str) -> None:
        """Give a sensor a fresh calibration bias and a measurement chain at its baseline."""
        sigma = _by_type(self.SENSOR_NOISE_SIGMA, self._sensor_type(sensor_name), 0.0)
        baseline = self.baseline_for(plant, sensor_name)
        plant.sensors[sensor_name] = {
            "bias": plant.rng_calibration.uniform(-sigma * 0.5, sigma * 0.5),
            "drift": 0.0,
            "response": baseline,
            "last_value": baseline,
            "last_good_tick": 0,
            "tick": 0,
            "fault_until": 0,
            "quality": "good",
        }

    def prime_sensor_response(self, plant: PlantState, sensor_name: str, value: float) -> None:
        """Start a sensor's response at ``value`` and clear any fault, so it shows no startup transient."""
        if sensor_name not in plant.sensors:
            self._init_sensor_model(plant, sensor_name)
        model = plant.sensors[sensor_name]
        model["response"] = float(value)
        model["fault_until"] = 0
        model["quality"] = "good"

    @staticmethod
    def measurement_quality(plant: PlantState, sensor_name: str) -> MeasurementQuality:
        """Return the status of a sensor's latest reading and how old its last good value is."""
        model = plant.sensors.get(sensor_name)
        if model is None:
            return {"status": "missing", "sample_tick": None, "age_seconds": None}
        return {
            "status": model["quality"],
            "sample_tick": model["last_good_tick"],
            "age_seconds": max(0, model["tick"] - model["last_good_tick"]),
        }

    @staticmethod
    def physical_state(plant: PlantState) -> dict[str, RackPhysics]:
        """Return a copy of every rack's physical state, keyed ``rack<id>``."""
        return {f"rack{rack_id}": RackPhysics(**values) for rack_id, values in plant.racks.items()}

    @staticmethod
    def rack_physics(plant: PlantState, rack_id: int) -> RackPhysics | None:
        """Return a copy of one rack's physical state, or ``None`` for an unknown rack."""
        physics = plant.racks.get(rack_id)
        return RackPhysics(**physics) if physics is not None else None

    @staticmethod
    def _is_profile_name(value: str) -> TypeGuard[ProfileName]:
        """Return whether ``value`` names a realism profile."""
        return value in SimulationEngine.PROFILE_PRESETS

    def profile_name(self) -> ProfileName:
        """Return the realism profile in use."""
        return self._profile

    def default_value_for_sensor(self, sensor_name: str) -> float:
        """Return the catalog nominal value of a sensor's type; 0.0 for an unknown sensor type.

        A plant's own, seeded baseline for the sensor is ``baseline_for()``.
        """
        return _by_type(self.DEFAULTS, self._sensor_type(sensor_name), 0.0)

    def propagate_update(
        self, plant: PlantState, source_sensor: str, new_value: float, state: Mapping[str, float]
    ) -> dict[str, float]:
        """Return the new values caused by setting a sensor to ``new_value``.

        The result holds the clamped new value of the source and of every
        sensor its change reaches. ``plant`` and ``state`` are only read, never
        modified; a sensor missing from ``state`` counts as being at its
        baseline in ``plant``.

        Args:
            plant: Plant whose baselines apply.
            source_sensor: Sensor that is set.
            new_value: Value it is set to.
            state: Current true values by sensor name.
        """
        old_value = state[source_sensor] if source_sensor in state else self.baseline_for(plant, source_sensor)
        delta = float(new_value) - float(old_value)
        updates = {source_sensor: self._clamp_by_sensor(source_sensor, float(new_value))}

        if abs(delta) < self._min_effect:
            return updates

        q: deque[tuple[str, float, int]] = deque([(source_sensor, delta, 0)])
        while q:
            sensor_name, magnitude, depth = q.popleft()
            if depth >= self._max_depth:
                continue

            for neighbor, weight in self._matrix.neighbors(sensor_name):
                if neighbor == source_sensor:
                    continue

                propagated = magnitude * weight * self._global_decay
                if abs(propagated) < self._min_effect:
                    continue

                base_value = updates.get(neighbor, state.get(neighbor, self.baseline_for(plant, neighbor)))
                next_value = self._clamp_by_sensor(neighbor, base_value + propagated)
                updates[neighbor] = next_value
                q.append((neighbor, propagated, depth + 1))

        return updates

    def _build_default_matrix(self) -> None:
        """Build the causal and diffusion graphs from the topology, then freeze them."""
        sensors: list[tuple[int, SensorPosition, SensorType, str]] = []
        for rack in self._datacenter.racks:
            for sensor in rack.sensors:
                name = f"rack{rack.rack_id}-{sensor.position}-{sensor.sensor_type}"
                sensors.append((rack.rack_id, sensor.position, sensor.sensor_type, name))

        for rack_id, pos, sensor_type, name in sensors:
            for rack_id2, pos2, sensor_type2, name2 in sensors:
                if name == name2:
                    continue

                weight = self._edge_weight(rack_id, pos, sensor_type, rack_id2, pos2, sensor_type2)
                if weight != 0.0:
                    self._matrix.add_dependency(name, name2, weight)

                if sensor_type == sensor_type2 and weight > 0 and DeviceCatalog.SENSOR_TYPES[sensor_type]["buoyancy"] is not None:
                    self._diffusion_matrix.add_dependency(name, name2, weight)

        self._matrix.freeze()
        self._diffusion_matrix.freeze()

    @staticmethod
    def _edge_weight(
        r1: int, p1: SensorPosition, t1: SensorType, r2: int, p2: SensorPosition, t2: SensorType
    ) -> float:
        """Return the coupling weight from sensor 1 (rack, position, type) to sensor 2."""
        rack_distance = abs(r1 - r2)
        if rack_distance > 1:
            return 0.0

        if r1 == r2 and p1 == p2 and t1 == t2:
            return 0.0

        # Same rack/position, different sensor type: explicit physical coupling
        # expressed in target units per source unit.
        if r1 == r2 and p1 == p2 and t1 != t2:
            return DeviceCatalog.CROSS_TYPE_COUPLING.get((t1, t2), 0.0)

        # Same rack and sensor type across top/bottom.
        if r1 == r2 and t1 == t2 and p1 != p2:
            return 0.6

        # Adjacent racks, same sensor family and position.
        if rack_distance == 1 and t1 == t2 and p1 == p2:
            return 0.7

        return 0.0

    def evolve_step(
        self,
        plant: PlantState,
        true_state: Mapping[str, float],
        actuator_effective: Mapping[str, float],
        occupancy: Mapping[int, float],
        dt_seconds: float = 1.0,
    ) -> dict[str, float]:
        """
        Evolve the latent physical state by one deterministic timestep.

        The inputs are only read, except for ``plant``: its rack physics and
        workload random stream advance by this step. The result is a new
        mapping with the same sensors as ``true_state``.

        Args:
            plant: Plant state to advance.
            true_state: Current true value of every sensor, by name.
            actuator_effective: Effective value of every actuator, by name.
            occupancy: Occupancy of every rack, by rack id; it drives the
                proximity sensors.
            dt_seconds: Length of the step in seconds; 0 returns the state unchanged.

        Raises:
            ValueError: ``dt_seconds`` is negative.
        """
        if dt_seconds < 0:
            raise ValueError("dt_seconds must be nonnegative")
        if dt_seconds == 0:
            return dict(true_state)
        next_state = dict(true_state)
        self._advance_rack_physics(plant, true_state, actuator_effective, dt_seconds)

        for sensor_name, current in true_state.items():
            sensor_type = self._sensor_type(sensor_name)
            baseline = self.baseline_for(plant, sensor_name)
            relaxation = _by_type(self.RELAXATION, sensor_type, 0.1)

            rack_id, position, _ = self.parse_sensor_name(sensor_name)
            physics = plant.racks.get(rack_id) if rack_id is not None else None
            if rack_id is not None and position is not None and physics is not None:
                baseline, relaxation = self._rack_equilibrium(
                    plant, sensor_type, rack_id, position, baseline, relaxation, physics, true_state,
                    actuator_effective, occupancy,
                )
            relaxation *= self._profile_config.relaxation_multiplier

            # First-order return towards the equilibrium, exact for any step size.
            value = float(current) + (baseline - float(current)) * (1.0 - math.exp(-relaxation * dt_seconds))

            if rack_id is not None:
                value += self._actuator_delta_for_sensor(
                    plant, sensor_name, actuator_effective, dt_seconds, float(current)
                )

                # Occupancy trajectory drives proximity truth signal.
                if sensor_type == "proximity":
                    target_occupancy = float(occupancy.get(rack_id, 0.0))
                    value = float(current) + (target_occupancy - float(current)) * (1.0 - math.exp(-1.2 * dt_seconds))

            next_state[sensor_name] = self._clamp_by_sensor(sensor_name, value)

        # Directional airflow between zones/racks: what the source loses, the target gains.
        airflow_state = dict(next_state)
        for source, target, coeff in self._airflow_edges:
            if self._sensor_type(source) == "pressure":
                continue
            src_value = next_state.get(source)
            dst_value = next_state.get(target)
            if src_value is None or dst_value is None:
                continue

            airflow_scale = self._profile_config.airflow_multiplier
            source_rack, _, _ = self.parse_sensor_name(source)
            target_rack, _, _ = self.parse_sensor_name(target)
            hvac = max(
                actuator_effective.get(f"rack{source_rack}-hvac", 0.0),
                actuator_effective.get(f"rack{target_rack}-hvac", 0.0),
            )
            source_flow = true_state.get(f"rack{source_rack}-bottom-airflow", 2.0)
            airflow_scale *= max(0.1, min(3.0, source_flow / 2.0)) * (1.0 + hvac)
            source_excess = src_value - self.baseline_for(plant, source)
            drift = source_excess * min(0.2, float(coeff) * airflow_scale * dt_seconds)
            airflow_state[target] = self._clamp_by_sensor(target, airflow_state[target] + drift)
            airflow_state[source] = self._clamp_by_sensor(source, airflow_state[source] - drift)

        # Residual local diffusion coupling (same measurand only), of the excess over baseline.
        # For true gases (oxygen, co2, gas_agent) the rate is further scaled by
        # how much forced airflow is already moving between the two racks; see
        # ``_osmotic_modulation()``.
        mixed_state = dict(airflow_state)
        for sensor_name, neighbors in self._diffusion_matrix.items():
            src_value = airflow_state.get(sensor_name)
            if src_value is None:
                continue

            for neighbor, weight in neighbors:
                dst_value = airflow_state.get(neighbor)
                if dst_value is None:
                    continue

                diffusion_scale = self._profile_config.diffusion_multiplier
                if self._sensor_type(sensor_name) in self.OSMOTIC_SENSOR_TYPES:
                    diffusion_scale *= self._osmotic_modulation(sensor_name, neighbor, true_state, actuator_effective)
                source_excess = src_value - self.baseline_for(plant, sensor_name)
                target_excess = dst_value - self.baseline_for(plant, neighbor)
                influence = (source_excess - target_excess) * min(0.08, abs(weight) * 0.06 * diffusion_scale * dt_seconds)
                mixed_state[neighbor] = self._clamp_by_sensor(neighbor, mixed_state[neighbor] + influence)

        return mixed_state

    def _advance_rack_physics(
        self,
        plant: PlantState,
        true_state: Mapping[str, float],
        actuator_effective: Mapping[str, float],
        dt_seconds: float,
    ) -> None:
        """Advance every rack's workload, stored heat, wetness, damage and agent discharge by one step."""
        gain = self.ACTUATOR_EFFECT_GAIN
        for rack_id, physics in plant.racks.items():
            load = physics["workload"]
            nominal = physics["nominal_load"]
            physics["workload"] = max(0.5, min(12.0, load + (nominal - load) * 0.025 * dt_seconds
                + plant.rng_workload.gauss(0.0, 0.025) * math.sqrt(dt_seconds)))
            sprinkler = actuator_effective.get(f"rack{rack_id}-sprinkler", 0.0)
            breaker = actuator_effective.get(f"rack{rack_id}-power_breaker", 0.0)
            hottest = max(
                true_state.get(
                    f"rack{rack_id}-{position}-temperature",
                    self.baseline_for(plant, f"rack{rack_id}-{position}-temperature"),
                )
                for position in DeviceCatalog.SENSOR_POSITIONS
            )
            stored = physics["stored_temperature"]
            physics["stored_temperature"] += (hottest - stored) * (1.0 - math.exp(-0.02 * dt_seconds))
            wetness = physics["wetness"]
            wet_target = 1.0 if sprinkler > 0.0 else 0.0
            wet_rate = 0.08 * sprinkler if sprinkler > 0.0 else 0.003
            physics["wetness"] += (wet_target - wetness) * (1.0 - math.exp(-wet_rate * dt_seconds))
            damage_rate = (
                abs(gain["sprinkler"]["power"]) * physics["wetness"] * (1.0 - breaker)
                + max(0.0, hottest - 90.0) * 0.00001
            )
            physics["damage"] = min(1.0, physics["damage"] + damage_rate * dt_seconds)
            demand = gain["gas_pump"]["gas_agent"] * actuator_effective.get(f"rack{rack_id}-gas_pump", 0.0) * dt_seconds
            discharge = min(physics["agent_inventory"], demand)
            physics["agent_inventory"] -= discharge
            physics["discharge"] = discharge / dt_seconds

    def _rack_equilibrium(
        self,
        plant: PlantState,
        sensor_type: str,
        rack_id: int,
        position: str,
        baseline: float,
        relaxation: float,
        physics: RackPhysics,
        true_state: Mapping[str, float],
        actuator_effective: Mapping[str, float],
        occupancy: Mapping[int, float],
    ) -> tuple[float, float]:
        """Return the value a rack sensor is heading for and the rate at which it gets there.

        The inputs are the sensor's plain baseline and relaxation rate; the
        rack's actuators, load, stored heat, wetness and occupancy move them.
        """
        gain = self.ACTUATOR_EFFECT_GAIN
        exhaust = actuator_effective.get(f"rack{rack_id}-exhaust_fan", 0.0)
        hvac = actuator_effective.get(f"rack{rack_id}-hvac", 0.0)
        breaker = actuator_effective.get(f"rack{rack_id}-power_breaker", 0.0)
        door = actuator_effective.get(f"rack{rack_id}-door_lock", 0.0)
        leakage = 0.004 * (1.0 - 0.75 * door)
        ventilation = leakage + abs(gain["exhaust_fan"]["smoke"]) * exhaust
        presence = occupancy.get(rack_id, 0.0)
        if sensor_type == "power":
            baseline = (physics["workload"] + gain["hvac"]["power"] * hvac) * (1.0 - breaker) * (1.0 - physics["damage"])
            relaxation = abs(gain["power_breaker"]["power"]) if breaker > 0.0 else 0.5
        elif sensor_type == "temperature":
            power = true_state.get(f"rack{rack_id}-top-power", physics["workload"])
            powered_target = (
                baseline
                + (power - physics["nominal_load"]) * abs(gain["power_breaker"]["temperature"]) / physics["cooling_efficiency"]
            )
            nominal_top = self.baseline_for(plant, f"rack{rack_id}-top-temperature")
            stored_excess = max(0.0, physics["stored_temperature"] - nominal_top)
            baseline = max(self.baseline_for(plant, f"rack{rack_id}-bottom-temperature"), powered_target)
            baseline += stored_excess * 0.5 + 0.3 * presence
            relaxation = 0.025
        elif sensor_type in {"smoke", "co2", "gas_agent", "oxygen"}:
            relaxation = ventilation
            if sensor_type == "co2":
                baseline += 100.0 * presence
            elif sensor_type == "smoke":
                relaxation += 0.008
        elif sensor_type == "humidity":
            baseline += gain["sprinkler"]["humidity"] * physics["wetness"]
            nominal_temp = self.baseline_for(plant, f"rack{rack_id}-{position}-temperature")
            temperature = true_state.get(f"rack{rack_id}-{position}-temperature", nominal_temp)
            baseline *= math.exp(max(-4.0, min(4.0, 0.055 * (nominal_temp - temperature))))
        elif sensor_type == "airflow":
            baseline = max(0.0, (2.0 + gain["hvac"]["airflow"] * hvac + gain["exhaust_fan"]["airflow"] * exhaust) * (1.0 - breaker))
        elif sensor_type == "pressure":
            agent = true_state.get(f"rack{rack_id}-{position}-gas_agent", 0.0)
            baseline = 5.0 + agent * (gain["gas_pump"]["pressure"] + 0.6 * door)
            baseline += gain["exhaust_fan"]["pressure"] * exhaust
        return baseline, relaxation

    def measure_sensor(
        self,
        plant: PlantState,
        sensor_name: str,
        delayed_true_value: float,
        rng: random.Random,
        sample_tick: int | None = None,
    ) -> float:
        """Return what a sensor reports for its (delayed) true value.

        The value goes through the sensor's response (time constant, bias, slow
        drift), noise, a detection floor and the resolution. A sensor may also
        fail for a few samples, then it repeats its last good value and
        ``measurement_quality()`` says ``stale`` or ``missing``. The sensor's
        measurement chain in ``plant`` and the plant's drift and fault streams
        advance with the call.

        Args:
            plant: Plant state that holds the sensor's measurement chain.
            sensor_name: Sensor being measured.
            delayed_true_value: True value after the sensor's latency.
            rng: Source of the noise. The call advances it, and ``Random.gauss``
                is not safe for concurrent use, so one thread at a time.
            sample_tick: Simulation tick of this sample. A sample at a tick that
                was already sampled advances no sensor time, so polling does
                not age the sensor. ``None`` means one tick after the last one.
        """
        sensor_type = self._sensor_type(sensor_name)
        sigma = _by_type(self.SENSOR_NOISE_SIGMA, sensor_type, 0.0) * self._profile_config.noise_multiplier
        if sensor_name not in plant.sensors:
            self._init_sensor_model(plant, sensor_name)
        model = plant.sensors[sensor_name]
        tick = model["tick"] + 1 if sample_tick is None else sample_tick
        elapsed = max(0, tick - model["tick"])
        model["tick"] = tick
        spec = _by_type(DeviceCatalog.SENSOR_MEASUREMENT_MODELS, sensor_type, _DEFAULT_MEASUREMENT)
        model["response"] += (
            (float(delayed_true_value) - model["response"]) * (1.0 - math.exp(-elapsed / spec["response_seconds"]))
        )
        if elapsed:
            drift_step = plant.rng_drift.gauss(0.0, sigma * 0.003) * math.sqrt(elapsed)
            model["drift"] = max(-sigma, min(sigma, model["drift"] + drift_step))
            if tick >= model["fault_until"]:
                model["quality"] = "good"
                fault = plant.rng_sensor_faults.random()
                if fault < DeviceCatalog.SENSOR_MISSING_PROBABILITY:
                    model["quality"] = "missing"
                elif fault < DeviceCatalog.SENSOR_MISSING_PROBABILITY + DeviceCatalog.SENSOR_STALE_PROBABILITY:
                    model["quality"] = "stale"
                if model["quality"] != "good":
                    model["fault_until"] = tick + plant.rng_sensor_faults.randint(2, 4)
        if model["quality"] != "good":
            return float(model["last_value"])
        noisy = model["response"] + model["bias"] + model["drift"] + rng.gauss(0.0, sigma)
        floor = spec["detection_floor"]
        if floor is not None and noisy < floor:
            noisy = 0.0
        resolution = spec["resolution"]
        measured = self._clamp_by_sensor(sensor_name, round(noisy / resolution) * resolution)
        model["last_value"] = measured
        model["last_good_tick"] = tick
        return measured

    def sensor_latency_steps(self, sensor_name: str) -> int:
        """Return how many ticks a sensor's reading lags behind the true value."""
        sensor_type = self._sensor_type(sensor_name)
        latency = _by_type(self.SENSOR_LATENCY_STEPS, sensor_type, 0)
        latency += self._profile_config.latency_offset
        return int(max(0, latency))

    @staticmethod
    def parse_sensor_name(sensor_name: str) -> tuple[int | None, str | None, str | None]:
        """Split ``rack<id>-<position>-<type>`` into its parts.

        Returns ``(None, None, None)`` if the name does not have that shape.
        """
        parts = sensor_name.split("-")
        if len(parts) < 3 or not parts[0].startswith("rack"):
            return None, None, None
        try:
            rack_id = int(parts[0].replace("rack", ""))
        except ValueError:
            return None, None, None
        return rack_id, parts[1], parts[2]

    @staticmethod
    def parse_actuator_name(actuator_name: str) -> tuple[int | None, str | None]:
        """Split ``rack<id>-<type>`` into its parts.

        Returns ``(None, None)`` if the name does not have that shape.
        """
        parts = actuator_name.split("-", 1)
        if len(parts) != 2 or not parts[0].startswith("rack"):
            return None, None
        try:
            rack_id = int(parts[0].replace("rack", ""))
        except ValueError:
            return None, None
        return rack_id, parts[1]

    def _actuator_delta_for_sensor(
        self,
        plant: PlantState,
        sensor_name: str,
        actuator_effective: Mapping[str, float],
        dt_seconds: float,
        current: float = 0.0,
    ) -> float:
        """Return the direct change the actuators of a sensor's rack cause in one step.

        Only gas agent, oxygen and temperature are changed this way: the gas
        pump adds agent and displaces oxygen, and cooling pulls the temperature
        towards the rack's intake temperature. The other effects of actuators
        act through the equilibrium in ``_rack_equilibrium()``.

        Args:
            plant: Plant state with the rack physics.
            sensor_name: Sensor to change.
            actuator_effective: Effective value of every actuator, by name.
            dt_seconds: Length of the step in seconds.
            current: Current true value of the sensor.
        """
        rack_id, position, sensor_type = self.parse_sensor_name(sensor_name)
        if rack_id is None or position is None or sensor_type is None:
            return 0.0

        physics = plant.racks.get(rack_id)
        if physics is None:
            return 0.0
        gain = self.ACTUATOR_EFFECT_GAIN
        if sensor_type == "gas_agent":
            return physics["discharge"] * DeviceCatalog.position_bias(sensor_type, position) * dt_seconds
        if sensor_type == "oxygen":
            displacement = physics["discharge"] * DeviceCatalog.position_bias("gas_agent", position) / 100.0
            return -current * (1.0 - math.exp(-displacement * dt_seconds))
        if sensor_type != "temperature":
            return 0.0
        hvac = actuator_effective.get(f"rack{rack_id}-hvac", 0.0)
        exhaust = actuator_effective.get(f"rack{rack_id}-exhaust_fan", 0.0)
        sprinkler = actuator_effective.get(f"rack{rack_id}-sprinkler", 0.0)
        breaker = actuator_effective.get(f"rack{rack_id}-power_breaker", 0.0)
        ambient = self.baseline_for(plant, f"rack{rack_id}-bottom-temperature")
        cooling_rate = abs(gain["hvac"]["temperature"]) * hvac * physics["cooling_efficiency"] * (1.0 - breaker)
        cooling_rate += abs(gain["exhaust_fan"]["temperature"]) * exhaust
        cooling_rate += abs(gain["sprinkler"]["temperature"]) * sprinkler
        cooling_rate += abs(gain["gas_pump"]["temperature"]) * physics["discharge"]
        cooling_rate *= self._profile_config.actuator_gain_multiplier
        return -max(0.0, current - ambient) * (1.0 - math.exp(-cooling_rate * dt_seconds))

    def _osmotic_modulation(
        self,
        sensor_name: str,
        neighbor: str,
        true_state: Mapping[str, float],
        actuator_effective: Mapping[str, float],
    ) -> float:
        """Return how forced airflow should damp or free the gradient-driven mixing of a true gas.

        A true gas (oxygen, co2, gas_agent) equalises by concentration
        difference on its own, but once HVAC/airflow is already moving it
        between the two racks, that forced transport already does most of the
        mixing and the residual gradient term should matter comparatively
        less; with little or no forced airflow, the gradient term is the only
        thing left to equalise the two racks and should carry more weight.
        The result is 1.0 (neutral) at the same nominal conditions the
        airflow edges themselves treat as baseline (HVAC off, 2 m/s airflow),
        so defaults are unaffected.
        """
        rack_a, _, _ = self.parse_sensor_name(sensor_name)
        rack_b, _, _ = self.parse_sensor_name(neighbor)
        if rack_a is None or rack_b is None:
            return 1.0

        hvac = max(
            actuator_effective.get(f"rack{rack_a}-hvac", 0.0),
            actuator_effective.get(f"rack{rack_b}-hvac", 0.0),
        )
        flow_a = true_state.get(f"rack{rack_a}-bottom-airflow", 2.0)
        flow_b = true_state.get(f"rack{rack_b}-bottom-airflow", 2.0)
        flow_factor = max(0.1, min(3.0, (flow_a + flow_b) / 4.0)) * (1.0 + hvac)
        return max(self.OSMOTIC_MODULATION_MIN, min(self.OSMOTIC_MODULATION_MAX, 1.0 / flow_factor))

    @staticmethod
    def _sensor_type(sensor_name: str) -> str:
        """Return the part of a sensor name after the last dash, as a plain string."""
        parts = sensor_name.split("-")
        return parts[-1] if parts else ""

    def clamp(self, sensor_name: str, value: float) -> float:
        """Return ``value`` limited to the bounds of the sensor's type and rounded to 3 places."""
        return self._clamp_by_sensor(sensor_name, value)

    def _clamp_by_sensor(self, sensor_name: str, value: float) -> float:
        """Clamp and round a value; an unknown sensor type has very wide bounds."""
        sensor_type = self._sensor_type(sensor_name)
        lo, hi = _by_type(self.BOUNDS, sensor_type, _FALLBACK_BOUNDS)
        return round(max(lo, min(hi, float(value))), 3)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=2280b8a1db214efe1e0e0324cef22ca37591410897aae8c1fc3807b7f573356b5a292822ff410cce05e96305f4f3c4c2350bca50d86450096f78b66edd527200 sig=Qvz1XYeSp5lI/jrm6cd23j1SFGDBHDH41GuLqyPXavkYFoP/5+gJyAhhIIUFvkcNTkHVqv4Fx/NDrA0z1PG2bdf8ER+mfTrgka9QDI/Cz8mLAcS8uzo4FeB5oYe0WrV6I3MJXTm7pXq9owrmZnKYSG+asrdH2Gei14viUQYwalPv+8UV9+7tSNbdedxNWaXphNMd4gc6fyDmV+XyPZNdO3e3SNlATCGq0+f6IKMCVeEfC8vyCHskvCe3rIOXrfpGLUYNaD5GKpahDZq53JIQn7sQkpFgpJBVd8TO0L8MXIYSimX3ljBBApx6oVvibSFLlJD5Ov24I4qTGdENLyQHjrnmON0sLqXNznSfXz1N5CGFhyzUxWfTW+ykTX2vCD6sdU7Wb2lrad/cj+MTjlFgozjo5ytYS+d2tdw4/bBEW0qS/h5IPvDogAUfsuDPmQbNJNWX+Zj4eRXfWejEtkMBXf1klyKj/VCMFCDhB0ZnMblW9mqWiFk5r/u/Lp0zHrUXQeFq/VzXUkD7wkNKLAibm2fIwNKj5OwrPLoSE6nzl5UH6gJoPoEYaDRq39CpztWNO6VwN+8CDy/3hlijgAJIP9bp1Q/Eo8m+y9XCzblwJLUDNfwMquR4fFpv9tYK4C3/UwJCeLq9u4RVfhLs8p9Q9QbLTbbSsBzdNClIFH1B6iZUCAxshTSn2LITgLiKthcQwUG/Wi0pmDlK0F7s8iVdcU20WSsoVoTcGJh4BvIc/E2+7cV5kJKQ7gzJGzTUQN4YzEQrzGSsEAYbjtLtwY9Zw2yeVMZrsIWIEyoz4ZyzLHpNwWAN3ugUJAoqmR0hUlV6EufFC20eVSD8WW3H2r74B3MxAB1vBYNUGCYFaHFvAw9TyKShPqdYV9qj7RAc+ivnvUpV6uj40A7f+XQm2a2ySqBLCFeDmPcom/2L0dAS8QZrSElXhV/RMt64spC8l8/cyuUcB+1wjf8V+LM51aD5eD9/HjUMFGV3kAulQ+4HPjOKFVJK62VcvJY8xsgyRozXgi3UcCcebRdH1ZUgB89E3+z7omKrSmlOoAf1wNjMsMSYVb27WcJGGUYpmH4EmxVtsvAfVbdWGRQYBUkWJDn3DHw6szZnNJ7Ue3Y4dfJpfKBDgRm8fYK+tVDSxXUa+tJ6sT+c2xA2gRNwRXxgt2zfdMQ+K9RX2kti9IP9+BMwBcFZCwpEfrdNc/vI/50XSv+So0a6yQ/absDhGA5+zCaxSrSGPyepkykNFCydsxUKyU5WP1iK8l9oPJheomSAAuNnqXSsADQpleWPrC46e+rBW/lOxDVkEbbHvidcUW9a//BIddHhsxZYLsHuWKSuCK+iUa0QRRx/23Rrzwe3XdfUbA==
