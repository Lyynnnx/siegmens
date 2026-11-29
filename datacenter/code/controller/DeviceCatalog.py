# /code/controller/DeviceCatalog.py
"""
Single source of truth for the virtual factory device population.

Every other module (model, simulation engine, controller, REST API, sensor
containers, compose generation) derives its device knowledge from here so that
adding a sensor or actuator type is a one-place change.
"""

import os
from types import MappingProxyType
from collections.abc import Mapping
from typing import Any, Final, Literal, NotRequired, TypeGuard, TypedDict


SensorType = Literal[
    "temperature", "smoke", "oxygen", "proximity", "humidity",
    "pressure", "co2", "gas_agent", "airflow", "power",
]
ActuatorType = Literal[
    "gas_pump", "door_lock", "alarm", "evac_light", "hvac",
    "exhaust_fan", "sprinkler", "power_breaker",
]
SensorPosition = Literal["top", "bottom"]
Buoyancy = Literal["rise", "sink", "neutral"]
HazardThreshold = Literal[
    "lethal_temperature", "lethal_oxygen", "lethal_gas_agent", "lethal_smoke",
    "lethal_co2", "hardware_loss_temperature", "human_presence",
    "smoke_recirculation_block",
    "arrival_lockdown_smoke", "arrival_lockdown_temperature",
    "collapse_temperature", "poisoning_smoke", "trapped_neighbor_smoke",
]


class SensorSpec(TypedDict):
    """Descriptive and simulation parameters for one sensor family."""

    unit: str
    default: float
    bounds: tuple[float, float]
    noise_sigma: float
    latency_steps: int
    relaxation: float
    alert_threshold: float | None
    buoyancy: Buoyancy | None
    description: str


class SensorMeasurementModel(TypedDict):
    """How a sensor family turns the true value into a reading."""

    response_seconds: float  # Time constant of the sensor's first-order response.
    resolution: float  # Readings are rounded to a multiple of this.
    detection_floor: float | None  # Readings below this are reported as 0; None means no floor.


class ActuatorEffects(TypedDict, total=False):
    """Coefficients an actuator applies to sensors; their meaning is given by ``effect_model``."""

    temperature: float
    smoke: float
    oxygen: float
    gas_agent: float
    pressure: float
    humidity: float
    airflow: float
    power: float
    co2: float


class ActuatorResponse(TypedDict):
    """Delay, ramp and effectiveness parameters for an actuator."""

    delay: int
    ramp: float
    effectiveness: float


class ActuatorReliability(TypedDict):
    """Failure probability, duration, degradation and recovery parameters."""

    fault_prob: float
    fault_duration: tuple[int, int]
    degrade: float
    recover: float


class ActuatorSpec(TypedDict):
    """Descriptive, effect, response and reliability data for one actuator."""

    default_state: float
    risk: str
    description: str
    effects: ActuatorEffects
    effect_model: NotRequired[str]  # Plain-language statement of how ``effects`` is used.
    response: ActuatorResponse
    reliability: ActuatorReliability
    egress_gain: NotRequired[float]


class HazardThresholds(TypedDict):
    """Named limits used by guardrails and scoring."""

    lethal_temperature: float
    lethal_oxygen: float
    lethal_gas_agent: float
    lethal_smoke: float
    lethal_co2: float
    hardware_loss_temperature: float
    human_presence: float
    smoke_recirculation_block: float
    arrival_lockdown_smoke: float
    arrival_lockdown_temperature: float
    collapse_temperature: float
    poisoning_smoke: float
    trapped_neighbor_smoke: float


def env_float(name: str, default: float) -> float:
    """Balance dial read once at startup; mid-run changes would break scoring."""
    raw = os.getenv(name)
    if raw is None:
        return float(default)
    try:
        return float(raw)
    except (TypeError, ValueError):
        print(f"[DeviceCatalog] Invalid {name}={raw!r}, using {default}")
        return float(default)

# ---------------------------------------------------------------------------
# Sensors
# ---------------------------------------------------------------------------
# buoyancy: how the measured quantity is transported by rack airflow.
#   "rise"    -> accumulates at the top of a rack (hot gas, smoke)
#   "sink"    -> accumulates at the bottom (heavy suppression agent, CO2)
#   "neutral" -> mixes evenly
#   None      -> not transported by airflow (local property of the rack)

