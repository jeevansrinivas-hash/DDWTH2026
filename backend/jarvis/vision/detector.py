"""Part detectors. detect(frame) -> (detections, hand boxes in px)."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import time
from pathlib import Path

from ..catalog import PARTS
from .types import Detection


class SimDetector:
    name = "sim"

    def __init__(self, scene) -> None:
        self.scene = scene

    async def detect(self, frame):
        return self.scene.detections()


class NullDetector:
    name = "none"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def detect(self, frame):
        return [], []


class _Hands:
    """Optional MediaPipe hand detector (legacy solutions API). Missing -> no hand boxes."""

    def __init__(self) -> None:
        self.h = None
        try:
            import mediapipe as mp  # type: ignore
            self.h = mp.solutions.hands.Hands(max_num_hands=2, min_detection_confidence=0.5)
        except Exception:
            self.h = None

    def boxes(self, frame) -> list[tuple[float, float, float, float]]:
        if self.h is None:
            return []
        import cv2
        res = self.h.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        out = []
        H, W = frame.shape[:2]
        for lm in res.multi_hand_landmarks or []:
            xs = [p.x * W for p in lm.landmark]
            ys = [p.y * H for p in lm.landmark]
            pad = 20
            out.append((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))
        return out


def gpu_device() -> tuple[str, str]:
    """('cuda:0', 'NVIDIA GeForce RTX ...') when PyTorch can see an NVIDIA GPU, else ('cpu', why)."""
    try:
        import torch  # type: ignore
    except Exception:
        return "cpu", "PyTorch not installed"
    try:
        if torch.cuda.is_available():
            return "cuda:0", torch.cuda.get_device_name(0)
        return "cpu", "PyTorch has no CUDA (CPU-only build, or no NVIDIA driver)"
    except Exception as e:  # pragma: no cover
        return "cpu", str(e)


class YoloDetector:
    """A trained YOLO model (your own parts). Runs on the GPU when there is one."""
    name = "yolo"

    def __init__(self, weights: str, conf: float = 0.25, imgsz: int = 1280, log=None) -> None:
        from ultralytics import YOLO  # type: ignore  # optional dependency group "vision"
        self.model = self._load(YOLO, weights)
        self.conf, self.imgsz = conf, imgsz
        self.device, self.gpu = gpu_device()
        self.half = self.device.startswith("cuda")
        self.hands = _Hands()
        self.hands_available = self.hands.h is not None
        if log is not None:
            where = f"GPU ({self.gpu})" if self.half else f"CPU, slower: {self.gpu}"
            log.add("info", f"{self.label} running on {where}.")

    label = "Custom YOLO detector"

    def _load(self, YOLO, weights):
        return YOLO(weights)

    def _cls(self, names, i: int) -> str:
        return names[i]

    def _detect(self, frame):
        res = self.model.predict(frame, conf=self.conf, imgsz=self.imgsz, device=self.device, verbose=False)[0]
        dets = []
        for b in res.boxes:
            cls = self._cls(res.names, int(b.cls))
            x1, y1, x2, y2 = (float(v) for v in b.xyxy[0].tolist())
            dets.append(Detection(cls, float(b.conf), (x1, y1, x2, y2)))
        return dets, self.hands.boxes(frame)

    async def detect(self, frame):
        return await asyncio.to_thread(self._detect, frame)


# What YOLO-World looks for: part class -> words. Extra parts can be added with JARVIS_WORLD_EXTRA="fan,LCD screen".
WORLD_PROMPTS: dict[str, str] = {
    "led": "LED", "resistor": "resistor", "push_button": "push button", "slide_switch": "slide switch",
    "buzzer": "buzzer", "jumper_wire": "jumper wire", "relay_module": "relay module",
    "esp32_board": "microcontroller board", "breadboard": "breadboard",
    "servo_motor": "servo motor", "ultrasonic_sensor": "ultrasonic sensor", "potentiometer": "potentiometer",
    "rotary_encoder": "rotary encoder", "capacitor": "capacitor", "battery": "battery",
    "lcd_display": "LCD screen", "oled_display": "OLED display", "electronic_module": "electronic module",
    "sensor_module": "sensor module", "circuit_board": "circuit board", "motor": "motor",
}


def world_prompts(extra: str = "") -> dict[str, str]:
    out = dict(WORLD_PROMPTS)
    for word in (w.strip() for w in extra.split(",")):
        if word:
            out[_slug(word)] = word
    return out


class YoloWorldDetector(YoloDetector):
    """Open-vocabulary YOLO: finds parts from their names, no training. Fast on the GPU; less precise than a
    model trained on your own parts, so its confidences run lower (shown as-is)."""
    name = "yolo-world"
    label = "YOLO-World detector"

    def __init__(self, weights: str = "yolov8s-worldv2.pt", prompts: dict[str, str] | None = None,
                 conf: float = 0.12, imgsz: int = 960, log=None) -> None:
        self.prompts = prompts or world_prompts()
        self.classes = list(self.prompts)
        super().__init__(weights, conf=conf, imgsz=imgsz, log=log)

    def _load(self, YOLO, weights):
        m = YOLO(weights)  # downloaded on first use (about 25 MB), plus the CLIP text model (about 340 MB)
        m.set_classes([self.prompts[c] for c in self.classes])
        return m

    def _cls(self, names, i: int) -> str:
        return self.classes[i] if 0 <= i < len(self.classes) else str(names[i])


GPT_DETECT_PROMPT = """You find electronic components in a photo from a workbench camera.
Return ONLY JSON: {"parts": [{"cls": one of %(classes)s or "other", "label": short human name,
"model": exact model if printed text shows it, else "", "confidence": 0-1, "box": [x1, y1, x2, y2]}]}
"box" is a tight box around the part in 0-1000 normalised image coordinates (x left to right, y top to bottom).
List each separate component you can clearly see (every LED, resistor, button, servo, sensor, board, etc.),
at most 20. Use "other" with a clear label for parts not in the list. Ignore hands, the table, and the USB
cable to the computer. If you see no components, return {"parts": []}."""


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40]


def parse_gpt_parts(data: dict, w: int, h: int, min_conf: float = 0.3) -> list[Detection]:
    """Turn the model's JSON into detections in image pixels. Anything malformed is skipped."""
    out: list[Detection] = []
    parts = data.get("parts") if isinstance(data, dict) else None
    for p in (parts if isinstance(parts, list) else [])[:20]:
        if not isinstance(p, dict):
            continue
        try:
            x1, y1, x2, y2 = (min(1000.0, max(0.0, float(v))) for v in p.get("box"))
        except (TypeError, ValueError):
            continue
        x1, x2 = sorted((x1, x2))
        y1, y2 = sorted((y1, y2))
        if x2 - x1 < 3 or y2 - y1 < 3:
            continue
        try:
            conf = min(1.0, max(0.0, float(p.get("confidence", 0.7))))
        except (TypeError, ValueError):
            conf = 0.7
        if conf < min_conf:
            continue
        cls = str(p.get("cls") or "").strip()
        if cls not in PARTS:
            cls = _slug(str(p.get("label") or "")) or "unknown_part"
        detail = str(p.get("model") or "").strip()[:60]
        out.append(Detection(cls, conf, (x1 * w / 1000, y1 * h / 1000, x2 * w / 1000, y2 * h / 1000), detail))
    return out


