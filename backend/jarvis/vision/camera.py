"""Frame sources. Both expose latest() -> (frame | None, timestamp)."""
from __future__ import annotations

import asyncio
import os
import threading
import time

import cv2
import numpy as np


class OpenCVCamera:
    name = "opencv"

    def __init__(self, index: int, width: int = 1920, height: int = 1080) -> None:
        self.index, self.width, self.height = index, width, height
        self.frame: np.ndarray | None = None
        self.ts = 0.0
        self.error: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    async def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="camera")
        self._thread.start()

    def _run(self) -> None:
        backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
        cap = cv2.VideoCapture(self.index, backend)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        if not cap.isOpened():
            self.error = f"Camera {self.index} could not be opened"
            return
        while not self._stop.is_set():
            ok, f = cap.read()
            if not ok:
                self.error = "Camera read failed"
                time.sleep(0.05)
                continue
            self.error = None
            with self._lock:
                self.frame, self.ts = f, time.time()
        cap.release()

    def latest(self) -> tuple[np.ndarray | None, float]:
        with self._lock:
            return self.frame, self.ts

    async def stop(self) -> None:
        self._stop.set()


class SimCamera:
    name = "sim"

    def __init__(self, scene, fps: float = 15.0) -> None:
        self.scene, self.fps = scene, fps
        self.frame: np.ndarray | None = None
        self.ts = 0.0
        self.error: str | None = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while True:
            self.frame, self.ts = self.scene.render(), time.time()
            await asyncio.sleep(1 / self.fps)

    def latest(self) -> tuple[np.ndarray | None, float]:
        return self.frame, self.ts

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
