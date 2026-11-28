"""Session orchestrator: owns every subsystem and the project state, and publishes state to the UI."""
from __future__ import annotations

import asyncio
import base64
import itertools
import re
import tempfile
import time
from collections import Counter
from pathlib import Path

import cv2
from pydantic import ValidationError

from .ai.assistant import Assistant, AssistantError
from .ai.commands import is_question_about_part, parse_command
from .ai.intake import CURATED, extract_manual, offline_intake, plan_from_gpt
from .arm.controller import ArmController
from .arm.kinematics import Kinematics
from .arm.planner import Verdict, check_ready
from .arm.sim_arm import SimArm
from .catalog import BOARDS, PARTS, SUBSTITUTES, SWITCH_CLASSES, name_of
from .config import DATA_DIR, Settings
from .events import EventLog, Hub
from .links import ArmLink, BoardLink, SerialTransport
from .models import ProjectPlan
from .verify.engine import VerificationEngine
from .verify.sim_board import SimBoard
from .vision.calibration import Calibration, sim_homography
from .vision.camera import OpenCVCamera, SimCamera
from .vision.detector import make_detector
from .vision.sim_scene import SimScene
from .vision.workspace import Workspace


class Session:
    def __init__(self, settings: Settings | None = None, persist: bool = True) -> None:
        S = self.S = settings or Settings()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.hub = Hub()
        self.log = EventLog(self.hub, DATA_DIR / "logs" if persist else None)
        self.calib = Calibration(DATA_DIR / "calibration.json" if persist
                                 else Path(tempfile.mkdtemp(prefix="jarvis-")) / "calibration.json")
        self.kin = Kinematics(S.geo, S.servo, self.calib.joint_offsets)
        self.sim_kin = Kinematics(S.geo, S.servo)  # simulator ground truth: no calibration offsets
        self.scene = SimScene(self.sim_kin, S.layout, S.vision) if S.any_sim else None
        if S.camera == "sim":
            self.camera = SimCamera(self.scene)
            self.calib.set_homography(sim_homography(S.layout, S.vision), "sim")
        else:
            self.camera = OpenCVCamera(int(S.camera))
        self.detector = make_detector(S.detector, S.camera, S.yolo_weights, self.scene, self.log)
        self.ws = Workspace(S.vision, S.layout, self.kin, self.calib)
        self.sim_arm = None
        if S.arm_port == "sim":
            home = self.sim_kin.to_servo(S.servo.home_phi, S.servo.home_theta, S.servo.claw_closed)
            self.sim_arm = SimArm(self.scene, self.sim_kin, S.servo.limits, home, S.sim_speed)
            arm_t = self.sim_arm
        else:
            arm_t = SerialTransport(S.arm_port)
        self.arm_link = ArmLink(arm_t, self.log)
        self.sim_board = SimBoard(self.scene) if S.board_port == "sim" else None
        self.board = BoardLink(self.sim_board or SerialTransport(S.board_port), self.log)
        self.ctrl = ArmController(self.arm_link, self.kin, S, self.ws, self.log, say=self.say,
                                  on_change=self.mark_dirty, on_handed=self._on_handed,
                                  calibrated=lambda: self.calib.ok)
        self.ctrl.highlight = self._highlight
        self.engine = VerificationEngine(self.board, self.ws, self.camera, BOARDS["esp32_devkitc"], self.log,
                                         self._on_verify)
        self.ai = Assistant(S.openai_model, self.log)
        self.style = S.style

        self.plan: ProjectPlan | None = None
        self.current = 0
        self.complete = False
        self.step_status: dict[int, dict] = {}
        self.chat: list[dict] = []
        self._chat_ids = itertools.count(1)
        self.pending_intake: dict | None = None
        self.pending_question: str | None = None
        self.offer: dict | None = None
        self.with_user: Counter = Counter()
        self._installed_prev: Counter = Counter()
        self.missing_since: dict[str, float] = {}
        self.offered: set[str] = set()
        self.fetch_attempted: set[tuple[int, str]] = set()
        self.reach_warned: set[tuple[int, str]] = set()
        self.identify_pending: dict[int, str] = {}
        self.vision_warning: str | None = None
        self.fps = 0.0
        self._last_counts: dict = {}
        self._dirty = True
        self._tasks: list[asyncio.Task] = []

    # ---- lifecycle --------------------------------------------------------------
    async def start(self) -> None:
        await self.camera.start()
        for name, coro in (("DUM-E", self.arm_link.start()), ("project board", self.board.start())):
            try:
                await coro
            except Exception as e:
                self.log.add("error", f"Could not open {name}: {e}")
        self._tasks = [asyncio.create_task(c) for c in (
            self._vision_loop(), self._monitor_loop(), self._state_loop(), self._drift_loop())]
        self.log.add("info", f"JARVIS started (camera={self.S.camera}, detector={self.detector.name}, "
                             f"arm={self.S.arm_port}, board={self.S.board_port}, "
                             f"GPT={'online' if self.ai.online else 'offline'})")
        self.say("JARVIS online. Tell me what you want to build, or upload the project manual.")

    async def stop(self) -> None:
        self.engine.stop()
        for t in self._tasks:
            t.cancel()
        await self.camera.stop()

    def mark_dirty(self) -> None:
        self._dirty = True

    # ---- chat ---------------------------------------------------------------------
    def say(self, text: str, kind: str = "say", dedupe: bool = False, data: dict | None = None) -> None:
        if dedupe and any(m["text"] == text for m in self.chat[-4:]):
            return
        msg = {"id": next(self._chat_ids), "role": "assistant", "kind": kind, "text": text, "t": time.time()}
        if data:
            msg["data"] = data
        self.chat = (self.chat + [msg])[-200:]
        self.hub.publish({"type": "chat", "msg": msg})
        if kind == "warn":
            self.log.add("info", f"JARVIS: {text}")

    def _user_msg(self, text: str) -> None:
        msg = {"id": next(self._chat_ids), "role": "user", "kind": "user", "text": text, "t": time.time()}
        self.chat = (self.chat + [msg])[-200:]
        self.hub.publish({"type": "chat", "msg": msg})

    def _highlight(self, track_id: int) -> None:
        self.hub.publish({"type": "highlight", "track_id": track_id, "secs": 3})

    # ---- loops ----------------------------------------------------------------------
    async def _vision_loop(self) -> None:
        last, n, t_fps = 0.0, 0, time.monotonic()
        min_dt = 1.0 / self.S.vision.detect_fps
        err_t = 0.0
        while True:
            frame, ts = self.camera.latest()
            if frame is None or ts == last:
                await asyncio.sleep(0.01)
                continue
            last = ts
            t0 = time.monotonic()
            try:
                dets, hands = await self.detector.detect(frame)
            except Exception as e:
                if t0 - err_t > 5:
                    self.log.add("error", f"Detector failed: {e}")
                    err_t = t0
                await asyncio.sleep(0.5)
                continue
            phi, theta = self.kin.from_servo(self.arm_link.joints)
            self.ws.claw = self.kin.tip_xyz(phi, theta)
            self.ws.update(dets, hands, ts)
            h, w = frame.shape[:2]
            counts = self.ws.counts()
            self.hub.publish({"type": "detections", "w": w, "h": h, "items": [t.as_json() for t in self.ws.visible(0.3)],
                              "hands": [list(hd["bbox"]) for hd in self.ws.hands], "counts": counts})
            if counts != self._last_counts:
                self._last_counts = counts
                self.log.add("detect", "Detected: " + (", ".join(f"{name_of(c)} x{n}" for c, n in sorted(counts.items()))
                                                       or "nothing"))
            n += 1
            if time.monotonic() - t_fps >= 1.0:
                self.fps, n, t_fps = n / (time.monotonic() - t_fps), 0, time.monotonic()
            await asyncio.sleep(max(0.0, min_dt - (time.monotonic() - t0)))

    async def _monitor_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            try:
                self._monitor_tick()
            except Exception as e:  # keep the loop alive; surface the bug
                self.log.add("error", f"monitor: {e!r}")

    async def _state_loop(self) -> None:
        while True:
            await asyncio.sleep(0.2)
            if self._dirty:
                self._dirty = False
                self.hub.publish({"type": "state", "state": self.snapshot()})

    async def _drift_loop(self) -> None:
        if self.S.camera == "sim":
            return
        while True:
            await asyncio.sleep(3.0)
            frame, _ = self.camera.latest()
            if frame is None:
                continue
            d = await asyncio.to_thread(self.calib.drift, frame)
            warn = None
            if not self.calib.ok:
                warn = "Camera not calibrated to the table. Run table calibration."
            elif d is not None and d > 5:
                warn = f"Camera or markers moved ({d:.0f} px). Recalibrate the table."
            if warn != self.vision_warning:
                self.vision_warning = warn
                if warn:
                    self.log.add("error", warn)
                self.mark_dirty()

    # ---- project -----------------------------------------------------------------------
    async def start_project(self, text: str, filename: str | None = None, data: bytes | None = None) -> None:
        manual, images = "", []
        if text:
            self._user_msg(text + (f"  [manual: {filename}]" if filename else ""))
        elif filename:
            self._user_msg(f"[manual: {filename}]")
        if data:
            manual, images, warn = extract_manual(filename or "", data)
            if warn:
                self.say(warn, kind="warn")
                if not manual and not images:
                    return
        self.pending_intake = {"request": text or "Build the project in the attached manual.", "manual": manual,
                               "images": images, "answers": []}
        await self._run_intake()

    async def _run_intake(self) -> None:
        pi = self.pending_intake
        plan, question = None, None
        if self.ai.online:
            req = pi["request"] + ("\nUser answers: " + "; ".join(pi["answers"]) if pi["answers"] else "")
            try:
                res = await self.ai.intake(req, pi["manual"], pi["images"], BOARDS["esp32_devkitc"].safe_io, CURATED)
                plan, question = plan_from_gpt(res)
            except (AssistantError, ValidationError, KeyError, TypeError, ValueError, AttributeError) as e:
                self.log.add("error", f"GPT intake failed: {e}")
                self.say("GPT couldn't plan this, so I'm using my offline setup.", kind="warn")
        if plan is None and question is None:
            plan, question = offline_intake(pi["request"], pi["manual"], pi["answers"])
        if question:
            self.pending_question = question
            self.say(question, kind="question")
            if plan is None and not self.ai.online and "offline" in question:
                self.pending_intake = None  # nothing more to ask; wait for a new request
                self.pending_question = None
            self.mark_dirty()
            return
        self.pending_intake = self.pending_question = None
        self._load_plan(plan)

    def _load_plan(self, plan: ProjectPlan) -> None:
        self.engine.stop()
        self.plan, self.current, self.complete = plan, 0, False
        self.step_status = {s.id: {"state": "waiting", "message": ""} for s in plan.steps}
        self.with_user.clear()
        self._installed_prev = Counter(t.cls for t in self.ws.find_all(zones=("build",), stable=True, max_age=1.0))
        self.offer = None
        self.offered.clear()
        self.missing_since.clear()
        self.fetch_attempted.clear()
        self.reach_warned.clear()
        self.engine.registered_chip = self.board.chip
        self.log.add("info", f"Project loaded: {plan.title} ({plan.source})")
        self.say(f"Project: {plan.title}. {len(plan.steps)} steps. {plan.summary}")
        unsupported = [p.cls for p in plan.parts if not p.supported]
        if unsupported:
            self.say(f"I can't detect these, so check them yourself: {', '.join(unsupported)}.", kind="warn")
        if plan.steps:
            self._start_step(0)
        self.mark_dirty()

    def reset_project(self) -> None:
        self.engine.stop()
        self.plan, self.offer, self.pending_intake, self.pending_question = None, None, None, None
        self.complete = False
        self.say("Project cleared. What do you want to build?")
        self.mark_dirty()

    def _schematic_url(self, idx: int) -> str | None:
        if not self.plan or self.plan.id != "switch_led" or not self.plan.steps[idx].schematic:
            return None
        sw = next((p.cls for p in self.plan.parts if p.cls in SWITCH_CLASSES), "push_button")
        p = self.plan.pins
        return f"/api/schematic/{idx + 1}.svg?sw={sw}&s={p.get('switch', 32)}&l={p.get('led', 25)}"

    def _start_step(self, idx: int) -> None:
        self.current = idx
        step = self.plan.steps[idx]
        self.step_status[step.id] = {"state": "pending", "message": "Checking..."}
        self.say(f"Step {idx + 1}/{len(self.plan.steps)}: {step.title}\n{step.instruction}", kind="step",
                 data={"step": idx, "schematic": self._schematic_url(idx),
                       "explain": step.explain if self.style == "teacher" else None})
        check_pins = {step.check.pin, step.check.in_pin, step.check.out_pin} - {None}
        self.engine.start(step, avoid_pins=set(self.plan.pins.values()) - check_pins)
        self.mark_dirty()

    def _on_verify(self, status: dict) -> None:
        if not self.plan:
            return
        sid = status["step_id"]
        self.step_status[sid] = status
        self.mark_dirty()
        if sid != self.plan.steps[self.current].id:
            return
        if status["state"] == "verified":
            self.say(f"Step {self.current + 1} verified. {status['message']}", kind="verify",
                     data={"state": "verified", "evidence": status.get("evidence")})
            asyncio.get_running_loop().call_later(1.5, self._advance_if, sid)
        elif status["state"] == "failed":
            self.say(status["message"], kind="verify", data={"state": "failed", "evidence": status.get("evidence")})

    def _advance_if(self, sid: int) -> None:
        if not self.plan or self.plan.steps[self.current].id != sid:
            return
        if self.current + 1 < len(self.plan.steps):
            self._start_step(self.current + 1)
        else:
            self.complete = True
            self.say("All steps verified. Project complete. Nice work!")
            self.mark_dirty()

    def confirm_step(self) -> Verdict:
        if not self.plan or self.complete:
            return Verdict(False, "no_step", "No active step.")
        step = self.plan.steps[self.current]
        if step.check.type != "manual":
            st = self.step_status.get(step.id, {})
            return Verdict(False, "auto", f"This step is checked automatically. Status: {st.get('message', '')}")
        self._on_verify({"step_id": step.id, "state": "verified", "message": "Marked done by you.",
                         "evidence": "user confirmation", "t": time.time()})
        return Verdict(True, "ok", "Marked done.")

    def recheck(self) -> Verdict:
        if not self.plan or self.complete:
            return Verdict(False, "no_step", "No active step.")
        step = self.plan.steps[self.current]
        check_pins = {step.check.pin, step.check.in_pin, step.check.out_pin} - {None}
        self.engine.start(step, avoid_pins=set(self.plan.pins.values()) - check_pins)
        return Verdict(True, "ok", "Re-checking this step.")

    # ---- parts, missing parts, auto-fetch -----------------------------------------------
    def _on_handed(self, cls: str) -> None:
        self.with_user[cls] += 1
        self.mark_dirty()

    def parts_rows(self) -> list[dict]:
        if not self.plan:
            return []
        counts = self.ws.counts()
        rows = []
        for p in self.plan.parts:
            info = PARTS.get(p.cls)
            if not info:
                rows.append({"cls": p.cls, "name": p.cls, "need": p.qty, "have": None, "status": "unchecked",
                             "spec": p.spec, "note": "not detectable: check yourself"})
                continue
            have = counts.get(p.cls, 0) + self.with_user[p.cls]
            if self.ctrl.holding == p.cls and not self.ws.find(p.cls, zones=("claw",), max_age=1.0):
                have += 1
            status = "ok" if have >= p.qty else ("missing" if have == 0 else "short")
            note = "type detected; value unverified" if p.spec and have else None
            rows.append({"cls": p.cls, "name": name_of(p.cls), "need": p.qty, "have": have, "status": status,
                         "spec": p.spec, "note": note})
        return rows

    def _monitor_tick(self) -> None:
        self.ctrl.tick()
        if not self.plan or self.complete:
            return
        installed = Counter(t.cls for t in self.ws.find_all(zones=("build",), stable=True, max_age=1.0))
        for cls, n in installed.items():
            diff = n - self._installed_prev.get(cls, 0)
            if diff > 0 and self.with_user[cls] > 0:
                self.with_user[cls] = max(0, self.with_user[cls] - diff)
        self._installed_prev = installed
        self._missing_check(self.parts_rows())
        self._auto_fetch(installed)
        self.mark_dirty()

    def _missing_check(self, rows: list[dict]) -> None:
        now = time.monotonic()
        needed = {c for s in self.plan.steps[self.current:] for c in s.parts_needed}
        counts = self.ws.counts()
        for r in rows:
            cls = r["cls"]
            if r["status"] in ("missing", "short") and cls in needed:
                since = self.missing_since.setdefault(cls, now)
                if now - since >= 2.0 and cls not in self.offered:
                    self.offered.add(cls)
                    self._flag_missing(cls, counts)
            elif r["status"] == "ok":
                self.missing_since.pop(cls, None)
                self.offered.discard(cls)
                if self.offer and self.offer["missing"] == cls:
                    self.offer = None

    def _flag_missing(self, cls: str, counts: dict) -> None:
        used = {p.cls for p in self.plan.parts}
        cands = [c for c in SUBSTITUTES.get(cls, []) if counts.get(c[0], 0) > 0 and c[0] not in used]
        name = name_of(cls)
        self.log.add("verify", f"Missing part: {name}")
        if cands:
            sub, why, diff = cands[0]
            self.offer = {"id": int(time.time() * 1000), "missing": cls, "substitute": sub,
                          "missing_name": name, "substitute_name": name_of(sub), "why": why, "difference": diff}
            self.say(f"I can't find the {name} anywhere on the table. I can see a {name_of(sub)}: {why} "
                     f"Difference: {diff} Use it instead?", kind="offer", data=self.offer)
        else:
            self.say(f"I can't find the {name} anywhere on the table, and nothing I can see is a safe "
                     "substitute. Please put one on a pickup pad.", kind="warn")

    def accept_offer(self) -> Verdict:
        o = self.offer
        if not o or not self.plan:
            return Verdict(False, "no_offer", "There's no substitution to accept.")
        self.plan.substitute(o["missing"], o["substitute"])
        self.offer = None
        self.offered.discard(o["missing"])
        self.missing_since.pop(o["missing"], None)
        self.log.add("info", f"Substitution accepted: {o['substitute']} for {o['missing']}")
        self.say(f"Plan updated: using the {o['substitute_name']} instead of the {o['missing_name']}.")
        if o["substitute"] in self.plan.steps[self.current].parts_needed:
            self._start_step(self.current)
        self.mark_dirty()
        return Verdict(True, "ok", "Substitution accepted.")

    def decline_offer(self) -> Verdict:
        if not self.offer:
            return Verdict(False, "no_offer", "There's no substitution pending.")
        self.say(f"OK, I'll wait for the {self.offer['missing_name']}.")
        self.offer = None
        self.mark_dirty()
        return Verdict(True, "ok", "Declined.")

    def _auto_fetch(self, installed: Counter) -> None:
        if self.ctrl.mode != "AUTO" or self.ctrl.busy or self.ctrl.holding or self.ctrl.paused:
            return
        step = self.plan.steps[self.current]
        if self.step_status.get(step.id, {}).get("state") == "verified":
            return
        for cls in step.parts_needed:
            if not PARTS.get(cls, {}).get("pickable"):
                continue
            key = (step.id, cls)
            if key in self.fetch_attempted or self.with_user[cls] > 0 or installed.get(cls, 0) > 0:
                continue
            cand = self.ws.find(cls, zones=self.ws.pad_zones, stable=True, max_age=0.5)
            if not cand:
                other = self.ws.find(cls, zones=("loose", "handoff"), stable=True, max_age=0.5)
                if other and key not in self.reach_warned:
                    self.reach_warned.add(key)
                    self._highlight(other.id)
                    self.say(f"I can see the {name_of(cls)}, but it's outside my reach. Put it on a pickup pad "
                             "(P1-P4) and I'll bring it over.", kind="warn")
                continue
            v = self.ctrl.request_fetch(cand, auto=True)
            if v.ok:
                self.fetch_attempted.add(key)
            elif v.reason not in ("not_stable", "hand_in_path", "busy", "paused", "arm_offline", "needs_rehome"):
                self.fetch_attempted.add(key)
                self.say(v.message, kind="warn")
            return

    # ---- actions (UI, voice, GPT) ------------------------------------------------------
    def _track(self, cls: str | None = None, track_id: int | None = None, for_fetch: bool = False):
        if track_id is not None:
            t = self.ws.tracks.get(int(track_id))
            return t if t and self.ws.frame_ts - t.last_seen <= 1.0 else None
        if not cls:
            return None
        cands = self.ws.find_all(cls, max_age=1.0)
        if for_fetch:
            order = {**{z: 0 for z in self.ws.pad_zones}, "loose": 1, "handoff": 1, "claw": 2, "build": 3}
            cands.sort(key=lambda t: (order.get(t.zone, 2), -t.conf_avg))
        return cands[0] if cands else None

    def act_fetch(self, cls: str | None = None, track_id: int | None = None, announce: bool = True) -> Verdict:
        v = self.ctrl.request_fetch(self._track(cls, track_id, for_fetch=True))
        if not v.ok and announce:
            self.say(v.message, kind="warn")
        return v

    def act_point(self, cls: str | None = None, track_id: int | None = None, announce: bool = True) -> Verdict:
        v = self.ctrl.request_point(self._track(cls, track_id))
        if announce:
            self.say(v.message, kind="say" if v.ok else "warn")
        return v

    def _preferred(self) -> list[str]:
        if not self.plan:
            return []
        step = self.plan.steps[min(self.current, len(self.plan.steps) - 1)]
        return step.parts_needed + [p.cls for p in self.plan.parts]

    def _exec_command(self, action: str, cls: str | None) -> None:
        c = self.ctrl
        if action == "stop":
            c.stop("chat/voice")
            self.say("Stopped. DUM-E is frozen in place.")
            return
        if action == "fetch":
            self.act_fetch(cls)
            return
        if action == "point":
            self.act_point(cls)
            return
        v = {"pause": c.pause, "resume": c.resume, "continue": c.request_continue, "release": c.request_release,
             "grip": c.request_grip, "hold": c.request_hold, "done": self.confirm_step,
             "recheck": self.recheck}[action]()
        self.say(v.message, kind="say" if v.ok else "warn")

    async def _exec_tool(self, name: str, args: dict) -> dict:
        if name == "request_part":
            return self.act_fetch(args.get("part_class"), announce=False).as_dict()
        if name == "point_to":
            return self.act_point(args.get("part_class"), announce=False).as_dict()
        if name == "hold_item":
            return self.ctrl.request_hold().as_dict()
        if name == "release_item":
            return self.ctrl.request_release().as_dict()
        if name == "recheck_step":
            return self.recheck().as_dict()
        if name == "propose_substitute":
            miss, cand = args.get("missing_class"), args.get("candidate_class")
            allowed = [c for c in SUBSTITUTES.get(miss, []) if c[0] == cand]
            if not allowed:
                return {"ok": False, "message": "Not an approved substitution; don't suggest it as compatible."}
            if not self.ws.find(cand, max_age=1.0):
                return {"ok": False, "message": f"No {name_of(cand)} is visible."}
            _, why, diff = allowed[0]
            self.offer = {"id": int(time.time() * 1000), "missing": miss, "substitute": cand,
                          "missing_name": name_of(miss), "substitute_name": name_of(cand), "why": why,
                          "difference": diff}
            self.mark_dirty()
            return {"ok": True, "message": "Offer shown to the user with Accept/Decline buttons."}
        return {"ok": False, "message": f"unknown tool {name}"}

    async def handle_chat(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self._user_msg(text)
        if self.pending_intake:
            self.pending_intake["answers"].append(text)
            await self._run_intake()
            return
        cmd = parse_command(text, self._preferred())
        if cmd:
            self._exec_command(*cmd)
            return
        ideas = re.search(r"what (can|could) i (build|make)", text.lower())
        if not self.plan and not ideas and not is_question_about_part(text, []):
            self.pending_intake = {"request": text, "manual": "", "images": [], "answers": []}
            await self._run_intake()
            return
        if self.ai.online:
            try:
                reply = await self.ai.converse(self._system_prompt(), self._history(), self._exec_tool)
                if reply:
                    self.say(reply)
                return
            except AssistantError:
                self.say("GPT is unavailable right now, so I'm answering from my offline notes.", kind="warn",
                         dedupe=True)
        self.say(self._offline_answer(text))

    def _history(self) -> list[dict]:
        out = []
        for m in self.chat[-16:]:
            out.append({"role": "user" if m["role"] == "user" else "assistant", "content": m["text"]})
        return out

    def _system_prompt(self) -> str:
        style = ("Teacher mode: explain what parts do and why each connection matters, in 2-5 short sentences."
                 if self.style == "teacher" else "Expert mode: be terse, one or two lines, just the connection.")
        lines = ["You are JARVIS, the assistant on an electronics workbench with a camera and a robot arm "
                 "called DUM-E. The user assembles; DUM-E only fetches, points and holds.", style,
                 "Rules: use tools for any arm action and report the tool result honestly. Never say a step is "
                 "verified; only the verification system decides that, and you report its status. Distinguish a "
                 "detected part type from a verified specification (e.g. resistor value is unverified unless the "
                 "user confirmed it). Ask at most one targeted question. Keep replies short; they may be "
                 "read aloud."]
        if self.plan:
            lines.append(f"Project: {self.plan.title}. {self.plan.summary}")
            for i, s in enumerate(self.plan.steps):
                st = self.step_status.get(s.id, {}).get("state", "waiting")
                mark = "->" if i == self.current else "  "
                lines.append(f"{mark} Step {i + 1} [{st}] {s.title}: {s.instruction}")
            cur = self.plan.steps[self.current]
            lines.append(f"Current step verification: {self.step_status.get(cur.id, {}).get('message', '')}")
            lines.append("Parts: " + "; ".join(f"{r['name']} {r['have']}/{r['need']} ({r['status']})"
                                               for r in self.parts_rows()))
        else:
            lines.append("No project loaded yet. If asked what could be built, suggest 2-3 projects from the "
                         "visible parts and say what else each needs.")
        lines.append(f"Workspace (camera): {self.ws.summary()}")
        a = self.ctrl
        lines.append(f"DUM-E: mode {a.mode}, status {a.status}, holding {a.holding or 'nothing'}, "
                     f"{'online' if self.arm_link.connected else 'OFFLINE'}.")
        return "\n".join(lines)

    def _offline_answer(self, text: str) -> str:
        t = text.lower()
        cls = is_question_about_part(text, self._preferred())
        if cls:
            n = name_of(cls)
            return f"{n[0].upper() + n[1:]}: {PARTS[cls]['function']}"
        if "why" in t and self.plan:
            ex = self.plan.steps[self.current].explain
            if ex:
                return ex
        if re.search(r"what (can|could) i (build|make)", t):
            return (f"I can see: {self.ws.summary()} Offline, I can guide the switch + LED build: it needs an "
                    "ESP32, breadboard, resistor, LED and a switch.")
        return ("I'm running without GPT, so I understand direct commands: \"point to the LED\", \"fetch the "
                "resistor\", \"hold this wire\", \"grip\", \"release\", \"stop\", \"check again\", or questions like "
                "\"what does a resistor do?\".")

    # ---- identify ---------------------------------------------------------------------------
    async def identify(self, track_id: int) -> Verdict:
        t = self._track(track_id=track_id)
        frame, _ = self.camera.latest()
        if t is None or frame is None:
            return Verdict(False, "not_detected", "That part isn't visible any more.")
        if not self.ai.online:
            msg = (f"Part identification needs GPT (set OPENAI_API_KEY). The detector says {name_of(t.cls)} "
                   f"({t.conf_avg:.0%}).")
            self.say(msg, kind="warn")
            return Verdict(False, "offline", msg)
        x1, y1, x2, y2 = (int(v) for v in t.bbox)
        h, w = frame.shape[:2]
        crop = frame[max(0, y1 - 20):min(h, y2 + 20), max(0, x1 - 20):min(w, x2 + 20)]
        ok, buf = cv2.imencode(".jpg", crop)
        if not ok:
            return Verdict(False, "crop_failed", "Couldn't crop the image.")
        try:
            res = await self.ai.identify(base64.b64encode(buf.tobytes()).decode(),
                                         f"{t.cls} ({t.conf_avg:.0%})")
        except AssistantError as e:
            self.say(f"Identification failed: {e}", kind="warn")
            return Verdict(False, "error", str(e))
        pc = res.get("part_class", "unknown")
        conf = float(res.get("confidence", 0) or 0)
        self.say(f"That looks like a {res.get('label', pc)} ({conf:.0%} confident, from GPT, unconfirmed). "
                 f"Markings: {res.get('markings') or 'none visible'}. Not verified from the image: "
                 f"{res.get('spec_note') or 'exact specification'}. Is that right?", kind="identify",
                 data={"track_id": t.id, "part_class": pc if pc in PARTS else None})
        return Verdict(True, "ok", "Identification shown.")

    def confirm_identify(self, track_id: int, cls: str) -> Verdict:
        t = self._track(track_id=track_id)
        if t is None or cls not in PARTS:
            return Verdict(False, "bad", "Can't confirm that part.")
        self.ws.add_override(t.x, t.y, cls)
        self.say(f"Thanks. Marked as {name_of(cls)} (confirmed by you).")
        return Verdict(True, "ok", "Confirmed.")

    # ---- settings / calibration / sim -------------------------------------------------------
    def update_settings(self, body: dict) -> Verdict:
        if "speed" in body:
            self.ctrl.speed = int(max(10, min(100, int(body["speed"]))))
        if "min_conf" in body:
            self.S.vision.min_conf = float(max(0.3, min(0.95, float(body["min_conf"]))))
        if body.get("style") in ("teacher", "expert"):
            self.style = body["style"]
        self.log.add("info", f"Settings: speed {self.ctrl.speed}%, min conf {self.S.vision.min_conf}, "
                             f"style {self.style}")
        self.mark_dirty()
        return Verdict(True, "ok", "Settings updated.")

    async def calibrate_table(self) -> Verdict:
        frame, _ = self.camera.latest()
        if frame is None:
            return Verdict(False, "no_frame", "No camera frame.")
        ok, msg = await asyncio.to_thread(self.calib.calibrate_from_frame, frame, self.S.layout,
                                          self.S.camera != "sim")
        self.log.add("info" if ok else "error", msg)
        self.vision_warning = None if ok else self.vision_warning
        self.mark_dirty()
        return Verdict(ok, "ok" if ok else "failed", msg)

    def arm_calibration(self, action: str, body: dict) -> Verdict:
        """Jog-to-dot calibration: go to a pad's nominal grip pose, jog the tip onto the dot, record, fit."""
        c = self.ctrl
        if action == "goto":
            if c.mode != "MANUAL":
                return Verdict(False, "not_manual", "Switch to MANUAL for arm calibration.")
            i = int(body.get("pad", 0))
            if not 0 <= i < len(self.ws.pads):
                return Verdict(False, "bad_pad", "Unknown pad.")
            r, phi = self.kin.polar(*self.ws.pads[i])
            th = self.kin.theta_for_height(self.S.layout.pad_grip_height)
            v = check_ready(c.readiness(), allow_holding=True)
            if v:
                return v
            target = self.kin.to_servo(phi, th, self.S.servo.claw_closed)
            self._cal_nominal = target
            c._launch("calibration move", self.arm_link.move(target, 30, f"calibration pad P{i + 1}"))
            return Verdict(True, "ok", f"Moving to pad P{i + 1}. Jog until the claw tip touches the dot, then Record.")
        if action == "record":
            nominal = getattr(self, "_cal_nominal", None)
            if nominal is None:
                return Verdict(False, "no_target", "Go to a pad first.")
            self.calib.record_arm_sample(nominal, list(self.arm_link.joints))
            self.log.add("info", f"Arm calibration sample: nominal {nominal} -> actual {self.arm_link.joints}")
            return Verdict(True, "ok", f"Recorded sample {len(self.calib.arm_samples)}.")
        if action == "fit":
            if not self.calib.arm_samples:
                return Verdict(False, "no_samples", "Record at least one sample first.")
            n = len(self.calib.arm_samples)
            offs = self.calib.fit_arm_offsets()
            self.kin.offsets = list(offs)
            self.log.add("info", f"Arm joint offsets fitted from {n} samples: {offs}")
            return Verdict(True, "ok", f"Offsets J0 {offs[0]:+.1f} deg, J1 {offs[1]:+.1f} deg (from {n} samples), saved.")
        return Verdict(False, "bad_action", f"Unknown calibration action {action}")

    def sim_action(self, action: str, body: dict) -> Verdict:
        sc = self.scene
        if sc is None:
            return Verdict(False, "no_sim", "Simulator is not active.")
        cls = body.get("cls")
        pin = body.get("pin")
        if action == "remove":
            ok = sc.remove_part(cls)
        elif action == "restore":
            sc.reset()
            ok = True
        elif action == "install":
            ok = sc.install(cls, int(pin) if pin not in (None, "") else None)
        elif action == "press":
            self.log.add("info", f"SIM: {sc.press_switch()}")
            return Verdict(True, "ok", "Switch actuated.")
        elif action == "occlude":
            ok = sc.occlude(cls or "led", float(body.get("secs", 3)))
        elif action == "nudge":
            ok = sc.nudge_part(cls)
        elif action == "drop_comms" and self.sim_arm:
            self.sim_arm.drop_comms(float(body.get("secs", 2)))
            ok = True
        elif action == "fail_grip":
            sc.fail_next_grip = True
            ok = True
        elif action == "estop" and self.sim_arm:
            self.sim_arm.set_estop(bool(body.get("on", True)))
            ok = True
        else:
            return Verdict(False, "bad_action", f"Unknown sim action {action}")
        self.log.add("info", f"SIM: {action} {cls or ''} {pin if pin is not None else ''}".strip())
        return Verdict(ok, "ok" if ok else "failed", "Done." if ok else "Nothing to do.")

    # ---- snapshot ------------------------------------------------------------------------------
    def snapshot(self, include_chat: bool = False) -> dict:
        L = self.S.layout
        project = None
        if self.plan:
            project = {"id": self.plan.id, "title": self.plan.title, "summary": self.plan.summary,
                       "board": self.plan.board, "source": self.plan.source, "current": self.current,
                       "complete": self.complete, "notes": self.plan.notes, "pins": self.plan.pins,
                       "steps": [{"index": i, "id": s.id, "title": s.title, "instruction": s.instruction,
                                  "explain": s.explain, "parts_needed": s.parts_needed, "check": s.check.type,
                                  "schematic_url": self._schematic_url(i),
                                  "status": self.step_status.get(s.id, {"state": "waiting"})}
                                 for i, s in enumerate(self.plan.steps)]}
        d = {
            "mode": self.ctrl.mode,
            "arm": {**self.ctrl.snapshot(), "port": self.S.arm_port},
            "board": {"connected": self.board.connected, "chip": self.board.chip, "port": self.S.board_port,
                      "registered": self.engine.registered_chip},
            "vision": {"camera": self.S.camera, "detector": self.detector.name,
                       "calibration": self.calib.source if self.calib.ok else "none", "fps": round(self.fps, 1),
                       "warning": self.vision_warning, "camera_error": getattr(self.camera, "error", None)},
            "layout": {"pads": [[round(x), round(y)] for x, y in self.ws.pads],
                       "handoff": [round(v) for v in self.ws.handoff], "build_zone": list(L.build_zone),
                       "ring_r": round(self.kin.ring_radius(L.pad_grip_height) or 0),
                       "table_x": list(L.table_x), "table_y": list(L.table_y),
                       "base_range": [self.S.geo.base_min_deg, self.S.geo.base_max_deg],
                       "keepout": list(self.S.geo.keepout_phi)},
            "project": project, "parts": self.parts_rows(), "offer": self.offer,
            "pending_question": self.pending_question,
            "settings": {"speed": self.ctrl.speed, "min_conf": self.S.vision.min_conf, "style": self.style},
            "sim": self.scene is not None, "sim_arm": self.sim_arm is not None,
            "ai": {"online": self.ai.online, "model": self.S.openai_model},
        }
        if include_chat:
            d["chat"] = self.chat[-150:]
        return d
