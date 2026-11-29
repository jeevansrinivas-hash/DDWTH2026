"""Session orchestrator: owns every subsystem and the project state, and publishes state to the UI."""
from __future__ import annotations

import asyncio
import base64
import itertools
import math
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
from .config import DATA_DIR, ROOT, Settings
from .events import EventLog, Hub
from .links import ArmLink, BoardLink, SerialTransport
from .models import ProjectPlan
from .safety import plan_is_unsafe, plan_safety, step_safety
from .schematic import wiring_svg as render_wiring
from .verify.engine import VerificationEngine
from .verify.sim_board import SimBoard
from .vision.calibration import Calibration, find_surface_quad, order_quad, quad_ok, sim_homography
from .vision.camera import OpenCVCamera, SimCamera, list_cameras, unique_cameras
from .vision.dataset import TrainingData
from .vision.sandbox import Sandbox
from .vision.twin import TwinPart, TwinRenderer, TwinState
from .vision.detector import GptVisionDetector, make_detector
from .vision.sim_scene import SimScene
from .vision.workspace import Workspace


IDEAS_RE = re.compile(r"what (can|could|should|else can) i (build|make|do)|what (else|other) (components|parts)"
                      r"|other (components|parts) (i|to)|project ideas|ideas? (for|with)|what to (build|make)")


