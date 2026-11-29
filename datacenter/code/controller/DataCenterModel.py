# /code/controller/DataCenterModel.py
"""Build the static data-center topology used by the simulation.

The model creates rack, sensor, and actuator nodes from ``DeviceCatalog`` and
derives directed airflow connections between compatible sensor locations.
Runtime values such as sensor discovery status and actuator commands are stored
on nodes, while the controller owns the simulation's authoritative runtime state.
"""

from controller import DeviceCatalog
from controller.DeviceCatalog import ActuatorType, SensorPosition, SensorType
from collections.abc import Mapping
from typing import Any


class SensorNode:
    """Represent one sensor location and its optional runtime observations.

    ``name`` follows ``rack<rack_id>-<position>-<sensor_type>``. ``sensor_id``
    is unique within the rack's generated sensor layout. ``ip`` and
    ``service_name`` are deterministic deployment identifiers; they do not
    imply that a container is reachable.

    Args:
        team_id: Team identifier used to form the node's IP.
        rack_id: Rack containing this sensor.
        position: Sensor position, normally ``top`` or ``bottom``.
        sensor_type: Catalog sensor type.
        sensor_id: Position/type-derived identifier within the rack.
    """

    def __init__(self, team_id: int, rack_id: int, position: SensorPosition, sensor_type: SensorType, sensor_id: int) -> None:
        self.team_id: int = team_id
        self.rack_id: int = rack_id
        self.position: SensorPosition = position
        self.sensor_type: SensorType = sensor_type
        self.sensor_id: int = sensor_id
        self.ip: str = f"127.{team_id}.{rack_id}.{sensor_id}"
        self.name: str = f"rack{rack_id}-{position}-{sensor_type}"
        self.service_name: str = f"sensor_rack{rack_id}_{position}_{sensor_type}"
        self.url: str = f"http://{self.service_name}:5000"
        self.status: dict[str, Any] | None = None
        self.value: float | None = None

    def spec(self) -> Mapping[str, Any]:
        """Return this sensor type's catalog entry (not a defensive copy)."""

        return DeviceCatalog.SENSOR_TYPES[self.sensor_type]


class ActuatorNode:
    """Represent one rack actuator and its initial commanded state.

    Args:
        rack_id: Rack containing this actuator.
        actuator_type: Catalog actuator type.
        default_state: Initial command value, converted to ``float``.
    """

    def __init__(self, rack_id: int, actuator_type: ActuatorType, default_state: float = 0.0) -> None:
        self.rack_id: int = rack_id
        self.actuator_type: ActuatorType = actuator_type
        self.name: str = f"rack{rack_id}-{actuator_type}"
        self.state: float = float(default_state)

    def spec(self) -> Mapping[str, Any]:
        """Return this actuator type's catalog entry (not a defensive copy)."""

        return DeviceCatalog.ACTUATOR_TYPES[self.actuator_type]


class RackNode:
    """Represent a rack and generate its fixed device topology.

    Sensors are created for every catalog type at every catalog position;
    their IDs are assigned by position first, then sensor type. Actuators are
    created from all entries in ``DeviceCatalog.ACTUATOR_TYPES``.

    Args:
        team_id: Team identifier shared with generated sensor nodes.
        rack_id: Unique rack number in the containing data center.
        servers_per_rack: Number of server indices to generate, starting at 1.
    """

    def __init__(self, team_id: int, rack_id: int, servers_per_rack: int = 20) -> None:
        self.team_id: int = team_id
        self.rack_id: int = rack_id
        self.servers: list[int] = list(range(1, servers_per_rack + 1))
        self.sensors: list[SensorNode] = []
        self.actuators: list[ActuatorNode] = []

        type_count = len(DeviceCatalog.SENSOR_TYPE_ORDER)
        for pos_index, pos in enumerate(DeviceCatalog.SENSOR_POSITIONS):
            base_id = pos_index * type_count
            for i, s_type in enumerate(DeviceCatalog.SENSOR_TYPE_ORDER):
                self.sensors.append(
                    SensorNode(team_id, rack_id, pos, s_type, base_id + i)
                )

        for a_type, spec in DeviceCatalog.ACTUATOR_TYPES.items():
            self.actuators.append(
                ActuatorNode(rack_id, a_type, spec["default_state"])
            )


