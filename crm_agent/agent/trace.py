"""Structured execution trace.

Every meaningful action emits one event: {ts, turn, kind, node, ...}. Events are
  * kept in memory for the CLI `--trace` view,
  * optionally appended to a JSONL file (`var/trace.jsonl`) for log shippers, and
  * tailed by the live architecture view, which lights up the diagram node named in `node`.
"""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any


class Tracer:
    def __init__(self, jsonl_path: Path | None = None):
        self.events: list[dict[str, Any]] = []
        self.sinks: list[Callable[[dict[str, Any]], None]] = []
        self.turn = 0
        self._lock = threading.Lock()
        self._fh = None
        if jsonl_path is not None:
            jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = jsonl_path.open("a", encoding="utf-8", buffering=1)

    def emit(self, kind: str, node: str = "", **data: Any) -> dict[str, Any]:
        ev = {"ts": round(time.time(), 3), "turn": self.turn, "kind": kind, "node": node, **data}
        with self._lock:
            self.events.append(ev)
            if self._fh:
                self._fh.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
            for s in self.sinks:
                s(ev)
        return ev

    def turn_events(self, turn: int) -> list[dict[str, Any]]:
        return [e for e in self.events if e["turn"] == turn]

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
