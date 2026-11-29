"""Frame sources. Both expose latest() -> (frame | None, timestamp)."""
from __future__ import annotations

import asyncio
import os
import threading
import time

# Media Foundation cameras (Iriun, most built-in webcams) open in a second instead of ~30 s without this.
os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")

import cv2  # noqa: E402
import numpy as np  # noqa: E402


# "auto" tries these indexes in order. A plugged-in USB webcam is usually 1 on a laptop (0 is the built-in one).
AUTO_INDEXES = (1, 0, 2, 3)


DSHOW_BASE, MSMF_BASE = 700, 1400  # OpenCV encodes the driver in the index: 700 + n is DirectShow camera n


def list_cameras() -> list[tuple[int, str]]:
    """(OpenCV index, name) of every camera on Windows, from both camera systems. The index includes the driver
    (700 + n = DirectShow, 1400 + n = Media Foundation), so cv2.VideoCapture(index) opens exactly that camera.
    Newer virtual cameras such as Iriun 2.9+ only appear under Media Foundation. Elsewhere: an empty list."""
    if os.name != "nt":
        return []
    try:
        from cv2_enumerate_cameras import enumerate_cameras  # type: ignore
    except Exception:
        return []
    out: list[tuple[int, str]] = []
    for api in (cv2.CAP_DSHOW, cv2.CAP_MSMF):
        try:
            out += [(int(c.index) + int(api), str(c.name)) for c in enumerate_cameras(api)]
        except Exception:
            continue
    return out


def unique_cameras(cams: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """One entry per camera name (the first driver that lists it), for the camera picker."""
    seen, out = set(), []
    for i, n in cams:
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append((i, n))
    return out


def parse_camera_setting(value: str | int, cameras: list[tuple[int, str]] | None = None) -> tuple[list[int], str]:
    """Camera setting -> (indexes to try, note).
    'auto' -> the auto order; '0', '1', ... -> that index; any other text -> the camera whose name contains it,
    e.g. 'iriun' for the Iriun phone webcam. An unknown name falls back to auto."""
    v = str(value).strip().lower()
    if v.isdigit():
        return [int(v)], ""
    cams = list_cameras() if cameras is None else cameras
    if v in ("auto", "webcam", ""):  # the Iriun phone webcam first, if it's installed
        iriun = [i for i, n in cams if "iriun" in n.lower()]
        return iriun + [i for i in AUTO_INDEXES if i not in iriun], ""
    hits = [i for i, n in cams if v in n.lower()]
    if hits:
        return hits, ""
    names = ", ".join(n for _, n in unique_cameras(cams)) or "none listed"
    return list(AUTO_INDEXES), f"No camera named '{value}' (cameras: {names}). Using the first one that works."


class OpenCVCamera:
    name = "opencv"

    def __init__(self, index: int | str, width: int = 1920, height: int = 1080, log=None) -> None:
        self.names = dict(list_cameras())
        self.candidates, self.note = parse_camera_setting(index, list(self.names.items()))
        self.index: int | None = self.candidates[0] if len(self.candidates) == 1 else None
        self.width, self.height, self.log = width, height, log
        self.frame: np.ndarray | None = None
        self.ts = 0.0
        self.error: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._thread = threading.Thread(target=self._run, daemon=True, name="camera")
        self._thread.start()

    def _log(self, kind: str, msg: str) -> None:
        """The camera runs in its own thread, so hand log messages to the event loop."""
        if self.log is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self.log.add, kind, msg)

    def _open(self, index: int):
        """Open one camera. Returns a capture that has delivered a frame, or None.
        Plain numbers (0, 1, ...) try each Windows driver in turn; driver-encoded indexes (700+, 1400+) open
        exactly that camera."""
        if index >= DSHOW_BASE or os.name != "nt":
            attempts = [(index, cv2.CAP_ANY)]
        else:
            attempts = [(index, cv2.CAP_DSHOW), (index, cv2.CAP_MSMF)]
        for idx, be in attempts:
            cap = cv2.VideoCapture(idx, be)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))  # full frame rate on USB webcams
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                for _ in range(10):  # virtual cameras can take a moment to deliver the first frame
                    ok, f = cap.read()
                    if ok and f is not None and f.size:
                        return cap
                    time.sleep(0.1)
            cap.release()
        return None

    @property
    def label(self) -> str:
        name = self.names.get(self.index) if self.index is not None else None
        return name if name else f"camera {self.index}"

    def _run(self) -> None:
        if self.note:
            self._log("error", self.note)
        cap = None
        for i in self.candidates:
            cap = self._open(i)
            if cap is not None:
                self.index = i
                break
        if cap is None:
            tried = ", ".join(str(i) for i in self.candidates)
            self.error = (f"No camera found (tried index {tried}). Check the webcam is plugged in and not open "
                          f"in another app, or set JARVIS_CAMERA to its number.")
            self._log("error", self.error)
            return
        h, w = cap.get(cv2.CAP_PROP_FRAME_HEIGHT), cap.get(cv2.CAP_PROP_FRAME_WIDTH)
        self._log("info", f"Camera {self.label} opened at {int(w)}x{int(h)}.")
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
        if self._thread is not None:  # let the driver release the device before anything reopens it
            await asyncio.to_thread(self._thread.join, 3.0)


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