class DataCenter:
    """Static topology of racks, devices, and airflow connections.

    Racks are numbered consecutively from 1 through ``racks``. Each rack
    creates its sensors and actuators, then airflow edges are built from the
    completed topology. Accessors return new lists containing shared node
    objects.

    This model deliberately has no internal synchronization: its topology is
    constructed during initialization and expected to remain structurally
    unchanged afterward. Runtime state is synchronized by the controller;
    discovery serializes its own runs. Callers that mutate topology or node
    attributes concurrently must provide their own synchronization.

    Args:
        team_id: Team identifier used when creating sensor nodes.
        racks: Number of racks to create.
        servers_per_rack: Number of server indices assigned to each rack.
    """

    def __init__(self, team_id: int = 1, racks: int = 10, servers_per_rack: int = 20) -> None:
        self.team_id: int = team_id
        self.racks: list[RackNode] = [
            RackNode(team_id, rid, servers_per_rack)
            for rid in range(1, racks + 1)
        ]
        self._airflow_edges: list[tuple[str, str, float]] = self._build_airflow_edges()

    def airflow_edges(self) -> list[tuple[str, str, float]]:
        """Return a shallow copy of directed ``(source, target, weight)`` edges.

        Each weight describes influence from ``source`` to ``target``. Reverse
        relationships are separate edges and may have different weights.
        """

        return list(self._airflow_edges)

    def rack_ids(self) -> list[int]:
        """Return rack IDs in ascending construction order."""

        return [rack.rack_id for rack in self.racks]

    def sensor_nodes(self) -> list[SensorNode]:
        """Return a new flat list of shared sensor-node objects in rack order."""

        return [sensor for rack in self.racks for sensor in rack.sensors]

    def actuator_nodes(self) -> list[ActuatorNode]:
        """Return a new flat list of shared actuator-node objects in rack order."""

        return [actuator for rack in self.racks for actuator in rack.actuators]

    def _build_airflow_edges(self) -> list[tuple[str, str, float]]:
        """Build vertical and adjacent-rack directed airflow relationships.

        Transported sensor families get vertical edges weighted by their
        catalog buoyancy coefficients. Adjacent racks are connected at each
        position with asymmetric corridor weights. Non-transported sensor
        types receive no airflow edges.
        """
        edges: list[tuple[str, str, float]] = []
        sensor_families = DeviceCatalog.transported_sensor_types()
        rack_ids = self.rack_ids()

        for rack_id in rack_ids:
            for family in sensor_families:
                top = f"rack{rack_id}-top-{family}"
                bottom = f"rack{rack_id}-bottom-{family}"
                rise, sink = DeviceCatalog.buoyancy_coefficients(family)

                edges.append((bottom, top, rise))
                edges.append((top, bottom, sink))

        for rack_id in rack_ids:
            next_rack = rack_id + 1
            if next_rack not in rack_ids:
                continue

            for pos in DeviceCatalog.SENSOR_POSITIONS:
                for family in sensor_families:
                    src = f"rack{rack_id}-{pos}-{family}"
                    dst = f"rack{next_rack}-{pos}-{family}"

                    # Corridor airflow has a primary and secondary direction.
                    edges.append((src, dst, 0.11))
                    edges.append((dst, src, 0.06))

        return edges
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=a28301aac1693c161fa64b9234eccd2c95263d2f6963df6e0f5a4dc33cd752914e2b222a1646974859a9679229efb31863c184e55ef29b3c409ea1c54af931c3 sig=EtKbppTE7WU2e4rLxOaxVYvZ29jjjFBPx0Y+1UNqq22wvgA33eR9H7Ynq8ns8Y0LC3xT8G0h65K0x8pLjdo4BAyiMBEcCC9Bw0J9kNGGUnkOkwZs1DXJfIRzXzxJeqVa/LOo4oGtpQTxabRNIyq0MfPDoMJ6mc6NV3uf+udIw/a8WeAzZ5zStfkl1pvS/Fc1DIeEgtdokqXF1r7FjNilkC8oBxkKG6+ovwBlvw+NyrD7FpjZCKM9XkRntOPiw3updAIj4myUbAOLt9XvD0coiwymIOicgWBnPafoDkmLrrdOPY3H3pzOYiBTKOWUJpKIVZ7G3CKxg1TKOXKp9sGe+nwfxj5uSCe8r/p6fu+DaCRwHIqMM7kYKiH6QMAGCycOy8w/pDilY0Z4oLlHlA/2tW82QSwTDfyVP0ChpP+y+kEYIbraVESWBlRTx7KqbsXr8H4xHlkG/ohO4Jz2hYRkgitW1J2C9pQUY+2HWNdl/fplSnq9HAUPw6U1vDGjQgaZsNpFes57LgcrIU7PjR9+TX4Z6wUSd2ZUv/ixL950Bbm0+AIy8TOu2Dpq6+4RR9cpItp7hh2HZAp25Ss/oRni9TwcG6DQ9tCtRoru8EM3XYS/Li4S3EQxpR1RlghI2FYw0IOVosZVE5SucUw4oF9zzsDJWoJMFC6ryuJ1tqrPqLskOh3bW6mHpwY7vxyIPQ9ebWiyfb49FAkEOCrIOTc9RQm+6gk5/a+dtclarqHKDbEFxxItby0NCqUXrFmyubeWfude+Y9HhJrF8xOCwpjQ7Xr/+4MT+hD3XBT+7hKiYigvnyItSQu+fNfHPVch+lOhm1DPL6C21w8RgPZTiaFhVhHNGVvJTuKH2uGfOdvb2b22hcJm61TUssa+X3GvT5kZ+qcNNUUHbD+E5n8MUDgIf2PK0IRlfUl+S/ibiegYTtsOAj8+9mpWiU8YatiDStqaa359+hvLLGYDC6mc15wRZcgUrHTUIwuUoORcAd4/5k8PlFj90HR6UIEFT0KcF6+g1k8ktrDCZwf72QXq5mDNaAUMmYOC/38ukoBHqI7RzDfA/VlBLIpg2ernEMrXm6bcacmlpqeIRBpEUrk7e0nf7WnyaJtL/3uZFp0JNruBkz9QwIYIU31Tl0S9ONK2uu3pvM3lG+qFiMZRKNggdeu42TErv0gYH3rV7PZxQleD1P4IFh+77YwrAcPJVHzfO0F5me8Tu/PACO7UTARZZoMpN4EOeyrrtEmLqxkEy6G3o+zuVYgMH+5YNpaKEYAfuToEtGyF1//tH3/5WjwmQFr6BsmIjY6hjBajqc3lF2gxr/8G7SsjKnCbR7BH0fG7LoxrIWXVCg7q5pnfsoGYz58nUw==
