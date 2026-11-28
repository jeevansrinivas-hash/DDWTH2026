"""Deterministic fast path for clear commands (works offline, and 'stop' never waits on GPT)."""
from __future__ import annotations

import re

from ..catalog import resolve_class

_RULES: list[tuple[str, str]] = [
    (r"^\s*(stop|halt|freeze|emergency stop)\b", "stop"),
    (r"^\s*pause\b", "pause"),
    (r"^\s*(resume|unpause)\b", "resume"),
    (r"^\s*(continue|go ahead|bring it( over)?)\s*[.!]?\s*$", "continue"),
    (r"\b(release|let go|drop it|open (the )?claw)\b", "release"),
    (r"^\s*(grip|grab it|close (the )?claw|hold on)\b", "grip"),
    (r"\bhold (this|the|my|a)?\s*(wire|it|this|part|cable|lead)\b|^\s*hold (this|it)\b", "hold"),
    (r"\b(point (to|at)|show me|where is|where's)\b", "point"),
    (r"\b(pick up|fetch|bring me|get me|grab|hand me|pass me|give me)\b", "fetch"),
    (r"^\s*(mark (it |this )?done|done|next step|skip)\s*[.!]?\s*$", "done"),
    (r"\b(check again|re-?check|verify again)\b", "recheck"),
]


def parse_command(text: str, prefer: list[str]) -> tuple[str, str | None] | None:
    t = text.strip().lower()
    for pat, action in _RULES:
        if re.search(pat, t):
            if action in ("point", "fetch"):
                cls = resolve_class(t, prefer)
                if cls is None:
                    return None  # let GPT handle vague requests
                return action, cls
            return action, None
    return None


def is_question_about_part(text: str, prefer: list[str]) -> str | None:
    t = text.lower()
    if re.search(r"\b(what (is|does|are)|what's|how does|explain)\b", t):
        return resolve_class(t, prefer)
    return None
