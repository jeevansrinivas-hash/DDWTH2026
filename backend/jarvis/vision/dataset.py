"""Training photos for your own YOLO detector, saved from the live camera.

Each photo is dataset/images/<id>.jpg with dataset/labels/<id>.json beside it:
    {"w": 1920, "h": 1080, "source": "gpt", "parts": [{"cls": "led", "box": [x1, y1, x2, y2]}, ...]}
Boxes are in image pixels and class names are kept as words, so new part types can be added at any time.
tools/train_detector.py turns this into a YOLO dataset (numbered classes, train/val split) and trains.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from .types import Detection


class TrainingData:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.images = root / "images"
        self.labels = root / "labels"
        self._stats: dict | None = None  # cached: the app shows these on every state update

    def _ids(self) -> list[str]:
        if not self.labels.exists():
            return []
        return sorted(p.stem for p in self.labels.glob("*.json") if (self.images / f"{p.stem}.jpg").exists())

    def save(self, frame: np.ndarray, dets: list[Detection], source: str) -> str:
        self.images.mkdir(parents=True, exist_ok=True)
        self.labels.mkdir(parents=True, exist_ok=True)
        pid = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        h, w = frame.shape[:2]
        cv2.imwrite(str(self.images / f"{pid}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        parts = [{"cls": d.cls, "box": [round(float(v), 1) for v in d.bbox]} for d in dets]
        (self.labels / f"{pid}.json").write_text(
            json.dumps({"w": w, "h": h, "source": source, "parts": parts}, indent=1), encoding="utf-8")
        self._stats = None
        return pid

    def undo_last(self) -> str | None:
        ids = self._ids()
        if not ids:
            return None
        pid = ids[-1]
        for p in (self.images / f"{pid}.jpg", self.labels / f"{pid}.json"):
            p.unlink(missing_ok=True)
        self._stats = None
        return pid

    def load(self, pid: str) -> dict:
        return json.loads((self.labels / f"{pid}.json").read_text(encoding="utf-8"))

    def stats(self) -> dict:
        if self._stats is None:
            self._stats = self._count()
        return self._stats

    def _count(self) -> dict:
        ids = self._ids()
        counts: Counter = Counter()
        for pid in ids:
            try:
                counts.update(p["cls"] for p in self.load(pid)["parts"])
            except (OSError, ValueError, KeyError):
                continue
        return {"photos": len(ids), "parts": dict(counts.most_common()), "last": ids[-1] if ids else None,
                "folder": str(self.root)}

    def preview(self, pid: str | None = None, max_side: int = 960) -> bytes | None:
        """The photo with its saved boxes drawn on, as JPEG bytes, so mistakes are easy to spot."""
        pid = pid or (self._ids() or [None])[-1]
        if pid is None:
            return None
        img = cv2.imread(str(self.images / f"{pid}.jpg"))
        if img is None:
            return None
        s = min(1.0, max_side / max(img.shape[:2]))
        if s < 1:
            img = cv2.resize(img, (int(img.shape[1] * s), int(img.shape[0] * s)))
        for p in self.load(pid)["parts"]:
            x1, y1, x2, y2 = (int(v * s) for v in p["box"])
            cv2.rectangle(img, (x1, y1), (x2, y2), (238, 211, 34), 2)
            cv2.putText(img, p["cls"], (x1, max(12, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (238, 211, 34), 1)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return buf.tobytes() if ok else None
