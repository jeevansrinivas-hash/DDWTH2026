"""Deterministic task validation. GPT asks for 'fetch the switch'; this decides whether that is allowed."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from ..catalog import PARTS, name_of
from ..config import ArmCfg, Layout, VisionCfg
from .kinematics import Kinematics


@dataclass
class Verdict:
    ok: bool
    reason: str = "ok"
    message: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class ArmReadiness:
    connected: bool
    estop: bool
    needs_rehome: bool
    paused: bool
    busy: bool
    holding: str | None
    mode: str
    calibrated: bool = True


def check_ready(a: ArmReadiness, *, require_auto: bool = False, allow_holding: bool = False) -> Verdict | None:
    if not a.connected:
        return Verdict(False, "arm_offline", "DUM-E is offline. Check its USB cable, then re-home.")
    if a.estop:
        return Verdict(False, "estop", "The emergency stop is pressed. Release it, then re-home.")
    if a.needs_rehome:
        return Verdict(False, "needs_rehome", "DUM-E needs to be re-homed before it moves (Home, then confirm).")
    if a.paused:
        return Verdict(False, "paused", "DUM-E is paused. Resume first.")
    if require_auto and a.mode != "AUTO":
        return Verdict(False, "not_auto", "Automatic fetching is off (MANUAL mode).")
    if a.busy:
        return Verdict(False, "busy", "DUM-E is busy with another action.")
    if a.holding and not allow_holding:
        return Verdict(False, "holding", f"DUM-E is still holding the {name_of(a.holding)}. Say \"release\" first.")
    return None


def validate_fetch(track, a: ArmReadiness, kin: Kinematics, layout: Layout, vcfg: VisionCfg, acfg: ArmCfg,
                   hand_near: bool, require_auto: bool = False) -> Verdict:
    v = check_ready(a, require_auto=require_auto)
    if v:
        return v
    if not a.calibrated:
        return Verdict(False, "uncalibrated", "The camera isn't calibrated to the table, so I can't locate parts.")
    if track is None:
        return Verdict(False, "not_detected", "I can't see that part on the table.")
    info = PARTS.get(track.cls)
    name = name_of(track.cls)
    if not info or not info["pickable"]:
        return Verdict(False, "not_pickable", f"The claw can't handle the {name}. I can point to it instead.")
    if track.conf_avg < vcfg.min_conf and not track.confirmed_by_user:
        return Verdict(False, "low_confidence",
                       f"I'm only {track.conf_avg:.0%} sure that's a {name}. Please confirm the part first.")
    if not track.stable:
        return Verdict(False, "not_stable", f"The {name} hasn't been still long enough to locate it reliably.")
    if track.zone == "build":
        return Verdict(False, "installed", f"The {name} is already in the build area.")
    if not track.zone.startswith("pad"):
        return Verdict(False, "not_in_pickup_zone",
                       f"The {name} is outside my reach. Put it on one of the marked pickup pads "
                       f"(P1-P{len(layout.pad_phis)}).")
    r, phi = kin.polar(track.x, track.y)
    ring = kin.ring_radius(info["grip_h"])
    if ring is None or abs(r - ring) > acfg.pick_tolerance_mm:
        off = abs(r - ring) if ring else 0
        return Verdict(False, "not_reachable", f"The {name} is {off:.0f} mm off my reach ring. Re-seat it in its pad.")
    if not kin.phi_in_range(phi) or kin.phi_in_keepout(phi):
        return Verdict(False, "not_reachable", f"The {name} is outside my base rotation range.")
    if hand_near:
        return Verdict(False, "hand_in_path", "Your hand is near that pickup pad. Move it away and ask again.")
    return Verdict(True, "ok", f"Fetching the {name} from {track.zone.replace('pad', 'pad P')}.")


def validate_point(track, a: ArmReadiness, kin: Kinematics) -> Verdict:
    v = check_ready(a)
    if v:
        return v
    if track is None:
        return Verdict(False, "not_detected", "I can't see that part.")
    name = name_of(track.cls)
    if track.zone == "build":
        return Verdict(False, "keepout", f"The {name} is in the build area. I don't move over it; "
                                         "it's highlighted on the camera feed instead.")
    _, phi = kin.polar(track.x, track.y)
    if not kin.phi_in_range(phi) or kin.phi_in_keepout(phi):
        return Verdict(False, "out_of_range", f"The {name} is outside my rotation range; "
                                              "it's highlighted on the camera feed instead.")
    return Verdict(True, "ok", f"Pointing to the {name}.")
