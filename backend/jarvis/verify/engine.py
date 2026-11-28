"""Step verification. Each check produces pending / verified / failed / inconclusive with evidence.

Functional evidence (project-board GPIO reads, LED blink correlated with the camera) establishes a working
connection. Camera presence only establishes that a part is in the build area.
"""
from __future__ import annotations

import asyncio
import time
from typing import Callable

import numpy as np

from ..catalog import BoardDef, name_of
from ..links import LinkError
from ..models import Step


def roi_brightness(frame: np.ndarray, bbox, pad: int = 3) -> float | None:
    h, w = frame.shape[:2]
    x1, y1 = max(0, int(bbox[0]) - pad), max(0, int(bbox[1]) - pad)
    x2, y2 = min(w, int(bbox[2]) + pad), min(h, int(bbox[3]) + pad)
    if x2 <= x1 or y2 <= y1:
        return None
    return float(frame[y1:y2, x1:x2].max(axis=2).mean())


class VerificationEngine:
    def __init__(self, board, workspace, camera, board_def: BoardDef, log,
                 on_update: Callable[[dict], None]) -> None:
        self.board, self.ws, self.camera, self.bd, self.log = board, workspace, camera, board_def, log
        self.on_update = on_update
        self.task: asyncio.Task | None = None
        self.step: Step | None = None
        self.status: dict = {"state": "idle"}
        self.registered_chip: str | None = None
        self.avoid_pins: set[int] = set()

    # ---- lifecycle ---------------------------------------------------------------
    def start(self, step: Step, avoid_pins: set[int] | None = None) -> None:
        self.stop()
        self.step = step
        self.avoid_pins = set(avoid_pins or ())
        self._set("pending", "Checking...")
        self.task = asyncio.create_task(self._run(step))

    def stop(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            if self.board is not None:
                asyncio.create_task(self.board.idle())
        self.task = None

    def _set(self, state: str, message: str, evidence: str | None = None) -> None:
        new = {"step_id": self.step.id if self.step else None, "state": state, "message": message,
               "evidence": evidence, "t": time.time()}
        changed = (new["state"], new["message"]) != (self.status.get("state"), self.status.get("message"))
        self.status = new
        if changed:
            self.log.add("verify", f"Step {new['step_id']}: {state} - {message}")
            self.on_update(new)

    async def _run(self, step: Step) -> None:
        c = step.check
        while True:
            try:
                if c.type == "manual":
                    self._set("pending", "This step can't be checked automatically. Mark it done when finished.")
                    return
                if c.type == "part_present":
                    return await self._part_present(c.cls, step)
                if not await self._board_ready():
                    await asyncio.sleep(1.0)
                    continue
                if c.type == "led_on_pin":
                    return await self._led_on_pin(c.pin)
                if c.type == "input_on_pin":
                    return await self._input_on_pin(c.pin)
                if c.type == "final_function":
                    return await self._final(c.in_pin, c.out_pin)
                return
            except asyncio.CancelledError:
                raise
            except LinkError as e:
                self._set("inconclusive", f"Project board didn't respond ({e}). Retrying...")
                await asyncio.sleep(2.0)

    async def _board_ready(self) -> bool:
        if self.board is None or not self.board.connected:
            self._set("inconclusive", "Project board not connected. Plug the ESP32 into the laptop over USB.")
            return False
        if self.registered_chip and self.board.chip and self.board.chip != self.registered_chip:
            self._set("failed", f"A different board is connected (chip {self.board.chip}, expected "
                                f"{self.registered_chip}). Reconnect the board you're building on.")
            return False
        return True

    # ---- helpers ------------------------------------------------------------------
    def _led_track(self):
        return self.ws.find("led", zones=("build",), max_age=1.0)

    async def _sample_led(self, duration: float) -> list[tuple[float, float]] | None:
        out, last, end, blocked = [], 0.0, time.monotonic() + duration, 0
        while time.monotonic() < end:
            frame, ts = self.camera.latest()
            if frame is not None and ts != last:
                last = ts
                led = self._led_track()
                if led is None or self.ws.hand_overlaps(led.bbox):
                    blocked += 1
                else:
                    b = roi_brightness(frame, led.bbox)
                    if b is not None:
                        out.append((ts, b))
            await asyncio.sleep(0.02)
        return None if blocked > len(out) else out

    async def _blink_correlate(self, pin: int, secs: float = 3.0, hz: float = 2.0) -> bool | None:
        """True: LED follows the pin. False: pin driven, LED doesn't follow. None: couldn't see."""
        q, unsub = self.board.subscribe()
        levels: list[tuple[float, int]] = []
        samples: list[tuple[float, float]] = []
        blocked = 0
        last = 0.0
        task = asyncio.create_task(self.board.blink(pin, hz, secs))
        try:
            while not task.done():
                frame, ts = self.camera.latest()
                if frame is not None and ts != last:
                    last = ts
                    led = self._led_track()
                    if led is None or self.ws.hand_overlaps(led.bbox):
                        blocked += 1
                    else:
                        b = roi_brightness(frame, led.bbox)
                        if b is not None:
                            samples.append((ts, b))
                while not q.empty():
                    m = q.get_nowait()
                    if m.get("evt") == "led" and m.get("pin") == pin:
                        levels.append((m["_t"], int(m["v"])))
                await asyncio.sleep(0.02)
            await task  # raises LinkError (e.g. pin_low_unsafe)
        finally:
            unsub()
            if not task.done():
                task.cancel()
        if len(samples) < 10 or blocked > len(samples):
            return None
        b = np.array([s for _, s in samples])
        e = np.array([self._level_at(levels, t) for t, _ in samples], dtype=float)
        if e.std() == 0:
            return None
        if b.std() < 1.5:
            return False
        corr = float(np.corrcoef(b, e)[0, 1])
        self.log.add("verify", f"LED blink correlation on GPIO {pin}: {corr:.2f}")
        return corr > 0.6

    @staticmethod
    def _level_at(levels: list[tuple[float, int]], t: float) -> int:
        v = 0
        for tt, lv in levels:
            if tt <= t:
                v = lv
            else:
                break
        return v

    # ---- checks ---------------------------------------------------------------------
    async def _part_present(self, cls: str, step: Step) -> None:
        name = name_of(cls)
        while True:
            t = self.ws.find(cls, zones=("build",), stable=True, max_age=1.0)
            if t:
                note = ""
                if cls == "resistor":
                    note = " Its value isn't verified by the camera; confirm it's the one the manual specifies."
                self._set("verified", f"{name[0].upper() + name[1:]} detected in the build area.{note}",
                          evidence="camera: part present (type only)")
                return
            if self.ws.hand_in_zone("build"):
                self._set("pending", "View blocked: move your hand so I can see the build area.")
            else:
                self._set("pending", f"Place the {name} in the build area.")
            await asyncio.sleep(0.3)

    async def _led_on_pin(self, pin: int) -> None:
        while True:
            if self._led_track() is None:
                if self.ws.hand_in_zone("build"):
                    self._set("pending", "View blocked: move your hand away from the LED.")
                else:
                    self._set("pending", "I can't see the LED in the build area yet.")
                await asyncio.sleep(0.5)
                continue
            self._set("pending", f"Testing: blinking GPIO {pin} and watching the LED...")
            try:
                ok = await self._blink_correlate(pin)
            except LinkError as e:
                if str(e) == "pin_low_unsafe":
                    self._set("failed", f"GPIO {pin} reads LOW before I drive it; it may be wired to GND. "
                                        "I won't drive it. Check that wiring.")
                    await asyncio.sleep(3)
                    continue
                raise
            if ok is None:
                self._set("inconclusive", "I couldn't see the LED clearly during the test (blocked or out of "
                                          "view). Retrying...")
                await asyncio.sleep(1.5)
                continue
            if ok:
                self._set("verified", f"The LED blinked in step with GPIO {pin}: it's wired to GPIO {pin} "
                                      "with the right polarity.", evidence="functional: blink correlated with camera")
                return
            found = None
            for p in self.bd.neighbours(pin):
                if p in self.avoid_pins or p not in self.bd.safe_io:
                    continue
                try:
                    if await self._blink_correlate(p, secs=1.5):
                        found = p
                        break
                except LinkError:
                    continue
            if found is not None:
                self._set("failed", f"The LED is on GPIO {found}, not GPIO {pin}. Move the resistor lead from "
                                    f"GPIO {found} to {self.bd.describe(pin)}.",
                          evidence=f"functional: LED followed GPIO {found}")
            else:
                self._set("failed", f"GPIO {pin} is driven but the LED stays dark. Check the LED's long leg "
                                    "goes to the resistor, the short leg to GND, and the GND jumper.",
                          evidence="functional: no light while pin driven")
            await asyncio.sleep(3.0)

    async def _input_on_pin(self, pin: int) -> None:
        q, unsub = self.board.subscribe()
        try:
            levels = await self.board.watch(self.bd.safe_io)
            if levels.get(pin) == 0:
                self._set("pending", f"GPIO {pin} already reads LOW (switch closed?). Open the switch, then "
                                     "close it again.")
            else:
                self._set("pending", f"Press the switch now (slide it, for a slide switch). Watching GPIO {pin}.")
            last_activity = time.monotonic()
            while True:
                try:
                    m = await asyncio.wait_for(q.get(), 1.0)
                except asyncio.TimeoutError:
                    if time.monotonic() - last_activity > 10:
                        self._set("pending", f"No change on GPIO {pin} yet. Press the switch again, and check "
                                             "its other leg goes to GND.")
                        last_activity = time.monotonic()
                    continue
                if m.get("evt") != "pin":
                    continue
                p, v = int(m["pin"]), int(m["v"])
                last_activity = time.monotonic()
                if p == pin:
                    chip = self.board.chip or "?"
                    self._set("verified", f"GPIO {pin} changed when the switch moved: it's connected to GPIO "
                                          f"{pin} on board {chip}.", evidence="functional: GPIO read on project board")
                    return
                if v == 0:
                    nb = " (they're next to each other)" if p in self.bd.neighbours(pin) else ""
                    self._set("failed", f"Your switch is on GPIO {p}, not GPIO {pin}{nb}. Move the lead to "
                                        f"{self.bd.describe(pin)}, then press it again.",
                              evidence=f"functional: GPIO {p} went LOW on press")
        finally:
            unsub()

    async def _final(self, inp: int, out: int) -> None:
        q, unsub = self.board.subscribe()
        try:
            await self.board.run(inp, out)
            base = await self._sample_led(0.5)
            if base is None:
                self._set("pending", "Final test: I can't see the LED. Move your hand away from it.")
            baseline = float(np.median([b for _, b in base])) if base else 0.0
            cycles = 0
            self._set("pending", "Final test: press the switch 3 times (slide on/off for a slide switch).")
            while cycles < 3:
                m = await q.get()
                if m.get("evt") != "pin" or int(m.get("pin", -1)) != inp:
                    continue
                if int(m["v"]) == 1:
                    await asyncio.sleep(0.3)
                    s = await self._sample_led(0.2)
                    if s:
                        baseline = float(np.median([b for _, b in s]))
                    continue
                await asyncio.sleep(0.15)
                s = await self._sample_led(0.25)
                if not s:
                    self._set("inconclusive", "Couldn't see the LED during that press. Keep it in view.")
                    continue
                lit = float(np.median([b for _, b in s]))
                if lit > baseline + 20:
                    cycles += 1
                    self._set("pending", f"Final test: {cycles}/3 presses lit the LED.")
                else:
                    self._set("failed", f"The switch registered on GPIO {inp} but the LED didn't light. "
                                        "Check the LED wiring.")
            self._set("verified", "Pressing the switch lights the LED 3 times out of 3. The circuit works.",
                      evidence="functional: input -> output with camera confirmation")
        finally:
            unsub()
