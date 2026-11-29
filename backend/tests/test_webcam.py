"""Webcam setting parsing and the vision-model part detector (no network: the model client is faked)."""
import asyncio
import json
from types import SimpleNamespace

import numpy as np

from jarvis.vision.camera import AUTO_INDEXES, parse_camera_setting, unique_cameras
from jarvis.vision.detector import GptVisionDetector, NullDetector, make_detector, parse_gpt_parts


class _Log:
    def __init__(self):
        self.entries = []

    def add(self, kind, msg, **_):
        self.entries.append((kind, msg))


def test_camera_setting():
    # what this laptop reported: Iriun 2.9 is only on Media Foundation (1400 + n), not DirectShow (700 + n)
    cams = [(700, "Integrated Camera"), (701, "Meta Quest 3"), (705, "OBS Virtual Camera"),
            (1400, "Integrated Camera"), (1401, "Iriun Webcam")]
    assert parse_camera_setting("iriun", cams) == ([1401], "")
    assert parse_camera_setting("auto", cams)[0][0] == 1401  # Iriun first
    assert parse_camera_setting("auto", [])[0] == list(AUTO_INDEXES)
    assert parse_camera_setting("1", cams) == ([1], "")
    assert parse_camera_setting("1401", cams) == ([1401], "")
    idx, note = parse_camera_setting("droidcam", cams)
    assert idx == list(AUTO_INDEXES) and "Iriun Webcam" in note and note.count("Integrated Camera") == 1
    assert unique_cameras(cams) == [(700, "Integrated Camera"), (701, "Meta Quest 3"), (705, "OBS Virtual Camera"),
                                    (1401, "Iriun Webcam")]


def test_camera_label(monkeypatch):
    import jarvis.vision.camera as cam
    monkeypatch.setattr(cam, "list_cameras", lambda: [(700, "Integrated Camera"), (1401, "Iriun Webcam")])
    c = cam.OpenCVCamera("iriun")
    assert c.candidates == [1401] and c.index == 1401 and c.label == "Iriun Webcam"
    assert cam.OpenCVCamera("auto").label == "camera None"


def test_parse_gpt_parts():
    data = {"parts": [
        {"cls": "led", "label": "red LED", "confidence": 0.9, "box": [100, 200, 150, 260]},
        {"cls": "other", "label": "SG90 servo", "confidence": 0.8, "box": [500, 500, 400, 700]},  # swapped x
        {"cls": "resistor", "confidence": 0.1, "box": [0, 0, 10, 10]},  # too unsure
        {"cls": "led", "box": "bad"},  # malformed
        "junk",
    ]}
    d = parse_gpt_parts(data, 1000, 500)
    assert [x.cls for x in d] == ["led", "sg90_servo"]
    assert d[0].bbox == (100.0, 100.0, 150.0, 130.0)
    assert d[1].bbox[0] < d[1].bbox[2]
    assert parse_gpt_parts({}, 10, 10) == [] and parse_gpt_parts([], 10, 10) == []


def test_auto_detector_choice(monkeypatch, tmp_path):
    import jarvis.vision.detector as D
    monkeypatch.setattr(D, "_ultralytics_available", lambda: False)
    log = _Log()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert isinstance(make_detector("auto", "auto", str(tmp_path / "none.pt"), None, log), NullDetector)
    assert any("OPENAI_API_KEY" in m for _, m in log.entries)
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    assert isinstance(make_detector("auto", "auto", str(tmp_path / "none.pt"), None, log), GptVisionDetector)


def test_gpt_detector_caches_results(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    log = _Log()
    det = GptVisionDetector("fake-model", log, interval=1.0)
    calls = []

    async def create(**kw):
        calls.append(kw)
        body = {"parts": [{"cls": "led", "label": "LED", "confidence": 0.95, "box": [0, 0, 500, 500]}]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(body)))])

    det.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    frame = np.zeros((480, 640, 3), np.uint8)

    async def go():
        first, hands = await det.detect(frame)  # starts a request, nothing known yet
        await asyncio.sleep(0.05)
        again, _ = await det.detect(frame)  # cached answer, no second request inside the interval
        return first, hands, again

    first, hands, again = asyncio.run(go())
    assert first == [] and hands == []
    assert len(calls) == 1
    assert [d.cls for d in again] == ["led"] and again[0].bbox == (0.0, 0.0, 320.0, 240.0)
    assert any("Vision model sees: led" in m for _, m in log.entries)
