"""In-process stand-in for firmware/project_verifier. Reads the circuit from the SimScene."""
from __future__ import annotations

import asyncio
import json

from ..catalog import BOARDS


class SimBoard:
    def __init__(self, scene, chip: str = "SIM-ESP32-0001", board: str = "esp32_devkitc") -> None:
        self.on_line = None
        self.scene, self.chip, self.board = scene, chip, BOARDS[board]
        self.watched: set[int] = set()
        self.last: dict[int, int] = {}
        self.run_pins: tuple[int, int] | None = None
        self._blink: asyncio.Task | None = None
        self._task: asyncio.Task | None = None
        self.connected = True

    async def open(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._poll())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()

    def write_line(self, line: str) -> None:
        if not self.connected:
            return
        self.loop.call_soon(self._handle, json.loads(line))

    def _send(self, obj: dict) -> None:
        if self.connected and self.on_line:
            self.on_line(json.dumps(obj))

    def _handle(self, m: dict) -> None:
        cmd, i = m.get("cmd"), m.get("id")
        if cmd == "whoami":
            self._send({"id": i, "ok": 1, "role": "verifier", "chip": self.chip, "board": self.board.id})
        elif cmd == "ping":
            self._send({"id": i, "ok": 1})
        elif cmd == "watch":
            pins = [int(p) for p in m.get("pins", [])]
            ok = [p for p in pins if p in self.board.safe_io]
            self.watched = set(ok)
            self.last = {p: self.scene.level(p) for p in ok}
            self._send({"id": i, "ok": 1, "levels": {str(p): v for p, v in self.last.items()},
                        "skipped": [p for p in pins if p not in ok]})
        elif cmd == "blink":
            pin = int(m.get("pin", -1))
            if pin not in self.board.safe_io:
                return self._send({"id": i, "err": "pin_not_allowed"})
            if pin not in self.scene.outputs and self.scene.level(pin) == 0:
                return self._send({"id": i, "err": "pin_low_unsafe"})
            if self._blink and not self._blink.done():
                self._blink.cancel()
            self._blink = asyncio.create_task(self._do_blink(i, pin, float(m.get("hz", 2)),
                                                             float(m.get("secs", 3))))
        elif cmd == "run":
            self.run_pins = (int(m["in"]), int(m["out"]))
            self.last.setdefault(self.run_pins[0], self.scene.level(self.run_pins[0]))
            self._send({"id": i, "ok": 1})
        elif cmd == "idle":
            if self._blink and not self._blink.done():
                self._blink.cancel()
            self.watched.clear()
            self.run_pins = None
            self.scene.outputs.clear()
            self._send({"id": i, "ok": 1})
        else:
            self._send({"id": i, "err": "unknown_cmd"})

    async def _do_blink(self, i: int, pin: int, hz: float, secs: float) -> None:
        half = 1 / (2 * hz)
        v = 0
        try:
            for _ in range(int(secs * 2 * hz)):
                v ^= 1
                self.scene.outputs[pin] = v
                self._send({"evt": "led", "pin": pin, "v": v})
                await asyncio.sleep(half)
        finally:
            self.scene.outputs.pop(pin, None)
        self._send({"evt": "led", "pin": pin, "v": 0})
        self._send({"id": i, "ok": 1})

    async def _poll(self) -> None:
        while True:
            if self.run_pins:
                inp, out = self.run_pins
                want = 1 if self.scene.level(inp) == 0 else 0
                if self.scene.outputs.get(out) != want:
                    self.scene.outputs[out] = want
                    self._send({"evt": "led", "pin": out, "v": want})
            pins = set(self.watched) | ({self.run_pins[0]} if self.run_pins else set())
            for p in pins:
                v = self.scene.level(p)
                if self.last.get(p) != v:
                    self.last[p] = v
                    self._send({"evt": "pin", "pin": p, "v": v})
            await asyncio.sleep(0.02)
