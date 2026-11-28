"""Simulated workbench: parts, hands, arm pose and the circuit, rendered as a top-down camera image.

The sim camera, sim detector, sim arm and sim project board all share one SimScene so the full
pipeline (detection -> tracking -> verification -> arm) runs without hardware.
"""
from __future__ import annotations

import itertools
import math
import random
import time
from dataclasses import dataclass

import cv2
import numpy as np

from ..arm.kinematics import Kinematics
from ..catalog import PARTS, SWITCH_CLASSES
from ..config import Layout, VisionCfg
from .calibration import ARUCO_DICT
from .types import Detection

INSTALL_SPOTS = {
    "resistor": (-175.0, 235.0), "led": (-145.0, 238.0), "push_button": (-150.0, 295.0),
    "slide_switch": (-150.0, 295.0), "buzzer": (-130.0, 340.0), "jumper_wire": (-250.0, 340.0),
}

COLORS = {  # BGR
    "led": (40, 40, 215), "resistor": (150, 195, 225), "push_button": (35, 35, 35),
    "slide_switch": (170, 110, 40), "buzzer": (25, 25, 25), "jumper_wire": (60, 160, 240),
    "relay_module": (160, 90, 30), "esp32_board": (45, 40, 30), "breadboard": (225, 225, 220),
}


@dataclass
class SimPart:
    id: int
    cls: str
    x: float
    y: float
    state: str = "table"  # table | held | user | installed