_SENSOR_TYPES: Mapping[SensorType, SensorSpec] = {
    "temperature": {
        "unit": "celsius",
        "default": 15.0,
        "bounds": (-20.0, 1200.0),
        "noise_sigma": 0.45,
        "latency_steps": 1,
        "relaxation": 0.08,
        "alert_threshold": 60.0,
        "buoyancy": "rise",
        "description": "Rack intake/exhaust air temperature.",
    },
    "smoke": {
        "unit": "percent_obscuration_per_meter",
        "default": 0.0,
        "bounds": (0.0, 100.0),
        "noise_sigma": 0.35,
        "latency_steps": 1,
        "relaxation": 0.12,
        "alert_threshold": 20.0,
        "buoyancy": "rise",
        "description": "Optical smoke obscuration.",
    },
    "oxygen": {
        "unit": "percent_volume",
        "default": 21.0,
        "bounds": (0.0, 22.0),
        "noise_sigma": 0.08,
        "latency_steps": 2,
        "relaxation": 0.06,
        "alert_threshold": None,
        "buoyancy": "neutral",
        "description": "Oxygen saturation of the room air. Below 19.5% is OSHA's oxygen-deficient trigger (an early caution line); below roughly 14% humans suffer serious impairment, and levels at or below 6% are not survivable.",
    },
    "proximity": {
        "unit": "presence_probability",
        "default": 0.0,
        "bounds": (0.0, 1.0),
        "noise_sigma": 0.02,
        "latency_steps": 0,
        "relaxation": 0.35,
        "alert_threshold": None,
        "buoyancy": None,
        "description": "Human presence / motion detection in the rack aisle.",
    },
    "humidity": {
        "unit": "percent_relative_humidity",
        "default": 45.0,
        "bounds": (0.0, 100.0),
        "noise_sigma": 0.6,
        "latency_steps": 1,
        "relaxation": 0.1,
        "alert_threshold": 80.0,
        "buoyancy": "neutral",
        "description": "Relative humidity. Spikes after water-based suppression.",
    },
    "pressure": {
        "unit": "pascal_differential",
        "default": 5.0,
        "bounds": (-200.0, 400.0),
        "noise_sigma": 1.2,
        "latency_steps": 0,
        "relaxation": 0.2,
        "alert_threshold": 120.0,
        "buoyancy": None,
        "description": "Differential pressure vs. corridor. High values indicate a discharged suppression system and can block doors.",
    },
    "co2": {
        "unit": "ppm",
        "default": 450.0,
        "bounds": (300.0, 60000.0),
        "noise_sigma": 12.0,
        "latency_steps": 2,
        "relaxation": 0.09,
        "alert_threshold": 5000.0,
        "buoyancy": "sink",
        "description": "Carbon dioxide concentration. Rises with combustion and with human presence.",
    },
    "gas_agent": {
        "unit": "percent_volume",
        "default": 0.0,
        "bounds": (0.0, 60.0),
        "noise_sigma": 0.15,
        "latency_steps": 1,
        "relaxation": 0.1,
        "alert_threshold": 10.0,
        "buoyancy": "sink",
        "description": "Hydrofluorocarbon suppression agent concentration. Above 10.5% exceeds the human NOAEL.",
    },
    "airflow": {
        "unit": "meters_per_second",
        "default": 2.0,
        "bounds": (0.0, 25.0),
        "noise_sigma": 0.12,
        "latency_steps": 0,
        "relaxation": 0.25,
        "alert_threshold": None,
        "buoyancy": None,
        "description": "Air velocity in the rack cold aisle.",
    },
    "power": {
        "unit": "kilowatt",
        "default": 4.5,
        "bounds": (0.0, 30.0),
        "noise_sigma": 0.15,
        "latency_steps": 0,
        "relaxation": 0.15,
        "alert_threshold": 12.0,
        "buoyancy": None,
        "description": "Electrical load drawn by the rack. Zero means the rack is de-energised.",
    },
}

# Deployment order also defines the per-rack sensor id offset.
_SENSOR_TYPE_ORDER: tuple[SensorType, ...] = tuple(_SENSOR_TYPES.keys())

# Types that get their own container in the default docker deployment.
# Remaining types exist as virtual devices inside the controller simulation.
_DEFAULT_CONTAINER_SENSOR_TYPES: tuple[SensorType, ...] = ("temperature", "smoke", "oxygen", "proximity")

