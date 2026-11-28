import math
import time

import numpy as np

from jarvis.ai.commands import parse_command
from jarvis.ai.intake import load_curated, offline_intake, plan_from_gpt
from jarvis.arm.kinematics import Kinematics
from jarvis.arm.planner import ArmReadiness, validate_fetch
from jarvis.catalog import BOARDS, resolve_class
from jarvis.config import Settings
from jarvis.schematic import switch_led_svg
from jarvis.vision.calibration import Calibration, sim_homography
from jarvis.vision.sim_scene import SimScene
from jarvis.vision.workspace import Track

S = Settings()
K = Kinematics(S.geo, S.servo)


def test_ring_radius_matches_sketch_geometry():
    # shoulder 255 mm, arm 345 mm, claw 60 mm tilted 45 deg -> table ring ~299 mm
    assert 290 < K.ring_radius(5.0) < 310


def test_inverse_height_roundtrip():
    for z in (5.0, 50.0, 100.0):
        th = K.theta_for_height(z)
        assert abs(K.tip_rz(th)[1] - z) < 0.01


def test_servo_mapping_roundtrip_and_limits():
    j = K.to_servo(30.0, 20.0, S.servo.claw_open)
    phi, th = K.from_servo(j)
    assert abs(phi - 30) < 0.11 and abs(th - 20) < 0.11
    assert K.within_limits(j)
    assert not K.within_limits(K.to_servo(80.0, 0.0, 15.0))  # base beyond 165 deg


def test_keepout_covers_build_zone():
    x1, y1, x2, y2 = S.layout.build_zone
    for x, y in ((x1, y1), (x1, y2), (x2, y1), (x2, y2)):
        assert K.phi_in_keepout(K.polar(x, y)[1])


def _track(zone="pad1", conf=0.9, stable=True, xy=None):
    x, y = xy or K.pad_positions(S.layout)[0]
    t = Track(1, "led", conf, (0, 0, 1, 1), x, y, 0, 0, zone=zone, stable=stable, conf_avg=conf)
    return t


def _ready(**kw):
    base = dict(connected=True, estop=False, needs_rehome=False, paused=False, busy=False, holding=None,
                mode="AUTO", calibrated=True)
    base.update(kw)
    return ArmReadiness(**base)


def _validate(track, hand=False, auto=True, **kw):
    return validate_fetch(track, _ready(**kw), K, S.layout, S.vision, S.arm, hand, require_auto=auto)


def test_validator_accepts_part_on_pad():
    assert _validate(_track()).ok


def test_validator_rejections():
    assert _validate(_track(zone="loose", xy=(260, -100))).reason == "not_in_pickup_zone"
    assert _validate(_track(conf=0.4)).reason == "low_confidence"
    assert _validate(_track(stable=False)).reason == "not_stable"
    assert _validate(_track(zone="build")).reason == "installed"
    assert _validate(_track(), hand=True).reason == "hand_in_path"
    assert _validate(_track(), mode="MANUAL").reason == "not_auto"
    assert _validate(_track(), connected=False).reason == "arm_offline"
    assert _validate(_track(), holding="resistor").reason == "holding"
    assert _validate(None).reason == "not_detected"
    off_ring = _track()
    off_ring.x, off_ring.y = K.xy(25.0, 340.0)
    assert _validate(off_ring).reason == "not_reachable"


def test_board_neighbours():
    b = BOARDS["esp32_devkitc"]
    assert b.neighbours(32) == [35, 33]
    assert "33" in b.describe(32)


def test_commands():
    assert parse_command("Stop!", []) == ("stop", None)
    assert parse_command("point to the switch", ["slide_switch"]) == ("point", "slide_switch")
    assert parse_command("can you fetch the LED", []) == ("fetch", "led")
    assert parse_command("hold this wire", [])[0] == "hold"
    assert parse_command("release", [])[0] == "release"
    assert parse_command("fetch the thing", []) is None
    assert resolve_class("the push button") == "push_button"


def test_offline_intake_asks_for_missing_pin_then_builds_plan():
    manual = "Connect the LED with a resistor. Wire the push button to the board and GND."
    plan, q = offline_intake("switch and LED", manual, [])
    assert plan is None and "GPIO" in q
    plan, q = offline_intake("switch and LED", manual, ["use 27"])
    assert q is None and plan.pins["switch"] == 27
    assert plan.steps[3].check.pin == 27


def test_substitute_updates_plan():
    plan = load_curated("switch_led", {})
    plan.substitute("push_button", "slide_switch")
    assert "slide switch" in plan.steps[3].instruction
    assert "slide_switch" in plan.steps[3].parts_needed
    assert any(p.cls == "slide_switch" for p in plan.parts)


def test_schematic_uses_pins():
    svg = switch_led_svg(4, {"switch": 33, "led": 26}, "slide_switch")
    assert "GPIO 33" in svg and "GPIO 26" in svg and "slide switch" in svg


def test_table_calibration_from_sim_frame(tmp_path):
    scene = SimScene(K, S.layout, S.vision)
    cal = Calibration(tmp_path / "c.json")
    ok, msg = cal.calibrate_from_frame(scene.render(), S.layout)
    assert ok, msg
    H = sim_homography(S.layout, S.vision)
    for u, v in ((100, 100), (480, 360), (900, 650)):
        p = H @ np.array([u, v, 1.0])
        x, y = cal.px_to_table(u, v)
        assert math.hypot(x - p[0] / p[2], y - p[1] / p[2]) < 3.0
    assert (tmp_path / "c.json").exists()


def test_sim_switch_levels():
    scene = SimScene(K, S.layout, S.vision)
    scene.install("push_button", 33)
    assert scene.level(33) == 1
    scene.press_switch()
    assert scene.level(33) == 0 and scene.level(32) == 1
    time.sleep(0.65)
    assert scene.level(33) == 1


def test_gpt_curated_pins_accept_dict_or_list():
    # GPT has returned pins both as {"switch": 33, "led": 26} and as a bare list in role order.
    for pins in ({"switch": 33, "led": 26}, [33, 26], ["33", "26"]):
        plan, question = plan_from_gpt({"curated": "switch_led", "pins": pins})
        assert question is None and plan.pins == {"switch": 33, "led": 26}
    plan, _ = plan_from_gpt({"curated": "switch_led", "pins": "32 and 25"})  # unusable -> defaults
    assert plan.pins == {"switch": 32, "led": 25}
