"""Camera-to-table calibration and camera-to-arm joint offsets.

The table frame is in mm with the arm base at (0, 0): +x to the right and +y toward the top of the camera image
(the same convention as the simulator). A calibration is built from the four corners of the work surface in one
camera frame (the "reference frame"):

  * auto:    the corners are found by computer vision (edges / surface region), or by the vision model as a backup
  * manual:  the user clicks the four corners on the camera image
  * markers: four ArUco markers, if they happen to be on the table (most precise, optional)

The reference frame is kept. While the app runs, every new frame is matched against it (SIFT features + RANSAC
homography over the table plane), so if the camera is nudged or moved the grid, the arm base and any marked spots
stay stuck to the same physical places instead of sliding with the image.
"""
from __future__ import annotations

import json
import math
import threading
from pathlib import Path

import cv2
import numpy as np

from ..config import Layout, VisionCfg

ARUCO_DICT = cv2.aruco.DICT_4X4_50
FEATURE_SIDE = 1280  # frames are downscaled to this for feature matching
GRID_MM = 50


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


# ---- geometry helpers -----------------------------------------------------------------------------------------
def order_quad(pts) -> np.ndarray:
    """Four points in any order -> top-left, top-right, bottom-right, bottom-left (image coordinates)."""
    p = np.asarray(pts, dtype=float).reshape(4, 2)
    c = p.mean(axis=0)
    p = p[np.argsort(np.arctan2(p[:, 1] - c[1], p[:, 0] - c[0]))]  # clockwise on screen (y points down)
    return np.roll(p, -int(np.argmin(p.sum(axis=1))), axis=0)


def _apply(H: np.ndarray, pts) -> np.ndarray:
    p = np.asarray(pts, dtype=float).reshape(-1, 2)
    q = np.hstack([p, np.ones((len(p), 1))]) @ H.T
    return q[:, :2] / q[:, 2:3]


def quad_ok(q: np.ndarray, w: int, h: int, min_frac: float = 0.04) -> bool:
    """A usable surface outline: convex, not tiny, no very sharp or very flat corners."""
    q = np.asarray(q, dtype=np.float32).reshape(4, 2)
    if not cv2.isContourConvex(q.reshape(-1, 1, 2)):
        return False
    if cv2.contourArea(q) < min_frac * w * h:
        return False
    for i in range(4):
        a, b, c = q[i - 1], q[i], q[(i + 1) % 4]
        v1, v2 = a - b, c - b
        cos = float(np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9))
        if not 25 <= math.degrees(math.acos(max(-1.0, min(1.0, cos)))) <= 155:
            return False
    return True


def _to_quad(contour) -> np.ndarray | None:
    hull = cv2.convexHull(contour)
    peri = cv2.arcLength(hull, True)
    for f in (0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.07, 0.09):
        a = cv2.approxPolyDP(hull, f * peri, True)
        if len(a) == 4:
            return a.reshape(4, 2).astype(float)
        if len(a) < 4:
            return None
    return None


def _refine_quad(gray: np.ndarray, q: np.ndarray, band: float = 10.0) -> np.ndarray:
    """Snap each side of a rough quad onto the real edge: fit a line to the edge pixels near that side (full
    resolution), then intersect neighbouring lines. Keeps the rough corner if a side has too little support."""
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 30, 90)
    ys, xs = np.nonzero(edges)
    pts = np.stack([xs, ys], axis=1).astype(np.float64)
    lines = []
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]
        d = b - a
        L = float(np.hypot(*d))
        n = np.array([-d[1], d[0]]) / (L + 1e-9)
        t = ((pts - a) @ d) / (L * L + 1e-9)
        dist = np.abs((pts - a) @ n)
        sel = pts[(t > 0.12) & (t < 0.88) & (dist < band)]
        if len(sel) < 0.3 * L:
            lines.append(None)
            continue
        vx, vy, x0, y0 = cv2.fitLine(sel.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0]), np.array([vx, vy])))
    out = q.copy()
    for i in range(4):  # corner i joins side i-1 (into it) and side i (out of it)
        l1, l2 = lines[i - 1], lines[i]
        if l1 is None or l2 is None:
            continue
        A = np.array([l1[1], -l2[1]]).T
        if abs(np.linalg.det(A)) < 1e-6:
            continue
        t1, _ = np.linalg.solve(A, l2[0] - l1[0])
        p = l1[0] + t1 * l1[1]
        if np.hypot(*(p - q[i])) < 4 * band:
            out[i] = p
    return out


