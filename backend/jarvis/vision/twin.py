"""Digital twin: the Prototype 3 simulation view, fed by the real camera.

The table, the parts and the arm are drawn top-down in the simulator's style, but every part comes from the live
camera (its real position in mm, its name and model), and the arm is the one acting on the bench (the virtual arm
when no physical arm is connected). It updates continuously, so moving a part on the real table moves it here.
"""
from __future__ import annotations

import math
import time
import zlib
from dataclasses import dataclass, field

import cv2
import numpy as np

from ..catalog import PARTS, name_of
from .sim_scene import SimScene

BG, GRID, GRID_MAJOR = (58, 62, 56), (66, 70, 64), (80, 92, 78)
TEXT, DIM = (225, 230, 225), (150, 160, 150)


@dataclass
class TwinPart:
    cls: str
    x: float
    y: float
    w: float = 20.0  # mm, measured from the camera box
    h: float = 14.0
    detail: str = ""
    pending: bool = False
    selected: bool = False
    sid: int | None = None  # id in a captured simulation


@dataclass
class TwinState:
    table_x: tuple[float, float]
    table_y: tuple[float, float]
    build_zone: tuple[float, float, float, float]
    handoff: tuple[float, float]
    calibrated: bool
    parts: list[TwinPart] = field(default_factory=list)
    hands: list[tuple[float, float]] = field(default_factory=list)
    spots: list[dict] = field(default_factory=list)
    tip: tuple[float, float, float] = (0.0, 150.0, 200.0)
    elbow: tuple[float, float, float] | None = None
    claw_open: bool = False
    holding: str | None = None
    holding_detail: str = ""
    status: str = "idle"
    virtual: bool = True
    note: str = ""
    mode: str = "live"  # live (from the camera) | sim (a captured simulation)
    caption: str = ""
    reach: tuple[float, float] | None = None  # drawn in the simulation: where the arm can reach


