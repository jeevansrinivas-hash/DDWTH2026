"""OpenAI GPT wrapper. GPT interprets projects and requests task-level actions; it never moves joints
or marks steps verified."""
from __future__ import annotations

import json
import os
from typing import Awaitable, Callable

from ..catalog import PARTS


class AssistantError(Exception):
    pass


def _fn(name: str, desc: str, props: dict, required: list[str] | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props, "required": required or [], "additionalProperties": False}}}


_CLS = {"type": "string", "enum": sorted(PARTS)}

TOOLS = [
    _fn("request_part", "Ask DUM-E to fetch a part to the handoff pad. Software validates identity, position "
        "and reach and returns whether it was accepted.", {"part_class": _CLS, "reason": {"type": "string"}},
        ["part_class"]),
    _fn("point_to", "Ask DUM-E to point at a detected part (also highlights it on the camera feed).",
        {"part_class": _CLS}, ["part_class"]),
    _fn("hold_item", "Move DUM-E to the handoff pad with the claw open so the user can give it a wire to hold.", {}),
    _fn("release_item", "Open the claw to release what DUM-E is holding.", {}),
    _fn("propose_substitute", "Offer a substitute for a missing part. Only allowed if the substitution "
        "table permits it; returns the result.", {"missing_class": _CLS, "candidate_class": _CLS},
        ["missing_class", "candidate_class"]),
    _fn("recheck_step", "Restart verification of the current step (e.g. after the user fixed wiring).", {}),
]

INTAKE_PROMPT = """You are JARVIS, planning an electronics build for a workbench with a camera and a robot arm.
Return ONLY a JSON object with keys: "question", "curated", "pins", "plan".
- If a detail needed for the next step is missing or ambiguous (e.g. which GPIO), set "question" to ONE short,
  targeted question and the other keys to null.
- If the request matches a curated project, set "curated" to its id, plan null, and "pins" to an object mapping
  each pin role named in that project's description to its GPIO number, e.g. {"switch": 32, "led": 25}.
- Otherwise set "plan" to {"title","summary","board","parts":[{"cls","qty","spec"}],"steps":[{"title",
  "instruction","explain","parts_needed":[cls],"check":{"type",...}}]}.
Part classes (use exactly): %(classes)s. Parts outside this list may be included with their own descriptive
cls; they are flagged as unsupported for detection.
Check types: part_present{cls}, led_on_pin{pin}, input_on_pin{pin}, final_function{in_pin,out_pin}, manual{}.
Use a check only when the step's success is observable that way; otherwise use manual.
Board: esp32_devkitc. Usable GPIOs: %(gpios)s.
Curated projects: %(curated)s
Each step = one actionable instruction. "explain" is a short beginner explanation of why."""

IDENTIFY_PROMPT = """You identify electronic components from a cropped workbench photo.
Return ONLY JSON: {"part_class": one of %(classes)s or "unknown", "label": short human name,
"confidence": 0-1, "markings": visible text/colour bands or "", "spec_note": what is NOT verifiable from the
image (e.g. exact resistance, model)}. Distinguish the component type from its specification."""


class Assistant:
    def __init__(self, model: str, log) -> None:
        self.model = model
        self.log = log
        self.client = None
        if os.getenv("OPENAI_API_KEY"):
            try:
                from openai import AsyncOpenAI, Timeout
                # The library default allows only 5 s to connect but 10 min to answer. A relay over venue
                # Wi-Fi needs longer to connect, and a stuck reply should fall back to offline mode quickly.
                self.client = AsyncOpenAI(timeout=Timeout(45.0, connect=12.0), max_retries=2)
            except Exception as e:  # pragma: no cover
                log.add("error", f"OpenAI client unavailable: {e}")

    @property
    def online(self) -> bool:
        return self.client is not None

    async def _create(self, **kw):
        if not self.client:
            raise AssistantError("offline")
        try:
            return await self.client.chat.completions.create(model=self.model, **kw)
        except Exception as e:
            self.log.add("error", f"GPT call failed: {e}")
            raise AssistantError(str(e)) from e

    async def _json(self, messages: list[dict]) -> dict:
        resp = await self._create(messages=messages, response_format={"type": "json_object"})
        text = resp.choices[0].message.content or "{}"
        try:
            return json.loads(text)
        except ValueError as e:
            raise AssistantError(f"GPT returned invalid JSON: {e}") from e

    async def intake(self, request: str, manual_text: str, images_b64: list[str], gpios: list[int],
                     curated: dict[str, str]) -> dict:
        sys = INTAKE_PROMPT % {"classes": ", ".join(sorted(PARTS)), "gpios": gpios,
                               "curated": json.dumps(curated)}
        content: list[dict] = [{"type": "text", "text": f"User request:\n{request}\n\nManual text:\n"
                                                        f"{manual_text[:12000] or '(none)'}"}]
        for b in images_b64[:4]:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}})
        self.log.add("ai", "GPT: interpreting project")
        return await self._json([{"role": "system", "content": sys}, {"role": "user", "content": content}])

    async def identify(self, jpeg_b64: str, hint: str) -> dict:
        self.log.add("ai", f"GPT: identifying part crop (detector says {hint})")
        return await self._json([
            {"role": "system", "content": IDENTIFY_PROMPT % {"classes": sorted(PARTS)}},
            {"role": "user", "content": [
                {"type": "text", "text": f"Detector guess: {hint}. What component is this?"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{jpeg_b64}"}}]}])

    async def converse(self, system: str, history: list[dict],
                       tool_exec: Callable[[str, dict], Awaitable[dict]]) -> str:
        messages = [{"role": "system", "content": system}] + history
        for _ in range(4):
            resp = await self._create(messages=messages, tools=TOOLS)
            msg = resp.choices[0].message
            if not msg.tool_calls:
                return msg.content or ""
            messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in msg.tool_calls]})
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except ValueError:
                    args = {}
                self.log.add("ai", f"GPT tool call: {tc.function.name}({args})")
                result = await tool_exec(tc.function.name, args)
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)})
        return "I've done what I can for that request."
