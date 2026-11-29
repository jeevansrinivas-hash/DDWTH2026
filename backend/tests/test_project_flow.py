"""Project ideas, better-part tips, wiring diagrams, safety rules, wrong-part warnings and the photo check."""
import asyncio

from jarvis.ai.intake import plan_from_gpt
from jarvis.config import Settings
from jarvis.models import Step, Wire
from jarvis.safety import plan_is_unsafe, step_safety, wiring_problems
from jarvis.schematic import wiring_svg
from jarvis.session import Session
from test_calibration import CORNERS, FakeCamera, make_scene
from test_virtual_arm import PartAt

GPT_PLAN = {"question": None, "curated": None, "pins": None, "plan": {
    "title": "Night light", "summary": "An LED that turns on in the dark.", "board": "esp32_devkitc",
    "tips": ["Use the 220 ohm resistor, not 10 kohm: the LED would be very dim.", "", "a", "b", "c"],
    "parts": [{"cls": "led", "qty": 1}, {"cls": "resistor", "qty": 1, "spec": "220 ohm"}],
    "steps": [
        {"title": "Place the LED", "instruction": "Put the LED in row 10.", "parts_needed": ["led"],
         "check": {"type": "part_present", "cls": "led"},
         "wiring": [{"from": "ESP32 GPIO 25", "to": "220 ohm resistor", "color": "yellow"},
                    {"from": "", "to": "nothing"}]},
        {"title": "Ground it", "instruction": "Connect the LED's short leg to GND, then plug in the USB.",
         "parts_needed": [], "check": {"type": "manual"}, "caution": "Short leg to GND, not 5V.",
         "wiring": [{"from": "LED short leg", "to": "ESP32 GND", "color": "black"}]},
    ]}}


def test_gpt_plan_keeps_tips_wiring_and_cautions():
    plan, q = plan_from_gpt(GPT_PLAN)
    assert q is None
    assert len(plan.tips) == 3 and plan.tips[0].startswith("Use the 220")
    assert [(w.frm, w.to) for w in plan.steps[0].wiring] == [("ESP32 GPIO 25", "220 ohm resistor")]
    assert plan.steps[1].caution == "Short leg to GND, not 5V."
    svg = wiring_svg(plan.steps[1].wiring, plan.steps[0].wiring, "Step 2")
    assert svg.startswith("<svg") and "ESP32 GND" in svg and "ESP32 GPIO 25" in svg


def test_safety_rules():
    step = Step(id=1, title="Wire the LED", instruction="Connect it, then plug in the USB.", parts_needed=["led"],
                wiring=[Wire(frm="ESP32 5V", to="GND rail"), Wire(frm="5V", to="GPIO 25")])
    notes = step_safety(step)
    assert notes[0].startswith("STOP") and "power straight to GND" in notes[0]
    assert notes[1].startswith("STOP") and "5 V on an ESP32 pin" in notes[1]
    assert len(notes) <= 4
    assert not wiring_problems([Wire(frm="ESP32 GND", to="breadboard - rail"), Wire(frm="3V3", to="button")])
    led = step_safety(Step(id=1, title="LED", instruction="Place the LED.", parts_needed=["led"]))
    assert any("long leg" in n for n in led)
    plan, _ = plan_from_gpt(GPT_PLAN)
    assert plan_is_unsafe(plan) is None
    plan.steps[0].instruction = "Wire the relay to the 230V wall socket."
    assert "mains" in plan_is_unsafe(plan)


def _session(tmp_path, monkeypatch, detector=None):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    img, M = make_scene(CORNERS)
    S = Session(Settings(camera="auto", detector="none", sim_speed=8.0), persist=False)
    S.camera = S.engine.camera = FakeCamera(img)
    return S, M


class Several:
    name = "fake"

    def __init__(self, dets):
        self.dets = dets

    async def detect(self, frame):
        return list(self.dets), []


async def _settle(S, n=20):
    await S.calibrate_table()
    for _ in range(n):
        await asyncio.sleep(0.1)