class GptVisionDetector:
    """Identifies parts by sending a camera frame to the vision model every few seconds. No training needed.
    Between answers it keeps returning the last result, so the boxes stay on screen and tracks stay stable."""
    name = "gpt-vision"

    def __init__(self, model: str, log, interval: float = 3.0, max_side: int = 1024) -> None:
        from openai import AsyncOpenAI, Timeout
        self.client = AsyncOpenAI(timeout=Timeout(40.0, connect=12.0), max_retries=1)
        self.model, self.log = model, log
        self.interval, self.max_side = max(1.0, interval), max_side
        self._dets: list[Detection] = []
        self._task: asyncio.Task | None = None
        self._last_start = 0.0
        self._err_t = 0.0
        self._last_summary = ""

    async def detect(self, frame):
        now = time.monotonic()
        if (self._task is None or self._task.done()) and now - self._last_start >= self.interval:
            self._last_start = now
            self._task = asyncio.create_task(self._ask(frame.copy()))
        return list(self._dets), []

    async def label(self, frame, max_side: int | None = None) -> list[Detection]:
        """One request: the parts in this frame, in its pixels. Raises on network or model errors."""
        import cv2
        h, w = frame.shape[:2]
        s = min(1.0, (max_side or self.max_side) / max(h, w))
        small = cv2.resize(frame, (int(w * s), int(h * s))) if s < 1 else frame
        ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            raise ValueError("couldn't encode the frame")
        b64 = base64.b64encode(buf.tobytes()).decode()
        resp = await self.client.chat.completions.create(
            model=self.model, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": GPT_DETECT_PROMPT % {"classes": sorted(PARTS)}},
                      {"role": "user", "content": [
                          {"type": "text", "text": "Find the components in this frame."},
                          {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}])
        return parse_gpt_parts(json.loads(resp.choices[0].message.content or "{}"), w, h)

    async def _ask(self, frame) -> None:
        try:
            dets = await self.label(frame)
        except Exception as e:
            if time.monotonic() - self._err_t > 15:
                self._err_t = time.monotonic()
                self.log.add("error", f"Camera part identification failed: {e}")
            return
        self._dets = dets
        summary = ", ".join(sorted(d.cls for d in self._dets))
        if summary != self._last_summary:
            self._last_summary = summary
            self.log.add("ai", f"Vision model sees: {summary or 'no parts'}")


IDENTIFY_BATCH_PROMPT = """You identify electronic components in numbered close-up crops from a workbench camera.
Each tile shows one object; its number is in the top-left corner. For EVERY number, say what the main object is.
Return ONLY JSON: {"items": [{"n": 1, "part_class": "...", "model": "...", "markings": "...", "confidence": 0-1}]}.
- "part_class": one of %(classes)s if it fits, otherwise a short snake_case name, e.g. lcd_display, oled_display,
  ultrasonic_sensor, servo_motor, dc_motor, stepper_motor, motor_driver, potentiometer, rotary_encoder, joystick,
  capacitor, transistor, diode, ir_sensor, temperature_sensor, battery, battery_holder, usb_cable, multimeter,
  screwdriver. Use "none" if it is not a part (a hand, shadow, table texture, paper, a reflection).
- "model": the specific model if you can tell, e.g. "1602 LCD with I2C backpack", "SG90 micro servo",
  "MG996R servo", "HC-SR04", "ESP32-S3 DevKitC-1", "HW-040 rotary encoder", "SSD1306 0.96in OLED"; else "".
  Read printed text and silkscreen: it usually names the model. Don't guess a model you can't support.
- "markings": the text or colour bands you can actually read, else "".
- Only call something a battery if you can see battery features (cell shape, + / - terminals, voltage label).
  Screens, modules and boards are not batteries."""


class _Seen:
    """One object the fast detector keeps finding at about the same place in the image."""
    __slots__ = ("box", "first", "last", "state", "cls", "detail", "conf", "tries")

    def __init__(self, box, now: float) -> None:
        self.box, self.first, self.last = box, now, now
        self.state = "new"  # new | asking | known | ignore | failed
        self.cls, self.detail, self.conf, self.tries = "", "", 0.0, 0


class IdentifyingDetector:
    """Two stages: a fast detector (YOLO / YOLO-World on the GPU) says WHERE things are many times a second, and
    the vision model says WHAT each new thing is, from a sharp full-resolution crop, including the exact model when
    printed text shows it. Each object is asked about once (re-asked only if it moves to a new spot), and things the
    model says aren't parts are hidden. Until an object is identified it's shown as "identifying" with low
    confidence, so the arm won't act on a guess."""

    TILE = 320

    def __init__(self, base, model: str, log, settle_s: float = 0.6, min_gap_s: float = 1.2, max_batch: int = 8,
                 keep_s: float = 8.0) -> None:
        from openai import AsyncOpenAI, Timeout
        self.client = AsyncOpenAI(timeout=Timeout(45.0, connect=12.0), max_retries=1)
        self.base, self.model, self.log = base, model, log
        self.name = f"{base.name} + AI identify"
        self.hands_available = getattr(base, "hands_available", False)
        self.settle_s, self.min_gap_s, self.max_batch, self.keep_s = settle_s, min_gap_s, max_batch, keep_s
        self.entries: list[_Seen] = []
        self._task: asyncio.Task | None = None
        self._last_ask = 0.0
        self._err_t = 0.0

    @staticmethod
    def _center(b):
        return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2

    def _match(self, box, used: set) -> _Seen | None:
        cx, cy = self._center(box)
        diag = ((box[2] - box[0]) ** 2 + (box[3] - box[1]) ** 2) ** 0.5
        best, best_d = None, max(25.0, 0.4 * diag)
        for e in self.entries:
            if id(e) in used:
                continue
            ex, ey = self._center(e.box)
            d = ((cx - ex) ** 2 + (cy - ey) ** 2) ** 0.5
            if d <= best_d:
                best, best_d = e, d
        return best

    async def detect(self, frame):
        dets, hands = await self.base.detect(frame)
        now = time.monotonic()
        out, used = [], set()
        for d in dets:
            e = self._match(d.bbox, used)
            if e is None:
                e = _Seen(d.bbox, now)
                self.entries.append(e)
            used.add(id(e))
            e.box, e.last = d.bbox, now
            if e.state == "known":
                out.append(Detection(e.cls, e.conf, d.bbox, e.detail))
            elif e.state == "failed":
                out.append(Detection(d.cls, min(d.conf, 0.5), d.bbox, "not confirmed"))
            elif e.state != "ignore":
                out.append(Detection("unidentified", min(d.conf, 0.3), d.bbox, "identifying..."))
        self.entries = [e for e in self.entries if now - e.last < self.keep_s]
        pending = [e for e in self.entries if e.state == "new" and now - e.first >= self.settle_s and e.last == now]
        if pending and (self._task is None or self._task.done()) and now - self._last_ask >= self.min_gap_s:
            self._last_ask = now
            batch = pending[:self.max_batch]
            for e in batch:
                e.state = "asking"
            self._task = asyncio.create_task(self._identify(frame.copy(), batch))
        return out, hands

    def contact_sheet(self, frame, boxes) -> "np.ndarray":
        """Numbered tiles of each box with some context around it, upscaled so small print is readable."""
        import cv2
        import numpy as np
        H, W = frame.shape[:2]
        T = self.TILE
        cols = min(4, len(boxes))
        rows = (len(boxes) + cols - 1) // cols
        sheet = np.full((rows * T, cols * T, 3), 24, np.uint8)
        for i, (x1, y1, x2, y2) in enumerate(boxes):
            bw, bh = x2 - x1, y2 - y1
            px, py = max(12, 0.3 * bw), max(12, 0.3 * bh)
            a, b = int(max(0, x1 - px)), int(min(W, x2 + px))
            c, d = int(max(0, y1 - py)), int(min(H, y2 + py))
            crop = frame[c:d, a:b]
            if crop.size == 0:
                continue
            s = min((T - 8) / crop.shape[1], (T - 8) / crop.shape[0], 4.0)
            crop = cv2.resize(crop, (max(1, int(crop.shape[1] * s)), max(1, int(crop.shape[0] * s))),
                              interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA)
            r, k = divmod(i, cols)
            oy, ox = r * T + (T - crop.shape[0]) // 2, k * T + (T - crop.shape[1]) // 2
            sheet[oy:oy + crop.shape[0], ox:ox + crop.shape[1]] = crop
            cv2.rectangle(sheet, (k * T, r * T), (k * T + 44, r * T + 34), (0, 0, 0), -1)
            cv2.putText(sheet, str(i + 1), (k * T + 6, r * T + 27), cv2.FONT_HERSHEY_SIMPLEX, 0.95, (0, 255, 255), 2)
            cv2.rectangle(sheet, (k * T, r * T), (k * T + T - 1, r * T + T - 1), (80, 80, 80), 1)
        return sheet

    async def _identify(self, frame, batch: list[_Seen]) -> None:
        import cv2
        sheet = self.contact_sheet(frame, [e.box for e in batch])
        ok, buf = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 90])
        try:
            if not ok:
                raise ValueError("couldn't encode the crops")
            resp = await self.client.chat.completions.create(
                model=self.model, response_format={"type": "json_object"},
                messages=[{"role": "system", "content": IDENTIFY_BATCH_PROMPT % {"classes": sorted(PARTS)}},
                          {"role": "user", "content": [
                              {"type": "text", "text": f"{len(batch)} numbered crops (1-{len(batch)})."},
                              {"type": "image_url", "image_url": {
                                  "url": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()}}]}])
            items = json.loads(resp.choices[0].message.content or "{}").get("items") or []
        except Exception as e:
            for x in batch:
                x.tries += 1
                x.state = "failed" if x.tries >= 3 else "new"
            if time.monotonic() - self._err_t > 15:
                self._err_t = time.monotonic()
                self.log.add("error", f"AI part identification failed: {e}")
            return
        by_n = {}
        for it in items if isinstance(items, list) else []:
            try:
                by_n[int(it.get("n"))] = it
            except (TypeError, ValueError, AttributeError):
                continue
        named = []
        for i, e in enumerate(batch, start=1):
            it = by_n.get(i)
            if not it:
                e.tries += 1
                e.state = "failed" if e.tries >= 3 else "new"
                continue
            raw = str(it.get("part_class") or "").strip().lower()
            if raw in ("", "none", "not_a_part", "unknown", "background"):
                e.state = "ignore"
                continue
            e.cls = raw if raw in PARTS else (_slug(raw) or "unknown_part")
            model, marks = str(it.get("model") or "").strip(), str(it.get("markings") or "").strip()
            e.detail = (model or (f"reads: {marks}" if marks else ""))[:60]
            try:
                e.conf = min(1.0, max(0.0, float(it.get("confidence", 0.8))))
            except (TypeError, ValueError):
                e.conf = 0.8
            e.state = "known"
            named.append(e.cls.replace("_", " ") + (f" ({e.detail})" if e.detail else ""))
        if named:
            self.log.add("ai", "AI identified: " + ", ".join(named))


