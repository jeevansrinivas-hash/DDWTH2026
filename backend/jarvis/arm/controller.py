"""Arm behaviours (point / fetch / hold / release / manual jog) with pause, stop and fault handling."""
from __future__ import annotations

import asyncio
import math
import time
from typing import Callable

from ..catalog import PARTS, name_of
from ..config import Settings
from ..links import ArmLink, LinkError, LinkStopped
from .kinematics import Kinematics
from .planner import ArmReadiness, Verdict, check_ready, validate_fetch, validate_point


class ActionAbort(Exception):
    pass


class ArmController:
    def __init__(self, link: ArmLink, kin: Kinematics, settings: Settings, workspace, log,
                 say: Callable[..., None], on_change: Callable[[], None],
                 on_handed: Callable[[str], None], calibrated: Callable[[], bool]) -> None:
        self.link, self.kin, self.S, self.ws, self.log = link, kin, settings, workspace, log
        self.cfg, self.layout, self.servo = settings.arm, settings.layout, settings.servo
        self.say, self.on_change, self.on_handed, self.calibrated = say, on_change, on_handed, calibrated
        self.mode = "MANUAL"
        self.paused = False
        self.task: asyncio.Task | None = None
        self.action: str | None = None
        self.holding: str | None = None
        self.hold_state: str | None = None  # handoff | wire_open | wire | inspect
        self.needs_rehome = False
        self.status = "idle"
        self.speed = self.cfg.speed
        self.hold_since: float | None = None
        self.hold_reminded = False
        self.highlight: Callable[[int], None] = lambda tid: None
        link.on_event = self._on_link_event

    # ---- state -----------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def readiness(self) -> ArmReadiness:
        return ArmReadiness(connected=self.link.connected, estop=self.link.estop,
                            needs_rehome=self.needs_rehome or self.link.locked, paused=self.paused,
                            busy=self.busy, holding=self.holding, mode=self.mode, calibrated=self.calibrated())

    def _set_status(self, s: str) -> None:
        self.status = s
        self.on_change()

    def _current(self) -> tuple[float, float]:
        return self.kin.from_servo(self.link.joints)

    def _claw_now(self) -> float:
        return self.link.joints[2] - self.kin.offsets[2]

    # ---- link events -----------------------------------------------------------
    def _on_link_event(self, evt: str, msg: dict) -> None:
        if evt in ("offline", "comm_lost", "estop"):
            if self.busy:
                self.task.cancel()
            self.needs_rehome = True
            text = {"offline": "Lost contact with DUM-E. The firmware watchdog has frozen the arm.",
                    "comm_lost": "DUM-E's watchdog tripped (no heartbeat). Arm frozen.",
                    "estop": "Emergency stop pressed. Servo power is cut."}[evt]
            self.say(text + " Re-home it (Home, then confirm) once it's safe.", kind="warn")
            self._set_status(evt)
        elif evt == "online":
            self._set_status("online - needs re-home" if self.needs_rehome or self.link.locked else "idle")

    # ---- task plumbing ---------------------------------------------------------
    def _launch(self, name: str, coro) -> None:
        self.action = name
        self.task = asyncio.create_task(self._wrap(name, coro))
        self.on_change()

    async def _wrap(self, name: str, coro) -> None:
        try:
            await coro
            if self.status not in ("offline", "comm_lost", "estop"):
                self._set_status("idle" if not self.hold_state else f"holding ({self.hold_state})")
        except asyncio.CancelledError:
            self.log.add("info", f"Action cancelled: {name}")
        except LinkStopped:
            self._set_status("stopped")
        except ActionAbort as e:
            self.say(str(e), kind="warn")
            self._set_status("aborted")
        except LinkError as e:
            self.log.add("error", f"Arm error during {name}: {e}")
            self.say(f"Arm error during {name}: {e}. Arm stopped.", kind="warn")
            self._set_status("error")
        finally:
            self.action = None
            self.on_change()

    async def _move(self, phi: float, theta: float, claw: float, label: str, spd: int | None = None,
                    guard: Callable[[], bool] | None = None) -> None:
        j = self.kin.to_servo(phi, theta, claw)
        if not self.kin.within_limits(j):
            raise ActionAbort(f"Move '{label}' would exceed DUM-E's joint limits; cancelled.")
        if self.kin.phi_in_keepout(phi):
            raise ActionAbort(f"Move '{label}' would sweep over the build area; cancelled.")
        while True:
            while self.paused:
                await asyncio.sleep(0.05)
            if guard and guard():
                await self._wait_clear(guard, label)
                continue
            self._set_status(label)
            mv = asyncio.create_task(self.link.move(j, spd or self.speed, label, self.cfg.move_timeout_s))
            try:
                while not mv.done():
                    if self.paused or (guard and guard()):
                        self.link.stop()
                        break
                    await asyncio.sleep(0.03)
                await mv
                return
            except LinkStopped:
                if self.paused or (guard and guard()):
                    continue
                raise
            finally:
                if not mv.done():
                    mv.cancel()

    async def _wait_clear(self, guard: Callable[[], bool], label: str) -> None:
        self._set_status(f"waiting: hand near target ({label})")
        self.say("Waiting: your hand is near where I'm reaching. I'll continue once it's clear.", kind="warn",
                 dedupe=True)
        clear_since = None
        while True:
            if guard():
                clear_since = None
            else:
                clear_since = clear_since or time.monotonic()
                if time.monotonic() - clear_since >= self.cfg.hand_clear_s:
                    return
            await asyncio.sleep(0.05)

    # ---- global controls ---------------------------------------------------------
    def stop(self, reason: str = "user") -> None:
        if self.busy:
            self.task.cancel()
        self.link.stop()
        self.paused = False
        self.log.add("cmd", f"Arm stopped ({reason})")
        self._set_status("stopped")

    def pause(self) -> Verdict:
        if not self.busy:
            return Verdict(False, "idle", "Nothing to pause.")
        self.paused = True
        self.link.stop()
        self._set_status("paused")
        return Verdict(True, "ok", "Paused. Say resume to continue.")

    def resume(self) -> Verdict:
        if not self.paused:
            return Verdict(False, "not_paused", "DUM-E isn't paused.")
        self.paused = False
        self.on_change()
        return Verdict(True, "ok", "Resuming.")

    def set_mode(self, mode: str) -> Verdict:
        mode = mode.upper()
        if mode not in ("AUTO", "MANUAL"):
            return Verdict(False, "bad_mode", "Mode must be AUTO or MANUAL.")
        if mode == self.mode:
            return Verdict(True, "ok", f"Already in {mode}.")
        if self.busy:
            self.stop("mode change")
        self.mode = mode
        self.on_change()
        return Verdict(True, "ok", f"{mode} mode. Arm motion frozen; nothing resumes automatically.")

    def request_home(self, confirm: bool) -> Verdict:
        if not self.link.connected:
            return Verdict(False, "arm_offline", "DUM-E is offline.")
        if self.link.estop:
            return Verdict(False, "estop", "Release the emergency stop first.")
        if (self.needs_rehome or self.link.locked) and not confirm:
            return Verdict(False, "confirm", "Confirm the area around DUM-E is clear, then re-home.")
        if self.busy:
            self.stop("home")
        self._launch("home", self._home())
        return Verdict(True, "ok", "Homing.")

    async def _home(self) -> None:
        claw = self.servo.claw_closed
        j = self.kin.to_servo(self.servo.home_phi, self.servo.home_theta, claw)
        self._set_status("homing")
        await self.link.home(j, min(self.speed, 40))
        self.needs_rehome = False
        self.paused = False

    # ---- point -------------------------------------------------------------------
    def request_point(self, track) -> Verdict:
        if track is not None:
            self.highlight(track.id)
        v = validate_point(track, self.readiness(), self.kin)
        if v.ok:
            self._launch(f"point {track.cls}", self._point(track.cls, track.x, track.y))
        return v

    async def _point(self, cls: str, x: float, y: float) -> None:
        r, phi = self.kin.polar(x, y)
        th = self.kin.theta_for_height(self.layout.hover_height)
        r_tip = self.kin.tip_rz(th)[0]
        cur_phi, _ = self._current()
        await self._move(cur_phi, self.servo.home_theta, self.servo.claw_closed, "raise")
        await self._move(phi, self.servo.home_theta, self.servo.claw_closed, "rotate")
        await self._move(phi, th, self.servo.claw_closed, "point")
        if abs(r_tip - r) > 80:
            self.say(f"I'm pointing along the {name_of(cls)}'s direction. It's "
                     f"{'closer' if r < r_tip else 'further'} than my hover reach; it's also highlighted.")
        await asyncio.sleep(3.0)
        await self._move(self.servo.home_phi, self.servo.home_theta, self.servo.claw_closed, "home")

    # ---- fetch -------------------------------------------------------------------
    def request_fetch(self, track, auto: bool = False) -> Verdict:
        hand = track is not None and self.ws.hand_near(track.x, track.y, self.cfg.hand_guard_mm)
        v = validate_fetch(track, self.readiness(), self.kin, self.layout, self.S.vision, self.cfg, hand,
                           require_auto=auto)
        if v.ok:
            self.highlight(track.id)
            self._launch(f"fetch {track.cls}", self._fetch(track.cls, (track.x, track.y), track.zone))
            self.say(v.message + " Watch your hands near the pads.")
        return v

    async def _fetch(self, cls: str, xy: tuple[float, float], pad: str, attempt: int = 0) -> None:
        name = name_of(cls)
        z = PARTS[cls]["grip_h"]
        r, phi = self.kin.polar(*xy)
        if attempt:
            phi += math.degrees(3.0 / r)  # 3 mm sideways adjustment on retry
        th_grip = self.kin.theta_for_height(z)
        th_app = self.kin.theta_for_height(z + self.cfg.approach_clearance)
        th_lift = self.kin.theta_for_height(z + self.cfg.lift_clearance)
        safe, opn, cls_ = self.servo.home_theta, self.servo.claw_open, self.servo.claw_closed
        guard = lambda: self.ws.hand_near(xy[0], xy[1], self.cfg.hand_guard_mm)  # noqa: E731
        t_start = time.time()
        cur_phi, _ = self._current()
        await self._move(cur_phi, safe, self._claw_now(), "raise")
        await self._move(phi, safe, opn, "rotate to pad")
        await self._move(phi, th_app, opn, "approach", guard=guard)
        await self._move(phi, th_grip, opn, "descend", spd=min(self.speed, 30), guard=guard)
        await self._move(phi, th_grip, cls_, "grip", spd=40)
        await asyncio.sleep(0.2)
        await self._move(phi, th_lift, cls_, "lift")
        insp = phi + 18 if phi + 18 <= self.S.geo.base_max_deg else phi - 18
        await self._move(insp, safe, cls_, "inspect")
        result, where = await self._verify_grip(cls, xy, t_start)
        self.log.add("verify", f"Grip check for {name}: {result}")
        if result == "ok":
            hphi, hth = self.kin.handoff_pose(self.layout)
            await self._move(hphi, hth, cls_, "to handoff")
            self.holding, self.hold_state = cls, "handoff"
            self.hold_since, self.hold_reminded = time.monotonic(), False
            self.say(f"Holding the {name} at the handoff pad. Take it and say \"release\".")
            return
        if result == "missed":
            if attempt == 0:
                self.say(f"Missed the {name} (it's still on the pad). Retrying once with a 3 mm adjustment.",
                         kind="warn")
                return await self._fetch(cls, xy, pad, attempt=1)
            self.say(f"Missed the {name} twice. Check it sits flat in the pad, then ask me again.", kind="warn")
            await self._move(insp, safe, opn, "open claw")
            await self._move(self.servo.home_phi, safe, cls_, "home")
            return
        if result == "dropped":
            self.say(f"I think I dropped the {name} near ({where[0]:.0f}, {where[1]:.0f}) mm. "
                     "Put it back on a pad and ask again.", kind="warn")
            await self._move(insp, safe, opn, "open claw")
            await self._move(self.servo.home_phi, safe, cls_, "home")
            return
        self.holding, self.hold_state = cls, "inspect"
        self.say(f"I can't confirm the grip: the pad is empty but I can't see the {name} in the claw or anywhere "
                 "else. Holding here. Check the claw, then say \"continue\" to bring it over or \"release\".",
                 kind="warn")

    async def _verify_grip(self, cls: str, xy: tuple[float, float], t_start: float):
        await asyncio.sleep(self.cfg.grip_check_s)
        if self.ws.find(cls, near=xy, radius=self.layout.pad_radius, max_age=0.3, zones=None):
            return "missed", None
        seen = self.ws.find(cls, zones=("claw",), max_age=self.cfg.grip_check_s)
        if seen or not self.cfg.claw_check:
            return "ok", None
        moved = [t for t in self.ws.find_all(cls, max_age=0.5) if t.first_seen >= t_start and t.zone != "claw"]
        if moved:
            return "dropped", (moved[0].x, moved[0].y)
        return "inconclusive", None

    def request_continue(self) -> Verdict:
        if self.hold_state != "inspect":
            return Verdict(False, "nothing", "There's nothing waiting to continue.")
        v = check_ready(self.readiness(), allow_holding=True)
        if v:
            return v

        async def go():
            hphi, hth = self.kin.handoff_pose(self.layout)
            await self._move(hphi, hth, self.servo.claw_closed, "to handoff")
            self.hold_state = "handoff"
            self.hold_since, self.hold_reminded = time.monotonic(), False
            self.say(f"At the handoff pad with the {name_of(self.holding)}. Say \"release\" when you have it.")

        self._launch("to handoff", go())
        return Verdict(True, "ok", "Bringing it to the handoff pad.")

    # ---- hold / grip / release ---------------------------------------------------
    def request_hold(self) -> Verdict:
        v = check_ready(self.readiness())
        if v:
            return v

        async def go():
            hphi, hth = self.kin.handoff_pose(self.layout)
            cur_phi, _ = self._current()
            await self._move(cur_phi, self.servo.home_theta, self.servo.claw_open, "raise")
            await self._move(hphi, hth, self.servo.claw_open, "to handoff")
            self.hold_state = "wire_open"
            self.say("Claw open at the handoff pad. Place the wire between the jaws and say \"grip\".")

        self._launch("hold", go())
        return Verdict(True, "ok", "Moving to the handoff pad to hold something for you.")

    def request_grip(self) -> Verdict:
        if self.hold_state != "wire_open" and self.mode != "MANUAL":
            return Verdict(False, "not_ready", "Say \"hold this wire\" first so I open the claw at the handoff pad.")
        v = check_ready(self.readiness(), allow_holding=True)
        if v:
            return v

        async def go():
            phi, th = self._current()
            await self._move(phi, th, self.servo.claw_closed, "grip", spd=30)
            if self.hold_state == "wire_open":
                self.holding, self.hold_state = "item", "wire"
                self.hold_since, self.hold_reminded = time.monotonic(), False
                self.say("Gripping. Say \"release\" when you're done.")

        self._launch("grip", go())
        return Verdict(True, "ok", "Gripping.")

    def request_release(self) -> Verdict:
        if not self.hold_state and self.mode != "MANUAL":
            return Verdict(False, "not_holding", "I'm not holding anything.")
        if self.busy:
            return Verdict(False, "busy", "DUM-E is still moving.")
        if not self.link.connected:
            return Verdict(False, "arm_offline", "DUM-E is offline.")
        self._launch("release", self._release())
        return Verdict(True, "ok", "Releasing.")

    async def _release(self) -> None:
        cls, state = self.holding, self.hold_state
        phi, th = self._current()
        await self._move(phi, th, self.servo.claw_open, "release", spd=20)
        if state == "handoff" and cls in PARTS:
            self.on_handed(cls)
        self.holding, self.hold_state, self.hold_since = None, None, None
        if state is None:
            return  # manual claw open
        hx, hy = self.ws.handoff
        t0, clear_since, warned = time.monotonic(), None, False
        while True:
            if self.ws.hand_near(hx, hy, 110):
                clear_since = None
                if time.monotonic() - t0 > 5 and not warned:
                    self.say("Waiting for your hand to clear the handoff area before I move.")
                    warned = True
            else:
                clear_since = clear_since or time.monotonic()
                if time.monotonic() - clear_since >= self.cfg.hand_clear_s:
                    break
            await asyncio.sleep(0.05)
        await self._move(phi, self.servo.home_theta, self.servo.claw_closed, "raise")
        await self._move(self.servo.home_phi, self.servo.home_theta, self.servo.claw_closed, "home")

    def tick(self) -> None:
        """Called periodically: hold-timeout reminder."""
        if self.hold_since and not self.hold_reminded and \
                time.monotonic() - self.hold_since > self.cfg.hold_reminder_s:
            self.hold_reminded = True
            self.say("I've been holding for 2 minutes. Say \"release\" when you're done, so the servos "
                     "can rest.")

    # ---- manual ----------------------------------------------------------------------
    def request_joint(self, joint: int, value: float | None = None, delta: float | None = None) -> Verdict:
        if self.mode != "MANUAL":
            return Verdict(False, "not_manual", "Switch to MANUAL mode to jog joints.")
        v = check_ready(self.readiness(), allow_holding=True)
        if v:
            return v
        if not 0 <= joint <= 3:
            return Verdict(False, "bad_joint", "Joint must be 0-3.")
        j = list(self.link.joints)
        j[joint] = (j[joint] + delta) if delta is not None else float(value)
        lo, hi = self.servo.limits[joint]
        j[joint] = round(max(lo, min(hi, j[joint])), 1)
        phi, _ = self.kin.from_servo(j)
        if self.kin.phi_in_keepout(phi) and joint == 0:
            return Verdict(False, "keepout", "That base angle would sweep over the build area.")

        async def go():
            self._set_status(f"jog J{joint}")
            await self.link.move(j, self.speed, f"jog J{joint}", self.cfg.move_timeout_s)

        self._launch(f"jog J{joint}", go())
        return Verdict(True, "ok", f"J{joint} -> {j[joint]}")

    def snapshot(self) -> dict:
        phi, theta = self._current()
        r, z = self.kin.tip_rz(theta)
        x, y = self.kin.xy(phi, r)
        er, ez = self.kin.elbow_rz(theta)
        return {
            "connected": self.link.connected, "joints": [round(v, 1) for v in self.link.joints],
            "busy": self.busy, "action": self.action, "holding": self.holding, "hold_state": self.hold_state,
            "needs_rehome": self.needs_rehome or self.link.locked, "estop": self.link.estop,
            "paused": self.paused, "status": self.status, "speed": self.speed, "mode": self.mode,
            "limits": self.servo.limits,
            "pose": {"phi": round(phi, 1), "theta": round(theta, 1), "tip": [round(x), round(y), round(z)],
                     "tip_rz": [round(r), round(z)], "elbow_rz": [round(er), round(ez)],
                     "shoulder_h": self.S.geo.shoulder_height},
        }
