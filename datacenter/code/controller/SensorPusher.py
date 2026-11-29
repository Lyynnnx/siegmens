# /code/controller/SensorPusher.py
"""
Background delivery of sensor values to sensor containers.

Per sensor, at most one request is in flight and one value waits as next. A
newer value replaces the waiting one, so a stalled container receives only the
value in flight and then the newest value. Callers never wait for delivery:
they report each push's result, or its current state, when building their
response.

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> InFlight: submit(v1)
    InFlight --> InFlightAndNext: submit(v2)
    InFlightAndNext --> InFlightAndNext: submit(v3), v2 superseded
    InFlight --> Idle: request done
    InFlightAndNext --> InFlight: request done, next value sent
```
"""

import concurrent.futures as cf
import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias

import requests

from controller.LogSetup import LoggerLike, LogTarget, configure_logger, log_if_enabled

PushState: TypeAlias = Literal["queued", "in_flight", "done"]
PushResult: TypeAlias = dict[str, object]


@dataclass
class PushJob:
    """One value to deliver to one sensor container."""

    url: str | None
    value: float
    auth: Mapping[str, str] | None
    future: "cf.Future[PushResult]" = field(default_factory=cf.Future)
    state: PushState = "queued"

    @classmethod
    def completed(cls, result: PushResult) -> "PushJob":
        """Return a job that needs no delivery and already has ``result``."""
        job = cls(url=None, value=0.0, auth=None, state="done")
        job.future.set_result(result)
        return job

    def report(self) -> PushResult:
        """Return the result if the push has finished, otherwise its current state."""
        if self.future.done():
            return self.future.result()
        return {"ok": False, "state": self.state}