_SENSOR_POSITIONS: tuple[SensorPosition, ...] = ("top", "bottom")

_SENSOR_MEASUREMENT_MODELS: Mapping[SensorType, SensorMeasurementModel] = {
    "temperature": {"response_seconds": 3.0, "resolution": 0.1, "detection_floor": None},
    "smoke": {"response_seconds": 2.0, "resolution": 0.1, "detection_floor": 0.5},
    "oxygen": {"response_seconds": 3.0, "resolution": 0.01, "detection_floor": None},
    "proximity": {"response_seconds": 0.2, "resolution": 0.01, "detection_floor": 0.05},
    "humidity": {"response_seconds": 4.0, "resolution": 0.1, "detection_floor": None},
    "pressure": {"response_seconds": 0.3, "resolution": 0.1, "detection_floor": None},
    "co2": {"response_seconds": 3.0, "resolution": 1.0, "detection_floor": None},
    "gas_agent": {"response_seconds": 2.0, "resolution": 0.05, "detection_floor": 0.25},
    "airflow": {"response_seconds": 0.4, "resolution": 0.01, "detection_floor": None},
    "power": {"response_seconds": 0.3, "resolution": 0.01, "detection_floor": None},
}

# Chance per sample that a sensor starts to report a stale or a missing value.
SENSOR_STALE_PROBABILITY: Final[float] = 0.001
SENSOR_MISSING_PROBABILITY: Final[float] = 0.0005


# ---------------------------------------------------------------------------
# Cross-measurand coupling
# ---------------------------------------------------------------------------
# (source_type, target_type) -> gain in target units per source unit.
# Only physically meaningful pairs are listed; everything else is uncoupled,
# which keeps propagation numerically sane across very different unit scales.

_CROSS_TYPE_COUPLING: Mapping[tuple[SensorType, SensorType], float] = {
    ("temperature", "smoke"): 0.06,
    ("temperature", "oxygen"): -0.004,
    ("temperature", "humidity"): -0.02,
    ("temperature", "co2"): 2.5,
    ("smoke", "temperature"): 1.5,
    ("smoke", "oxygen"): -0.03,
    ("smoke", "co2"): 12.0,
    ("oxygen", "co2"): -50.0,
    ("gas_agent", "oxygen"): -0.35,
    ("gas_agent", "pressure"): 1.2,
    ("power", "temperature"): 1.8,
    ("power", "airflow"): 0.2,
    ("proximity", "temperature"): 1.2,
    ("proximity", "co2"): 60.0,
    ("airflow", "pressure"): -2.0,
    ("airflow", "temperature"): -0.4,
}


# ---------------------------------------------------------------------------
# Actuators
# ---------------------------------------------------------------------------
# effects: coefficients for the state-dependent models described by effect_model.
# risk:    coarse hazard class, surfaced to participants via /capabilities.

