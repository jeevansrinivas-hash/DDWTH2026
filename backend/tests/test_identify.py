"""Two-stage detection: a fast GPU detector finds objects, the vision model names them (with exact models)."""
import asyncio
import json
from types import SimpleNamespace

import numpy as np

from jarvis.vision.detector import IdentifyingDetector
from jarvis.vision.types import Detection


class _Log:
    def __init__(self):
        self.entries = []

    def add(self, kind, msg, **_):
        self.entries.append((kind, msg))


class AllBatteries:
    """Like YOLO-World on that bench: finds the objects, calls every one a battery."""
    name = "yolo-world"
    hands_available = False
    boxes = [(100, 100, 300, 180), (500, 300, 560, 360), (800, 500, 830, 520)]

    async def detect(self, frame):
        return [Detection("battery", 0.4, b) for b in self.boxes], []


def _client(replies, calls):
    async def create(**kw):
        calls.append(kw)
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(r)))])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def _make(monkeypatch, replies, calls):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    log = _Log()
    det = IdentifyingDetector(AllBatteries(), "vision-model", log, settle_s=0.0, min_gap_s=0.0)
    det.client = _client(replies, calls)
    return det, log


def test_names_each_object_once_with_its_model(monkeypatch):
    calls = []
    det, log = _make(monkeypatch, [{"items": [
        {"n": 1, "part_class": "lcd_display", "model": "1602 LCD with I2C backpack", "markings": "1602A",
         "confidence": 0.93},
        {"n": 2, "part_class": "LED", "model": "", "markings": "", "confidence": 0.8},
        {"n": 3, "part_class": "none", "model": "", "markings": "", "confidence": 0.9},
    ]}], calls)
    frame = np.zeros((720, 1280, 3), np.uint8)

    async def go():
        first, _ = await det.detect(frame)  # not identified yet: shown as pending, low confidence
        assert {d.cls for d in first} == {"unidentified"} and max(d.conf for d in first) <= 0.3
        await asyncio.sleep(0.05)
        for _ in range(3):
            out, _ = await det.detect(frame)
            await asyncio.sleep(0.01)
        return out

    out = asyncio.run(go())
    assert len(calls) == 1  # one request for all three, not one per frame
    sheet_url = calls[0]["messages"][1]["content"][1]["image_url"]["url"]
    assert sheet_url.startswith("data:image/jpeg;base64,")
    got = {d.cls: d for d in out}
    assert set(got) == {"lcd_display", "led"}  # "none" (not a part) is hidden; no more "battery"
    assert got["lcd_display"].detail == "1602 LCD with I2C backpack" and got["lcd_display"].conf == 0.93
    assert any("AI identified: lcd display (1602 LCD with I2C backpack)" in m for _, m in log.entries)


def test_contact_sheet_numbers_and_upscales_small_parts(monkeypatch):
    det, _ = _make(monkeypatch, [], [])
    frame = np.random.default_rng(0).integers(0, 255, (1080, 1920, 3), np.uint8)
    sheet = det.contact_sheet(frame, [(10, 10, 40, 30), (1800, 1000, 1915, 1075), (500, 500, 900, 700)])
    assert sheet.shape == (320, 3 * 320, 3)


def test_retries_then_falls_back_when_the_model_fails(monkeypatch):
    calls = []
    det, log = _make(monkeypatch, [RuntimeError("timeout")] * 3, calls)
    frame = np.zeros((720, 1280, 3), np.uint8)

    async def go():
        out = []
        for _ in range(12):
            out, _ = await det.detect(frame)
            await asyncio.sleep(0.01)
        return out

    out = asyncio.run(go())
    assert len(calls) == 3
    assert {d.cls for d in out} == {"battery"} and all(d.detail == "not confirmed" and d.conf <= 0.5 for d in out)
    assert any("identification failed" in m for _, m in log.entries)
