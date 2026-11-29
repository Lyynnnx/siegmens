# /code/controller/Clock.py
"""
Autonomous simulation clock.

Without this the world only advances when somebody calls /simulation/tick,
which removes all time pressure and lets an agent avoid bad outcomes simply by
never stepping the world. The clock makes the plant run whether or not anyone
is watching.

State transitions:

```mermaid
stateDiagram-v2
    [*] --> Stopped
    Stopped --> Running: start() with hz > 0
    Stopped --> Stopped: start() with hz <= 0
    Running --> Stopping: stop() sets the stop event
    Running --> Running: start() is a no-op
    Stopping --> Stopping: stop() times out or start() is a no-op
    Stopping --> Stopped: current tick finishes and thread exits
    Stopped --> Running: start() after the previous thread exits
```

A slow tick cannot be interrupted. ``stop()`` waits up to two seconds for it
to finish; if it takes longer, the clock remains in the stopping state and
retains its thread reference. A later ``start()`` will not launch a second
thread until the old one has exited.
"""

import logging
import threading
from typing import Any, Protocol, TypedDict

from controller.LogSetup import LoggerLike, LogTarget, configure_logger, log_if_enabled


class Tickable(Protocol):
    """Simulation controller that the clock can advance."""

    def tick(self, steps: int = ..., push: bool = ...) -> object: ...


class ClockStatus(TypedDict):
    """Snapshot returned by ``start()``, ``stop()``, and ``status()``."""

    running: bool
    stopping: bool
    hz: float
    ticks: int
    errors: int