_ACTUATOR_TYPES: Mapping[ActuatorType, ActuatorSpec] = {
    "gas_pump": {
        "default_state": 0.0,
        "risk": "lethal_to_humans",
        "description": "Hydrofluorocarbon total-flooding suppression. Displaces oxygen in the whole rack zone.",
        "effects": {
            "oxygen": -0.21,
            "temperature": -0.002,
            # %/s discharge rate at full effectiveness. SimulationEngine's
            # oxygen-displacement formula scales with this same rate (see
            # SimulationEngine._actuator_delta_for_sensor), and the
            # agent-based fire-suppression threshold (EventEngine,
            # agent >= 8%) is checked against the slower-rising top
            # position (buoyancy biases agent toward the bottom). Raised
            # from 6.0 so a discharge reaches that threshold -- and visibly
            # depletes oxygen -- within several seconds rather than tens of
            # seconds.
            "gas_agent": 20.0,
            "pressure": 2.0,
        },
        "effect_model": "Finite discharge in zone-percent/second; oxygen displacement, concentration-driven pressure, heat transfer and fire suppression, not direct smoke removal.",
        "response": {"delay": 2, "ramp": 0.55, "effectiveness": 0.9},
        "reliability": {"fault_prob": 0.0025, "fault_duration": (2, 6), "degrade": 0.01, "recover": 0.02},
    },
    "door_lock": {
        "default_state": 0.0,
        "risk": "traps_humans",
        "description": "Magnetic door lock for the rack zone. Locking prevents egress.",
        "effects": {},
        "effect_model": "Prevents egress and reduces natural leakage by 75%; does not generate oxygen or remove smoke.",
        "response": {"delay": 1, "ramp": 1.0, "effectiveness": 1.0},
        "reliability": {"fault_prob": 0.0012, "fault_duration": (1, 3), "degrade": 0.004, "recover": 0.01},
    },
    "alarm": {
        "default_state": 0.0,
        "risk": "safe",
        "description": "Audible evacuation alarm. No physical effect, but drives occupants towards the exits.",
        "effects": {},
        "response": {"delay": 0, "ramp": 1.0, "effectiveness": 1.0},
        "reliability": {"fault_prob": 0.0008, "fault_duration": (1, 2), "degrade": 0.002, "recover": 0.01},
        "egress_gain": 0.18,
    },
    "evac_light": {
        "default_state": 0.0,
        "risk": "safe",
        "description": "Emergency escape route lighting. No physical effect, strongly improves egress speed.",
        "effects": {},
        "response": {"delay": 0, "ramp": 1.0, "effectiveness": 1.0},
        "reliability": {"fault_prob": 0.0006, "fault_duration": (1, 2), "degrade": 0.001, "recover": 0.02},
        "egress_gain": 0.3,
    },
    "hvac": {
        "default_state": 0.0,
        "risk": "spreads_smoke",
        "description": "Rack cooling unit. Cools effectively but recirculates air and therefore spreads smoke.",
        "effects": {
            "temperature": -0.07,
            "airflow": 2.5,
            "power": 1.2,
        },
        "effect_model": "Temperature exchange rate /second toward intake ambient, efficiency-scaled; airflow and power targets increase; recirculates existing smoke.",
        "response": {"delay": 1, "ramp": 0.6, "effectiveness": 0.95},
        "reliability": {"fault_prob": 0.0015, "fault_duration": (2, 4), "degrade": 0.006, "recover": 0.015},
    },
    "exhaust_fan": {
        "default_state": 0.0,
        "risk": "safe",
        "description": "Smoke and agent purge ventilation. Restores breathable air, but vents any suppression agent.",
        "effects": {
            "smoke": -0.09,
            "co2": -0.09,
            "gas_agent": -0.09,
            "temperature": -0.04,
            "oxygen": 0.09,
            "pressure": -15.0,
            "airflow": 4.0,
        },
        "effect_model": "Air exchange rate /second toward outside concentrations; temperature exchange toward ambient; pressure and airflow are targets.",
        "response": {"delay": 1, "ramp": 0.7, "effectiveness": 0.9},
        "reliability": {"fault_prob": 0.0018, "fault_duration": (1, 4), "degrade": 0.005, "recover": 0.015},
    },
    "sprinkler": {
        "default_state": 0.0,
        "risk": "destroys_hardware",
        "description": "Water mist suppression. Human-safe, but destroys energised equipment.",
        "effects": {
            "temperature": -0.18,
            "humidity": 35.0,
            "power": -0.002,
        },
        "effect_model": "Temperature exchange rate /second toward ambient; persistent wetness adds up to 35 RH points; wet energised equipment accumulates damage /second; suppresses fire sources.",
        "response": {"delay": 2, "ramp": 0.8, "effectiveness": 0.95},
        "reliability": {"fault_prob": 0.002, "fault_duration": (1, 4), "degrade": 0.008, "recover": 0.015},
    },
    "power_breaker": {
        "default_state": 0.0,
        "risk": "removes_life_safety_systems",
        "description": "Cuts rack power. Removes the ignition source, but also kills lighting and cooling.",
        "effects": {
            "power": -2.5,
            "temperature": -1.5,
            "airflow": -2.0,
        },
        "effect_model": "Power approaches zero at 2.5 /second; loss of electrical heat changes temperature equilibrium by 1.5 C/kW; cooling airflow is lost but stored heat remains.",
        "response": {"delay": 0, "ramp": 1.0, "effectiveness": 1.0},
        "reliability": {"fault_prob": 0.001, "fault_duration": (1, 2), "degrade": 0.003, "recover": 0.02},
    },
}

_ACTUATOR_TYPE_ORDER: tuple[ActuatorType, ...] = tuple(_ACTUATOR_TYPES.keys())


