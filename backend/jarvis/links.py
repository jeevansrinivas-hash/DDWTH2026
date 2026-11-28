"""JSON-lines links to the two ESP32s (DUM-E arm and project-board verifier). See docs/protocol.md."""
from __future__ import annotations

import asyncio
import itertools
import json
import threading
import time
from typing import Callable


class LinkError(Exception):
    pass


class LinkStopped(LinkError):
    pass


class LinkTimeout(LinkError):
    pass


class SerialTransport:
    def __init__(self, port: str, baud: int = 115200) -> None:
        self.port, self.baud = port, baud
        self.on_line: Callable[[str], None] | None = None
        self.ser = None
        self._run = False

    async def open(self) -> None:
        import serial  # pyserial
        self.loop = asyncio.get_running_loop()
        self.ser = serial.Serial(self.port, self.baud, timeout=0.1)
        await asyncio.sleep(1.5)  # ESP32 resets when the port opens
        self._run = True
        threading.Thread(target=self._reader, daemon=True, name=f"serial-{self.port}").start()

    def _reader(self) -> None:
        buf = b""
        while self._run:
            try:
                data = self.ser.read(256)
            except Exception:
                self._run = False
                break
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode(errors="replace").strip()
                if text and self.on_line:
                    self.loop.call_soon_threadsafe(self.on_line, text)

    def write_line(self, line: str) -> None:
        if self.ser is None:
            return
        try:
            self.ser.write((line + "\n").encode())
        except Exception:
            pass

    async def close(self) -> None:
        self._run = False
        if self.ser is not None:
            self.ser.close()