def _ultralytics_available() -> bool:
    try:
        import ultralytics  # type: ignore  # noqa: F401
        return True
    except Exception:
        return False


def make_detector(kind: str, camera_kind: str, weights: str, scene, log, model: str = "gpt-5-mini",
                  gpt_interval: float = 3.0, world_weights: str = "yolov8s-worldv2.pt", world_extra: str = "",
                  identify: bool = True, vision_model: str = ""):
    """auto, real camera: your trained YOLO if its weights exist, else YOLO-World (GPU, no training), else the
    online vision model, else nothing. Each step falls through to the next if it can't start."""
    order = [kind]
    if kind == "auto":
        if camera_kind == "sim":
            order = ["sim"]
        else:
            order = (["yolo"] if Path(weights).exists() else []) + \
                    (["world"] if _ultralytics_available() else []) + \
                    (["gpt"] if os.getenv("OPENAI_API_KEY") else [])
            if not order:
                log.add("error", "No detector available: no trained YOLO, the GPU packages aren't installed (run "
                                 "start.bat) and there's no OPENAI_API_KEY. The camera shows video but won't "
                                 "identify parts.")
                return NullDetector("no detector available")
    for k in order:
        det = _make_one(k, weights, scene, log, model, gpt_interval, world_weights, world_extra)
        if det is not None:
            if k in ("world", "yolo") and identify and os.getenv("OPENAI_API_KEY"):
                try:
                    det = IdentifyingDetector(det, vision_model or model, log)
                    log.add("info", f"Parts are named by the AI vision model ({vision_model or model}) from close-up "
                                    "crops; the GPU detector finds where they are.")
                except Exception as e:
                    log.add("error", f"AI identification unavailable: {e}")
            return det
    return NullDetector("disabled" if kind == "none" else "no detector could start")


