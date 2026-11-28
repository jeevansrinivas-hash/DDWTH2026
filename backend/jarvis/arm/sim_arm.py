"""In-process stand-in for the DUM-E firmware. Same JSON-lines protocol, limits, ramping and watchdog
as firmware/dume_arm/dume_arm.ino, plus fault injection for rehearsals."""
from __future__ import annotations

import asyncio
import json
import math
import time


class SimArm:
    WATCHDOG_S = 0.5

    def __init__(self, scene, kin, limits: list, home: list[float], speed_scale: float = 1.0) -> None:
        self.on_line = None
        self.scene, self.kin, self.limits = scene, kin, limits
        self.cur = [float(v) for v in home]
        self.tgt = list(self.cur)
        self.spd = 50
        self.move_id: int | None = None
        self.locked = self.estop = self.active = False
        self.last_rx = time.monotonic()
        self.drop_until = 0.0
        self.scale = speed_scale
        self._claw_prev = self.cur[2]
        self._task: asyncio.Task | None = None

    async def open(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run())
        self._sync_scene()

    async def close(self) -> None:
        if self._task:
            self._task.cancel()

    def drop_comms(self, secs: float) -> None:
        self.drop_until = time.monotonic() + secs

    def set_estop(self, on: bool) -> None:
        self.estop = on
        if on:
            self._halt("estop")
            self._send({"evt": "estop"})

    def _dropped(self) -> bool:
        return time.monotonic() < self.drop_until

    def write_line(self, line: str) -> None:
        if self._dropped():
            return
        self.last_rx = time.monotonic()
        self.active = True
        try:
            msg = json.loads(line)
        except ValueError:
            self._halt("bad_line")
            return
        self.loop.call_soon(self._handle, msg)

    def _send(self, obj: dict) -> None:
        if self._dropped() or not self.on_line:
            return
        self.on_line(json.dumps(obj))

    def _handle(self, m: dict) -> None:
        cmd, i = m.get("cmd"), m.get("id")
        if cmd == "hb":
            self._send({"hb": 1, "j": [round(v, 1) for v in self.cur], "mv": int(self.move_id is not None),
                        "lk": int(self.locked), "es": int(self.estop)})
        elif cmd == "whoami":
            self._send({"id": i, "ok": 1, "role": "dume", "fw": "sim-1.0"})
        elif cmd == "stop":
            self._halt("stopped")
            self._send({"evt": "stopped"})
        elif cmd in ("move", "home"):
            j = m.get("j")
            if not isinstance(j, list) or len(j) != 4:
                return self._send({"id": i, "err": "bad_args"})
            if self.estop:
                return self._send({"id": i, "err": "estop"})
            if cmd == "move" and self.locked:
                return self._send({"id": i, "err": "locked"})
            for k, (v, (lo, hi)) in enumerate(zip(j, self.limits)):
                if not lo <= v <= hi:
                    return self._send({"id": i, "err": f"limit_j{k}"})
            if self.move_id is not None:
                self._send({"id": self.move_id, "err": "superseded"})
            if cmd == "home":
                self.locked = False
            self.tgt = [float(v) for v in j]
            self.spd = max(1, min(100, int(m.get("spd", 50))))
            self.move_id = i
            self._send({"id": i, "ack": 1})
        else:
            self._send({"id": i, "err": "unknown_cmd"})

    def _halt(self, reason: str) -> None:
        self.tgt = list(self.cur)
        if self.move_id is not None:
            mid, self.move_id = self.move_id, None
            self._send({"id": mid, "err": reason})

    async def _run(self) -> None:
        dt = 0.02
        while True:
            await asyncio.sleep(dt)
            now = time.monotonic()
            if self.active and not self.locked and now - self.last_rx > self.WATCHDOG_S:
                self.locked = True
                self._halt("comm_lost")
                self._send({"evt": "comm_lost"})
            step = 90.0 * self.spd / 100.0 * dt * self.scale
            done = True
            for k in range(4):
                d = self.tgt[k] - self.cur[k]
                if abs(d) > step:
                    self.cur[k] += math.copysign(step, d)
                    done = False
                else:
                    self.cur[k] = self.tgt[k]
            self._sync_scene()
            if done and self.move_id is not None:
                mid, self.move_id = self.move_id, None
                self._send({"id": mid, "done": 1, "j": [round(v, 1) for v in self.cur]})

    def _sync_scene(self) -> None:
        phi, theta = self.kin.from_servo(self.cur)
        self.scene.arm.update(phi=phi, theta=theta, claw=self.cur[2])
        claw = self.cur[2]
        if self._claw_prev > 30 >= claw:
            self.scene.try_grip()
        if self._claw_prev < 40 <= claw:
            self.scene.release()
        self._claw_prev = claw
