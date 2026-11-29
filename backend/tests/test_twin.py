"""The digital twin: the simulator's view, built from the real camera's parts and the arm."""
import asyncio
import time

import numpy as np

from jarvis.config import Settings
from jarvis.session import Session
from jarvis.vision.twin import TwinRenderer
from test_calibration import CORNERS, FakeCamera, make_scene
from test_project_flow import Several
from test_virtual_arm import PartAt


def test_twin_mirrors_real_parts_and_the_arm(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    img, M = make_scene(CORNERS)
    S = Session(Settings(camera="auto", detector="none", sim_speed=8.0), persist=False)
    S.camera = S.engine.camera = FakeCamera(img)
    led = PartAt(M, "led", (740, 120)).det
    lcd = PartAt(M, "lcd_display", (560, 400), size=60).det
    lcd.detail = "1602 LCD with I2C backpack"
    S.detector = Several([led, lcd])

    async def go():
        await S.start()
        try:
            before = S.twin_state()
            assert not before.calibrated and before.parts == []
            assert isinstance(S.twin.render(before), np.ndarray)  # draws a "calibrate first" view
            assert (await S.calibrate_table()).ok
            for _ in range(25):
                await asyncio.sleep(0.1)
            st = S.twin_state()
            got = {p.cls: p for p in st.parts}
            assert set(got) == {"led", "lcd_display"}
            assert got["lcd_display"].detail == "1602 LCD with I2C backpack"
            assert 40 < got["lcd_display"].w < 80  # its real size, measured through the calibration
            frame = S.twin.render(st)
            assert frame.shape[1] == 960 and frame.shape[0] == 720  # 800 x 600 mm table at 1.2 px/mm
            assert S.act_fetch("led").ok
            t0 = time.monotonic()
            while S.ctrl.busy and time.monotonic() - t0 < 30:
                await asyncio.sleep(0.05)
            st = S.twin_state(dt=5.0)
            assert st.holding == "led" and "led" not in {p.cls for p in st.parts}  # in the claw, not on the table
            hx, hy = S.ws.handoff[:2]
            assert abs(st.tip[0] - hx) < 5 and abs(st.tip[1] - hy) < 5 and st.elbow is not None
            S.twin.render(st)
        finally:
            await S.stop()

    asyncio.run(go())


def test_renderer_handles_unknown_and_pending_parts():
    from jarvis.vision.twin import TwinPart, TwinState
    st = TwinState((-400, 400), (-150, 450), (-330, 130, -90, 390), (50, 350), True,
                   [TwinPart("unidentified", 0, 200, 30, 30, "", True), TwinPart("lcd_display", 100, 100, 80, 36),
                    TwinPart("push_button", -50, 50)], hands=[(200, 200)], spots=[{"name": "bin", "x": 300, "y": 0}],
                   holding="led")
    out = TwinRenderer().render(st)
    assert out.shape == (720, 960, 3) and out.mean() > 30


def test_captured_simulation_moves_parts_without_the_real_arm(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    img, M = make_scene(CORNERS)
    S = Session(Settings(camera="auto", detector="none", sim_speed=3.0), persist=False)
    S.camera = S.engine.camera = FakeCamera(img)
    S.detector = Several([PartAt(M, "led", (740, 120)).det, PartAt(M, "resistor", (560, 400)).det])

    async def wait_idle():
        t0 = time.monotonic()
        while S.sandbox.busy and time.monotonic() - t0 < 20:
            await asyncio.sleep(0.05)
        assert not S.sandbox.busy

    async def go():
        await S.start()
        try:
            assert not S.sim_do("capture", {}).ok  # needs calibration first
            assert (await S.calibrate_table()).ok
            for _ in range(25):
                await asyncio.sleep(0.1)
            v = S.sim_do("capture", {})
            assert v.ok, v.message
            sb = S.sandbox
            assert {it.cls for it in sb.items} == {"led", "resistor"}
            assert S.snapshot()["sandbox"]["active"] and S.twin_view().mode == "sim"
            led = sb.find("led")
            (x0, x1), (y0, y1) = sb.base.table_x, sb.base.table_y
            uv = lambda x, y: {"u": (x - x0) / (x1 - x0), "v": (y1 - y) / (y1 - y0)}  # noqa: E731
            assert S.sim_do("click", uv(led.x, led.y)).ok and sb.selected == led.id
            dest = (150.0, 250.0)
            v = S.sim_do("click", uv(*dest))
            assert v.ok, v.message
            await wait_idle()
            assert abs(led.x - dest[0]) < 2 and abs(led.y - dest[1]) < 2 and sb.moves == 1
            # chat commands drive the simulation, not the real arm
            await S.handle_chat("fetch the resistor")
            await wait_idle()
            assert sb.holding and sb.holding.cls == "resistor"
            assert S.ctrl.holding is None and S.ctrl.status in ("idle", "")
            S.twin.render(S.twin_view())
            assert S.sim_do("release", {}).ok
            await wait_idle()
            assert sb.holding is None
            assert S.sim_do("reset", {}).ok and abs(sb.find("led").x - led.x) > 2
            assert S.sim_do("live", {}).ok and S.sandbox is None and S.twin_view().mode == "live"
        finally:
            await S.stop()

    asyncio.run(go())


def test_octo_talks_about_the_captured_parts(tmp_path, monkeypatch):
    """Asking about "them" after a capture must use the captured parts, not ask which parts, even when the live
    camera currently sees nothing."""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from jarvis.vision.sandbox import Sandbox
    from jarvis.vision.twin import TwinPart
    S = Session(Settings(camera="auto", detector="none"), persist=False)
    base = S.twin_state()
    parts = [TwinPart("arduino_board", 100, 200, 70, 55, "Arduino Uno"), TwinPart("breadboard", -50, 150, 160, 55)]
    S.sandbox = Sandbox(parts, base, (60, 700))
    assert "Arduino Uno" in S._on_table() and "breadboard" in S._on_table()

    async def go():
        await S.handle_chat("what can i do with them what other components i can use")

    asyncio.run(go())
    assert S.pending_intake is None and S.pending_question is None  # no "which components?" question
    last = S.chat[-1]["text"]
    assert "Arduino Uno" in last and "breadboard" in last
    assert "Parts in the captured simulation" in S._system_prompt()
