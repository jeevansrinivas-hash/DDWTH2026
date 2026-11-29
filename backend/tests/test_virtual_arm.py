"""The virtual arm: drawn on the live camera, fetching and presenting real detected parts."""
import asyncio
import math
import time

import numpy as np

from jarvis.config import Settings
from jarvis.session import Session
from jarvis.vision.calibration import _apply
from jarvis.vision.types import Detection
from test_calibration import CORNERS, FakeCamera, make_scene


class PartAt:
    """A detector that always sees one part at a fixed spot on the table (texture mm -> image px via M)."""
    name = "fake"

    def __init__(self, M, cls, mm, size=24):
        u, v = _apply(M, [mm])[0]
        self.det = Detection(cls, 0.9, (u - size / 2, v - size / 2, u + size / 2, v + size / 2))

    async def detect(self, frame):
        return [self.det], []


def _run(coro):
    return asyncio.run(coro)


def test_virtual_mode_is_automatic():
    assert Settings(camera="iriun", arm_port="sim").virtual_arm
    assert not Settings(camera="sim", arm_port="sim").virtual_arm
    assert not Settings(camera="iriun", arm_port="COM5").virtual_arm
    assert Settings(camera="sim", arm_port="sim", virtual_arm_setting="on").virtual_arm


def test_virtual_fetch_reaches_the_real_part_and_presents_it(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    img, M = make_scene(CORNERS)
    # texture mm (from the table's top-left) -> table frame: x = u - 400, y = 450 - v (default arm base)
    part_mm = (740, 120)
    want = (part_mm[0] - 400, 450 - part_mm[1])  # (340, 330): far right, off any pickup pad

    async def go():
        S = Session(Settings(camera="auto", detector="none", sim_speed=8.0), persist=False)
        S.camera = S.engine.camera = FakeCamera(img)
        S.detector = PartAt(M, "servo_motor", part_mm)  # not in the catalog: still fine for the virtual arm
        await S.start()
        try:
            assert S.ctrl.virtual and S.ctrl.mode == "AUTO"
            assert (await S.calibrate_table()).ok
            t = None
            for _ in range(60):
                await asyncio.sleep(0.1)
                t = S._track("servo_motor")
                if t and t.stable:
                    break
            assert t and t.stable and t.zone == "loose"
            assert math.hypot(t.x - want[0], t.y - want[1]) < 15
            seen = []
            v = S.act_fetch("servo_motor")
            assert v.ok, v.message
            deadline = time.monotonic() + 30
            while S.ctrl.busy and time.monotonic() < deadline:
                seen.append((S.ctrl.status, S.ctrl.vtip, S.ctrl.vclaw))
                await asyncio.sleep(0.02)
            assert not S.ctrl.busy
            grips = [tip for st, tip, claw in seen if st == "grip"]
            assert grips and math.hypot(grips[0][0] - t.x, grips[0][1] - t.y) < 1  # the claw went to the part
            assert S.ctrl.holding == "servo_motor" and S.ctrl.hold_state == "handoff"
            hx, hy = S.ws.handoff[:2]
            assert math.hypot(S.ctrl.vtip[0] - hx, S.ctrl.vtip[1] - hy) < 5  # presented at the handoff spot
            snap = S.snapshot()
            assert snap["arm"]["virtual"]["holding"] == "servo_motor"
            assert snap["virtual_arm"]["upper"] > 200 and snap["calib_overlay"]["hinv"]
            assert S.ctrl.request_release().ok
            while S.ctrl.busy:
                await asyncio.sleep(0.05)
            assert S.ctrl.holding is None
        finally:
            await S.stop()

    _run(go())


def test_virtual_arm_still_refuses_unsafe_fetches(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    img, M = make_scene(CORNERS)

    async def go():
        S = Session(Settings(camera="auto", detector="none", sim_speed=8.0), persist=False)
        S.camera = S.engine.camera = FakeCamera(img)
        S.detector = PartAt(M, "led", (200, 150))  # inside the build area (x -200, y 300)
        await S.start()
        try:
            v = S.act_fetch("led", announce=False)
            assert not v.ok  # not calibrated yet / not seen
            assert (await S.calibrate_table()).ok
            for _ in range(60):
                await asyncio.sleep(0.1)
                t = S._track("led")
                if t and t.stable:
                    break
            assert t.zone == "build"
            v = S.act_fetch("led", announce=False)
            assert not v.ok and v.reason == "installed"
            S.calib.tracking = "lost"  # camera lost the table: no reaching for anything
            v = S.act_fetch("led", announce=False)
            assert not v.ok and v.reason == "uncalibrated"
        finally:
            await S.stop()

    _run(go())
