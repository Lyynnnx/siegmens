from sensor.SensorError import SensorError
import random
import threading
import queue
#TODO: when implementing SNMP, this needs to be fixed from pysnmp.hlapi import *


class BaseSensor:
    def __init__(
        self, name: str, failure_rate: float = 0.01, recovery_factor: float = 0.2, threshold: float | None = None
    ):
        self._name = name
        self._failure_rate = failure_rate
        self._recovery_factor = recovery_factor
        self._recovery_status = 0
        self._failed = False
        self._value: float | None = None
        self._external_value: float | None = None

        # Alert threshold
        self._threshold = threshold

        # Worker thread + queue
        self._alert_queue: queue.Queue[tuple[str, float]] = queue.Queue()
        self._alert_thread = threading.Thread(target=self._alert_worker, daemon=True)
        self._alert_thread.start()

    # -----------------------------
    # Failure simulation
    # -----------------------------
    def _simulate_failure(self):
        if self._failed:
            self._recovery_status += self._recovery_factor * random.random()

            if self._recovery_status > 1:
                self._failed = False
                self._recovery_status = 0
        else:
            if random.random() < self._failure_rate:
                self._failed = True

        return self._failed

    # -----------------------------
    # Read
    # -----------------------------
    def read(self):
        if self._simulate_failure():
            raise SensorError(f"Sensor {self._name} failed")

        if self._external_value is not None:
            value = self._external_value
        else:
            value = self._read_impl()

        # Threshold check
        if self._threshold is not None and value is not None:
            if value >= self._threshold:
                self._alert_queue.put((self._name, value))

        return value

    # -----------------------------
    # Permanent failure
    # -----------------------------
    def setPermanentFailure(self):
        self._failed = True
        self._recovery_status = 0
        self._recovery_factor = 0

    # -----------------------------
    # Simulation write
    # -----------------------------
    def simulationWrite(self, value) -> bool:
        self._external_value = value
        return True

    def clearSimulationOverride(self):
        self._external_value = None

    # -----------------------------
    # Virtual methods
    # -----------------------------
    def _write_impl(self, value):
        self._external_value = value
        return True

    def _read_impl(self):
        raise NotImplementedError("pure virtual call.")

    def _alert_impl(self, sensor_name: str, value: float):
        return None

    # -----------------------------
    # Alert worker thread
    # -----------------------------
    def _alert_worker(self):
        while True:
            sensor_name, value = self._alert_queue.get()
            self._alert_impl(sensor_name, value)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=1195f9f452fdcea41cf4744cf4efd7cb21edd2daf7f89d18ed5c3ced5aff7ead5d1a7a416ec64a6fac3af82071e515f232e90d38380bd11e54d315631c5607a1 sig=wXyEs0/Y+pV9qhd6aNpPrvzEcEYjxpmgBlSGWra02yaxZBWUbulNNH65icHJGK/DsdsFC7P2StW2bcMdcqwGyEy6lc8Xi737yyekArxaFftKMpPdBWdaVAW+cKdPcwRj+cKOZPRhzPvGdDeimkZNe2PzFL57jchcUAOVW2/feHWMCI9FJ+o4OE1A/R0bn98o4Ev4yE0UirUH4pCB8Z3lxMI7p5PTIP7MQW48StzQOv3hgmqX+JWPreR8zDqqzJ0HC2TE5mBtcN9c6fGeYLFoxHBc5KgK/bx0NIj52yLp1A5znLM5TnFuVvI8TW727udQLn+FKTLEpxVaCBNzm9A3B+v3DYX9X1cmll+ZvuxhJEF72cs0yRPXFKwj4+1X7oN44PtMr3mfwnRhaOhh6biB5FJGTYmmoZ8FErZeR6jk5hAzYabL+56xucByRxC8OVRyQvPPYnXlqiG7yTXEWhsHyI3G6RlZDIWal4SZbaNmVUIAx4YmjRXPsASb9X2gnsFGKh0Mn6VPq1pccrQq/OX/KA/pDNALmKNwYHNcqKLW+YDZHrJ7nfkZi+1q+u1Y1hELgl0G9m9NHtVer/SqRG9rM/Iyj2Cb8f0oHZgMjA3wpEF7FfxsOJ2oqFnFNRRapRplSAcKxXpshapQ2NX6yH+tD/l2R6V/AQ1WmowogMF0uy9C8TTKkgxAOU3j+BNajtYqidry8H569lgc0pUBzMAJKLRSBVVsiRnW9Sy/9Wz5gv7X7rkByLyArEhk5S6vo3c+rC1ljbW+1p55pAXWV4m9U3mOJceOxFOC44oL4Dr2VecwJ1a1hgajnYnxIKGm/1UilStiWwzJKfUoG2vap+C4n6NG3rcFEpmD7JWqU/xw4LhFvV+kdjujTtcclPmwyvviHAE4mf4XdG712PrcfSDdutPHRBsMEwQOv9PmZUcEXQoDsIZ5oxwIezxHo7nEmkHXyJgjXi4/E4O02FTaEpqoVuE+dtwhUuiyCP7yRXdW/2y+1lTm9cQ4ln9NAUYN1u+fNIrEaFWNpcg5+gq8z3AS7+hXSjKPBSnqYL3KDDAw4PjrmqGZlR9sU3X6AXFk50PIhDYOzxpKuSABwHvn+FXmovJWX0AqBzFiMo4Oh0kdGCRn/fX3OsVJ5kobHJYeZD2f8/8RMDT9ZUPP/qJ32LbGaR1W+uCBI7Dcq91h5KhhnQOnFK2gJoLYwE5vRW8KR7iQhPrQAwSk+AGtz6rQG643TV+uvwy9QG3JTztKlHrCL1yGGwsYhG81q2n+0T/JeBceU/qMsIlWaQjomy2UMg1T3DoFQ6IJjJ6qZ0kgkHbstfUjI8Fev4PJ+a7jiOZuG5NVlgi4uDFy/oqGKmRUrHUQXQ==