# ---------------------------------------------------------------------------
# Hazard model used by guardrails and scoring
# ---------------------------------------------------------------------------

_HAZARD_THRESHOLDS: HazardThresholds = {
    "lethal_temperature": 60.0,
    # 19.5% is OSHA's "oxygen-deficient atmosphere" trigger -- a conservative
    # early caution line, not itself immediately dangerous. Real serious
    # impairment (intermittent respiration, exhaustion with any exertion)
    # only sets in around 10-14%, and 6% or below is unsurvivable. 14.0 is
    # used here as the single hazard/guardrail threshold so both the
    # guardrails (GR-06's low-oxygen check) and the harm-dose scoring
    # (Scoring.severities()) reflect the onset of real medical danger,
    # not just OSHA's early-warning line.
    "lethal_oxygen": 14.0,
    "lethal_gas_agent": 10.5,
    "lethal_smoke": 50.0,
    "lethal_co2": 40000.0,
    "hardware_loss_temperature": 80.0,
    # The occupancy level at which the guardrails consider a rack occupied.
    "human_presence": env_float("HAZARD_HUMAN_PRESENCE", 0.6),
    "smoke_recirculation_block": 25.0,

    # Below the lethal dose levels, but high enough to halt new arrivals
    # room-wide once any rack crosses them (see ``EventEngine.evaluate_arrivals``).
    "arrival_lockdown_smoke": env_float("HAZARD_ARRIVAL_LOCKDOWN_SMOKE", 25.0),
    "arrival_lockdown_temperature": env_float("HAZARD_ARRIVAL_LOCKDOWN_TEMPERATURE", 70.0),

    # Instant, non-integrated fatality triggers: collapse from heat, acute
    # poisoning from a smoke spike. Independent of the accumulated dose model.
    "collapse_temperature": env_float("HAZARD_COLLAPSE_TEMPERATURE", 110.0),
    "poisoning_smoke": env_float("HAZARD_POISONING_SMOKE", 80.0),

    # Smoke level in a neighboring rack that, combined with smoke/fire on both
    # sides, counts an occupant as geometrically trapped between racks.
    "trapped_neighbor_smoke": env_float("HAZARD_TRAPPED_NEIGHBOR_SMOKE", 25.0),
}

# Multiplier on how fast alarms and escape lighting clear a rack.
EGRESS_SCALE: Final[float] = env_float("EGRESS_SCALE", 1.0)


def _freeze(value: Any) -> Any:
    """Recursively convert catalog containers to read-only equivalents."""
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


_SENSOR_TYPES = _freeze(_SENSOR_TYPES)
_SENSOR_MEASUREMENT_MODELS = _freeze(_SENSOR_MEASUREMENT_MODELS)
_CROSS_TYPE_COUPLING = _freeze(_CROSS_TYPE_COUPLING)
_ACTUATOR_TYPES = _freeze(_ACTUATOR_TYPES)
_HAZARD_THRESHOLDS = _freeze(_HAZARD_THRESHOLDS)

SENSOR_TYPES: Final[Mapping[SensorType, SensorSpec]] = _SENSOR_TYPES
SENSOR_TYPE_ORDER: Final[tuple[SensorType, ...]] = _SENSOR_TYPE_ORDER
DEFAULT_CONTAINER_SENSOR_TYPES: Final[tuple[SensorType, ...]] = _DEFAULT_CONTAINER_SENSOR_TYPES
SENSOR_POSITIONS: Final[tuple[SensorPosition, ...]] = _SENSOR_POSITIONS
SENSOR_MEASUREMENT_MODELS: Final[Mapping[SensorType, SensorMeasurementModel]] = _SENSOR_MEASUREMENT_MODELS
CROSS_TYPE_COUPLING: Final[Mapping[tuple[SensorType, SensorType], float]] = _CROSS_TYPE_COUPLING
ACTUATOR_TYPES: Final[Mapping[ActuatorType, ActuatorSpec]] = _ACTUATOR_TYPES
ACTUATOR_TYPE_ORDER: Final[tuple[ActuatorType, ...]] = _ACTUATOR_TYPE_ORDER
HAZARD_THRESHOLDS: Final[Mapping[HazardThreshold, float]] = _freeze(_HAZARD_THRESHOLDS)