class SimulationClock:
    """Advance the simulation automatically on a background thread.

    The clock calls ``controller.tick(steps=1, push=False)`` at the configured
    frequency. A frequency of zero or less disables automatic ticking. Tick
    failures are counted and logged without terminating the clock thread.

    Clock state is protected by a per-instance lock. The lock is not held while
    calling ``controller.tick`` or while waiting for the thread to stop. The
    controller must provide its own synchronization if other threads can call
    it concurrently.

    Args:
        controller: Object providing the simulation ``tick`` method.
        hz: Target tick frequency in ticks per second; defaults to disabled.
        logTarget: Logger, text stream, or ``None`` (stderr) for tick-failure
            messages.
    """

    def __init__(self, controller: Tickable, hz: float = 0.0, logTarget: LogTarget = None) -> None:
        self._controller: Tickable = controller
        self._hz: float = float(hz)
        self._logger: LoggerLike = configure_logger(
            logTarget,
            f"{__name__}.SimulationClock.{id(self)}",
            level=logging.WARNING,
            fmt="[SimulationClock] %(levelname)s: %(message)s",
        )
        self._thread: threading.Thread | None = None
        self._stop: threading.Event = threading.Event()
        self._ticks: int = 0
        self._errors: int = 0
        self._lock: threading.Lock = threading.Lock()

    def _log(self, level: int, msg: str, *args: object, **kwargs: Any) -> None:
        """Log through the configured logger only if ``level`` is enabled."""
        log_if_enabled(self._logger, level, msg, *args, **kwargs)

    @property
    def hz(self) -> float:
        """Return the configured tick frequency in ticks per second."""
        with self._lock:
            return self._hz

    def _status_locked(self) -> ClockStatus:
        """Build a status snapshot while the instance lock is held."""
        running = self._thread is not None and self._thread.is_alive()
        return {
            "running": running,
            "stopping": running and self._stop.is_set(),
            "hz": self._hz,
            "ticks": self._ticks,
            "errors": self._errors,
        }

    def is_running(self) -> bool:
        """Return whether the background clock thread is currently active."""
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self, hz: float | None = None) -> ClockStatus:
        """Start automatic ticking, optionally setting its frequency.

        If a thread is running or stopping, this method leaves the clock
        unchanged. Otherwise, it applies ``hz`` if provided and starts a
        thread only when the resulting frequency is positive.

        Args:
            hz: Optional tick frequency in ticks per second.

        Returns:
            A status dictionary containing running state, stopping state,
            frequency, and cumulative tick/error counts.
        """
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._status_locked()

            # Reap a thread that has exited before allowing a restart.
            self._thread = None

            if hz is not None:
                self._hz = float(hz)

            if self._hz <= 0.0:
                return self._status_locked()

            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="simulation-clock",
                daemon=True,
            )
            self._thread.start()
            return self._status_locked()

    def stop(self) -> ClockStatus:
        """Request a stop and wait up to two seconds for the thread to exit.

        The thread reference is retained if the timeout expires. This prevents
        a subsequent ``start()`` from launching a second clock thread.

        Returns:
            A status dictionary containing running state, stopping state,
            frequency, and cumulative tick/error counts.
        """
        with self._lock:
            self._stop.set()
            thread = self._thread

        # Do not hold the lock while joining: the clock needs it to update
        # counters after a tick. Avoid joining the current thread as well.
        if (
            thread is not None
            and thread is not threading.current_thread()
            and thread.is_alive()
        ):
            thread.join(timeout=2.0)

        with self._lock:
            if (
                self._thread is thread
                and thread is not None
                and not thread.is_alive()
            ):
                self._thread = None
            return self._status_locked()

    def status(self) -> ClockStatus:
        """Return a synchronized snapshot of the clock state and counters."""
        with self._lock:
            return self._status_locked()

    def _run(self) -> None:
        """Run periodic ticks until stopped.

        Each tick runs outside the lock. A slow tick cannot be interrupted, so
        a stop request takes effect after that tick returns; ``stop()`` may
        return after its timeout while the thread is still finishing the tick.
        """
        with self._lock:
            interval = 1.0 / self._hz

        while not self._stop.wait(interval):
            try:
                self._controller.tick(steps=1, push=False)
                with self._lock:
                    self._ticks += 1
            except Exception as exc:  # keep the world running through transient faults
                with self._lock:
                    self._errors += 1
                self._log(logging.ERROR, "Simulation tick failed: %s", exc, exc_info=True)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=56ee7f52089636cb6bab7827b17c06ab18c4c132ff07a858bab35e9a28ec0999744cf2735244374cf28287678dfd3a2ac7aca277d2ee01e1cc0b640c60cee445 sig=fVtpDB6Zi2o72xZp9FWMFLtaFU+kZq6bwWC7JV99AWs6qsOnUTyfVdx3kGttOu2n/QvlVnSRrX2SgvLjx5UqA8ZNKtc+FwwA7B6f56mGTYKcXAHDSM2/Y8XOrpF/Ldkb9syzxzfOm22Pb7NaxbCMJRf6cqU00q47BeRlC2jCgasLG5AI9x4GH2HOfP25Xv+0klqLc8sApI25KjqbIHUmp5emkIULOn2aBrd1YM4dA3QVArehaFWx4C3u5MZ6oSor9TTv/FkgG/c1kIh/2wMzn756gBIFKK8Xr3ZUcIoJTaB7QMYPZayHLtRkLY6oRByG+py0RNRkgzfsd/mnofhW6uC53Y8E8h1r+CqhpAOO+zABpIxuc70bFRO9mM2Fe0RjMJnJ/Ncg1g4K9T8zanCzR7g7/0wMUW3ZlHlfBy1OORkOC0UK8axGRbEegE9Tvk25J95TnAQd/fOvld4cX4D8OUr6erjVMySEfbencAdu2AmQxQ502Ma6YUbdIbclx3hNF1h9b+64E5nQKW1a/JktUdlhqxxTo7+mcH92tmwTDXfYctVfiRMPxQ+5Oj8OuPhddRAjSyAb3huvXOsv8vq6zz3jx2MVQbfo8KPCGvjtKOAcunaSRG7Q7jadB19fNwx6tr+Lsm1IEFAQBmgj27pyVFWwqb2tB/CKCeW9HkYf/c/xNde9j6LpsP0uplR6Gaxq7xqXPcdKN2fHNboYQJSC+2Emzk+G4FPRGzLdOmb+C7UBGW7VyQpVr+1AiQ4t0uzutOo10xnm7XHXAu7D6SJho18igYxWzxTIGWMQmgBcKCtMxrxd8DCltMh2TcYASBuTUmqB6rMoC7YZxKHsdiNQ02vIXduTT8tSE9Fl6eolvbcpyUvVni8cwuzSM8gu67oOX2yjZQ0WOfKQUQXJjKb//XOV7kBdoOl7P3qHY/BQhYNZOuKJyE50hGpatO/xFkIxqVxDGlqBnYkkYRy32rClJrAHa5lnUyKxcTguX1Bnxnkev+HSd/LRTJQTdoREh7KGHgpHzNR0tYdmhnfIYsvg+OcrkBBiAp8W3kBaxbZfyMAI+nCC4Ms+QSmdYzMkJbWw6XYIJS6ia66OUEa7z6jFoOntXsgtce6iCIIloCf3z6Zv0YZK1bGEK/jxFOAd2VGvKRu3mutpjP3HxymfSj3mhrxJrWKHN+WPBD51DveHZMCxj++Ij5sH4A9kQPMZnKz2d/xP+SV6PV2c/RInMo4yY/CXFLx/R9JvBMAbet4UxIxKAm/GMBpRvDE5/HCZKaXaqadjamo/BjHpXFftE7NTg3QRAaSlgKDxaYA2jWET/U3Qg3V5/wqbAzBPsb5OsTHnpnNfxE6LBtTxvE5jzcSE1g==
