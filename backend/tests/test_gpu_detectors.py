"""Detector choice and the GPU YOLO / YOLO-World wrappers, with a fake ultralytics (no torch needed)."""
import asyncio
import sys
import types
from types import SimpleNamespace

import numpy as np

from jarvis.vision import detector as D


class _Log:
    def __init__(self):
        self.entries = []

    def add(self, kind, msg, **_):
        self.entries.append((kind, msg))


class _Box:
    def __init__(self, cls, conf, xyxy):
        self.cls, self.conf = cls, conf
        self.xyxy = [SimpleNamespace(tolist=lambda xyxy=xyxy: list(xyxy))]


class FakeYOLO:
    made = []

    def __init__(self, weights):
        self.weights, self.classes, self.calls = weights, None, []
        FakeYOLO.made.append(self)

    def set_classes(self, classes):
        self.classes = classes

    def predict(self, frame, **kw):
        self.calls.append(kw)
        names = {0: "led", 1: "resistor"}
        return [SimpleNamespace(names=names, boxes=[_Box(1, 0.8, (10, 20, 30, 40))])]


def _fake_ultralytics(monkeypatch):
    mod = types.ModuleType("ultralytics")
    mod.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", mod)
    monkeypatch.setattr(D, "gpu_device", lambda: ("cuda:0", "NVIDIA GeForce RTX Test"))


def test_trained_yolo_runs_on_gpu(monkeypatch, tmp_path):
    _fake_ultralytics(monkeypatch)
    w = tmp_path / "parts.pt"
    w.write_bytes(b"x")
    log = _Log()
    det = D.make_detector("auto", "auto", str(w), None, log)
    assert isinstance(det, D.YoloDetector) and not isinstance(det, D.YoloWorldDetector)
    dets, hands = asyncio.run(det.detect(np.zeros((100, 100, 3), np.uint8)))
    assert [d.cls for d in dets] == ["resistor"] and dets[0].bbox == (10.0, 20.0, 30.0, 40.0)
    assert FakeYOLO.made[-1].calls[-1]["device"] == "cuda:0"
    assert any("GPU (NVIDIA GeForce RTX Test)" in m for _, m in log.entries)


def test_world_used_when_no_trained_model(monkeypatch, tmp_path):
    _fake_ultralytics(monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    det = D.make_detector("auto", "iriun", str(tmp_path / "none.pt"), None, _Log(), world_extra="fan, LCD screen")
    assert isinstance(det, D.YoloWorldDetector)
    m = FakeYOLO.made[-1]
    assert "servo motor" in m.classes and "fan" in m.classes and "LCD screen" in m.classes
    dets, _ = asyncio.run(det.detect(np.zeros((100, 100, 3), np.uint8)))
    assert dets[0].cls == det.classes[1]  # world class ids map back to our part names


def test_falls_back_to_online_model_when_world_fails(monkeypatch, tmp_path):
    _fake_ultralytics(monkeypatch)

    class Broken(FakeYOLO):
        def set_classes(self, classes):
            raise RuntimeError("CLIP download failed")

    sys.modules["ultralytics"].YOLO = Broken
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    log = _Log()
    det = D.make_detector("auto", "auto", str(tmp_path / "none.pt"), None, log)
    assert isinstance(det, D.GptVisionDetector)
    assert any("YOLO-World unavailable: CLIP download failed" in m for _, m in log.entries)


def test_nothing_available(monkeypatch, tmp_path):
    monkeypatch.setattr(D, "_ultralytics_available", lambda: False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    log = _Log()
    assert isinstance(D.make_detector("auto", "auto", str(tmp_path / "x.pt"), None, log), D.NullDetector)
    assert any("No detector available" in m for _, m in log.entries)
