"""Bench-safety precautions. Deterministic rules (not GPT), so they're the same every time and can't be talked
out of: general rules for every build, per-part rules, keyword rules on the step text, sanity checks on the
planner's wiring, and a hard stop for mains voltage."""
from __future__ import annotations

import re

GENERAL = [
    "Unplug the ESP32's USB cable before adding or moving wires. Plug it in only when a step says so.",
    "Never connect 5V or 3V3 straight to GND: that short can burn the board or your laptop's USB port.",
    "ESP32 pins take 3.3 V only. Never put 5 V on a GPIO pin.",
    "If anything gets hot, smells, or smokes: unplug the USB cable first, then look.",
]

PART_RULES = {
    "led": "LED: long leg (+) toward the GPIO side, short leg (-) to GND, and always a 220-330 ohm resistor in series.",
    "resistor": "Check the resistor's colour bands: a much smaller value than planned lets too much current through.",
    "buzzer": "Buzzer: match its + leg to the GPIO side; an active buzzer is loud, so test briefly.",
    "relay_module": "Relay: only switch low-voltage loads at the bench (under 12 V). Never mains.",
    "servo_motor": "Servo: power it from a separate 5-6 V supply, not an ESP32 pin, and join the two GNDs.",
    "large_servo_motor": "Big servo: it can draw over 2 A. Use a separate 5-6 V supply and join the GNDs.",
    "dc_motor": "Motor: never drive it straight from a GPIO pin. Use a driver board or transistor and its own supply.",
    "ultrasonic_sensor": "HC-SR04: its Echo pin outputs 5 V. Use a 1k + 2k resistor divider before the ESP32 pin.",
    "battery": "Battery: check + and - before connecting, never short its terminals, and disconnect it when done.",
    "capacitor": "Electrolytic capacitor: the stripe marks the - leg. Backwards, it can burst.",
}

KEYWORD_RULES = [
    (r"\b(5\s?v|vin|vbus)\b", "This step uses 5 V: make sure it doesn't reach a GPIO pin or go straight to GND."),
    (r"\b(plug|power|usb|upload|flash|turn (it )?on)\b",
     "Before plugging in: check no bare wire ends touch, and that nothing links 3V3 or 5V to GND."),
    (r"\b(motor|servo)\b", "Motors and servos jump when powered. Keep fingers and loose wires clear."),
]

MAINS = re.compile(r"\b(mains|wall (plug|socket|outlet|power)|ac power|[12][1-4]0\s?v(olts?)?\s?ac|"
                   r"(110|120|220|230|240)\s?v(olts?)?\b)", re.IGNORECASE)

POWER = re.compile(r"\b(5\s?v|vin|vbus|3v3|3\.3\s?v|vcc|v\+|\+5)\b", re.IGNORECASE)
GND = re.compile(r"\b(gnd|ground|0\s?v|v-|negative rail)\b", re.IGNORECASE)
GPIO = re.compile(r"\b(gpio|io)\s?\d+\b|\bpin\s?\d+\b", re.IGNORECASE)
FIVE = re.compile(r"\b(5\s?v|vin|vbus|\+5)\b", re.IGNORECASE)


def mains_risk(text: str) -> bool:
    return bool(MAINS.search(text or ""))


def wiring_problems(wires) -> list[str]:
    """Sanity checks on the planner's own wiring list: catches a plan that would short the supply."""
    out = []
    for w in wires:
        a, b = f"{w.frm}", f"{w.to}"
        if (POWER.search(a) and GND.search(b)) or (POWER.search(b) and GND.search(a)):
            out.append(f"STOP: \"{w.frm} -> {w.to}\" connects power straight to GND. Don't make this connection; "
                       "ask Octo to re-plan.")
        elif (FIVE.search(a) and GPIO.search(b)) or (FIVE.search(b) and GPIO.search(a)):
            out.append(f"STOP: \"{w.frm} -> {w.to}\" puts 5 V on an ESP32 pin, which can damage it. Don't make "
                       "this connection.")
    return out


def step_safety(step, plan_parts: list[str] | None = None) -> list[str]:
    """Precautions for one step, most important first, at most 4."""
    text = " ".join([step.title, step.instruction, *(f"{w.frm} {w.to}" for w in step.wiring)])
    notes: list[str] = list(wiring_problems(step.wiring))
    if mains_risk(text):
        notes.append("STOP: this step mentions mains (wall) voltage. Don't do it at the bench.")
    if step.caution:
        notes.append(step.caution)
    for cls in step.parts_needed:
        if cls in PART_RULES:
            notes.append(PART_RULES[cls])
    for pat, note in KEYWORD_RULES:
        if re.search(pat, text, re.IGNORECASE):
            notes.append(note)
    seen, out = set(), []
    for n in notes:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out[:4]


def plan_safety(plan) -> list[str]:
    """Checklist shown once when a project loads: the general rules plus any part-specific ones it needs."""
    extra = [PART_RULES[p.cls] for p in plan.parts if p.cls in PART_RULES and p.cls not in ("led", "resistor")]
    return GENERAL + extra[:3]


def plan_is_unsafe(plan) -> str | None:
    """A reason to refuse the whole plan, or None."""
    text = " ".join([plan.title, plan.summary, *(f"{s.title} {s.instruction}" for s in plan.steps),
                     *(p.spec or "" for p in plan.parts)])
    if mains_risk(text):
        return ("This project uses mains (wall) voltage. I won't guide that at the bench: it can kill. "
                "Try a low-voltage version, e.g. switching a 5 V LED strip or a USB fan.")
    return None
