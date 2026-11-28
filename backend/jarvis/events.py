"""WebSocket fan-out hub and the event log shown in the Logs pop-up."""
from __future__ import annotations

import asyncio
import itertools
import json
import time
from collections import deque
from pathlib import Path


class Hub:
    def __init__(self) -> None:
        self.queues: set[asyncio.Queue] = set()

    def register(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self.queues.add(q)
        return q

    def unregister(self, q: asyncio.Queue) -> None:
        self.queues.discard(q)

    def publish(self, msg: dict) -> None:
        if not self.queues:
            return
        data = json.dumps(msg, default=str)
        for q in list(self.queues):
            if q.full():  # slow client: drop the oldest message
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(data)


class EventLog:
    KINDS = ("detect", "cmd", "hw", "verify", "error", "info", "ai")

    def __init__(self, hub: Hub, log_dir: Path | None = None, size: int = 600) -> None:
        self.hub = hub
        self.buf: deque = deque(maxlen=size)
        self._ids = itertools.count(1)
        self.file = None
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)
            self.file = log_dir / f"session-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"

    def add(self, kind: str, msg: str, **data) -> dict:
        e = {"id": next(self._ids), "t": time.time(), "kind": kind, "msg": msg}
        if data:
            e["data"] = data
        self.buf.append(e)
        self.hub.publish({"type": "log", "entry": e})
        if self.file is not None:
            try:
                with self.file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(e, default=str) + "\n")
            except OSError:
                pass
        return e

    def entries(self) -> list[dict]:
        return list(self.buf)