class Session:
    def __init__(self, settings: Settings | None = None, persist: bool = True) -> None:
        S = self.S = settings or Settings()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.hub = Hub()
        self.log = EventLog(self.hub, DATA_DIR / "logs" if persist else None)
        self.calib = Calibration(DATA_DIR / "calibration.json" if persist
                                 else Path(tempfile.mkdtemp(prefix="jarvis-")) / "calibration.json", S.layout)
        self.kin = Kinematics(S.geo, S.servo, self.calib.joint_offsets)
        self.sim_kin = Kinematics(S.geo, S.servo)  # simulator ground truth: no calibration offsets
        self.scene = SimScene(self.sim_kin, S.layout, S.vision) if S.any_sim else None
        if S.camera == "sim":
            self.camera = SimCamera(self.scene)
            self.calib.set_homography(sim_homography(S.layout, S.vision), "sim")
        else:
            self.camera = OpenCVCamera(S.camera, log=self.log)
        self.detector = make_detector(S.detector, S.camera, S.yolo_weights, self.scene, self.log,
                                      model=S.openai_model, gpt_interval=S.gpt_detect_secs,
                                      world_weights=S.world_weights, world_extra=S.world_extra,
                                      identify=S.identify, vision_model=S.vision_model)
        self.dataset = TrainingData(ROOT / "dataset")
        self._labeler = None  # one-shot online labeller for training photos, made on first use
        self.auto_calibrate = True  # look for the table by itself while uncalibrated
        self._plan_rev = 0  # bumps with each new plan, so the browser never shows an old diagram
        self.wrong_warned: set[tuple[int, str]] = set()
        self.twin = TwinRenderer()
        self._twin_tip: tuple[float, float, float] | None = None
        self.sandbox: Sandbox | None = None  # a captured simulation of the table, when one is open
        self._auto_try = 0.0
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
                                  calibrated=lambda: self.calib.usable)
        self.ctrl.highlight = self._highlight
        self.ctrl.virtual = S.virtual_arm
        if self.ctrl.virtual:  # nothing physical can be hit, so the arm may act on its own
            self.ctrl.mode = "AUTO"
        self.engine = VerificationEngine(self.board, self.ws, self.camera, BOARDS["esp32_devkitc"], self.log,
                                         self._on_verify)
        self.ai = Assistant(S.openai_model, self.log)
        self.style = S.style
        self._sync_layout()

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
        for name, coro in (("robot arm", self.arm_link.start()), ("project board", self.board.start())):
            try:
                await coro
            except Exception as e:
                self.log.add("error", f"Could not open {name}: {e}")
        self._tasks = [asyncio.create_task(c) for c in (
            self._vision_loop(), self._monitor_loop(), self._state_loop(), self._track_loop())]
        self.log.add("info", f"Octo started (camera={self.S.camera}, detector={self.detector.name}, "
                             f"arm={self.S.arm_port}, board={self.S.board_port}, "
                             f"GPT={'online' if self.ai.online else 'offline'})")
        self.say("Octo online. Type what you want to build in the box below, or attach the project manual.")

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
            self.log.add("info", f"Octo: {text}")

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

    async def _track_loop(self) -> None:
        """Keeps the table grid locked to the table when the camera moves (real cameras only)."""
        if self.S.camera == "sim":
            return
        while True:
            await asyncio.sleep(0.6)
            frame, _ = self.camera.latest()
            if frame is None:
                continue
            try:
                changed = await asyncio.to_thread(self.calib.track, frame)
            except Exception as e:  # never let tracking take the app down
                self.log.add("error", f"Table tracking failed: {e}")
                await asyncio.sleep(3)
                continue
            if self.calib.frame_size is None:
                self.calib.frame_size = (frame.shape[1], frame.shape[0])
            if not self.calib.ok and self.auto_calibrate and time.monotonic() - self._auto_try > 4.0:
                self._auto_try = time.monotonic()
                if await self._try_auto_calibrate(frame):
                    changed = True
            warn = None
            if not self.calib.ok:
                warn = ("No grid yet: looking for the table. Get all four table corners in view, or press Click "
                        "corners under the camera. Parts are still identified." if self.auto_calibrate else
                        "No grid: press Auto-calibrate or Click corners under the camera.")
            elif self.calib.tracking == "lost":
                warn = ("Lost track of the table: the camera moved a lot or the view is blocked. Move it back, or "
                        "calibrate again. The arm won't reach for parts until then.")
            if changed:
                self.mark_dirty()
            if warn != self.vision_warning:
                self.vision_warning = warn
                if warn:
                    self.log.add("error", warn)
                elif self.calib.tracking == "locked":
                    self.log.add("info", "Table tracking locked.")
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
                res = await self.ai.intake(req, pi["manual"], pi["images"], BOARDS["esp32_devkitc"].safe_io, CURATED,
                                           on_table=self._on_table())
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

    def wiring_svg(self, idx: int) -> str | None:
        if not self.plan or not 0 <= idx < len(self.plan.steps):
            return None
        before = [w for s in self.plan.steps[:idx] for w in s.wiring]
        step = self.plan.steps[idx]
        return render_wiring(step.wiring, before, f"Step {idx + 1}: {step.title}")

    def _load_plan(self, plan: ProjectPlan) -> None:
        unsafe = plan_is_unsafe(plan)
        if unsafe:
            self.log.add("error", f"Plan refused: {plan.title}")
            self.say(unsafe, kind="warn")
            self.mark_dirty()
            return
        self._plan_rev += 1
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
        self.say("Before you start:\n" + "\n".join(f"- {n}" for n in plan_safety(plan)), kind="safety")
        self.wrong_warned: set[tuple[int, str]] = set()
        if plan.tips:
            self.say("Suggestions for better parts:\n" + "\n".join(f"- {t}" for t in plan.tips), kind="tip")
        unsupported = [p.cls for p in plan.parts if not p.supported]
        if unsupported:
            self.say(f"I can't detect these, so check them yourself: {', '.join(unsupported)}.", kind="warn")
        if plan.steps:
            self._start_step(0)
        self.mark_dirty()

    # ---- project ideas from what's on the table -----------------------------------------------------------
    def parts_seen(self) -> list[tuple[str, str]]:
        """(class, model detail) of every part on the table: the captured simulation while one is open (that's
        what the user is looking at), else what the camera saw in the last few seconds."""
        if self.sandbox:
            return [(it.cls, it.detail) for it in self.sandbox.items]
        out = [(t.cls, t.detail) for t in self.ws.visible(3.0)
               if t.zone != "claw" and t.cls != "unidentified"]
        if not out:
            out = [(c, "") for c, n in self.ws.counts().items() for _ in range(n)]
        return out

    def _on_table(self) -> str:
        groups: dict[str, list[str]] = {}
        for cls, detail in self.parts_seen():
            groups.setdefault(cls, []).append(detail)
        out = []
        for cls, details in sorted(groups.items()):
            models = sorted({d for d in details if d})
            out.append(f"{name_of(cls)} x{len(details)}" + (f" ({', '.join(models)})" if models else ""))
        return ", ".join(out)

    async def suggest_projects(self, echo: bool = True) -> Verdict:
        on_table = self._on_table()
        if not on_table:
            self.say("I can't see any parts on the table yet. Lay out your components where the camera can see "
                     "them, then ask again.", kind="warn")
            return Verdict(False, "no_parts", "No parts in view.")
        if echo:
            self._user_msg("What can I build with the parts on the table?")
        ideas: list[dict] = []
        if self.ai.online:
            try:
                res = await self.ai.ideas(on_table)
                for i in (res.get("ideas") or [])[:4]:
                    if isinstance(i, dict) and i.get("title") and i.get("request"):
                        ideas.append({"title": str(i["title"])[:80], "summary": str(i.get("summary", ""))[:200],
                                      "uses": [str(u)[:40] for u in (i.get("uses") or [])][:8],
                                      "extra_parts": [{"name": str(e.get("name", ""))[:40],
                                                       "why": str(e.get("why", ""))[:120]}
                                                      for e in (i.get("extra_parts") or []) if isinstance(e, dict)][:3],
                                      "difficulty": str(i.get("difficulty", ""))[:10],
                                      "request": str(i["request"])[:300]})
            except (AssistantError, TypeError, ValueError, AttributeError) as e:
                self.log.add("error", f"GPT ideas failed: {e}")
        if not ideas:
            ideas = self._offline_ideas()
        if not ideas:
            self.say(f"I can see: {on_table}. Offline I can only plan a switch + LED build; add an API key for "
                     "more ideas.", kind="warn")
            return Verdict(False, "no_ideas", "No ideas offline for these parts.")
        self.say(f"I can see: {on_table}. Here's what you could build. Pick one and I'll plan it step by step.",
                 kind="ideas", data={"ideas": ideas})
        return Verdict(True, "ok", f"{len(ideas)} ideas.")

    def _offline_ideas(self) -> list[dict]:
        counts: dict[str, int] = {}
        for cls, _ in self.parts_seen():
            counts[cls] = counts.get(cls, 0) + 1
        sw = next((c for c in ("push_button", "slide_switch") if counts.get(c)), None)
        if counts.get("led") and sw:
            label = name_of(sw)
            return [{"title": f"{label.capitalize()}-controlled LED", "difficulty": "easy",
                     "summary": f"Use the {label} to switch an LED on through the ESP32.",
                     "uses": ["LED", label, "resistor", "ESP32 board"], "extra_parts": [],
                     "request": f"A {label} that turns on an LED with my ESP32. Switch on GPIO 32, LED on GPIO 25."}]
        return []

    def reset_project(self) -> None:
        self.engine.stop()
        self.plan, self.offer, self.pending_intake, self.pending_question = None, None, None, None
        self.complete = False
        self.say("Project cleared. What do you want to build?")
        self.mark_dirty()

    def _schematic_url(self, idx: int) -> str | None:
        if not self.plan:
            return None
        if self.plan.id != "switch_led":  # any other plan: a connection diagram, if the planner listed wires
            if any(s.wiring for s in self.plan.steps[:idx + 1]):
                return f"/api/wiring/{idx + 1}.svg?rev={self._plan_rev}"
            return None
        if not self.plan.steps[idx].schematic:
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

    async def check_wiring(self) -> Verdict:
        """An AI look at the build area for the current step. Advice only: it never marks a step verified."""
        if not self.plan or self.complete:
            return Verdict(False, "no_step", "No active step.")
        if not self.ai.online:
            msg = "The photo check needs an API key. The project board's electrical check still works."
            self.say(msg, kind="warn")
            return Verdict(False, "offline", msg)
        frame, _ = self.camera.latest()
        if frame is None:
            return Verdict(False, "no_frame", "No camera frame yet.")
        crop = self._build_crop(frame)
        ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 90])
        step = self.plan.steps[self.current]
        wires = "\n".join(f"- {w.frm} -> {w.to}" + (f" ({w.color})" if w.color else "") for s in
                          self.plan.steps[:self.current + 1] for w in s.wiring)
        self._user_msg("Check my wiring")
        try:
            res = await self.ai.check_wiring(base64.b64encode(buf.tobytes()).decode(),
                                             f"{step.title}: {step.instruction}", wires)
        except AssistantError as e:
            self.say(f"Couldn't check the photo: {e}", kind="warn")
            return Verdict(False, "failed", str(e))
        verdict = str(res.get("verdict", "cant_tell"))
        issues = [str(i)[:200] for i in (res.get("issues") or []) if str(i).strip()][:4]
        tip = str(res.get("tip", ""))[:200]
        head = {"looks_right": "From the photo, this looks right.",
                "problem": "From the photo, I think something's wrong:"}.get(
            verdict, "I can't tell from the photo.")
        body = "\n".join(f"- {i}" for i in issues)
        text = "\n".join(x for x in (head, body, tip, "(AI photo check: a second opinion, not a guarantee. The "
                                                      "step is only verified by the checks above.)") if x)
        self.log.add("verify", f"AI wiring look: {verdict} {issues}")
        self.say(text, kind="warn" if verdict == "problem" else "say")
        return Verdict(True, "ok", head)

    def _build_crop(self, frame):
        """The build area plus a margin, from the full-resolution frame (more detail for small parts)."""
        if not self.calib.ok:
            return frame
        x1, y1, x2, y2 = self.S.layout.build_zone
        pts = [self.calib.table_to_px(x, y) for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))]
        h, w = frame.shape[:2]
        us, vs = [p[0] for p in pts], [p[1] for p in pts]
        mx, my = 0.15 * (max(us) - min(us)), 0.15 * (max(vs) - min(vs))
        a, b = int(max(0, min(us) - mx)), int(min(w, max(us) + mx))
        c, d = int(max(0, min(vs) - my)), int(min(h, max(vs) + my))
        return frame[c:d, a:b] if b - a > 50 and d - c > 50 else frame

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
        self._wrong_part_check(installed)
        self._missing_check(self.parts_rows())
        self._auto_fetch(installed)
        self.mark_dirty()

    # parts that are always fine in the build area
    BUILD_BASICS = {"breadboard", "esp32_board", "jumper_wire", "microcontroller_board", "circuit_board",
                    "usb_cable", "wire"}

    def _wrong_part_check(self, installed: Counter) -> None:
        """A part in the build area that this project never uses is probably a mistake: say so once per step."""
        step = self.plan.steps[self.current]
        wanted = {p.cls for p in self.plan.parts} | {p.cls.replace(" ", "_").lower() for p in self.plan.parts}
        for cls in installed:
            key = (step.id, cls)
            if cls in wanted or cls in self.BUILD_BASICS or key in getattr(self, "wrong_warned", set()):
                continue
            self.wrong_warned.add(key)
            t = self.ws.find(cls, zones=("build",), max_age=1.0)
            if t:
                self._highlight(t.id)
            self.log.add("verify", f"Unexpected part in the build area: {cls}")
            self.say(f"There's a {name_of(cls)} in the build area, but this project doesn't use one. Take it out "
                     "so it doesn't end up in the circuit by mistake. (It's highlighted on the camera.)", kind="warn")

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
                     "substitute. Please put one " + ("on the table where the camera can see it." if self.ctrl.virtual
                                                      else "on a pickup pad."), kind="warn")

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
            if not PARTS.get(cls, {}).get("pickable", self.ctrl.virtual):
                continue
            key = (step.id, cls)
            if key in self.fetch_attempted or self.with_user[cls] > 0 or installed.get(cls, 0) > 0:
                continue
            zones = self.ws.pad_zones + (("loose", "handoff") if self.ctrl.virtual else ())
            cand = self.ws.find(cls, zones=zones, stable=True, max_age=0.5)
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
        sv = self._sim_command(action, cls)
        if sv is not None:
            self.say(sv.message, kind="say" if sv.ok else "warn")
            return
        if action == "stop":
            c.stop("chat/voice")
            self.say("Stopped. The arm is frozen in place.")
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
        if self.sandbox and name in ("request_part", "point_to", "release_item"):
            act = {"request_part": "fetch", "point_to": "point", "release_item": "release"}[name]
            return self._sim_command(act, args.get("part_class")).as_dict()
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
        if not self.plan and IDEAS_RE.search(text.lower()):
            self.pending_intake = self.pending_question = None
            await self.suggest_projects(echo=False)
            return
        if self.pending_intake:
            self.pending_intake["answers"].append(text)
            await self._run_intake()
            return
        cmd = parse_command(text, self._preferred())
        if cmd:
            self._exec_command(*cmd)
            return
        ideas = IDEAS_RE.search(text.lower())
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
        lines = ["You are Octo, the assistant on an electronics workbench with a camera and a robot arm "
                 "The user assembles; the arm only fetches, points and holds.", style,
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
        seen = self._on_table()
        where = "in the captured simulation" if self.sandbox else "on the table (camera)"
        lines.append(f"Parts {where}: {seen or 'none yet'}. When the user says 'them', 'these' or 'the ones you "
                     "detected', they mean exactly these parts: never ask which parts they mean.")
        if self.sandbox:
            lines.append("A captured simulation is open: arm commands act on the simulated arm, the real arm stays still.")
        lines.append(f"Live camera right now: {self.ws.summary()}")
        a = self.ctrl
        lines.append(f"The arm: mode {a.mode}, status {a.status}, holding {a.holding or 'nothing'}, "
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
            return (f"I can see: {self._on_table() or 'no parts yet'}. Offline, I can guide the switch + LED build: it needs an "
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

    # ---- what the camera view draws -------------------------------------------------------------------
    def _overlay(self) -> dict | None:
        x1, y1, x2, y2 = self.S.layout.build_zone
        pts = {"handoff": [self.ws.handoff[:2]], "build": [(x1, y2), (x2, y2), (x2, y1), (x1, y1)]}
        if not self.ctrl.virtual:  # the virtual arm picks from anywhere; pads only matter for the real one
            pts["pads"] = list(self.ws.pads)
        return self.calib.overlay(pts)

    def twin_state(self, dt: float = 0.1) -> TwinState:
        """What the digital twin draws: the real parts from the camera and the arm acting on them."""
        L = self.S.layout
        holding = self.ctrl.holding if self.ctrl.holding not in (None, "item") else None
        parts = []
        for t in self.ws.find_all(max_age=1.0):
            if t.zone == "claw":
                continue
            if holding and t.cls == holding and self.ctrl.vfrom and \
                    math.hypot(t.x - self.ctrl.vfrom[0], t.y - self.ctrl.vfrom[1]) < 45:
                continue  # in the twin it's in the arm's claw
            w, h = self._size_mm(t.bbox)
            parts.append(TwinPart(t.cls, t.x, t.y, w, h, t.detail, t.cls == "unidentified"))
        if self.ctrl.virtual:
            target = self.ctrl.vtip
            cur = self._twin_tip or target
            k = 1 - math.exp(-max(0.0, dt) / 0.22)
            tip = tuple(c + (g - c) * k for c, g in zip(cur, target))
            self._twin_tip = tip
            elbow = self._elbow_for(tip)
            claw_open = self.ctrl.vclaw == "open"
        else:
            phi, theta = self.ctrl._current()
            tip = self.ctrl._kin_tip(phi, theta)
            er, ez = self.kin.elbow_rz(theta)
            elbow = (*self.kin.xy(phi, er), ez)
            claw_open = self.ctrl._claw_now() > (self.S.servo.claw_open + self.S.servo.claw_closed) / 2
        held = next(iter(self.ws.find_all(holding, max_age=5.0)), None) if holding else None
        note = "lost the table: positions frozen" if self.calib.ok and not self.calib.usable else ""
        return TwinState(L.table_x, L.table_y, L.build_zone, tuple(self.ws.handoff[:2]), self.calib.ok, parts,
                         [(hd["x"], hd["y"]) for hd in self.ws.hands],
                         self.calib.spots_table() if self.calib.ok else [], tip, elbow, claw_open, holding,
                         held.detail if held else "", self.ctrl.status, self.ctrl.virtual, note)

    # ---- captured simulation ------------------------------------------------------------------------------
    def twin_view(self, dt: float = 0.1) -> TwinState:
        return self.sandbox.view(self._elbow_for) if self.sandbox else self.twin_state(dt)

    def capture_sim(self) -> Verdict:
        """Freeze what the camera sees into a simulation the arm can be tried on. Never moves the real arm."""
        if not self.calib.ok:
            return Verdict(False, "not_calibrated", "Calibrate the table first, so I know where the parts are.")
        live = self.twin_state()
        parts = [p for p in live.parts if not p.pending]
        if not parts:
            return Verdict(False, "empty", "I can't see any parts on the table to capture yet.")
        if self.sandbox:
            self.sandbox.stop()
        from .arm.planner import VIRTUAL_REACH_MM
        self.sandbox = Sandbox(parts, live, VIRTUAL_REACH_MM, say=lambda m, k="say": self.say(m, kind=k),
                               on_change=self.mark_dirty, speed=max(0.5, min(3.0, self.S.sim_speed)))
        names = ", ".join(sorted({name_of(p.cls) for p in parts}))
        self.log.add("info", f"Captured {len(parts)} parts into the simulation: {names}.")
        self.mark_dirty()
        return Verdict(True, "ok", f"Captured {len(parts)} parts into the simulation ({names}). Click a part, "
                                   "then click where the arm should put it, or say \"fetch the ...\". The real arm "
                                   "stays still.")

    def sim_live(self) -> Verdict:
        if self.sandbox:
            self.sandbox.stop()
        self.sandbox = None
        self.mark_dirty()
        return Verdict(True, "ok", "Back to the live camera.")

    def sim_do(self, action: str, body: dict) -> Verdict:
        if action == "capture":
            return self.capture_sim()
        if action == "live":
            return self.sim_live()
        sb = self.sandbox
        if sb is None:
            return Verdict(False, "no_sim", "Capture the table into the simulation first.")
        if action == "click":
            (x0, x1), (y0, y1) = sb.base.table_x, sb.base.table_y
            u, v = float(body.get("u", -1)), float(body.get("v", -1))
            if not (0 <= u <= 1 and 0 <= v <= 1):
                return Verdict(False, "bad_click", "Click inside the simulation.")
            ok, msg = sb.click(x0 + u * (x1 - x0), y1 - v * (y1 - y0))
        elif action == "fetch":
            iid = body.get("id", sb.selected)
            if iid is None and body.get("cls"):
                it = sb.find(body["cls"])
                iid = it.id if it else None
            if iid is None:
                return Verdict(False, "nothing", "Click a part in the simulation first.")
            ok, msg = sb.fetch(int(iid))
        elif action == "release":
            ok, msg = sb.release()
        elif action == "home":
            ok, msg = sb.home()
        elif action == "reset":
            ok, msg = sb.reset()
        elif action == "stop":
            sb.stop()
            ok, msg = True, "Simulation stopped."
        else:
            return Verdict(False, "bad_action", f"Unknown simulation action {action}.")
        return Verdict(ok, "ok" if ok else "refused", msg)

    def _sim_command(self, action: str, cls: str | None) -> Verdict | None:
        """While a simulation is open, arm commands act on it (the real arm stays still)."""
        sb = self.sandbox
        if sb is None or action not in ("fetch", "release", "stop", "point"):
            return None
        if action == "stop":
            self.ctrl.stop("chat/voice")
            sb.stop()
            return Verdict(True, "ok", "Stopped. The simulation and the arm are frozen.")
        if action == "release":
            ok, msg = sb.release()
            return Verdict(ok, "ok" if ok else "refused", msg)
        it = sb.find(cls) if cls else None
        if it is None:
            return Verdict(False, "not_found", f"There's no {name_of(cls) if cls else 'part'} in the simulation.")
        if action == "point":
            sb.selected = it.id
            self.mark_dirty()
            return Verdict(True, "ok", f"That's the {it.name}, highlighted in the simulation.")
        ok, msg = sb.fetch(it.id)
        return Verdict(ok, "ok" if ok else "refused", msg)

    def _size_mm(self, bbox) -> tuple[float, float]:
        x1, y1, x2, y2 = bbox
        a = self.calib.px_to_table(x1, y1)
        b = self.calib.px_to_table(x2, y1)
        c = self.calib.px_to_table(x1, y2)
        w = math.hypot(b[0] - a[0], b[1] - a[1])
        h = math.hypot(c[0] - a[0], c[1] - a[1])
        return max(8.0, min(220.0, w)), max(8.0, min(220.0, h))

    def _elbow_for(self, tip) -> tuple[float, float, float]:
        """The same two-link pose the camera view draws (shoulder on a post, elbow up)."""
        g = self._drawn_arm_geometry()
        tx, ty, tz = tip
        phi = math.atan2(ty, tx)
        r = math.hypot(tx, ty)
        dz = tz + g["claw"] - g["shoulder"]
        L1, L2 = g["upper"], g["fore"]
        d = min(math.hypot(r, dz), L1 + L2 - 1)
        cos_b = max(-1.0, min(1.0, (L1 * L1 + d * d - L2 * L2) / (2 * L1 * d or 1)))
        e = math.atan2(dz, r) + math.acos(cos_b)
        er = L1 * math.cos(e)
        return er * math.cos(phi), er * math.sin(phi), g["shoulder"] + L1 * math.sin(e)

    def _virtual_arm_geometry(self) -> dict | None:
        return self._drawn_arm_geometry() if self.ctrl.virtual else None

    def _drawn_arm_geometry(self) -> dict:
        """Link lengths for drawing the virtual arm: long enough to reach every corner of the table."""
        g = self.S.geo
        (x0, x1), (y0, y1) = self.S.layout.table_x, self.S.layout.table_y
        far = max(math.hypot(x, y) for x in (x0, x1) for y in (y0, y1))
        claw, post = g.claw_length, 160.0  # a lower post than the real arm keeps the drawing inside the view
        link = max(200.0, (math.hypot(far, post) - claw) / 2 + 15)
        return {"shoulder": post, "upper": round(link), "fore": round(link), "claw": claw,
                "handoff": [round(v) for v in self.ws.handoff[:2]]}

    # ---- table calibration ----------------------------------------------------------------------------------
    def _sync_layout(self) -> None:
        """With a real camera the calibrated surface defines the table extents the UI and planner use."""
        if self.S.camera != "sim" and self.calib.quad_ref is not None:
            self.S.layout.table_x, self.S.layout.table_y = self.calib.extents()

    def _calib_done(self, msg: str) -> Verdict:
        self._sync_layout()
        self.vision_warning = None
        self.log.add("info", msg)
        self.mark_dirty()
        return Verdict(True, "ok", msg)

    async def calibrate_table(self) -> Verdict:
        """Auto-calibrate: ArUco markers if all four are visible, else the table outline by computer vision,
        else the vision model. The user can always fall back to clicking the corners."""
        frame, _ = self.camera.latest()
        if frame is None:
            return Verdict(False, "no_frame", "No camera frame yet.")
        self.auto_calibrate = True
        if self.S.camera == "sim":
            ok, msg = await asyncio.to_thread(self.calib.calibrate_from_frame, frame, self.S.layout, False)
            self.log.add("info" if ok else "error", msg)
            self.mark_dirty()
            return Verdict(ok, "ok" if ok else "failed", msg)
        ok, msg = await asyncio.to_thread(self.calib.calibrate_from_frame, frame, self.S.layout, True)
        if ok:
            return self._calib_done(msg)
        quad, why = await asyncio.to_thread(find_surface_quad, frame)
        if quad is not None:
            await asyncio.to_thread(self.calib.set_surface, frame, quad, "auto")
            W, D = self.calib.size
            return self._calib_done(f"Table found by computer vision. Grid is {W:.0f} x {D:.0f} mm; set the real "
                                    f"size in Settings if it's different, and click the arm base if it isn't "
                                    f"where the green dot is.")
        if self.ai.online:
            h, w = frame.shape[:2]
            s = min(1.0, 1280 / max(h, w))
            ok_jpg, buf = cv2.imencode(".jpg", cv2.resize(frame, (int(w * s), int(h * s))) if s < 1 else frame)
            try:
                res = await self.ai.find_surface(base64.b64encode(buf.tobytes()).decode()) if ok_jpg else {}
                pts = [(float(x) * w / 1000, float(y) * h / 1000) for x, y in res.get("corners") or []]
            except (AssistantError, TypeError, ValueError) as e:
                res, pts = {"note": str(e)}, []
            if res.get("found") and len(pts) == 4 and quad_ok(order_quad(pts), w, h):
                await asyncio.to_thread(self.calib.set_surface, frame, pts, "ai")
                return self._calib_done("Table corners found by the vision model. Check the green grid sits on the "
                                        "table; if it's off, use Click corners.")
            why += f" The vision model couldn't find it either{': ' + res['note'] if res.get('note') else ''}."
        self.log.add("error", f"Auto-calibration failed: {why}")
        return Verdict(False, "failed", why)

    async def calibrate_manual(self, corners: list) -> Verdict:
        frame, _ = self.camera.latest()
        if frame is None:
            return Verdict(False, "no_frame", "No camera frame yet.")
        try:
            pts = [(float(p[0]), float(p[1])) for p in corners]
        except (TypeError, ValueError, IndexError):
            pts = []
        h, w = frame.shape[:2]
        if len(pts) != 4 or not quad_ok(order_quad(pts), w, h, min_frac=0.01):
            return Verdict(False, "bad_corners", "Those 4 points don't make a sensible table outline. Click the four "
                                                 "corners of the table (any order) and try again.")
        await asyncio.to_thread(self.calib.set_surface, frame, pts, "manual")
        return self._calib_done("Table calibrated from your clicks. The grid stays on the table if the camera moves.")

    def _need_calib(self) -> Verdict | None:
        if not self.calib.ok or self.calib.quad_ref is None:
            return Verdict(False, "uncalibrated", "Calibrate the table first.")
        return None

    def calibrate_base(self, point: list | None) -> Verdict:
        if (v := self._need_calib()):
            return v
        if point is None:
            self.calib.reset_base()
            return self._calib_done("Arm base reset to the default spot.")
        self.calib.set_base(float(point[0]), float(point[1]))
        return self._calib_done("Arm base set. All positions are now measured from there.")

    def add_spot(self, point: list, name: str) -> Verdict:
        if (v := self._need_calib()):
            return v
        name = (name or "").strip()[:40] or f"Spot {len(self.calib.spots) + 1}"
        self.calib.add_spot(float(point[0]), float(point[1]), name)
        sp = self.calib.spots_table()[-1]
        self.mark_dirty()
        msg = f"Marked {name} at x {sp['x']} mm, y {sp['y']} mm from the arm base. It stays put if the camera moves."
        self.log.add("info", msg)
        return Verdict(True, "ok", msg)

    def clear_spots(self) -> Verdict:
        self.calib.clear_spots()
        self.mark_dirty()
        return Verdict(True, "ok", "Spots cleared.")

    def rotate_grid(self) -> Verdict:
        if (v := self._need_calib()):
            return v
        self.calib.rotate()
        return self._calib_done("Grid turned a quarter turn.")

    def set_surface_size(self, width, depth) -> Verdict:
        try:
            W, D = float(width), float(depth)
        except (TypeError, ValueError):
            return Verdict(False, "bad_size", "Enter the width and depth in mm.")
        if not (50 <= W <= 5000 and 50 <= D <= 5000):
            return Verdict(False, "bad_size", "Width and depth must be between 50 and 5000 mm.")
        self.calib.set_size(W, D)
        return self._calib_done(f"Table size set to {W:.0f} x {D:.0f} mm.")

    def reset_calibration(self) -> Verdict:
        self.calib.reset()
        self.auto_calibrate = False  # don't snap straight back; Auto-calibrate or Click corners when ready
        self.mark_dirty()
        return Verdict(True, "ok", "Table calibration cleared. Press Auto-calibrate or Click corners to set it again.")

    async def _try_auto_calibrate(self, frame) -> bool:
        """Quietly look for the table while uncalibrated (computer vision only: no API cost), so the grid
        appears by itself as soon as all four table corners are in view."""
        try:
            quad, _ = await asyncio.to_thread(find_surface_quad, frame)
        except Exception:
            return False
        if quad is None or self.calib.ok:
            return False
        await asyncio.to_thread(self.calib.set_surface, frame, quad, "auto")
        self._calib_done("Found the table by itself and laid the grid on it. If it's off, use Click corners.")
        return True

    # ---- training photos for your own detector -----------------------------------------------------------
    async def capture_training(self) -> Verdict:
        """Save the current frame with labelled boxes. The online vision model labels it (most accurate) when
        there's a key; otherwise the live detector's boxes are saved."""
        frame, _ = self.camera.latest()
        if frame is None:
            return Verdict(False, "no_frame", "No camera frame yet.")
        frame = frame.copy()
        source = "detector"
        if self.ai.online:
            try:
                if self._labeler is None:
                    self._labeler = GptVisionDetector(self.S.openai_model, self.log)
                dets = await self._labeler.label(frame, max_side=1280)
                source = "gpt"
            except Exception as e:
                return Verdict(False, "label_failed", f"The vision model couldn't label this photo: {e}")
        else:
            dets = [hit for hit in (await self.detector.detect(frame))[0]]
        pid = await asyncio.to_thread(self.dataset.save, frame, dets, source)
        st = self.dataset.stats()
        found = ", ".join(sorted(d.cls for d in dets)) or "no parts"
        self.log.add("info", f"Training photo {st['photos']} saved ({pid}): {found}")
        self.mark_dirty()
        return Verdict(True, "ok", f"Saved photo {st['photos']}: {found}.")

    def undo_training(self) -> Verdict:
        pid = self.dataset.undo_last()
        self.mark_dirty()
        return Verdict(pid is not None, "ok" if pid else "empty",
                       "Removed the last training photo." if pid else "No training photos yet.")

    # ---- camera choice ----------------------------------------------------------------------------------------
    def cameras(self) -> dict:
        return {"cameras": [{"index": i, "name": n} for i, n in unique_cameras(list_cameras())],
                "current": getattr(self.camera, "index", None), "sim": self.S.camera == "sim"}

    async def switch_camera(self, value: str) -> Verdict:
        if self.S.camera == "sim":
            return Verdict(False, "sim", "Running the simulator. Start with start.bat (not start.bat sim) to use a "
                                         "real camera.")
        old = self.camera
        await old.stop()
        self.camera = OpenCVCamera(str(value), log=self.log)
        await self.camera.start()
        self.engine.camera = self.camera
        self.S.camera = str(value)
        self.log.add("info", f"Switching camera to {value}.")
        self.mark_dirty()
        return Verdict(True, "ok", f"Switching to camera {value}. If the view is different, calibrate again.")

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
                                  "schematic_url": self._schematic_url(i), "safety": step_safety(s),
                                  "status": self.step_status.get(s.id, {"state": "waiting"})}
                                 for i, s in enumerate(self.plan.steps)]}
        d = {
            "sandbox": self.sandbox.snapshot() if self.sandbox else {"active": False},
            "mode": self.ctrl.mode,
            "arm": {**self.ctrl.snapshot(), "port": self.S.arm_port},
            "board": {"connected": self.board.connected, "chip": self.board.chip, "port": self.S.board_port,
                      "registered": self.engine.registered_chip},
            "vision": {"camera": self.S.camera if getattr(self.camera, "index", None) is None
                       else getattr(self.camera, "label", f"camera {self.camera.index}"),
                       "detector": self.detector.name,
                       "calibration": self.calib.source if self.calib.ok else "none", "fps": round(self.fps, 1),
                       "warning": self.vision_warning, "camera_error": getattr(self.camera, "error", None)},
            "calibration": self.calib.info(),
            "dataset": self.dataset.stats(),
            "calib_overlay": self._overlay(),
            "virtual_arm": self._virtual_arm_geometry(),
            "layout": {"pads": [[round(x), round(y)] for x, y in self.ws.pads],
                       "handoff": [round(v) for v in self.ws.handoff], "build_zone": list(L.build_zone),
                       "ring_r": round(self.kin.ring_radius(L.pad_grip_height) or 0),
                       "table_x": list(L.table_x), "table_y": list(L.table_y),
                       "base_range": [self.S.geo.base_min_deg, self.S.geo.base_max_deg],
                       "keepout": list(self.S.geo.keepout_phi)},
            "project": project, "parts": self.parts_rows(), "offer": self.offer,
            "pending_question": self.pending_question,
            "settings": {"speed": self.ctrl.speed, "min_conf": self.S.vision.min_conf, "style": self.style},
            "sim": self.scene is not None, "sim_arm": self.sim_arm is not None, "sim_camera": self.S.camera == "sim",
            "ai": {"online": self.ai.online, "model": self.S.openai_model},
        }
        if include_chat:
            d["chat"] = self.chat[-150:]
        return d