class LineLink:
    def __init__(self, transport, log, name: str) -> None:
        self.t = transport
        self.t.on_line = self._on_line
        self.log = log
        self.name = name
        self._pending: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self.last_rx = 0.0
        self.listeners: list[Callable[[dict], None]] = []
        self.opened = False

    async def open(self) -> None:
        await self.t.open()
        self.opened = True

    def send(self, obj: dict) -> None:
        self.t.write_line(json.dumps(obj, separators=(",", ":")))

    async def request(self, cmd: dict, timeout: float = 5.0) -> dict:
        i = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[i] = fut
        self.send({"id": i, **cmd})
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise LinkTimeout(f"{self.name}: no reply to {cmd.get('cmd')}") from None
        finally:
            self._pending.pop(i, None)

    def fail_all(self, exc: Exception) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(exc)
                fut.exception()  # mark retrieved

    def _on_line(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            self.log.add("hw", f"{self.name}: {line}")
            return
        if not isinstance(msg, dict):
            return
        self.last_rx = time.monotonic()
        i = msg.get("id")
        if i is not None and i in self._pending:
            fut = self._pending[i]
            if not fut.done():
                if "err" in msg:
                    err = msg["err"]
                    fut.set_exception(LinkStopped(err) if err == "stopped" else LinkError(err))
                    fut.exception()
                elif msg.get("done") or msg.get("ok"):
                    fut.set_result(msg)
        for cb in list(self.listeners):
            cb(msg)


class ArmLink(LineLink):
    def __init__(self, transport, log) -> None:
        super().__init__(transport, log, "DUM-E")
        self.connected = False
        self.joints = [90.0, 80.0, 15.0, 90.0]
        self.moving = self.locked = self.estop = False
        self.info: dict = {}
        self.on_event: Callable[[str, dict], None] | None = None
        self.listeners.append(self._telemetry)
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        await self.open()
        self._task = asyncio.create_task(self._heartbeat())
        try:
            self.info = await self.request({"cmd": "whoami"}, timeout=3)
            self.log.add("hw", f"DUM-E firmware: {self.info.get('fw', '?')}")
        except LinkError as e:
            self.log.add("error", f"DUM-E whoami failed: {e}")

    def _telemetry(self, msg: dict) -> None:
        if msg.get("done") and "j" in msg:
            self.joints = [float(v) for v in msg["j"]]
        if "hb" in msg:
            self.joints = [float(v) for v in msg.get("j", self.joints)]
            self.moving = bool(msg.get("mv"))
            self.locked = bool(msg.get("lk"))
            self.estop = bool(msg.get("es"))
        elif "evt" in msg:
            evt = msg["evt"]
            self.log.add("hw" if evt not in ("estop", "comm_lost") else "error", f"DUM-E event: {evt}")
            if evt == "estop":
                self.estop = True
            if evt == "comm_lost":
                self.locked = True
            if self.on_event:
                self.on_event(evt, msg)
        elif "err" in msg:
            self.log.add("error", f"DUM-E error: {msg['err']}", id=msg.get("id"))

    async def _heartbeat(self) -> None:
        while True:
            self.send({"cmd": "hb"})
            await asyncio.sleep(0.2)
            up = self.opened and time.monotonic() - self.last_rx < 1.0
            if up != self.connected:
                self.connected = up
                self.log.add("hw" if up else "error", "DUM-E link up" if up else "DUM-E link lost")
                if self.on_event:
                    self.on_event("online" if up else "offline", {})

    async def move(self, joints: list[float], spd: int, label: str = "", timeout: float = 20.0) -> dict:
        self.log.add("cmd", f"move {label}: {joints} @ {spd}%")
        return await self.request({"cmd": "move", "j": joints, "spd": int(spd)}, timeout)

    async def home(self, joints: list[float], spd: int) -> dict:
        self.log.add("cmd", f"home: {joints}")
        r = await self.request({"cmd": "home", "j": joints, "spd": int(spd)}, 20.0)
        self.locked = False  # firmware unlocks on a completed home; don't wait for telemetry
        return r

    def stop(self) -> None:
        self.send({"cmd": "stop"})
        self.log.add("cmd", "STOP")
        self.fail_all(LinkStopped("stopped"))


class BoardLink(LineLink):
    """Project-board ESP32 running the verifier firmware."""

    def __init__(self, transport, log) -> None:
        super().__init__(transport, log, "Project board")
        self.chip: str | None = None
        self.connected = False
        self._task: asyncio.Task | None = None
        self.listeners.append(self._log_events)

    async def start(self) -> None:
        await self.open()
        self._task = asyncio.create_task(self._ping())

    async def _ping(self) -> None:
        while True:
            try:
                if self.chip is None:
                    r = await self.request({"cmd": "whoami"}, timeout=2)
                    self.chip = r.get("chip")
                    self.log.add("hw", f"Project board: {r.get('board', '?')} chip {self.chip}")
                else:
                    await self.request({"cmd": "ping"}, timeout=2)
                up = True
            except LinkError:
                up = False
            if up != self.connected:
                self.connected = up
                if not up:
                    self.chip = None
                    self.log.add("error", "Project board not responding")
            await asyncio.sleep(1.0)

    def _log_events(self, msg: dict) -> None:
        if msg.get("evt") == "pin":
            self.log.add("hw", f"board: GPIO {msg.get('pin')} -> {'LOW' if msg.get('v') == 0 else 'HIGH'}")

    def subscribe(self) -> tuple[asyncio.Queue, Callable[[], None]]:
        q: asyncio.Queue = asyncio.Queue()

        def cb(m: dict) -> None:
            if "evt" in m:
                q.put_nowait({**m, "_t": time.time()})

        self.listeners.append(cb)
        return q, lambda: self.listeners.remove(cb) if cb in self.listeners else None

    async def watch(self, pins: list[int]) -> dict[int, int]:
        r = await self.request({"cmd": "watch", "pins": pins})
        return {int(k): int(v) for k, v in r.get("levels", {}).items()}

    async def blink(self, pin: int, hz: float, secs: float) -> dict:
        self.log.add("cmd", f"board: blink GPIO {pin} at {hz} Hz for {secs}s")
        return await self.request({"cmd": "blink", "pin": pin, "hz": hz, "secs": secs}, timeout=secs + 3)

    async def run(self, inp: int, out: int) -> dict:
        self.log.add("cmd", f"board: run (input GPIO {inp} -> LED GPIO {out})")
        return await self.request({"cmd": "run", "in": inp, "out": out})

    async def idle(self) -> None:
        try:
            await self.request({"cmd": "idle"}, timeout=2)
        except LinkError:
            pass