class SensorPusher:
    """Send sensor values to their containers on a small thread pool.

    The pusher never touches controller state, so its lock is independent of
    the controller lock and cannot deadlock with it.

    Args:
        max_workers: Number of concurrent HTTP requests across all sensors.
        timeout: ``(connect, read)`` timeout in seconds for each request.
        logTarget: Logger, text stream, or ``None`` (stderr) for failed pushes.
    """

    def __init__(
        self,
        max_workers: int = 8,
        timeout: tuple[float, float] = (1.0, 2.0),
        logTarget: LogTarget = None,
    ) -> None:
        self._logger: LoggerLike = configure_logger(
            logTarget,
            f"{__name__}.SensorPusher.{id(self)}",
            level=logging.WARNING,
            fmt="[SensorPusher] %(levelname)s: %(message)s",
        )
        self._pool = cf.ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="sensor-push")
        self._timeout = timeout
        self._lock = threading.Lock()
        self._in_flight: dict[str, PushJob] = {}
        self._next: dict[str, PushJob] = {}

    def _log(self, level: int, msg: str, *args: object, **kwargs: Any) -> None:
        """Log through the configured logger only if ``level`` is enabled."""
        log_if_enabled(self._logger, level, msg, *args, **kwargs)

    def submit(
        self, sensor_name: str, url: str, value: float, auth: Mapping[str, str] | None = None
    ) -> PushJob:
        """Queue ``value`` for ``sensor_name`` and return its job without waiting."""
        job = PushJob(url, value, auth)
        with self._lock:
            replaced = self._next.pop(sensor_name, None)
            if replaced is not None:
                replaced.state = "done"
                replaced.future.set_result({"ok": False, "state": "superseded"})
            if sensor_name in self._in_flight:
                self._next[sensor_name] = job
            else:
                self._start_locked(sensor_name, job)
        return job

    def _start_locked(self, sensor_name: str, job: PushJob) -> None:
        job.state = "in_flight"
        self._in_flight[sensor_name] = job
        try:
            self._pool.submit(self._send, sensor_name, job)
        except RuntimeError:  # the pool has been shut down
            del self._in_flight[sensor_name]
            job.state = "done"
            job.future.set_result({"ok": False, "error": "sensor pusher is shut down"})
            self._log(logging.WARNING, "Push of %s to sensor %s dropped: pusher is shut down", job.value, sensor_name)

    def _send(self, sensor_name: str, job: PushJob) -> None:
        result = self._post(job)
        job.future.set_result(result)
        if not result.get("ok"):
            self._log(logging.WARNING, "Push of %s to sensor %s failed: %s", job.value, sensor_name, result.get("error"))
        with self._lock:
            job.state = "done"
            del self._in_flight[sensor_name]
            following = self._next.pop(sensor_name, None)
            if following is not None:
                self._start_locked(sensor_name, following)

    def _post(self, job: PushJob) -> PushResult:
        if job.url is None:
            return {"ok": False, "error": "no URL provided"}

        headers = {}
        if job.auth and job.auth.get("token"):
            headers["Authorization"] = f"Bearer {job.auth['token']}"
        try:
            response = requests.post(job.url, json={"value": job.value}, headers=headers, timeout=self._timeout)
            response.raise_for_status()
            return {"ok": True, "status": response.status_code}
        except Exception as e:
            return {"ok": False, "error": str(e)}
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=9656933d283f9dddf423def2c51cfc9090a1ce9793538ffb63ed69018e020370f0227c4c96b43664ec5509b8e50ff0d00ffce0bda7547f2612aeb19316e8d9f9 sig=VV+qDaRzkzdvU3cC/bHIjXV/HwTZtN0shiGE9J62TJGhUFxb4Mj7lIFlFFvfqYl9v6xTQIQLGI6LpAlEvJwv3QDrLc/+VCZRlaeajDNszc72dj2fWDillO6G/T9kDnKfyAwlUueCt6NgX9ZQs+01toLDfimD1rGPOlPGbqNjFL+s1A+rWm3YrER9+Kq6jj1kySXNDnNo/iJr3myC+S1j+Dm1elaJJEeIEVzNbSVhb6k+dUXWsUclxbHq301grvMWWXAh1rXpZm2Rmu907xXa8bXJ7tlczqDh/igusIhkpMl93IZ7PuW5E0aVIcnfI2A8mFgkn0OmjRIz92KxLpcurhEd1X0FipBb9aMD83S46gsSoa11PlMZ5rVIsSVGdHafbunkHzCSwTndfPF37i3qjQoan6dJ4HOwwnwE+uSxWj2EHDBy69eohLB3H3cFeI/RkQ7T+DBbqMsFfjFhVLvhueIPwbnXThvGvHQg1umpOFzvTW7JXCWla6c+DI2awohRzAO97DmHvslsur2sV7AOr/b/al5e9AlsdkD3IfHEcaHGLcTiLZlxfK/a2HkXHxGDmV5tJ21qpSs1mRRXDwoFpTNrEGjGsve6mDAdoAyZbCEBPaX5c5OvODb5d+pxjVE0rvtVwDrjSBZrTe8Wakqul0NqsSaVYAEua4qiDD/WR4j504CM/kV6zzRfrD1+mQmZJUNRGg95zSjaifh0Bauc9TXEwQCst+KgMQfOOWmbiM2BdixO2757uyyV9rXXL6uYrReU3DP2ZcoA1UDCCrIdnMqvxLt7cZgkLcdVxBPRMq2QeTEdiEbrXqA29SSROUTBAVkzhnlHRZKUbj9/FpJ1bYk/bVYh415qhTCVk7LiTYscGjPhTqz/n/aJHwA91hV7jp1tG52mnhdFMBL5LmCb4Zb9wZpvPM3VrjQcFTdHYSY91PSj9QoVY6AtqGDkiu7ogBYohEk950xrC6Tk8fUzwwpilCbhfcuDBsu4hsoc6ZLRHc6r5IBFkVl5KjIdEZV62/0U+guwGp9OW0+Mvw1gRcS9L8YLkwNzBG5LlgFphdkcCPEjslAozMK3BQC4xfw9fUUH5PBTpHAmv2ldc8f5sTTiS5wdQFnIH5nolq1KDq1ClNNB16YTRdAeNjMKYtHoB8qzVQ+Gs8KcuZM4wNXHRKfHLHu3Ni2UeS+Bz+RAp91/499XQE7Mud/yj1kvGcN6Tbgu1aphxvNWL4Hj/TvlqWd7RmVPofryySbIGBCM7aDLZ4K5mNgGlyjAbAnKfkZkvFZkEseuzyyWbn6XU+/bcCaGrzknMzC7WSZ02UIYYoNtBq1Wa9fOgPMLkpoSsWQZmBkR9USUMpp15AZ0vLPFAg==