class TwinRenderer:
    def __init__(self, width: int = 960) -> None:
        self.width = width

    # helpers with the names SimScene's part drawing expects
    def _ip(self, x: float, y: float) -> tuple[int, int]:
        return int(round((x - self._x0) * self.s)), int(round((self._y1 - y) * self.s))

    def _mm(self, d: float) -> int:
        return max(1, int(round(d * self.s)))

    def _text(self, img, text: str, x: float, y: float, color=TEXT, scale: float = 0.42, center=True) -> None:
        u, v = self._ip(x, y)
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
        u = u - tw // 2 if center else u
        cv2.rectangle(img, (u - 3, v - th - 3), (u + tw + 3, v + 4), (30, 32, 30), -1)
        cv2.putText(img, text, (u, v), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)

    def _part(self, img, p: TwinPart) -> None:
        if p.cls in PARTS and not p.pending:
            w, h = PARTS[p.cls]["size"]
            cv2.rectangle(img, self._ip(p.x - w / 2 - 4, p.y + h / 2 + 4), self._ip(p.x + w / 2 + 4, p.y - h / 2 - 4),
                          (200, 205, 200), 1, cv2.LINE_AA)  # outline, so dark parts show on the dark table
            SimScene._draw_part(self, img, p.cls, p.x, p.y)  # the original simulator's icon
        else:
            hue = zlib.crc32(p.cls.encode()) % 180
            col = cv2.cvtColor(np.uint8([[[hue, 120, 200]]]), cv2.COLOR_HSV2BGR)[0, 0].tolist()
            if p.pending:
                col = (120, 120, 120)
            a, b = self._ip(p.x - p.w / 2, p.y + p.h / 2), self._ip(p.x + p.w / 2, p.y - p.h / 2)
            cv2.rectangle(img, a, b, col, -1)
            cv2.rectangle(img, a, b, (20, 20, 20), 1)
        if p.selected:
            pad = 9
            cv2.rectangle(img, self._ip(p.x - p.w / 2 - pad, p.y + p.h / 2 + pad),
                          self._ip(p.x + p.w / 2 + pad, p.y - p.h / 2 - pad), (60, 230, 255), 2, cv2.LINE_AA)
        label = "identifying..." if p.pending else name_of(p.cls) + (f" ({p.detail})" if p.detail else "")
        self._text(img, label[:44], p.x, p.y - max(p.h / 2, 8) - 9, DIM if p.pending else TEXT, 0.38)

    def render(self, t: TwinState) -> np.ndarray:
        (self._x0, x1), (y0, self._y1) = t.table_x, t.table_y
        self.s = self.width / max(1.0, x1 - self._x0)
        H = int(round((self._y1 - y0) * self.s))
        img = np.full((H, self.width, 3), BG, np.uint8)
        for gx in range(int(math.ceil(self._x0 / 50) * 50), int(x1) + 1, 50):
            cv2.line(img, self._ip(gx, y0), self._ip(gx, self._y1), GRID_MAJOR if gx == 0 else GRID, 1)
        for gy in range(int(math.ceil(y0 / 50) * 50), int(self._y1) + 1, 50):
            cv2.line(img, self._ip(self._x0, gy), self._ip(x1, gy), GRID_MAJOR if gy == 0 else GRID, 1)
        if not t.calibrated:
            cv2.putText(img, "Calibrate the table (camera view) to see your parts here",
                        (20, H // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.7, TEXT, 2, cv2.LINE_AA)
            return img

        bx1, by1, bx2, by2 = t.build_zone
        cv2.rectangle(img, self._ip(bx1, by2), self._ip(bx2, by1), (120, 160, 120), 1)
        cv2.putText(img, "BUILD AREA", self._ip(bx1 + 6, by2 - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                    (140, 180, 140), 1, cv2.LINE_AA)
        hx, hy = t.handoff
        cv2.circle(img, self._ip(hx, hy), self._mm(35), (80, 200, 230), 1, cv2.LINE_AA)
        self._text(img, "HAND-OFF", hx, hy - 48, (120, 220, 240), 0.4)
        for sp in t.spots:
            cv2.circle(img, self._ip(sp["x"], sp["y"]), 5, (180, 110, 240), -1)
            self._text(img, sp["name"], sp["x"], sp["y"] - 14, (220, 170, 250), 0.38)

        for p in sorted(t.parts, key=lambda p: p.cls != "breadboard"):
            self._part(img, p)
        for x, y in t.hands:
            cv2.ellipse(img, self._ip(x, y), (self._mm(42), self._mm(58)), 0, 0, 360, (120, 150, 200), -1)
            self._text(img, "hand", x, y, (60, 60, 60), 0.4)
        self._arm(img, t)

        n = len(t.parts) + (1 if t.holding else 0)
        head = (t.caption or "LIVE from camera") + f": {n} parts" + (f"  |  {t.note}" if t.note else "")
        live = head
        cv2.rectangle(img, (0, 0), (self.width, 26), (30, 32, 30) if t.mode == "live" else (70, 45, 20), -1)
        if t.mode == "live":
            cv2.circle(img, (14, 13), 5, (60, 60, 230) if int(time.time() * 2) % 2 else (40, 40, 140), -1)
        else:
            cv2.rectangle(img, (9, 8), (19, 18), (240, 200, 120), -1)
        cv2.putText(img, live, (26, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, TEXT, 1, cv2.LINE_AA)
        arm = "Arm" + (" (simulated)" if t.mode == "sim" else " (virtual)" if t.virtual else "") + f": {t.status or 'idle'}"
        (tw, _), _ = cv2.getTextSize(arm, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
        cv2.putText(img, arm, (self.width - tw - 12, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (120, 220, 255), 1,
                    cv2.LINE_AA)
        return img

    def _arm(self, img, t: TwinState) -> None:
        tx, ty, tz = t.tip
        cv2.circle(img, self._ip(0, 0), self._mm(32), (95, 95, 100), -1)
        if t.elbow is not None:
            ex, ey, _ = t.elbow
            cv2.line(img, self._ip(0, 0), self._ip(ex, ey), (60, 170, 230), self._mm(12), cv2.LINE_AA)
            cv2.line(img, self._ip(ex, ey), self._ip(tx, ty), (80, 200, 250), self._mm(8), cv2.LINE_AA)
            cv2.circle(img, self._ip(ex, ey), self._mm(7), (40, 40, 45), -1)
        else:
            cv2.line(img, self._ip(0, 0), self._ip(tx, ty), (80, 200, 250), self._mm(10), cv2.LINE_AA)
        phi = math.atan2(tx, ty)
        jaw = self._mm(16 if t.claw_open else 7)
        for sgn in (-1, 1):
            jx = tx + sgn * jaw / self.s * math.cos(phi)
            jy = ty - sgn * jaw / self.s * math.sin(phi)
            cv2.line(img, self._ip(tx, ty), self._ip(jx, jy), (220, 220, 225), 3, cv2.LINE_AA)
        # height cue: a ring under the claw that shrinks as it gets closer to the table
        cv2.circle(img, self._ip(tx, ty), self._mm(6 + tz * 0.12), (80, 220, 250), 1, cv2.LINE_AA)
        if t.holding:
            p = TwinPart(t.holding, tx, ty, detail=t.holding_detail)
            if p.cls in PARTS:
                SimScene._draw_part(self, img, p.cls, tx, ty)
            self._text(img, f"holding: {name_of(t.holding)}", tx, ty + 30, (120, 220, 255), 0.45)
        self._text(img, f"claw {tz:.0f} mm up", tx, ty - 26, DIM, 0.35)