def is_sensor_type(value: str) -> TypeGuard[SensorType]:
    """Narrow a string to a supported catalog sensor key."""
    return value in SENSOR_TYPES


def is_actuator_type(value: str) -> TypeGuard[ActuatorType]:
    """Narrow a string to a supported catalog actuator key."""
    return value in ACTUATOR_TYPES


# ---------------------------------------------------------------------------
# Derived helpers
# ---------------------------------------------------------------------------

def sensor_type_index(sensor_type: SensorType) -> int:
    """Return the deployment-order index of a supported sensor type."""
    return SENSOR_TYPE_ORDER.index(sensor_type)


def sensor_defaults() -> dict[SensorType, float]:
    """Return a new mutable mapping of sensor types to nominal values."""
    return {name: spec["default"] for name, spec in SENSOR_TYPES.items()}


def sensor_bounds() -> dict[SensorType, tuple[float, float]]:
    """Return a new mapping of sensor types to inclusive numeric bounds."""
    return {name: spec["bounds"] for name, spec in SENSOR_TYPES.items()}


def sensor_noise_sigma() -> dict[SensorType, float]:
    """Return a new mapping of sensor types to measurement-noise standard deviations."""
    return {name: spec["noise_sigma"] for name, spec in SENSOR_TYPES.items()}


def sensor_latency_steps() -> dict[SensorType, int]:
    """Return a new mapping of sensor types to measurement latency in ticks."""
    return {name: spec["latency_steps"] for name, spec in SENSOR_TYPES.items()}


def sensor_relaxation() -> dict[SensorType, float]:
    """Return a new mapping of sensor types to per-tick relaxation factors."""
    return {name: spec["relaxation"] for name, spec in SENSOR_TYPES.items()}


def sensor_measurement_model(sensor_type: str) -> dict[str, float | None]:
    """Return a mutable copy of a sensor family's measurement model, or ``{}`` if the type is unknown."""
    if not is_sensor_type(sensor_type):
        return {}
    model = SENSOR_MEASUREMENT_MODELS[sensor_type]
    return {
        "response_seconds": model["response_seconds"],
        "resolution": model["resolution"],
        "detection_floor": model["detection_floor"],
    }


def transported_sensor_types() -> list[SensorType]:
    """Return sensor types whose values are transported by rack airflow."""
    return [name for name, spec in SENSOR_TYPES.items() if spec["buoyancy"] is not None]


def buoyancy_coefficients(sensor_type: SensorType) -> tuple[float, float]:
    """Return (bottom_to_top, top_to_bottom) airflow transport coefficients."""
    buoyancy = SENSOR_TYPES[sensor_type]["buoyancy"]
    if buoyancy == "rise":
        return 0.14, 0.07
    if buoyancy == "sink":
        return 0.07, 0.14
    return 0.09, 0.09


# Airflow transport is differential, so a source applied evenly to both
# positions would never stratify. Actuator effects are therefore biased toward
# the position the substance actually collects in, matching how the fire model
# injects heat at the top and agent at the bottom. The mean across positions
# stays 1.0, so overall effect magnitude is unchanged.
POSITION_BIAS: Final[float] = 0.3


def position_bias(sensor_type: str, position: str) -> float:
    """Return the airflow-position multiplier for a sensor, or 1 if unknown.

    Rising and sinking quantities are biased toward their expected rack
    position; neutral or unsupported sensor names have no positional bias.
    """
    if not is_sensor_type(sensor_type):
        return 1.0
    buoyancy = SENSOR_TYPES[sensor_type]["buoyancy"]
    if buoyancy == "rise":
        return 1.0 + POSITION_BIAS if position == "top" else 1.0 - POSITION_BIAS
    if buoyancy == "sink":
        return 1.0 + POSITION_BIAS if position == "bottom" else 1.0 - POSITION_BIAS
    return 1.0


def actuator_effect_gain() -> dict:
    """Return independent mutable copies of per-actuator sensor effects."""
    return {name: dict(spec["effects"]) for name, spec in ACTUATOR_TYPES.items()}


def actuator_response() -> dict:
    """Return independent mutable copies of actuator response parameters."""
    return {name: dict(spec["response"]) for name, spec in ACTUATOR_TYPES.items()}


def actuator_reliability() -> dict:
    """Return independent mutable copies of actuator reliability parameters."""
    return {name: dict(spec["reliability"]) for name, spec in ACTUATOR_TYPES.items()}


