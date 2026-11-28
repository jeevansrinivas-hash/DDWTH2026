"""Part detectors. detect(frame) -> (detections, hand boxes in px)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from .types import Detection


class SimDetector:
    name = "sim"

    def __init__(self, scene) -> None:
        self.scene = scene

    async def detect(self, frame):
        return self.scene.detections()


class NullDetector:
    name = "none"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def detect(self, frame):
        return [], []


class _Hands:
    """Optional MediaPipe hand detector (legacy solutions API). Missing -> no hand boxes."""

    def __init__(self) -> None:
        self.h = None
        try:
            import mediapipe as mp  # type: ignore
            self.h = mp.solutions.hands.Hands(max_num_hands=2, min_detection_confidence=0.5)
        except Exception:
            self.h = None

    def boxes(self, frame) -> list[tuple[float, float, float, float]]:
        if self.h is None:
            return []
        import cv2
        res = self.h.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        out = []
        H, W = frame.shape[:2]
        for lm in res.multi_hand_landmarks or []:
            xs = [p.x * W for p in lm.landmark]
            ys = [p.y * H for p in lm.landmark]
            pad = 20
            out.append((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))
        return out


class YoloDetector:
    name = "yolo"

    def __init__(self, weights: str, conf: float = 0.25) -> None:
        from ultralytics import YOLO  # type: ignore  # optional dependency group "vision"
        self.model = YOLO(weights)
        self.conf = conf
        self.hands = _Hands()
        self.hands_available = self.hands.h is not None

    def _detect(self, frame):
        res = self.model.predict(frame, conf=self.conf, verbose=False)[0]
        dets = []
        for b in res.boxes:
            cls = res.names[int(b.cls)]
            x1, y1, x2, y2 = (float(v) for v in b.xyxy[0].tolist())
            dets.append(Detection(cls, float(b.conf), (x1, y1, x2, y2)))
        return dets, self.hands.boxes(frame)

    async def detect(self, frame):
        return await asyncio.to_thread(self._detect, frame)


def make_detector(kind: str, camera_kind: str, weights: str, scene, log):
    if kind == "auto":
        kind = "sim" if camera_kind == "sim" else "yolo"
    if kind == "sim":
        if scene is None:
            return NullDetector("sim detector needs the sim scene")
        return SimDetector(scene)
    if kind == "yolo":
        if not Path(weights).exists():
            log.add("error", f"YOLO weights not found at {weights}. Train with tools/train_detector.py.")
            return NullDetector("no weights")
        try:
            det = YoloDetector(weights)
            if not det.hands_available:
                log.add("error", "MediaPipe not available: hand/occlusion detection disabled.")
            return det
        except Exception as e:  # ultralytics missing or bad weights
            log.add("error", f"YOLO detector unavailable: {e}. Install with `uv sync --extra vision`.")
            return NullDetector(str(e))
    return NullDetector("disabled")
