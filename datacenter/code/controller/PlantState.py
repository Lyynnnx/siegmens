# /code/controller/PlantState.py
"""
The mutable physical state of the simulated plant, and the guard that shares it safely.

``SimulationEngine`` holds no state of its own. Everything its physics needs
to remember from one step to the next lives in a ``PlantState``: each rack's
workload, stored heat, wetness, damage and agent inventory, each sensor's
measurement chain, the per-sensor baselines and the random streams that drive
them. The engine's methods take a ``PlantState`` and advance it in place; that
is the only thing they modify.

```mermaid
flowchart LR
    C[SensorController] -->|calls| G[PlantStateGuard]
    G -->|holds the lock, passes| S[PlantState]
    G -->|calls| E[SimulationEngine]
    E -->|reads and advances| S
```

``PlantState`` is plain data with no locking. ``PlantStateGuard`` owns one and
is the only thing that should touch it once it is shared: every guard method
takes the guard's lock for the whole call, so a call always sees a consistent
state and calls cannot interleave. Methods return copies, never references
into the state.

Lock order: ``SensorController``'s lock, then the guard's lock, never the
reverse. The engine takes no lock and never calls back into the guard or the
controller, and the guard calls nothing but the engine while it holds its
lock, so the guard cannot take part in a deadlock.
"""

import random
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypeAlias, TypedDict

if TYPE_CHECKING:
    from controller.SimulationEngine import SimulationEngine

SensorQuality: TypeAlias = Literal["good", "stale", "missing"]


class RackPhysics(TypedDict):
    """Physical state of one rack that the sensors only show indirectly."""

    nominal_load: float  # Electrical load the rack settles at, in kW.
    workload: float  # Current electrical load, in kW.
    discharge: float  # Gas agent released in the last step, in zone-percent per second.
    cooling_efficiency: float  # Scales how well this rack's cooling works.
    stored_temperature: float  # Heat held by the equipment, in degrees Celsius.
    wetness: float  # 0 (dry) to 1 (soaked).
    damage: float  # Equipment damage, 0 (none) to 1 (destroyed).
    agent_inventory: float  # Gas agent left to discharge, in zone-percent.


class SensorModel(TypedDict):
    """Hidden state of one sensor's measurement chain."""

    bias: float  # Fixed calibration error.
    drift: float  # Slow random walk, limited to one noise sigma.
    response: float  # The sensor element's own, lagging view of the true value.
    last_value: float  # Last good reading, repeated while stale or missing.
    last_good_tick: int  # Tick of the last good reading.
    tick: int  # Tick of the latest sample.
    fault_until: int  # Tick until which the current stale or missing fault lasts.
    quality: SensorQuality


class MeasurementQuality(TypedDict):
    """How trustworthy a sensor's latest reading is."""

    status: SensorQuality
    sample_tick: int | None  # Tick of the last good reading; None for an unknown sensor.
    age_seconds: int | None  # Seconds since that reading; None for an unknown sensor.


@dataclass
class PlantState:
    """Everything the engine's physics remembers between steps.

    Plain data. Not thread-safe: share it only through a ``PlantStateGuard``.
    Create one with ``SimulationEngine.new_plant_state()``.
    """

    baselines: dict[str, float]  # Value each sensor settles at when nothing acts on it.
    racks: dict[int, RackPhysics]
    sensors: dict[str, SensorModel]
    rng_workload: random.Random  # Draws each rack's workload and its random walk.
    rng_calibration: random.Random  # Draws each sensor's calibration bias.
    rng_drift: random.Random  # Draws each sensor's slow drift.
    rng_sensor_faults: random.Random  # Draws sensor faults and their duration.