class SimScene:
    def __init__(self, kin: Kinematics, layout: Layout, vcfg: VisionCfg, seed: int = 7) -> None:
        self.kin, self.L, self.v = kin, layout, vcfg
        self.s = vcfg.px_per_mm
        self.W, self.H = vcfg.frame_w, vcfg.frame_h
        self.rng = random.Random(seed)
        self.pads = kin.pad_positions(layout)
        self.handoff = kin.handoff_ground(layout)
        self.arm = {"phi": 50.0, "theta": -10.0, "claw": 15.0}
        side = int(layout.marker_size * self.s)
        d = cv2.aruco.getPredefinedDictionary(ARUCO_DICT)
        self._markers = {mid: cv2.cvtColor(cv2.aruco.generateImageMarker(d, mid, side), cv2.COLOR_GRAY2BGR)
                         for mid in layout.markers}
        self.miss_rate = 0.02
        self.reset()

    # ---- state -------------------------------------------------------------
    def reset(self) -> None:
        self.parts: list[SimPart] = []
        self._ids = itertools.count(1)
        self.hands: list[dict] = []
        self.outputs: dict[int, int] = {}
        self.fail_next_grip = False
        self.circuit: dict = {"switch": None, "led": None, "resistor": False}
        self._add("breadboard", -210.0, 260.0, "installed")
        self._add("esp32_board", -210.0, 275.0, "installed")
        for cls, (x, y) in zip(["resistor", "led", "push_button", "slide_switch"], self.pads):
            self._add(cls, x, y)
        for x, y in [(-330.0, 40.0), (-280.0, 70.0), (-230.0, 30.0)]:
            self._add("jumper_wire", x, y)
        self._add("buzzer", 260.0, -100.0)  # visible but outside the arm's reach

    def _add(self, cls: str, x: float, y: float, state: str = "table") -> SimPart:
        p = SimPart(next(self._ids), cls, x, y, state)
        self.parts.append(p)
        return p

    def claw_xyz(self) -> tuple[float, float, float]:
        return self.kin.tip_xyz(self.arm["phi"], self.arm["theta"])

    def _first(self, cls: str, states: tuple[str, ...]) -> SimPart | None:
        return next((p for p in self.parts if p.cls == cls and p.state in states), None)

    # ---- arm interaction ---------------------------------------------------
    def try_grip(self) -> SimPart | None:
        if any(p.state == "held" for p in self.parts):
            return None
        x, y, z = self.claw_xyz()
        if self.fail_next_grip:
            self.fail_next_grip = False
            return None
        best, best_d = None, 15.0
        for p in self.parts:
            info = PARTS.get(p.cls, {})
            if p.state != "table" or not info.get("pickable"):
                continue
            d = math.hypot(p.x - x, p.y - y)
            if d <= best_d and z <= info["grip_h"] + 15:
                best, best_d = p, d
        if best:
            best.state = "held"
        return best

    def release(self) -> None:
        x, y, z = self.claw_xyz()
        for p in self.parts:
            if p.state != "held":
                continue
            hx, hy = self.handoff
            if z > 30 and math.hypot(x - hx, y - hy) < 70:
                p.state = "user"
                self.hands.append({"x": hx, "y": hy + 30, "until": time.monotonic() + 1.5})
            else:
                p.state, p.x, p.y = "table", x, y

    # ---- user / judge actions ---------------------------------------------
    def remove_part(self, cls: str) -> bool:
        p = self._first(cls, ("table",))
        if p:
            self.parts.remove(p)
        return p is not None

    def nudge_part(self, cls: str, dx: float = 25.0, dy: float = 15.0) -> bool:
        p = self._first(cls, ("table",))
        if p:
            p.x += dx
            p.y += dy
        return p is not None

    def install(self, cls: str, pin: int | None = None) -> bool:
        p = (self._first(cls, ("user",)) or self._first(cls, ("installed",))
             or self._first(cls, ("table",)))
        if not p:
            return False
        p.state = "installed"
        p.x, p.y = INSTALL_SPOTS.get(cls, (-200.0, 350.0))
        if cls in SWITCH_CLASSES:
            prev = self.circuit["switch"]
            self.circuit["switch"] = {"cls": cls, "pin": pin if pin is not None else 32,
                                      "closed": False, "pressed_until": 0.0}
            if prev and prev["cls"] != cls:  # swapping switch types: old one goes back to the table
                old = self._first(prev["cls"], ("installed",))
                if old:
                    old.state, old.x, old.y = "table", 150.0, -60.0
        elif cls == "led":
            self.circuit["led"] = {"pin": pin if pin is not None else 25, "polarity_ok": True}
        elif cls == "resistor":
            self.circuit["resistor"] = True
        return True

    def press_switch(self) -> str:
        sw = self.circuit["switch"]
        if not sw:
            return "No switch installed."
        if sw["cls"] == "slide_switch":
            sw["closed"] = not sw["closed"]
            return f"Slide switch {'ON' if sw['closed'] else 'OFF'}."
        sw["pressed_until"] = time.monotonic() + 0.6
        return "Button pressed."

    def occlude(self, cls: str, secs: float = 3.0) -> bool:
        p = self._first(cls, ("installed", "table"))
        if not p:
            return False
        self.hands.append({"x": p.x, "y": p.y, "until": time.monotonic() + secs})
        return True

    # ---- electrical model ---------------------------------------------------
    def switch_closed(self) -> bool:
        sw = self.circuit["switch"]
        if not sw:
            return False
        if sw["cls"] == "slide_switch":
            return sw["closed"]
        return time.monotonic() < sw["pressed_until"]

    def level(self, pin: int) -> int:
        """Pin level as read with the internal pull-up enabled."""
        sw = self.circuit["switch"]
        if sw and sw["pin"] == pin and self.switch_closed():
            return 0
        if pin in self.outputs:
            return self.outputs[pin]
        return 1

    def led_lit(self) -> bool:
        led = self.circuit["led"]
        return bool(led and led["polarity_ok"] and self.outputs.get(led["pin"], 0) == 1
                    and self._first("led", ("installed",)))

    # ---- camera ----------------------------------------------------------------
    def to_px(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.L.table_x[0]) * self.s, (self.L.table_y[1] - y) * self.s

    def _ip(self, x: float, y: float) -> tuple[int, int]:
        u, v = self.to_px(x, y)
        return int(round(u)), int(round(v))

    def _mm(self, d: float) -> int:
        return max(1, int(round(d * self.s)))

    def _active_hands(self) -> list[dict]:
        now = time.monotonic()
        self.hands = [h for h in self.hands if h["until"] > now]
        return self.hands

    def _occluded(self, x: float, y: float) -> bool:
        for h in self._active_hands():
            if ((x - h["x"]) / 42) ** 2 + ((y - h["y"]) / 58) ** 2 <= 1:
                return True
        return False

    def render(self) -> np.ndarray:
        img = np.full((self.H, self.W, 3), (58, 62, 56), np.uint8)
        for gx in range(-400, 401, 50):
            cv2.line(img, self._ip(gx, -150), self._ip(gx, 450), (64, 68, 62), 1)
        for gy in range(-150, 451, 50):
            cv2.line(img, self._ip(-400, gy), self._ip(400, gy), (64, 68, 62), 1)
        for mid, (mx, my) in self.L.markers.items():
            m = self._markers[mid]
            q = 8
            u, v = self._ip(mx, my)
            h = m.shape[0]
            y0, x0 = v - h // 2, u - h // 2
            cv2.rectangle(img, (x0 - q, y0 - q), (x0 + h + q, y0 + h + q), (255, 255, 255), -1)
            img[y0:y0 + h, x0:x0 + h] = m
        x1, y1, x2, y2 = self.L.build_zone
        cv2.rectangle(img, self._ip(x1, y2), self._ip(x2, y1), (90, 110, 90), 1)
        cv2.putText(img, "BUILD", self._ip(x1 + 5, y2 - 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (120, 150, 120), 1)
        for i, (px, py) in enumerate(self.pads):
            cv2.circle(img, self._ip(px, py), self._mm(self.L.pad_radius), (110, 120, 110), 1)
            cv2.putText(img, f"P{i + 1}", self._ip(px + 22, py + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                        (140, 150, 140), 1)
        hx, hy = self.handoff
        cv2.rectangle(img, self._ip(hx - 35, hy + 35), self._ip(hx + 35, hy - 35), (100, 140, 170), 1)
        cv2.putText(img, "HANDOFF", self._ip(hx - 35, hy + 42), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (120, 160, 190), 1)

        for p in sorted(self.parts, key=lambda p: p.cls != "breadboard"):
            if p.state in ("table", "installed"):
                self._draw_part(img, p.cls, p.x, p.y)
        if self.led_lit():
            led = self._first("led", ("installed",))
            cv2.circle(img, self._ip(led.x, led.y), self._mm(12), (190, 235, 255), -1)
            cv2.circle(img, self._ip(led.x, led.y), self._mm(5), (150, 170, 255), -1)
        self._draw_arm(img)
        for h in self._active_hands():
            cv2.ellipse(img, self._ip(h["x"], h["y"]), (self._mm(42), self._mm(58)), 0, 0, 360, (120, 150, 200), -1)
        return img

    def _draw_part(self, img: np.ndarray, cls: str, x: float, y: float) -> None:
        w, h = PARTS[cls]["size"]
        c = COLORS.get(cls, (200, 200, 200))
        u, v = self._ip(x, y)
        hw, hh = self._mm(w / 2), self._mm(h / 2)
        if cls == "led":
            cv2.line(img, (u - 2, v), (u - 2, v + self._mm(14)), (170, 170, 170), 1)
            cv2.line(img, (u + 2, v), (u + 2, v + self._mm(11)), (170, 170, 170), 1)
            cv2.circle(img, (u, v), hw, c, -1)
        elif cls == "buzzer":
            cv2.circle(img, (u, v), hw, c, -1)
            cv2.circle(img, (u, v), 3, (90, 90, 90), -1)
        elif cls == "jumper_wire":
            cv2.line(img, (u - hw, v), (u + hw, v), c, 3)
            cv2.rectangle(img, (u - hw - 4, v - 2), (u - hw, v + 2), (20, 20, 20), -1)
            cv2.rectangle(img, (u + hw, v - 2), (u + hw + 4, v + 2), (20, 20, 20), -1)
        else:
            cv2.rectangle(img, (u - hw, v - hh), (u + hw, v + hh), c, -1)
            if cls == "breadboard":
                for gx in range(u - hw + 6, u + hw - 4, 7):
                    for gy in range(v - hh + 8, v + hh - 6, 7):
                        img[gy, gx] = (150, 150, 145)
            elif cls == "push_button":
                cv2.circle(img, (u, v), max(2, hw - 4), (110, 110, 110), -1)
            elif cls == "slide_switch":
                cv2.rectangle(img, (u - 3, v - hh + 2), (u + 3, v + hh - 2), (240, 240, 240), -1)
            elif cls == "resistor":
                for k in (-4, 0, 4):
                    cv2.line(img, (u + k, v - hh), (u + k, v + hh), (40, 60, 160), 2)
            elif cls == "esp32_board":
                cv2.rectangle(img, (u - hw, v - hh), (u + hw, v + hh), (60, 170, 200), 1)

    def _draw_arm(self, img: np.ndarray) -> None:
        phi, theta = self.arm["phi"], self.arm["theta"]
        ra, _ = self.kin.elbow_rz(theta)
        ex, ey = self.kin.xy(phi, ra)
        tx, ty, _ = self.claw_xyz()
        cv2.circle(img, self._ip(0, 0), self._mm(32), (95, 95, 100), -1)
        cv2.line(img, self._ip(0, 0), self._ip(ex, ey), (150, 150, 155), self._mm(12))
        cv2.line(img, self._ip(ex, ey), self._ip(tx, ty), (120, 120, 125), self._mm(6))
        open_frac = max(0.0, min(1.0, (self.arm["claw"] - 15) / 65))
        jaw = self._mm(6 + 10 * open_frac)
        perp = math.radians(phi + 90)
        for sgn in (-1, 1):
            jx, jy = tx + sgn * jaw / self.s * math.sin(perp), ty + sgn * jaw / self.s * math.cos(perp)
            cv2.line(img, self._ip(tx, ty), self._ip(jx, jy), (200, 200, 205), 2)
        held = next((p for p in self.parts if p.state == "held"), None)
        if held:
            self._draw_part(img, held.cls, tx, ty)

    def detections(self) -> tuple[list[Detection], list[tuple[float, float, float, float]]]:
        out: list[Detection] = []
        for p in self.parts:
            if p.state not in ("table", "installed", "held"):
                continue
            if p.state == "held":
                x, y, _ = self.claw_xyz()
                conf = 0.72
            else:
                x, y = p.x, p.y
                conf = min(0.99, 0.9 + self.rng.gauss(0, 0.03))
            if self._occluded(x, y) or self.rng.random() < self.miss_rate:
                continue
            w, h = PARTS[p.cls]["size"]
            u, v = self.to_px(x, y)
            u += self.rng.gauss(0, 0.8)
            v += self.rng.gauss(0, 0.8)
            hw, hh = w * self.s / 2 + 2, h * self.s / 2 + 2
            out.append(Detection(p.cls, conf, (u - hw, v - hh, u + hw, v + hh)))
        hands = []
        for hd in self._active_hands():
            u, v = self.to_px(hd["x"], hd["y"])
            hands.append((u - 42 * self.s, v - 58 * self.s, u + 42 * self.s, v + 58 * self.s))
        return out, hands