def test_ideas_offline_and_online(tmp_path, monkeypatch):
    S, M = _session(tmp_path, monkeypatch)
    S.detector = Several([PartAt(M, "led", (600, 300)).det, PartAt(M, "push_button", (650, 400)).det])

    async def go():
        await S.start()
        try:
            await _settle(S)
            assert (await S.suggest_projects()).ok
            msg = S.chat[-1]
            assert msg["kind"] == "ideas" and "Push button-controlled LED" in msg["data"]["ideas"][0]["title"]

            async def ideas(on_table):
                assert "LED x1" in on_table and "push button x1" in on_table
                return {"ideas": [{"title": "Doorbell", "summary": "Beep when pressed.", "uses": ["push button"],
                                   "extra_parts": [{"name": "buzzer", "why": "makes the sound"}],
                                   "difficulty": "easy", "request": "A doorbell: button on GPIO 32, buzzer on 25."},
                                  {"title": "no request"}]}
            monkeypatch.setattr(type(S.ai), "online", property(lambda self: True))
            S.ai.ideas = ideas
            assert (await S.suggest_projects()).ok
            got = S.chat[-1]["data"]["ideas"]
            assert [i["title"] for i in got] == ["Doorbell"] and got[0]["extra_parts"][0]["name"] == "buzzer"
        finally:
            await S.stop()

    asyncio.run(go())


def test_plan_tips_safety_and_mains_refusal(tmp_path, monkeypatch):
    S, _ = _session(tmp_path, monkeypatch)

    async def go():
        await S.start()
        try:
            plan, _ = plan_from_gpt(GPT_PLAN)
            S._load_plan(plan)
            kinds = [m["kind"] for m in S.chat]
            assert "tip" in kinds and "safety" in kinds
            snap = S.snapshot()
            steps = snap["project"]["steps"]
            assert steps[0]["schematic_url"].startswith("/api/wiring/1.svg")
            assert any("long leg" in n for n in steps[0]["safety"])
            assert "Short leg to GND, not 5V." in steps[1]["safety"]
            assert "ESP32 GPIO 25" in S.wiring_svg(1)  # step 2's diagram shows step 1's wire, dimmed
            bad, _ = plan_from_gpt(GPT_PLAN)
            bad.summary = "Switch a 230V lamp from the wall socket."
            S._load_plan(bad)
            assert S.plan.title == "Night light" and S.plan is plan  # refused: the safe plan is still loaded
            assert "mains" in S.chat[-1]["text"]
        finally:
            await S.stop()

    asyncio.run(go())


def test_wrong_part_in_build_area_and_photo_check(tmp_path, monkeypatch):
    S, M = _session(tmp_path, monkeypatch)
    # a buzzer in the build area (table x -200, y 300), which the switch + LED build doesn't use
    S.detector = Several([PartAt(M, "buzzer", (200, 150)).det])

    async def go():
        await S.start()
        try:
            await _settle(S, 25)
            from jarvis.ai.intake import load_curated
            S._load_plan(load_curated("switch_led", {}))
            for _ in range(15):
                await asyncio.sleep(0.1)
            warns = [m["text"] for m in S.chat if m["kind"] == "warn"]
            assert sum("buzzer in the build area" in w for w in warns) == 1  # said once, not every tick
            assert (await S.check_wiring()).reason == "offline"

            async def look(jpeg, step, wiring):
                assert step.startswith("Place") or step  # current step text is sent
                return {"verdict": "problem", "issues": ["The LED's long leg is in the GND row."], "tip": "Flip it."}
            monkeypatch.setattr(type(S.ai), "online", property(lambda self: True))
            S.ai.check_wiring = look
            v = await S.check_wiring()
            assert v.ok and S.chat[-1]["kind"] == "warn" and "long leg" in S.chat[-1]["text"]
            assert "not a guarantee" in S.chat[-1]["text"]
            assert S.step_status[S.plan.steps[S.current].id]["state"] != "verified"  # advice never verifies
        finally:
            await S.stop()

    asyncio.run(go())