def find_surface_quad(frame: np.ndarray, min_frac: float = 0.12) -> tuple[np.ndarray | None, str]:
    """Find the table / mat / board the parts sit on, as four corners in image px (TL, TR, BR, BL).

    Two independent cues are tried and the most rectangle-like large outline wins:
      1. strong edges (the table's border against the floor or wall),
      2. the colour region that grows outward from the middle of the image (the table surface itself).
    Returns (None, reason) if no surface with all four corners inside the image is found."""
    H0, W0 = frame.shape[:2]
    s = min(1.0, 640.0 / max(H0, W0))
    small = cv2.resize(frame, (int(W0 * s), int(H0 * s)), interpolation=cv2.INTER_AREA) if s < 1 else frame
    h, w = small.shape[:2]
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    contours: list = []

    med = float(np.median(gray))
    edges = cv2.Canny(gray, int(max(10, 0.5 * med)), int(min(255, max(40, 1.2 * med))))
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
    contours += list(cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0])

    lab = cv2.cvtColor(cv2.GaussianBlur(small, (9, 9), 0), cv2.COLOR_BGR2LAB)
    k = max(9, (min(h, w) // 25) | 1)
    for fx, fy in ((0.5, 0.5), (0.5, 0.72), (0.3, 0.6), (0.7, 0.6), (0.5, 0.3)):
        mask = np.zeros((h + 2, w + 2), np.uint8)
        cv2.floodFill(lab.copy(), mask, (int(fx * w), int(fy * h)), 0, (10, 5, 5), (10, 5, 5),
                      4 | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE | (255 << 8))
        region = cv2.morphologyEx(mask[1:-1, 1:-1], cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
        contours += list(cv2.findContours(region, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0])

    best, best_score, clipped_seen = None, 0.0, False
    margin = 0.008 * max(w, h)
    for c in contours:
        area = cv2.contourArea(cv2.convexHull(c))
        if area < min_frac * w * h or area > 0.985 * w * h:
            continue
        q = _to_quad(c)
        if q is None or not quad_ok(q, w, h, min_frac):
            continue
        clipped = bool(np.any((q[:, 0] < margin) | (q[:, 0] > w - 1 - margin) |
                              (q[:, 1] < margin) | (q[:, 1] > h - 1 - margin)))
        if clipped:
            clipped_seen = True
            continue
        fill = area / max(1.0, cv2.contourArea(q.astype(np.float32)))  # how well 4 corners describe the shape
        if fill > 1.08:
            continue
        score = (area / (w * h)) * min(fill, 1.0) ** 2
        if score > best_score:
            best, best_score = q, score
    if best is None:
        why = ("The table edges run out of the camera view. Move the phone back so all four corners are visible, "
               "or click the corners yourself.") if clipped_seen else \
              "Couldn't see a clear table outline. Try more light or a plainer background, or click the corners."
        return None, why
    best = _refine_quad(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), order_quad(best / s))
    return best, f"Found the table outline (score {best_score:.2f})."


class _Features:
    """SIFT keypoints of a frame, downscaled to FEATURE_SIDE. `scale` maps full px -> feature px."""

    def __init__(self, frame: np.ndarray, quad: np.ndarray | None = None) -> None:
        h, w = frame.shape[:2]
        self.scale = min(1.0, FEATURE_SIDE / max(h, w))
        img = cv2.resize(frame, (int(w * self.scale), int(h * self.scale)), interpolation=cv2.INTER_AREA) \
            if self.scale < 1 else frame
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)  # helps plain, low-contrast tables
        mask = None
        if quad is not None:  # features on (and just around) the table plane
            mask = np.zeros(gray.shape, np.uint8)
            q = np.asarray(quad, float) * self.scale
            c = q.mean(axis=0)
            cv2.fillConvexPoly(mask, ((q - c) * 1.3 + c).astype(np.int32), 255)
        self.kp, self.des = cv2.SIFT_create(nfeatures=2500).detectAndCompute(gray, mask)

    def __len__(self) -> int:
        return 0 if self.des is None else len(self.des)


class Calibration:
    MIN_INLIERS = 25

    def __init__(self, path: Path, layout: Layout | None = None) -> None:
        self.path = path
        self.ref_path = path.with_name(path.stem + "_ref.jpg")
        L = layout or Layout()
        self.default_size = (L.table_x[1] - L.table_x[0], L.table_y[1] - L.table_y[0])
        self.default_base = (-L.table_x[0], L.table_y[1])  # arm base inside the surface, mm from its top-left
        self.H: np.ndarray | None = None
        self.Hinv: np.ndarray | None = None
        self.source = "none"  # none | sim | file | markers | auto | ai | manual
        self.ref_px: dict[int, tuple[float, float]] = {}
        self.joint_offsets = [0.0, 0.0, 0.0, 0.0]
        self.arm_samples: list[dict] = []
        # surface model (all pixel positions are in the reference frame)
        self.size = self.default_size  # mm along the grid's top edge, mm along its left edge
        self.quad_ref: np.ndarray | None = None  # TL, TR, BR, BL
        self.rotation = 0  # which detected corner is the grid's top-left (0-3)
        self.base_px_ref: tuple[float, float] | None = None  # clicked arm base, or None = default spot
        self.spots: list[dict] = []  # {"name", "px_ref": [u, v]}
        self.G = np.eye(3)  # current frame px -> reference frame px
        self.tracking = "off"  # off | locked | lost
        self.track_quality = 0
        self.frame_size: tuple[int, int] | None = None
        self._ref: _Features | None = None
        self._ref_frame: np.ndarray | None = None
        self._misses = 0
        self.grid_locked = False  # the user says the camera is fixed: never move the grid
        self._cands: list[np.ndarray] = []  # recent tracking estimates (table corners in current px)
        self._lock = threading.Lock()
        self.load()

    # ---- basic mapping ------------------------------------------------------------------------------------------
    def set_homography(self, H: np.ndarray, source: str, ref_px: dict | None = None) -> None:
        self.H = np.asarray(H, dtype=float)
        self.Hinv = np.linalg.inv(self.H)
        self.source = source
        self.ref_px = dict(ref_px or {})

    @property
    def ok(self) -> bool:
        return self.H is not None

    @property
    def usable(self) -> bool:
        """Safe for the arm to rely on: calibrated and not lost track of the table."""
        return self.H is not None and self.tracking != "lost"

    @property
    def trackable(self) -> bool:
        return self.quad_ref is not None and self._ref is not None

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

    # ---- surface model ----------------------------------------------------------------------------------------
    def _surface_H(self) -> np.ndarray:
        """Reference px -> surface mm (u along the grid's top edge, v down its left edge)."""
        W, D = self.size
        src = np.roll(self.quad_ref, -self.rotation, axis=0).astype(np.float32)
        dst = np.array([[0, 0], [W, 0], [W, D], [0, D]], dtype=np.float32)
        return cv2.getPerspectiveTransform(src, dst)

    def base_uv(self) -> tuple[float, float]:
        if self.base_px_ref is not None and self.quad_ref is not None:
            u, v = _apply(self._surface_H(), [self.base_px_ref])[0]
            return float(u), float(v)
        W, D = self.size
        if (round(W), round(D)) == (round(self.default_size[0]), round(self.default_size[1])):
            return self.default_base
        return W * 0.5, D * 0.75

    def extents(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """Table x and y ranges of the calibrated surface (arm base at 0, 0)."""
        W, D = self.size
        bu, bv = self.base_uv()
        return (-bu, W - bu), (bv - D, bv)

    def _compose(self) -> None:
        bu, bv = self.base_uv()
        T = np.array([[1.0, 0, -bu], [0, -1.0, bv], [0, 0, 1.0]])
        H_ref = T @ self._surface_H()
        self.H = H_ref @ self.G
        self.Hinv = np.linalg.inv(self.H)

    def _cur_to_ref(self, pts) -> np.ndarray:
        return _apply(self.G, pts)

    def _ref_to_cur(self, pts) -> np.ndarray:
        return _apply(np.linalg.inv(self.G), pts)

    def set_surface(self, frame: np.ndarray, quad_px, source: str, persist: bool = True) -> None:
        """Start a new calibration from four corners seen in `frame` (current px). Marked spots and a clicked arm
        base keep their physical place."""
        with self._lock:
            keep_spots = [(s["name"], self._ref_to_cur([s["px_ref"]])[0]) for s in self.spots] \
                if self.quad_ref is not None else []
            keep_base = self._ref_to_cur([self.base_px_ref])[0] if self.base_px_ref is not None else None
            self.quad_ref = order_quad(quad_px)
            self.rotation = 0
            self.G = np.eye(3)
            self._ref_frame = frame.copy()
            self._ref = _Features(frame, self.quad_ref)
            self.frame_size = (frame.shape[1], frame.shape[0])
            self.spots = [{"name": n, "px_ref": [float(p[0]), float(p[1])]} for n, p in keep_spots]
            self.base_px_ref = (float(keep_base[0]), float(keep_base[1])) if keep_base is not None else None
            self.source = source
            self.ref_px = {}
            self.tracking = "locked"
            self.track_quality = len(self._ref)
            self._misses = 0
            self._cands.clear()
            self._compose()
        if persist:
            self.save()

    def set_base(self, u: float, v: float) -> None:
        with self._lock:
            self.base_px_ref = tuple(float(c) for c in self._cur_to_ref([(u, v)])[0])
            self._compose()
        self.save()

    def reset_base(self) -> None:
        with self._lock:
            self.base_px_ref = None
            if self.quad_ref is not None:
                self._compose()
        self.save()

    def set_size(self, width: float, depth: float) -> None:
        with self._lock:
            self.size = (float(width), float(depth))
            if self.quad_ref is not None:
                self._compose()
        self.save()

    def rotate(self) -> None:
        """Turn the grid a quarter turn (if the arm's side of the table isn't where the app assumed)."""
        with self._lock:
            self.rotation = (self.rotation + 1) % 4
            self.size = (self.size[1], self.size[0])
            if self.quad_ref is not None:
                self._compose()
        self.save()

    def add_spot(self, u: float, v: float, name: str) -> dict:
        with self._lock:
            p = self._cur_to_ref([(u, v)])[0]
            spot = {"name": name, "px_ref": [float(p[0]), float(p[1])]}
            self.spots.append(spot)
        self.save()
        return spot

    def clear_spots(self) -> None:
        self.spots = []
        self.save()

    def spots_table(self) -> list[dict]:
        out = []
        for s in self.spots:
            u, v = (float(c) for c in self._ref_to_cur([s["px_ref"]])[0])
            x, y = self.px_to_table(u, v)
            out.append({"name": s["name"], "x": round(x), "y": round(y), "px": [round(u, 1), round(v, 1)]})
        return out

    def reset(self) -> None:
        with self._lock:
            self.H = self.Hinv = None
            self.source = "none"
            self.quad_ref = self._ref = self._ref_frame = None
            self.base_px_ref = None
            self.spots = []
            self.rotation = 0
            self.size = self.default_size
            self.G = np.eye(3)
            self.tracking = "off"
        for p in (self.path, self.ref_path):
            try:
                p.unlink()
            except OSError:
                pass
        self.save()

    # ---- markers (optional, most precise) ---------------------------------------------------------------------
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
        if not persist:  # simulator: fixed camera, no tracking needed
            self.set_homography(H, "sim", {i: found[i] for i in ids})
        else:
            Hinv = np.linalg.inv(H)
            (x0, x1), (y0, y1) = layout.table_x, layout.table_y
            corners = _apply(Hinv, [(x0, y1), (x1, y1), (x1, y0), (x0, y0)])
            self.size = (x1 - x0, y1 - y0)
            self.base_px_ref = None
            self.set_surface(frame, corners, "markers", persist=False)
            self.set_homography(H, "markers", {i: found[i] for i in ids})  # exact marker fit for the ref frame
            self.save()
        err = max(np.hypot(*(np.array(self.px_to_table(*found[i])) - np.array(layout.markers[i]))) for i in ids)
        return True, f"Table calibrated from {len(ids)} markers (max error {err:.1f} mm)."

    # ---- tracking ---------------------------------------------------------------------------------------------
    def track(self, frame: np.ndarray) -> bool:
        """Re-align to the reference frame. Returns True if the calibration or the tracking state changed."""
        if not self.trackable or self.grid_locked:
            return False
        self.frame_size = (frame.shape[1], frame.shape[0])
        cur = _Features(frame)
        before = self.tracking
        G = None
        inliers = 0
        if len(cur) >= 8 and len(self._ref) >= 8:
            pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(cur.des, self._ref.des, k=2)
            good = [m for m, *n in pairs if n and m.distance < 0.8 * n[0].distance]
            if len(good) >= self.MIN_INLIERS:
                src = np.float32([cur.kp[m.queryIdx].pt for m in good]) / cur.scale
                dst = np.float32([self._ref.kp[m.trainIdx].pt for m in good]) / self._ref.scale
                G, mask = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
                inliers = int(mask.sum()) if mask is not None else 0
        with self._lock:
            if G is None or inliers < self.MIN_INLIERS or not self._plausible(G):
                self._misses += 1
                if self._misses >= 3:
                    self.tracking = "lost"
                return self.tracking != before
            self._misses = 0
            self.tracking = "locked"
            self.track_quality = inliers
            if not self._camera_moved(G):
                return self.tracking != before
            self.G = G
            self._cands.clear()
            if self.source != "none":
                self._compose()
            return True

    def _camera_moved(self, G: np.ndarray) -> bool:
        """Only move the grid when the camera really moved, and has settled.

        Every estimate wobbles by a few pixels (glare, auto-exposure, hands and parts moving on the table), so a
        small shift never moves the grid on one estimate: it moves only when three estimates in a row agree with each
        other (the camera really was nudged and is still again). A big move is followed at once.
        """
        corners_now = _apply(np.linalg.inv(G), self.quad_ref)
        corners_old = _apply(np.linalg.inv(self.G), self.quad_ref)
        w, h = self.frame_size or (1280, 720)
        diag = math.hypot(w, h)
        shift = float(np.max(np.hypot(*(corners_now - corners_old).T)))
        self._cands = (self._cands + [corners_now])[-3:]
        if shift < 0.004 * diag:  # about 6 px on a 720p frame: jitter, the camera hasn't moved
            self._cands = self._cands[-1:]
            return False
        agree = lambda a, b, tol: float(np.max(np.hypot(*(a - b).T))) < tol * diag  # noqa: E731
        if shift >= 0.02 * diag:  # a clear move of the camera (25+ matched features agree): follow it at once
            return True
        # a small nudge: three estimates in a row must agree closely, so random wobble never counts
        return len(self._cands) >= 3 and all(agree(c, self._cands[-1], 0.0025) for c in self._cands[:-1])

    def set_locked(self, on: bool) -> None:
        with self._lock:
            self.grid_locked = bool(on)
            self._cands.clear()
            if on:
                self.tracking = "off"
        self.save()

    def _plausible(self, G: np.ndarray) -> bool:
        q = _apply(np.linalg.inv(G), self.quad_ref)
        w, h = self.frame_size or (2000, 2000)
        return bool(np.all(np.isfinite(q))) and quad_ok(q, w, h, min_frac=0.01)

    # ---- for the UI ---------------------------------------------------------------------------------------------
    def overlay(self, points: dict[str, list] | None = None) -> dict | None:
        """Everything the camera view draws, in current frame px."""
        if self.H is None or self.source == "sim":
            return None
        (x0, x1), (y0, y1) = self.extents() if self.quad_ref is not None else ((-400, 400), (-150, 450))
        lines = []
        for x in range(int(math.ceil(x0 / GRID_MM) * GRID_MM), int(x1) + 1, GRID_MM):
            lines.append([self.table_to_px(x, y0), self.table_to_px(x, y1), x == 0])
        for y in range(int(math.ceil(y0 / GRID_MM) * GRID_MM), int(y1) + 1, GRID_MM):
            lines.append([self.table_to_px(x0, y), self.table_to_px(x1, y), y == 0])
        r = lambda p: [round(float(p[0]), 1), round(float(p[1]), 1)]  # noqa: E731
        out = {
            "w": self.frame_size[0] if self.frame_size else None,
            "h": self.frame_size[1] if self.frame_size else None,
            "quad": [r(self.table_to_px(x, y)) for x, y in ((x0, y1), (x1, y1), (x1, y0), (x0, y0))],
            "grid": [[r(a), r(b), major] for a, b, major in lines],
            "base": r(self.table_to_px(0, 0)),
            "spots": self.spots_table(),
            "points": {k: [r(self.table_to_px(x, y)) for x, y in v] for k, v in (points or {}).items()},
            "hinv": [[float(v) for v in row] for row in self.Hinv],  # table mm -> image px, for drawing in 3D
        }
        return out

    def info(self) -> dict:
        bu, bv = self.base_uv() if self.quad_ref is not None else self.default_base
        return {"source": self.source if self.ok else "none", "tracking": self.tracking,
                "quality": self.track_quality, "locked": self.grid_locked, "size": [round(self.size[0]), round(self.size[1])],
                "rotation": self.rotation, "base_clicked": self.base_px_ref is not None,
                "base_from_corner": [round(bu), round(bv)], "spots": self.spots_table() if self.ok else []}

    # ---- arm offsets ------------------------------------------------------------------------------------------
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

    # ---- persistence ------------------------------------------------------------------------------------------
    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data: dict = {"joint_offsets": self.joint_offsets, "size": list(self.size), "grid_locked": self.grid_locked}
        if self.quad_ref is not None and self._ref_frame is not None and self.source not in ("none", "sim"):
            data.update({"source": self.source, "quad_ref": self.quad_ref.tolist(), "rotation": self.rotation,
                         "base_px_ref": self.base_px_ref, "spots": self.spots})
            if self.source == "markers" and self.H is not None:
                data["H_ref"] = (self.H @ np.linalg.inv(self.G)).tolist()
            cv2.imwrite(str(self.ref_path), self._ref_frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        elif self.source == "file" and self.H is not None:  # legacy marker calibration without a ref frame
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
        if "size" in data:
            self.size = tuple(float(v) for v in data["size"])
        self.grid_locked = bool(data.get("grid_locked", False))
        ref = cv2.imread(str(self.ref_path)) if self.ref_path.exists() else None
        if "quad_ref" in data and ref is not None:
            self.quad_ref = np.array(data["quad_ref"], dtype=float)
            self.rotation = int(data.get("rotation", 0)) % 4
            b = data.get("base_px_ref")
            self.base_px_ref = tuple(b) if b else None
            self.spots = list(data.get("spots", []))
            self._ref_frame = ref
            self._ref = _Features(ref, self.quad_ref)
            self.frame_size = (ref.shape[1], ref.shape[0])
            self.source = data.get("source", "manual")
            self.tracking = "off"  # confirmed on the first tracked frame
            if "H_ref" in data:
                self.set_homography(np.array(data["H_ref"]), self.source)
            else:
                self._compose()
        elif "H" in data:
            self.set_homography(np.array(data["H"]), "file",
                                {int(k): tuple(v) for k, v in data.get("ref_px", {}).items()})
