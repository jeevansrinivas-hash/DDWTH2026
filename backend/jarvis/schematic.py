"""Per-step wiring schematic for the switch + LED project, rendered with the project's actual pins."""
from __future__ import annotations

from .catalog import name_of

FG, HI, DIM, BG = "#cbd5e1", "#22d3ee", "#475569", "#0f172a"


def _gnd(x: float, y: float, c: str) -> str:
    return (f'<path d="M{x} {y} v10 M{x-10} {y+10} h20 M{x-6} {y+15} h12 M{x-2} {y+20} h4" '
            f'stroke="{c}" stroke-width="2" fill="none"/>')


def switch_led_svg(stage: int, pins: dict[str, int], switch_cls: str = "push_button") -> str:
    """stage 1..5 = step index; elements added in the current stage are highlighted."""
    sw, led = pins.get("switch", 32), pins.get("led", 25)

    def col(s: int) -> str:
        return HI if s == stage else (FG if s < stage else DIM)

    def show(s: int) -> bool:
        return s <= stage or stage >= 5

    parts = [f'<rect x="0" y="0" width="400" height="220" rx="10" fill="{BG}"/>',
             f'<rect x="20" y="30" width="110" height="160" rx="6" fill="none" stroke="{col(1)}" stroke-width="2"/>',
             f'<text x="75" y="55" fill="{col(1)}" font-size="14" text-anchor="middle" font-family="sans-serif">ESP32</text>']
    for y, label in ((80, f"GPIO {led}"), (140, f"GPIO {sw}"), (175, "GND")):
        parts.append(f'<text x="124" y="{y + 4}" fill="{col(1)}" font-size="11" text-anchor="end" '
                     f'font-family="monospace">{label}</text><circle cx="130" cy="{y}" r="3" fill="{col(1)}"/>')
    if show(2):
        c = col(2)
        parts.append(f'<path d="M130 80 H160 l5 -8 l10 16 l10 -16 l10 16 l10 -16 l5 8 H230" stroke="{c}" '
                     f'stroke-width="2" fill="none"/><text x="195" y="68" fill="{c}" font-size="11" '
                     f'text-anchor="middle" font-family="sans-serif">220 Ω</text>')
    if show(3):
        c = col(3)
        parts.append(f'<path d="M230 80 H255 M255 68 v24 l22 -12 z M277 68 v24 M277 80 H330 V160" stroke="{c}" '
                     f'stroke-width="2" fill="none"/><path d="M262 64 l8 -8 M270 66 l8 -8" stroke="{c}" '
                     f'stroke-width="1.5"/><text x="266" y="108" fill="{c}" font-size="11" text-anchor="middle" '
                     f'font-family="sans-serif">LED</text>' + _gnd(330, 160, c))
    if show(4):
        c = col(4)
        label = name_of(switch_cls)
        parts.append(f'<path d="M130 140 H200 M200 140 l30 -14 M230 140 H280 V160" stroke="{c}" stroke-width="2" '
                     f'fill="none"/><circle cx="200" cy="140" r="3" fill="{c}"/><circle cx="230" cy="140" r="3" '
                     f'fill="{c}"/><text x="215" y="160" fill="{c}" font-size="11" text-anchor="middle" '
                     f'font-family="sans-serif">{label}</text>' + _gnd(280, 160, c))
    if stage >= 5:
        parts.append(f'<text x="200" y="210" fill="{HI}" font-size="12" text-anchor="middle" '
                     f'font-family="sans-serif">Close the switch: GPIO {sw} LOW, so GPIO {led} drives the LED</text>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 220">{"".join(parts)}</svg>'