def _make_one(kind, weights, scene, log, model, gpt_interval, world_weights, world_extra):
    if kind == "sim":
        if scene is None:
            log.add("error", "The sim detector needs the simulated camera.")
            return None
        return SimDetector(scene)
    if kind == "yolo":
        if not Path(weights).exists():
            log.add("error", f"YOLO weights not found at {weights}. Train them with train.bat.")
            return None
        try:
            det = YoloDetector(weights, log=log)
        except Exception as e:  # ultralytics missing or bad weights
            log.add("error", f"Trained YOLO detector unavailable: {e}. Run start.bat to install the GPU packages.")
            return None
        if not det.hands_available:
            log.add("error", "MediaPipe not available: hand/occlusion detection disabled.")
        return det
    if kind == "world":
        try:
            det = YoloWorldDetector(world_weights, world_prompts(world_extra), log=log)
        except Exception as e:
            log.add("error", f"YOLO-World unavailable: {e}")
            return None
        if not det.hands_available:
            log.add("error", "MediaPipe not available: hand/occlusion detection disabled.")
        return det
    if kind == "gpt":
        if not os.getenv("OPENAI_API_KEY"):
            log.add("error", "The online vision detector needs OPENAI_API_KEY in the .env file.")
            return None
        try:
            return GptVisionDetector(model, log, interval=gpt_interval)
        except Exception as e:
            log.add("error", f"Vision-model detector unavailable: {e}")
            return None
    return None
