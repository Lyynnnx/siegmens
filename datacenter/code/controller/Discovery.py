import os
import threading
from concurrent.futures import ThreadPoolExecutor

import requests


class SensorDiscovery:
    """
    Probes every sensor node of the physical model in parallel and registers
    the ones that answer. Nodes that do not answer stay as virtual devices in
    the controller simulation. Concurrent calls to ``discover()`` on the same
    instance are serialized; the probes within each call remain parallel.

    A discovery pass waits for all probes to finish before registering their
    results. It has no overall deadline or cancellation behavior: if a probe
    stalls, this call remains blocked and later calls on this instance wait.
    Registration uses the controller's last-call-wins behavior. A result
    registered after a manual registration replaces it, even if that discovery
    request started earlier.

    Every probe carries ``token`` as a bearer token when one is given; the
    sensor containers reject requests without their token.
    """

    def __init__(self, controller, datacenter, timeout=2.0, max_workers=32, token=None):
        self.controller = controller
        self.datacenter = datacenter
        self.token = token
        self.timeout = float(os.getenv("DISCOVERY_TIMEOUT_SECONDS", timeout))
        self.max_workers = int(os.getenv("DISCOVERY_MAX_WORKERS", max_workers))
        self._discover_lock = threading.Lock()

    def discover(self):
        """Probe and register sensors after any earlier run on this instance.

        The discovery lock is held for the complete pass. There is no stall
        timeout beyond each individual request's configured connect/read
        timeout, and no manual-registration priority rule.
        """
        with self._discover_lock:
            return self._discover_locked()

    def _discover_locked(self):
        """Run one discovery pass while the per-instance lock is held."""
        sensors = self.datacenter.sensor_nodes()
        found = []

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            results = list(pool.map(self._probe, sensors))

        for sensor, payload in zip(sensors, results):
            if payload is None:
                continue
            sensor.status = payload
            self.controller.register_sensor(
                sensor_name=sensor.name,
                sensor_type=sensor.sensor_type,
                url=sensor.url,
            )
            found.append(sensor.name)

        print(f"[Discovery] {len(found)}/{len(sensors)} sensor containers reachable")
        return {"probed": len(sensors), "found": len(found), "sensors": found}

    def _probe(self, sensor):
        url = f"{sensor.url}/sensor/{sensor.sensor_type}/status"
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        try:
            response = requests.get(url, headers=headers, timeout=self.timeout)
        except requests.RequestException:
            return None

        if response.status_code != 200:
            return None

        try:
            return response.json()
        except ValueError:
            return None
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=490ab18a4d4a688361f0d79d4d6606451eb6fa193035120e94451176a55d9acd15f87c4a8b7f3325d463094a9ca90b454cf4faa8d94dbf80719bec898b330dba sig=thIBd6vlukzd4F1r3o5Ccu0dqOAM5wf6mpIhF1mlb54MTsy/z2qDZsab8wN3YPWLtfKX9xjKxw8SjIV4ezok/N9ogS+sjw+B9lx2cJZyjz02T2cZY+1xWKsN0eMY32s0lnZMu2cKzHAx2TzvviQEIwjCc52AzDlpfxe2UBmBOwLbQn78vLuyexW3j8Bm2wiLWevVA0JdvGZMjgDG/5LgFvlNfe6qQAW2nYgSgLoGcMSMpscSPA5rFcHqS9TY0t8Wcb1UBZlQQp5xJ64Lr0B/fAlo9lHoIaMgWvqJ8RXTdLz6RNdNbxfc2YINnsSH4FxxOJTS1/OBJuCxnmC4qvE1NID+iR+3K64xh1dUKJmlmyXBdxtvLVVjZkFkVVfyu5DW1biqaTu/2XGVnmHOqNZGDvLHFiM1bkhM4XVakpC5jfAPQBSyPREyQELkbmfL1WtiTrvoPMqVM1E7GQW8ZwJzqrEV/x29h/io8V2RdRjy6/mMrcKrZV1vGD9WHwup6qZxPfhnugc1wPNnN12LIDTN6Adbg+LORs8ih/bQL0u0UjRB1BFo2GUy/Jl8LTxnQPDexait3qI/slE84ZKMErX3V81AVmTO2ZQtntW/j9KcPNLJOzXc06BH6s3Luisll85zTRCsK5m1X7OnRONUpkveHy03gLRt7aDoOhqGpn64ZpOQtHcDWUWkSshGJLJNqnNpT6BKGOhVnOuq93bsyFGZ+M1/mYQvVcmU4Yh+sg0w7WajrKk4nZrA2gtO7NHJxAPv1BkpzMKkw/stPPwDVioSmljC09/SP87aLHfyTl3mvTnBCZhehVB30e6oraCjhCbw1G7FKzagjfcQsT3v4vqRbzsKmSyc+OBq3OnI8QBWeMEyK/i26DxJmwZDYDzoTAWf2iYJxseX38i/67frOmftTgJxpAIvAxekAJuz/iQEJXbPJVI8whq6IntBm5/Hx8W8xxfjbMn1B+puboPFJ56SK4ajsdoNtvpn8TztdmoN89gjaC4v0RTt2NJ8p6oIignxaAkzj2B4YqYetXmFI9Fdgi8ncZrz+IP32Y2AeXT2EzvR6mLeRanSMM6c0vrJZrauYS3GplN2hzJMaz+Z+s6MKpKe8tVLgn0IV7VAM1dXXjd79+5I95oG874/9XUohHhJdAJd6rSejRVzS7NAbtcMSZMznU0y5uGZCVL3zFB+1T/aBnAeBnNheAvv3+YxZS/JroNpKh48dFvVHj/McGwBLYVIosjNexczP3CV/u5pzo8kc9wArUK4KVcOMGtooWFUbkUd44X2DasqFOBU7aqua6Y1cBruxV0ePCFoSjx8ny3KETCs2I7lb7iK4SPYgNx8EQInm9aCdx2+qwU3GQy9XA==
