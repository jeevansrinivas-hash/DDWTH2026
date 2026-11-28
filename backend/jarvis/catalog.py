"""Supported part classes, substitution rules and board pin maps (deterministic knowledge)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

PARTS: dict[str, dict] = {
    "led": dict(
        name="LED", pickable=True, grip_h=5.0, size=(10, 10),
        aliases=["led", "leds", "light", "diode"],
        function="A light-emitting diode. Current flows from the long leg (anode, +) to the short leg "
                 "(cathode, -) and makes it glow. It always needs a series resistor to limit current."),
    "resistor": dict(
        name="resistor", pickable=True, grip_h=3.0, size=(16, 5),
        aliases=["resistor", "resistors"],
        function="Limits current. With an LED, a 220-330 ohm resistor keeps the current around 5-10 mA so "
                 "neither the LED nor the GPIO pin is damaged. Its value is printed as colour bands."),
    "push_button": dict(
        name="push button", pickable=True, grip_h=5.0, size=(12, 12),
        aliases=["push button", "pushbutton", "button", "tactile switch", "tact switch"],
        function="A momentary switch: it connects its two legs only while pressed, then springs back."),
    "slide_switch": dict(
        name="slide switch", pickable=True, grip_h=5.0, size=(18, 8),
        aliases=["slide switch", "toggle switch", "slider switch"],
        function="A latching switch: it stays on or off until you slide it back."),
    "buzzer": dict(
        name="buzzer", pickable=True, grip_h=8.0, size=(24, 24),
        aliases=["buzzer", "beeper", "piezo"],
        function="Makes a tone when powered (active buzzer) or driven with a square wave (passive buzzer)."),
    "jumper_wire": dict(
        name="jumper wire", pickable=False, grip_h=3.0, size=(60, 4),
        aliases=["jumper wire", "jumper", "jumpers", "wires", "wire", "dupont"],
        function="Connects breadboard rows and pins."),
    "relay_module": dict(
        name="relay module", pickable=False, grip_h=15.0, size=(50, 26),
        aliases=["relay module", "relay"],
        function="An electrically controlled switch that lets a GPIO pin switch a separate, higher-power circuit."),
    "esp32_board": dict(
        name="ESP32 board", pickable=False, grip_h=10.0, size=(52, 28),
        aliases=["esp32", "dev board", "devkit", "microcontroller"],
        function="The microcontroller that reads the switch and drives the LED."),
    "breadboard": dict(
        name="breadboard", pickable=False, grip_h=8.0, size=(160, 100),
        aliases=["breadboard"],
        function="Solderless board: holes in each short row of five are connected; the long rails along "
                 "the edges carry power and GND."),
}

SWITCH_CLASSES = ("push_button", "slide_switch")

# missing class -> list of (substitute, why it works, what differs). Only these are offered.
SUBSTITUTES: dict[str, list[tuple[str, str, str]]] = {
    "push_button": [(
        "slide_switch",
        "Both are a single on/off contact. Wired between the switch GPIO and GND with the pull-up enabled, "
        "closing either one pulls the pin LOW, so the code and the check are the same.",
        "A slide switch stays on until you slide it back; a push button springs back when released.")],
    "slide_switch": [(
        "push_button",
        "Both are a single on/off contact between the GPIO and GND, so the pin reads LOW when closed.",
        "A push button only stays closed while you hold it down.")],
}


def name_of(cls: str) -> str:
    return PARTS.get(cls, {}).get("name", cls.replace("_", " "))


def resolve_class(text: str, prefer: list[str] | None = None) -> str | None:
    """Map free text ("the switch", "LED") to a part class. 'switch' prefers the class in `prefer`."""
    t = " " + re.sub(r"[^a-z0-9 ]", " ", text.lower()) + " "
    best, best_len = None, 0
    for cls, info in PARTS.items():
        for a in info["aliases"]:
            if f" {a} " in t and len(a) > best_len:
                best, best_len = cls, len(a)
    if best:
        return best
    if " switch " in t or " switches " in t:
        for c in (prefer or []):
            if c in SWITCH_CLASSES:
                return c
        return "push_button"
    return None


@dataclass
class BoardDef:
    id: str
    label: str
    left: list[str]
    right: list[str]
    safe_io: list[int]
    input_only: list[int] = field(default_factory=list)

    def _header(self, pin: int) -> tuple[list[str], int] | None:
        for h in (self.left, self.right):
            if str(pin) in h:
                return h, h.index(str(pin))
        return None

    def neighbours(self, pin: int) -> list[int]:
        found = self._header(pin)
        if not found:
            return []
        h, i = found
        out = []
        for j in (i - 1, i + 1):
            if 0 <= j < len(h) and h[j].isdigit():
                out.append(int(h[j]))
        return out

    def describe(self, pin: int) -> str:
        found = self._header(pin)
        if not found:
            return f"GPIO {pin}"
        h, i = found
        side = "left" if h is self.left else "right"
        nb = [h[j] for j in (i - 1, i + 1) if 0 <= j < len(h)]
        nb_txt = " and ".join(f"GPIO {n}" if n.isdigit() else n for n in nb)
        return f"GPIO {pin} ({side} header, between {nb_txt})"


BOARDS: dict[str, BoardDef] = {
    "esp32_devkitc": BoardDef(
        id="esp32_devkitc", label="ESP32 DevKitC (V4)",
        left=["3V3", "EN", "36", "39", "34", "35", "32", "33", "25", "26", "27", "14", "12", "GND",
              "13", "9", "10", "11", "5V"],
        right=["GND", "23", "22", "1", "3", "21", "GND", "19", "18", "5", "17", "16", "4", "0", "2",
               "15", "8", "7", "6"],
        # excludes strapping (0, 2, 5, 12, 15), flash (6-11) and UART (1, 3) pins
        safe_io=[4, 13, 14, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33],
        input_only=[34, 35, 36, 39],
    ),
}
