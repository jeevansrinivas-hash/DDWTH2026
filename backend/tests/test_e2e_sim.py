"""The full demo script against the simulator: intake -> detection -> auto-fetch -> verification ->
missing part + substitution -> wrong pin -> fix -> final test. Plus comms-loss recovery."""
import asyncio
import time

import pytest

from jarvis.config import PROJECTS_DIR, Settings
from jarvis.session import Session


async def wait_for(pred, timeout, what):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for: {what}")


def fast_settings() -> Settings:
    s = Settings(camera="sim", detector="sim", arm_port="sim", board_port="sim")
    s.sim_speed = 6.0
    s.vision.stable_frames = 5
    s.arm.grip_check_s = 0.5
    s.arm.hand_clear_s = 0.4
    return s


async def make_session() -> Session:
    S = Session(fast_settings(), persist=False)
    S.scene.miss_rate = 0.0
    await S.start()
    await wait_for(lambda: S.arm_link.connected and S.board.chip, 6, "arm + board links")
    return S


async def deliver(S: Session, cls: str, pin: int | None = None):
    await wait_for(lambda: S.ctrl.holding == cls and S.ctrl.hold_state == "handoff", 30, f"{cls} at handoff")
    assert S.ctrl.request_release().ok
    await wait_for(lambda: not S.ctrl.busy, 20, "arm back home")
    assert S.with_user[cls] == 1
    S.sim_action("install", {"cls": cls, "pin": pin})


@pytest.fixture(autouse=True)
def no_openai(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def status(S):
    return S.step_status[S.plan.steps[S.current].id]


def test_full_demo_flow():
    async def flow():
        S = await make_session()
        try:
            manual = (PROJECTS_DIR / "switch_led" / "manual.md").read_bytes()
            await S.start_project("Help me build this kit", "manual.md", manual)
            assert S.plan is not None and S.plan.pins == {"switch": 32, "led": 25}
            await wait_for(lambda: S.current == 1, 10, "step 1 (ESP32 present) verified")

            S.ctrl.set_mode("AUTO")
            await deliver(S, "resistor")
            await wait_for(lambda: S.current == 2, 10, "resistor step verified")

            # Judge removes the push button while the LED step runs.
            S.sim_action("remove", {"cls": "push_button"})
            await deliver(S, "led", 25)
            await wait_for(lambda: S.current == 3, 20, "LED blink check verified")

            await wait_for(lambda: S.offer is not None, 10, "substitution offer")
            assert S.offer["missing"] == "push_button" and S.offer["substitute"] == "slide_switch"
            assert S.accept_offer().ok
            assert "slide_switch" in S.plan.steps[3].parts_needed

            await deliver(S, "slide_switch", 33)  # wired to the wrong pin
            await asyncio.sleep(0.5)
            S.sim_action("press", {})
            await wait_for(lambda: status(S)["state"] == "failed" and "GPIO 33" in status(S)["message"], 5,
                           "wrong-pin failure naming GPIO 33")
            S.sim_action("install", {"cls": "slide_switch", "pin": 32})  # fix the wiring
            await asyncio.sleep(0.3)
            S.sim_action("press", {})
            await wait_for(lambda: S.current == 4, 10, "switch step verified on GPIO 32")

            for _ in range(12):
                if S.complete:
                    break
                await asyncio.sleep(0.8)
                S.sim_action("press", {})
            await wait_for(lambda: S.complete, 5, "final functional test")
            kinds = {e["kind"] for e in S.log.entries()}
            assert {"detect", "cmd", "hw", "verify"} <= kinds
        finally:
            await S.stop()

    asyncio.run(flow())


def test_comms_loss_freezes_and_requires_rehome():
    async def flow():
        S = await make_session()
        try:
            S.sim_arm.drop_comms(2.0)
            await wait_for(lambda: not S.arm_link.connected, 3, "link marked offline")
            assert S.ctrl.readiness().needs_rehome
            await wait_for(lambda: S.arm_link.connected, 5, "link back")
            v = S.ctrl.request_home(confirm=False)
            assert not v.ok and v.reason == "confirm"
            assert S.ctrl.request_home(confirm=True).ok
            await wait_for(lambda: not S.ctrl.busy, 10, "homed")
            assert not S.ctrl.readiness().needs_rehome
        finally:
            await S.stop()

    asyncio.run(flow())


def test_failed_grip_retries_once():
    async def flow():
        S = await make_session()
        try:
            await asyncio.sleep(1.0)
            S.scene.fail_next_grip = True
            assert S.act_fetch("led").ok
            await wait_for(lambda: S.ctrl.holding == "led" and S.ctrl.hold_state == "handoff", 40,
                           "LED delivered after one retry")
            assert any("Retrying once" in m["text"] for m in S.chat)
        finally:
            await S.stop()

    asyncio.run(flow())


def test_arm_calibration_fits_offsets():
    async def flow():
        S = await make_session()
        try:
            assert S.arm_calibration("goto", {"pad": 0}).ok
            await wait_for(lambda: not S.ctrl.busy, 10, "at pad P1")
            assert S.ctrl.request_joint(0, delta=2.0).ok  # user nudges base 2 deg onto the dot
            await wait_for(lambda: not S.ctrl.busy, 10, "jog done")
            assert S.arm_calibration("record", {}).ok
            v = S.arm_calibration("fit", {})
            assert v.ok and abs(S.kin.offsets[0] - 2.0) < 0.2
        finally:
            await S.stop()

    asyncio.run(flow())


def test_out_of_reach_part_is_rejected():
    async def flow():
        S = await make_session()
        try:
            await asyncio.sleep(1.0)
            v = S.act_fetch("buzzer")
            assert not v.ok and v.reason == "not_in_pickup_zone"
        finally:
            await S.stop()

    asyncio.run(flow())
