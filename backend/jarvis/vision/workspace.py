"""Tracks detected parts over time in table coordinates, assigns zones and smooths counts."""
from __future__ import annotations

import itertools
import math
import statistics
from collections import Counter, deque
from dataclasses import dataclass, field

from ..arm.kinematics import Kinematics
from ..catalog import name_of
from ..config import Layout, VisionCfg
from .calibration import Calibration
from .types import Detection


@dataclass
class Track:
    id: int
    cls: str
    conf: float
    bbox: tuple[float, float, float, float]
    x: float
    y: float
    first_seen: float
    last_seen: float
    consec: int = 1
    zone: str = "loose"
    stable: bool = False
    conf_avg: float = 0.0
    confirmed_by_user: bool = False
    detail: str = ""
    hist: deque = field(default_factory=lambda: deque(maxlen=40))

    def as_json(self) -> dict:
        return {"id": self.id, "cls": self.cls, "name": name_of(self.cls), "conf": round(self.conf_avg, 2),
                "bbox": [round(v, 1) for v in self.bbox], "x": round(self.x), "y": round(self.y),
                "zone": self.zone, "stable": self.stable, "confirmed": self.confirmed_by_user,
                "detail": self.detail}


class Workspace:
    def __init__(self, vcfg: VisionCfg, layout: Layout, kin: Kinematics, calib: Calibration) -> None:
        self.v, self.L, self.kin, self.calib = vcfg, layout, kin, calib
        self.tracks: dict[int, Track] = {}
        self._ids = itertools.count(1)
        self.hands: list[dict] = []
        self.count_hist: deque = deque()
        self.frame_ts = 0.0
        self.claw = (0.0, 0.0, 999.0)
        self.pads = kin.pad_positions(layout)
        self.pad_zones = tuple(f"pad{i + 1}" for i in range(len(self.pads)))
        self.handoff = kin.handoff_ground(layout)
        self.overrides: list[dict] = []  # user-confirmed identities {x, y, cls}

    def add_override(self, x: float, y: float, cls: str) -> None:
        self.overrides = [o for o in self.overrides if math.hypot(o["x"] - x, o["y"] - y) > 25] + \
                         [{"x": x, "y": y, "cls": cls}]

    def _override(self, x: float, y: float) -> str | None:
        for o in self.overrides:
            if math.hypot(o["x"] - x, o["y"] - y) <= 25:
                return o["cls"]
        return None

    # ---- zones ---------------------------------------------------------------
    def zone_of(self, x: float, y: float) -> str:
        cx, cy, cz = self.claw
        if cz > 25 and math.hypot(x - cx, y - cy) < 45:
            return "claw"
        for i, (px, py) in enumerate(self.pads):
            if math.hypot(x - px, y - py) < self.L.pad_radius:
                return f"pad{i + 1}"
        x1, y1, x2, y2 = self.L.build_zone
        if x1 <= x <= x2 and y1 <= y <= y2:
            return "build"
        if math.hypot(x - self.handoff[0], y - self.handoff[1]) < 60:
            return "handoff"
        return "loose"

    # ---- update ----------------------------------------------------------------
    def update(self, dets: list[Detection], hand_boxes: list, ts: float) -> None:
        obs = []
        for d in dets:
            u, v = (d.bbox[0] + d.bbox[2]) / 2, (d.bbox[1] + d.bbox[3]) / 2
            x, y = self.calib.px_to_table(u, v)
            ov = self._override(x, y)
            if ov and ov != d.cls:
                d = Detection(ov, max(d.conf, 0.9), d.bbox, d.detail)
            obs.append((d, x, y))
        pairs = []
        for oi, (d, x, y) in enumerate(obs):
            for t in self.tracks.values():
                if t.cls == d.cls:
                    dist = math.hypot(t.x - x, t.y - y)
                    if dist <= self.v.track_match_mm:
                        pairs.append((dist, t.id, oi))
        pairs.sort()
        used_t, used_o = set(), set()
        for dist, tid, oi in pairs:
            if tid in used_t or oi in used_o:
                continue
            used_t.add(tid)
            used_o.add(oi)
            d, x, y = obs[oi]
            t = self.tracks[tid]
            t.bbox, t.x, t.y, t.conf, t.last_seen = d.bbox, x, y, d.conf, ts
            t.detail = d.detail or t.detail
            t.conf_avg = 0.8 * t.conf_avg + 0.2 * d.conf
            t.consec += 1
            t.hist.append((x, y))
        for oi, (d, x, y) in enumerate(obs):
            if oi in used_o:
                continue
            t = Track(next(self._ids), d.cls, d.conf, d.bbox, x, y, ts, ts, conf_avg=d.conf, detail=d.detail)
            t.hist.append((x, y))
            self.tracks[t.id] = t
        for t in list(self.tracks.values()):
            if t.id not in used_t and t.last_seen != ts:
                t.consec = t.consec // 2
            if ts - t.last_seen > self.v.track_timeout_s:
                del self.tracks[t.id]
                continue
            t.zone = self.zone_of(t.x, t.y)
            t.stable = self._is_stable(t)
            t.confirmed_by_user = self._override(t.x, t.y) == t.cls
        self.hands = []
        for b in hand_boxes:
            hx, hy = self.calib.px_to_table((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
            self.hands.append({"bbox": tuple(b), "x": hx, "y": hy})
        counts = Counter(t.cls for t in self.visible(0.25))
        self.count_hist.append((ts, counts))
        while self.count_hist and ts - self.count_hist[0][0] > self.v.count_window_s:
            self.count_hist.popleft()
        self.frame_ts = ts

    def _is_stable(self, t: Track) -> bool:
        n = self.v.stable_frames
        if t.consec < n or len(t.hist) < min(n, t.hist.maxlen):
            return False
        recent = list(t.hist)[-n:]
        x0, y0 = recent[0]
        return all(math.hypot(x - x0, y - y0) <= self.v.stable_move_mm for x, y in recent)

    # ---- queries -----------------------------------------------------------------
    def visible(self, max_age: float = 0.5) -> list[Track]:
        return [t for t in self.tracks.values() if self.frame_ts - t.last_seen <= max_age]

    def find_all(self, cls: str | None = None, zones: tuple[str, ...] | None = None, stable: bool = False,
                 max_age: float = 0.5, near: tuple[float, float] | None = None,
                 radius: float = 30.0) -> list[Track]:
        out = []
        for t in self.visible(max_age):
            if cls and t.cls != cls:
                continue
            if zones and t.zone not in zones:
                continue
            if stable and not t.stable:
                continue
            if near and math.hypot(t.x - near[0], t.y - near[1]) > radius:
                continue
            out.append(t)
        return sorted(out, key=lambda t: -t.conf_avg)

    def find(self, cls: str | None = None, **kw) -> Track | None:
        r = self.find_all(cls, **kw)
        return r[0] if r else None

    def counts(self) -> dict[str, int]:
        if not self.count_hist:
            return {}
        classes = set().union(*(c for _, c in self.count_hist))
        return {c: int(round(statistics.median([cnt.get(c, 0) for _, cnt in self.count_hist])))
                for c in classes}

    def hand_near(self, x: float, y: float, radius: float) -> bool:
        return any(math.hypot(h["x"] - x, h["y"] - y) < radius for h in self.hands)

    def hand_overlaps(self, bbox) -> bool:
        for h in self.hands:
            b = h["bbox"]
            if b[0] < bbox[2] and bbox[0] < b[2] and b[1] < bbox[3] and bbox[1] < b[3]:
                return True
        return False

    def hand_in_zone(self, zone: str) -> bool:
        return any(self.zone_of(h["x"], h["y"]) == zone for h in self.hands)

    def summary(self) -> str:
        groups: dict[str, Counter] = {}
        for t in self.visible(0.5):
            groups.setdefault(t.cls, Counter())[t.zone] += 1
        if not groups:
            return "No parts detected."
        parts = []
        for cls, zones in sorted(groups.items()):
            where = ", ".join(f"{z}" + (f" x{n}" if n > 1 else "") for z, n in zones.items())
            parts.append(f"{name_of(cls)} x{sum(zones.values())} ({where})")
        hands = f"; {len(self.hands)} hand(s) in view" if self.hands else ""
        return "; ".join(parts) + hands
