"""Camera-to-table homography (ArUco markers) and camera-to-arm joint offsets."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from ..config import Layout, VisionCfg

ARUCO_DICT = cv2.aruco.DICT_4X4_50


def sim_homography(layout: Layout, vcfg: VisionCfg) -> np.ndarray:
    """Image px -> table mm for the simulated top-down camera."""
    s = vcfg.px_per_mm
    x0, y1 = layout.table_x[0], layout.table_y[1]
    return np.array([[1 / s, 0, x0], [0, -1 / s, y1], [0, 0, 1]], dtype=float)


def detect_markers(frame: np.ndarray) -> dict[int, tuple[float, float]]:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(ARUCO_DICT), cv2.aruco.DetectorParameters())
    corners, ids, _ = det.detectMarkers(gray)
    out: dict[int, tuple[float, float]] = {}
    if ids is not None:
        for c, i in zip(corners, ids.flatten()):
            pts = c.reshape(4, 2)
            out[int(i)] = (float(pts[:, 0].mean()), float(pts[:, 1].mean()))
    return out


class Calibration:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.H: np.ndarray | None = None
        self.Hinv: np.ndarray | None = None
        self.source = "none"  # none | sim | file
        self.ref_px: dict[int, tuple[float, float]] = {}
        self.joint_offsets = [0.0, 0.0, 0.0, 0.0]
        self.arm_samples: list[dict] = []
        self.load()

    # ---- homography -------------------------------------------------------
    def set_homography(self, H: np.ndarray, source: str, ref_px: dict | None = None) -> None:
        self.H = np.asarray(H, dtype=float)
        self.Hinv = np.linalg.inv(self.H)
        self.source = source
        self.ref_px = dict(ref_px or {})

    @property
    def ok(self) -> bool:
        return self.H is not None

    def px_to_table(self, u: float, v: float) -> tuple[float, float]:
        if self.H is None:
            return u, v
        p = self.H @ np.array([u, v, 1.0])
        return float(p[0] / p[2]), float(p[1] / p[2])

    def table_to_px(self, x: float, y: float) -> tuple[float, float]:
        if self.Hinv is None:
            return x, y
        p = self.Hinv @ np.array([x, y, 1.0])
        return float(p[0] / p[2]), float(p[1] / p[2])

    def calibrate_from_frame(self, frame: np.ndarray, layout: Layout, persist: bool = True) -> tuple[bool, str]:
        found = detect_markers(frame)
        ids = [i for i in layout.markers if i in found]
        if len(ids) < 4:
            return False, f"Found markers {sorted(found)}; need all of {sorted(layout.markers)}."
        img = np.array([found[i] for i in ids], dtype=np.float32)
        tab = np.array([layout.markers[i] for i in ids], dtype=np.float32)
        H, _ = cv2.findHomography(img, tab)
        if H is None:
            return False, "Homography failed (markers collinear?)."
        self.set_homography(H, "file" if persist else "sim", {i: found[i] for i in ids})
        err = max(np.hypot(*(np.array(self.px_to_table(*found[i])) - np.array(layout.markers[i]))) for i in ids)
        if persist:
            self.save()
        return True, f"Table calibrated from {len(ids)} markers (max error {err:.1f} mm)."

    def drift(self, frame: np.ndarray) -> float | None:
        """Largest marker displacement (px) since calibration, or None if markers not visible."""
        if not self.ref_px:
            return None
        found = detect_markers(frame)
        d = [np.hypot(found[i][0] - p[0], found[i][1] - p[1]) for i, p in self.ref_px.items() if i in found]
        return float(max(d)) if d else None

    # ---- arm offsets ------------------------------------------------------
    def record_arm_sample(self, nominal: list[float], corrected: list[float]) -> None:
        self.arm_samples.append({"nominal": list(nominal), "corrected": list(corrected)})

    def fit_arm_offsets(self) -> list[float]:
        """Least-squares constant offset per joint = mean(corrected - nominal) over recorded samples."""
        if not self.arm_samples:
            return self.joint_offsets
        diffs = np.array([[c - n for n, c in zip(s["nominal"], s["corrected"])] for s in self.arm_samples])
        fitted = diffs.mean(axis=0)
        self.joint_offsets = [round(float(self.joint_offsets[k] + fitted[k]), 2) if k < 2 else
                              self.joint_offsets[k] for k in range(4)]
        self.arm_samples.clear()
        self.save()
        return self.joint_offsets

    # ---- persistence ------------------------------------------------------
    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"joint_offsets": self.joint_offsets}
        if self.source == "file" and self.H is not None:
            data["H"] = self.H.tolist()
            data["ref_px"] = {str(k): v for k, v in self.ref_px.items()}
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.joint_offsets = [float(v) for v in data.get("joint_offsets", self.joint_offsets)]
        if "H" in data:
            self.set_homography(np.array(data["H"]), "file",
                                {int(k): tuple(v) for k, v in data.get("ref_px", {}).items()})
