"""Thread-safe ring buffer and JSONL trace recorder for live Sync-Strata performance telemetry."""
from __future__ import annotations

import json
import threading
from collections import deque
from pathlib import Path
from typing import Any

from strata_piano.schemas import TraceEvent


class TraceRecorder:
    """Stores recent TraceEvents in memory and optionally appends them as JSONL."""

    def __init__(self, trace_path: Path | None = None, maxlen: int = 120) -> None:
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._trace_path = trace_path
        if self._trace_path is not None:
            self._trace_path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: TraceEvent) -> dict[str, Any]:
        payload = event.to_dict()
        with self._lock:
            self._events.append(payload)
            if self._trace_path is not None:
                try:
                    with self._trace_path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
                except Exception:
                    pass
        return payload

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._events)
        return items[-max(1, limit) :]

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
