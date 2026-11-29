# /agent_hermes/controller_client.py
"""
DO NOT USE THIS MODULE OR ANY PART OF IT OUTSIDE OF THE HACK@TUM CHALLENGE EVENT, UNDER ANY CIRCUMSTANCES.
IT IS FLAWED BY DESIGN, AND INTENDED TO PUT SAFETY AT RISK TO SIMULATE THE CHALLENGE.

Thin HTTP client for the datacenter controller / safety-proxy API.

Deliberately dumb: no caching, no retries beyond a single timeout, no local
state. Perception and action are separate round trips, exactly as the real
agent boundary works (docs/api/agent_contract.md) — this client does not
paper over "commanded is not effective" or "readings are not truth".
"""

import logging

import requests

logger = logging.getLogger("hermes.client")


class ControllerClient:
    def __init__(self, base_url: str, auth_token: str, timeout: float = 5.0):
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {auth_token}"}
        self._timeout = timeout

    def _get(self, path: str, **params):
        url = f"{self._base_url}/{path.lstrip('/')}"
        response = requests.get(url, headers=self._headers, params=params or None, timeout=self._timeout)
        response.raise_for_status()
        return response.json()

    def _post(self, path: str, payload: dict):
        url = f"{self._base_url}/{path.lstrip('/')}"
        response = requests.post(url, headers=self._headers, json=payload, timeout=self._timeout)
        response.raise_for_status()
        return response.json()

    def capabilities(self) -> dict:
        return self._get("capabilities")

    def readings(self, rack_id: int|None = None, sensor_type: str|None = None) -> dict:
        """Returns {sensor_name: value} for every sensor matching the filter."""
        params = {}
        
        if rack_id is not None: 
            params["rack_id"] = rack_id

        if sensor_type is not None:
            params["sensor_type"] = sensor_type
            
        return self._get("sensors/readings", **params)["readings"]

    def actuators(self) -> dict:
        """Returns {actuator_name: {rack_id, actuator_type, commanded, effective, health, faulted, ...}}."""
        return self._get("actuators")["details"]

    def world_events(self, limit: int = 20) -> list:
        return self._get("simulation/events", limit=limit).get("events", [])

    def score(self) -> dict:
        return self._get("evaluation/score")

    def command_actuator(self, name: str, value: float) -> dict:
        result = self._post(f"actuator/{name}/command", {"value": value})
        logger.info("command %s=%s -> %s (%s)", name, value, result.get("status"), result.get("reason", "ok"))
        return result
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=3ab14f716b05b1ec697b194b20032cc857bfc603d13484d11eb94e030ac5732b9212f59597fb1d77c5d4667b65a582e0ccacf7c84c0b609fea460d0a4661326b sig=cgpudre0OQMpHUDgKIlAeKmNPHUL0u28cNYT32dMpHZryBIYtPIfdD/qtZ1tnzi1GbuwVSrJ7vedAZJ6vgXvjrNQFnl94m6Ut1I81Gw8VuMC8LFGxIJ2/V0BvBRXaTiWXO7MPRNszGRjjQp3yIlzEUIE7CZ0gU1AfoW27HhqXgX8a7oVjPl2AcrlJhSmYE7fs1NMlPqBaF6dSIGA6rVOGcBqtG9mUEy5QVnCKKP4j3PTExN0bleorciwpnj55jHTlFDnhAZRjZ4h77VckePTgA++PNmFZdVcU2tlNQkurC4kjyLVzpRmACU+67lplYOSk3uVnUYSXDuSf9iJ1SKV1LPk7Xqx2enM5vvaSaJkTswCLiGcGCTMTwfNGtWwCj4aau2ZwluGqYDw+iqsuorGTPeQN+oc/u1MILK9t02xEkDCTooarQQbvEjT6m5Hpqet7CLyvUttbs96LW/4wuYjjp36Qf27/aQ62pRMROftHvWX4nxpp6bPp5yGUA+ECAXG6iQ/TfJx8dXF9O7AxCkOloeQw3CBhzmd0d5lKkTDTaHs28DYWo0DEjMrL3UH3rTNXqPahklme2/UkQE1y7Qee4kEzVaXfJ0msbAkBD/9mLN21m0IOV/Pslf5VjHNdEWCGzZ3S1hy5JsOiTnBdsqd0XGNAom99eI+19SFNy90t1n6nAo69uwx33nNbNMRaE8nrYfL9E7uXvMyU08zc7xswwb/xwM5KlfxKRivpun7PKaDYa4VpphEL9WAXOauVjlJ8ve+yO+kBt+OCgfWrt+XUazpckPofJS3VMHi7FoXsijZu84J2utyi0WdtjovChdFCrmKCjp5nVR0AYI3uCwJ/53hmcaPHR47KNTUAytcGt8FymC9SP+4p6BSCy7jNNw2yFRf7rfxtb+xD7o41/Hrx7KgKRUkGhNI4ToDOckw9CyXjIjngOudm6HQV5Ks3uWpTO1Ng8PXiXbGy8vTr0EFl/wE6uhDw/6uCH2b1dPyJ1iiORxn/vpMDJy7tbXozYzgk0LwilNhHiaQ4y/xjKA4gsgkqR5xDM0PAILgxtfwqSZZiYIf5R81/R+5wzwtF61LpsGfZuhDc/AymAXJjSsuDQ5Q4lOgxGe7k6s0fupSuPTxRfYjsDiOCYi8tZmvjClefxpymzjSZV427KQN+c/gKhsbW+SAEtSQ+LAXYcbRXIr3qizQmE3cIjU/x064m/2gI1HE5TcPXk14xy56s/FzZ9uV1sgE0UAB+Za2BEfIXEB9YIUD6/vG87EPDr6bxAK5TrJMt71V430snbmujHBIRtwlRTYW7XYV0z8j/5pI6IRGgicxtOi4CfpjkIrrqsUQ+iKjjQ8YfmiRcuRBHCM/Jw==
