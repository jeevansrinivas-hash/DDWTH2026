"""Project intake: read the manual, build a validated plan (curated, GPT, or offline fallback)."""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path

from ..config import PROJECTS_DIR
from ..models import ProjectPlan, sanitize_plan

CURATED = {"switch_led": "Switch-controlled LED on an ESP32: a switch on one GPIO turns an LED (with resistor) "
                         "on another GPIO on. Pins: switch, led."}
DEFAULT_PINS = {"switch_led": {"switch": 32, "led": 25}}


def extract_manual(filename: str, data: bytes) -> tuple[str, list[str], str | None]:
    """-> (text, images as base64 jpeg/png, warning)."""
    ext = Path(filename or "").suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((p.extract_text() or "") for p in reader.pages)
        except Exception as e:
            return "", [], f"Couldn't read that PDF ({e})."
        if len(text.strip()) < 40:
            return "", [], "That PDF looks scanned (no text layer). Upload photos of the pages instead."
        return text, [], None
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        return "", [base64.b64encode(data).decode()], None
    if ext in (".txt", ".md", ".markdown", ""):
        return data.decode("utf-8", errors="replace"), [], None
    return "", [], f"Unsupported manual format '{ext}'. Use PDF, text/markdown, or a photo."


def _pin_map(pid: str, pins) -> dict[str, int]:
    """Normalise GPT's pins into {role: gpio}. Accepts a dict, or a list in the curated role order
    (e.g. [32, 25] -> switch, led); anything else falls back to the defaults."""
    roles = list(DEFAULT_PINS.get(pid, {}))
    if isinstance(pins, (list, tuple)):
        pins = dict(zip(roles, pins))
    if not isinstance(pins, dict):
        return {}
    out = {}
    for k, v in pins.items():
        if k in roles and v is not None:
            try:
                out[k] = int(v)
            except (TypeError, ValueError):
                continue
    return out


def load_curated(pid: str, pins) -> ProjectPlan:
    raw = (PROJECTS_DIR / pid / "project.json").read_text(encoding="utf-8")
    p = {**DEFAULT_PINS.get(pid, {}), **_pin_map(pid, pins)}
    for k, v in p.items():
        raw = raw.replace(f'"{{{k}_pin}}"', str(v)).replace(f"{{{k}_pin}}", str(v))
    plan = ProjectPlan.model_validate(json.loads(raw))
    plan.pins = p
    return plan


_SW = r"(?:switch|button)"


def find_pin(text: str, role: str) -> int | None:
    words = _SW if role == "switch" else r"(?:led|light)"
    for pat in (rf"{words}[^.\n]{{0,60}}?(?:gpio|pin|io)\s*#?\s*(\d{{1,2}})",
                rf"(?:gpio|pin|io)\s*#?\s*(\d{{1,2}})[^.\n]{{0,40}}?{words}"):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


def offline_intake(request: str, manual_text: str, answers: list[str]) -> tuple[ProjectPlan | None, str | None]:
    """Keyword fallback used when GPT is unavailable. -> (plan, question)."""
    text = f"{request}\n{manual_text}".lower()
    if not (re.search(_SW, text) and re.search(r"\bled\b|light", text)):
        return None, ("I'm offline (no OpenAI key), so I can only set up the supported demo build: a switch that "
                      "turns on an LED with an ESP32. Describe it that way or add an API key.")
    all_text = "\n".join([request, manual_text, *answers])
    sw, led = find_pin(all_text, "switch"), find_pin(all_text, "led")
    if answers and sw is None:
        m = re.search(r"\b(\d{1,2})\b", answers[-1])
        sw = int(m.group(1)) if m else None
    if manual_text.strip() and sw is None:
        return None, "Your manual doesn't say which GPIO the switch connects to. Which GPIO should I use?"
    return load_curated("switch_led", {"switch": sw, "led": led}), None


def plan_from_gpt(result: dict) -> tuple[ProjectPlan | None, str | None]:
    if result.get("question"):
        return None, str(result["question"])
    cid = result.get("curated")
    if cid in CURATED:
        return load_curated(cid, result.get("pins") or {}), None
    raw = result.get("plan")
    if not isinstance(raw, dict):
        return None, "I couldn't turn that into steps. Could you describe the circuit in more detail?"
    steps = [{"id": i + 1, **s} for i, s in enumerate(raw.get("steps", []))]
    plan = ProjectPlan.model_validate({**raw, "steps": steps, "source": "gpt", "id": "custom"})
    return sanitize_plan(plan), None