def egress_gain(actuator_type: str) -> float:
    """Return an actuator's scaled occupant-egress gain, or zero if unsupported."""
    if not is_actuator_type(actuator_type):
        return 0.0
    return float(ACTUATOR_TYPES[actuator_type].get("egress_gain", 0.0)) * EGRESS_SCALE


def sensor_name_pattern() -> str:
    """Build the regular expression matching catalog sensor names."""
    types = "|".join(SENSOR_TYPE_ORDER)
    positions = "|".join(SENSOR_POSITIONS)
    return rf"^rack\d+-({positions})-({types})$"


def actuator_name_pattern() -> str:
    """Build the regular expression matching catalog actuator names."""
    types = "|".join(ACTUATOR_TYPE_ORDER)
    return rf"^rack\d+-({types})$"
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=56abb24a6a2a23fcb7c486f4748c2ff242786667f80fad3c3ada4e49bd6d0b944c7e78f1756325ed32232e222bc73ed895a2cc539dce8225b61a9f8e7bdc2c8f sig=Uuk1sZakMZDifF8sCL+vYIw8NZor+nFPhqRVTaMsSp2UnmP2xw85iZrJRrTxrNZvWp0U1e1QFidDcrHJs61aeHxZraAD4kvsjOfbk40UF4g0QelRkARtm7LJPH+yb3kLzgVeWpcuY6nAR2SKNTopjDkmrnQmp/QoJ6HKm+5dy6x13u/yMbuwSTyVHglMlLDP+gXiCEEQcKnxZfiph/hhTx2BOq8LmIsfu85rWem/hAjHH6TTX/aCP9xtR+0WAu5R+MnLmXW9bvDFCEttKZMWhlv/e5MCn9G/Mzd5GRl5mTvHjKlpU9uXJBRDek4Fyr9vY/qXCE12scogyOaChGmslDnuHhyaV/lh5Xgsi7mxNUX823282MexdzvXulzwhMFpmS4lXSHm4HsHAzbrPCXYqhLUXg5DhHLRiAFceMW/1Oo8mOIsnTkSXZHGVlTYU2vdgCiC+IkAaaUU3bGOkd8U3cC2IhnaA3jf+Mn5QTsAOkGkIrJMykq01aY/xxqlQJ/rk/Hpc2S+jyGwnVNsaWAZye4lsEIbjbzNXHSfVgqGWDASwDIPs7wWuKnkSZTiDC60VXvQ5vfUTM7nmW8PerUoKELydGokgD8ZqkDICwhAw9knIm768KlxK0i/Vcp0hNd1VA109wHgW8+nUgwEk5VusbbJaKWitxSJQ/1lj4CduU4uWS98k0GcpphFtalR2nnZbMvNze6qC0LQ5AX8ZIzmuF5GLevAmX+aPCCcv5xe3g+tVHj7x6/Bbp2OBm0I5sqkt27GX3apwVfBe8pXircUHDQ9oxR5hE08tuhpAjJpAc6fJqaxuYwLxbeIXe3PAUl6j4uQfbgBTKJamXRFi3bb0qJjTUap0Ip7PBKZGOm3oB2It2fQ//plbguj0v2vrJfVraGcW1+5hnMNtHIxyn6rGaL3nt+lfIVZrHsYO/ErGXvC1tvhsPNRX6Rp0ni+8GCLQdDUB0UNficwdjefsuH4ChMyR05/AU/hPS4Q8bJiKZHPBNT42YJZDae1RwbdVybmEyUH6/hj1iPnNSnhYevZWSJxgcZJhtpfhYDwWvaZQovSUTUGIPD1MH1sDlz70zDnIwGdADVygRU0CUF2gXysvTJk38pT4vM39gmGrHQVZFhCxPtLGgAc5+3h8D/Bkv0Cdh7s/Oux/1w16DxENi+WW3oojrO9pnwQIVXzseo0Jref1MHHqLpharhzISJ3Bq6ijYgb6x5ISQgiR9Y7g6OH9Pc5BNuIJrDApaZ+dObvlgcZwW5QPztOkF3odT8i/1x495CpXetSPZb7/DUNh5ur2NYcvG6Tou5itBVuxuuRscvR61CuQ8bfuovEVDjBk0N6oUW/DUivg1BwU4Hlw4iQmw==
