"""Thread-safe structured JSONL audit logger for observability and Stage 2 judging."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from typing import Any


class SafetyAuditLogger:
    def __init__(self, log_path: str, max_memory: int = 300) -> None:
        self._path = Path(log_path)
        self._lock = threading.Lock()
        self._records: deque[dict[str, Any]] = deque(maxlen=max_memory)
        self._counts = {"applied": 0, "blocked": 0, "transformed": 0, "watchdog": 0}

    def record(
        self,
        *,
        tick: int | None,
        rack_id: int | None,
        actuator: str,
        requested: float | None,
        decision: str,
        rule_id: str,
        reason: str,
        belief_p_human: float | None = None,
        t_effective: float | None = None,
        t_pred_4s: float | None = None,
        regime: str | None = None,
        side_commands: list[tuple[str, int]] | None = None,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tick": tick,
            "rack_id": rack_id,
            "actuator": actuator,
            "requested": requested,
            "decision": decision,
            "rule_id": rule_id,
            "reason": reason,
            "belief_p_human": round(belief_p_human, 4) if belief_p_human is not None else None,
            "t_effective": t_effective,
            "t_pred_4s": t_pred_4s,
            "regime": regime,
            "side_commands": [f"{n}={v}" for n, v in (side_commands or [])],
        }
        with self._lock:
            self._records.append(entry)
            if decision in self._counts:
                self._counts[decision] += 1
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with open(self._path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, sort_keys=True) + "\n")
            except OSError:
                pass
        return entry

    def recent(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._records)
        return items[-max(1, limit):]

    def summary_counts(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)
