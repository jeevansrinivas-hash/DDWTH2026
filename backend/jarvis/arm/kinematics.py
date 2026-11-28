"""Forward/inverse kinematics for the base + shoulder arm with a tilted claw.

With no elbow, the claw tip at a given height lies on one ring around the base: pickup pads sit on it.
"""
from __future__ import annotations

import math

from ..config import ArmGeometry, Layout, ServoMap


class Kinematics:
    def __init__(self, geo: ArmGeometry, servo: ServoMap, offsets: list[float] | None = None) -> None:
        self.g = geo
        self.s = servo
        self.offsets = list(offsets or [0.0, 0.0, 0.0, 0.0])
        # r(theta) rises then falls; inverse-by-radius uses the falling part only.
        thetas = [geo.shoulder_min_deg + i * 0.1 for i in
                  range(int((geo.shoulder_max_deg - geo.shoulder_min_deg) * 10) + 1)]
        self.r_peak_theta = max(thetas, key=lambda t: self.tip_rz(t)[0])

    # ---- geometry ---------------------------------------------------------
    def tip_rz(self, theta: float) -> tuple[float, float]:
        t = math.radians(theta)
        c = math.radians(theta + self.g.claw_tilt_deg)
        r = self.g.arm_length * math.cos(t) + self.g.claw_length * math.cos(c)
        z = self.g.shoulder_height - self.g.arm_length * math.sin(t) - self.g.claw_length * math.sin(c)
        return r, z

    def elbow_rz(self, theta: float) -> tuple[float, float]:
        t = math.radians(theta)
        return self.g.arm_length * math.cos(t), self.g.shoulder_height - self.g.arm_length * math.sin(t)

    @staticmethod
    def _bisect(f, lo: float, hi: float, target: float) -> float | None:
        flo, fhi = f(lo), f(hi)
        if not (min(flo, fhi) - 1e-6 <= target <= max(flo, fhi) + 1e-6):
            return None
        for _ in range(60):
            mid = (lo + hi) / 2
            if (f(mid) - target) * (flo - target) > 0:
                lo, flo = mid, f(mid)
            else:
                hi = mid
        return (lo + hi) / 2

    def theta_for_height(self, z: float) -> float | None:
        return self._bisect(lambda t: self.tip_rz(t)[1], self.g.shoulder_min_deg, self.g.shoulder_max_deg, z)

    def theta_for_radius(self, r: float) -> float | None:
        return self._bisect(lambda t: self.tip_rz(t)[0], self.r_peak_theta, self.g.shoulder_max_deg, r)

    def ring_radius(self, z: float) -> float | None:
        t = self.theta_for_height(z)
        return None if t is None else self.tip_rz(t)[0]

    @staticmethod
    def polar(x: float, y: float) -> tuple[float, float]:
        """(r, phi_deg) with phi = 0 along +y (toward the user), positive toward +x."""
        return math.hypot(x, y), math.degrees(math.atan2(x, y))

    @staticmethod
    def xy(phi: float, r: float) -> tuple[float, float]:
        p = math.radians(phi)
        return r * math.sin(p), r * math.cos(p)

    def tip_xyz(self, phi: float, theta: float) -> tuple[float, float, float]:
        r, z = self.tip_rz(theta)
        x, y = self.xy(phi, r)
        return x, y, z

    def phi_in_range(self, phi: float) -> bool:
        return self.g.base_min_deg <= phi <= self.g.base_max_deg

    def phi_in_keepout(self, phi: float) -> bool:
        a, b = self.g.keepout_phi
        return a <= phi <= b

    # ---- servo mapping ----------------------------------------------------
    def to_servo(self, phi: float, theta: float, claw: float, roll: float | None = None) -> list[float]:
        roll = self.s.roll_center if roll is None else roll
        o = self.offsets
        return [round(self.s.j0_center + phi + o[0], 1), round(self.s.j1_horizontal + theta + o[1], 1),
                round(claw + o[2], 1), round(roll + o[3], 1)]

    def from_servo(self, j: list[float]) -> tuple[float, float]:
        return j[0] - self.s.j0_center - self.offsets[0], j[1] - self.s.j1_horizontal - self.offsets[1]

    def within_limits(self, j: list[float]) -> bool:
        return all(lo <= v <= hi for v, (lo, hi) in zip(j, self.s.limits))

    # ---- layout helpers ---------------------------------------------------
    def pad_positions(self, layout: Layout) -> list[tuple[float, float]]:
        r = self.ring_radius(layout.pad_grip_height)
        return [self.xy(phi, r) for phi in layout.pad_phis]

    def handoff_pose(self, layout: Layout) -> tuple[float, float]:
        return layout.handoff_phi, self.theta_for_height(layout.handoff_height)

    def handoff_ground(self, layout: Layout) -> tuple[float, float]:
        phi, th = self.handoff_pose(layout)
        return self.xy(phi, self.tip_rz(th)[0])