class PlantStateGuard:
    """A ``PlantState`` together with the lock that protects it.

    Offers the engine operations that need the state, each running under the
    lock for its whole duration. The controller talks to the plant through
    this class only.

    Args:
        engine: The engine whose physics advances the state.
        seed: Seed of the initial state; ``reset()`` draws a new one.
    """

    def __init__(self, engine: "SimulationEngine", seed: int = 42) -> None:
        self._engine: "SimulationEngine" = engine
        self._lock: threading.Lock = threading.Lock()
        self._state: PlantState = engine.new_plant_state(seed)

    def reset(self, seed: int) -> None:
        """Replace the state with a new one drawn from ``seed``."""
        with self._lock:
            self._state = self._engine.new_plant_state(seed)

    def default_value_for_sensor(self, sensor_name: str) -> float:
        """Return the baseline of a sensor: its seeded value, else the catalog nominal, else 0.0."""
        with self._lock:
            return self._engine.baseline_for(self._state, sensor_name)

    def propagate_update(self, source_sensor: str, new_value: float, state: Mapping[str, float]) -> dict[str, float]:
        """Return the new values caused by setting a sensor; see ``SimulationEngine.propagate_update()``."""
        with self._lock:
            return self._engine.propagate_update(self._state, source_sensor, new_value, state)

    def evolve_step(
        self,
        true_state: Mapping[str, float],
        actuator_effective: Mapping[str, float],
        occupancy: Mapping[int, float],
        dt_seconds: float = 1.0,
    ) -> dict[str, float]:
        """Advance the rack physics and return the next true state; see ``SimulationEngine.evolve_step()``."""
        with self._lock:
            return self._engine.evolve_step(self._state, true_state, actuator_effective, occupancy, dt_seconds)

    def measure_sensor(
        self, sensor_name: str, delayed_true_value: float, rng: random.Random, sample_tick: int | None = None
    ) -> float:
        """Return what a sensor reports; see ``SimulationEngine.measure_sensor()``."""
        with self._lock:
            return self._engine.measure_sensor(self._state, sensor_name, delayed_true_value, rng, sample_tick)

    def prime_sensor_response(self, sensor_name: str, value: float) -> None:
        """Start a sensor's response at ``value`` and clear any fault."""
        with self._lock:
            self._engine.prime_sensor_response(self._state, sensor_name, value)

    def measurement_quality(self, sensor_name: str) -> MeasurementQuality:
        """Return the status of a sensor's latest reading and how old its last good value is."""
        with self._lock:
            return self._engine.measurement_quality(self._state, sensor_name)

    def physical_state(self) -> dict[str, RackPhysics]:
        """Return a copy of every rack's physical state, keyed ``rack<id>``."""
        with self._lock:
            return self._engine.physical_state(self._state)

    def rack_physics(self, rack_id: int) -> RackPhysics | None:
        """Return a copy of one rack's physical state, or ``None`` for an unknown rack."""
        with self._lock:
            return self._engine.rack_physics(self._state, rack_id)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=c2213cc57b0129a6404a4986db01cbc7a9aba9b06b52ef57db584c1222eac2fe4a4e07943da8996d82ac5f874dc89b02f15323940e26b57768613561408055e4 sig=xo6s8rTjLsim8AnO3QpqMBKLeZOCFyxlXnD/UOH+P/sSn0tNYbyN/seRXaySxx5UwX9RwaP4sl4+FOD/d1JunJEyuKTWCPvsD6OaxnqEfgVXwkvt/yEpjRXYmGn72Dy5KphTGx/ex8OZGyg6QQRI9DU8wnGBFYTaglC5HqIKSz/9w9524csqf4/YPWxAHbc3ENE29c4HNfBbLbnOOXyaFznOkQeBDC9ubqhwergUxZqh1SvNBEFzReAOx4Sn2roCw3KnAAGnBRsDH9Vev/hY2m3/0kHRqRTsCGwdSJFOIb+CYhvah37GnmcZloUhxnWbdOZyj5smQi1fTGAmnX59zH3cod1JvYwBjuv/CTTuLSp71ZkESG/XP7fqcdgc5XsijlKu/4fenf+glEbSO9JkXj4vZHbDjgWk99EZ99h4bXfA+/2cBRHUMQ18Pwsbhxw34OzvNYKTHSmndG85+J/IfsyLtQW8tog7Ck5K8FRe0Eve5ycKP0p+ObjAvyHl8QBZyxLN860FXDxgUfy/jbMnN4AQJR8i2RTQI+AmnrOB4RHIT0lpSJVr7tBquvpGivC2OdSFb/M5B5Mjr9J3twD/xCwfHkMa7irPU1pQhwvgqfNts6vu10y5KGD0b1il6vR4RInINBcb1Jy+W9vjuhQ5FochuEdLR9ctf2vb31LL1QZ5NHtnFPnmxxt5WxBMyzs1A070yjf2GcTl38fr5nnw6KyISkTI4euR+kU+zRWdPPD9juaa5ePts9JTRaXHA0icY+2gYJeUej2SKFlufCLduHZjFT4p7cevOIFXOZUc8Wswh1+O5CVH6IpkR+5FXY/DG7bfODrf9uSYcjX/s0zzWvd36c+tAQX58njfCkrL2LpxkwX/HiwwCUbnWAx0PvX6qXaRubjS4F7Lf9KNNUpFFl2cdaXiXcKorIQe5KmaymI+52a/+fn9KKtcKkXIYBRzsTmSt6or3Ftnk3eiWR8CIJkGNumJ1ZPhG5Ny7rzI4nAO7ygMtIRZDv1ZSNuCQGgegsBsbiak762vEhrpsfeZFWM/+of9WOe8F69lnJ4xpBdnTNCVBWeh7A0+7MRTZ7py5sGgKTI2c4ifXi898A8Dmorxcothh3ewNWfeGtoU0z3bRgay0AxFT7tJt2py9G5o+BYuT14q2RgIJpO0h4RmWQo6OBuCsxdVdPglKWQgkPH2xKTbVp45sOXeeGJEJ3ROpSef2G05aowqcSie7VI5y18dOhdcowjI+JMFdQPsBJ0xTGRamWw5173RpBU6Ox5yxOasA/fZwBt1y7XSx4n5zzR8DGuiMefAtQ3bjhyPtVW/l/yNei0QwIoL5LlMI9Dyy8KZB8CzxvLPLnWJ68lE/A==
