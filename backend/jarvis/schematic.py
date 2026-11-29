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


WIRE_COLORS = {"red": "#ef4444", "black": "#94a3b8", "yellow": "#facc15", "green": "#22c55e", "blue": "#3b82f6",
               "white": "#f1f5f9", "orange": "#f97316", "purple": "#a855f7", "grey": "#9ca3af", "gray": "#9ca3af",
               "brown": "#b45309", "pink": "#ec4899"}


def _esc(t: str) -> str:
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def wiring_svg(now: list, before: list | None = None, title: str = "") -> str:
    """Connection diagram for any project: one row per wire, from -> to, in the wire's colour.
    Wires added in this step are bright; wires from earlier steps are dimmed underneath, so the whole
    circuit so far is visible. `now` / `before`: objects with frm, to, color, note."""
    rows = [(w, False) for w in (before or [])][-10:] + [(w, True) for w in now]
    W, ROW, TOP = 520, 34, 34 if title else 12
    H = TOP + ROW * max(1, len(rows)) + 14
    out = [f'<rect x="0" y="0" width="{W}" height="{H}" rx="10" fill="{BG}"/>']
    if title:
        out.append(f'<text x="16" y="22" fill="{FG}" font-size="13" font-family="sans-serif">{_esc(title)}</text>')
    if not rows:
        out.append(f'<text x="{W / 2}" y="{TOP + 20}" fill="{DIM}" font-size="12" text-anchor="middle" '
                   f'font-family="sans-serif">No new wires in this step.</text>')
    for i, (w, bright) in enumerate(rows):
        y = TOP + i * ROW + ROW / 2
        col = WIRE_COLORS.get(w.color.strip().lower(), HI) if bright else DIM
        txt = FG if bright else DIM
        op = "1" if bright else "0.55"
        out.append(f'<g opacity="{op}">'
                   f'<rect x="10" y="{y - 12}" width="190" height="24" rx="5" fill="none" stroke="{txt}"/>'
                   f'<text x="105" y="{y + 4}" fill="{txt}" font-size="11.5" text-anchor="middle" '
                   f'font-family="sans-serif">{_esc(w.frm)}</text>'
                   f'<path d="M200 {y} C 240 {y}, 280 {y}, 320 {y}" stroke="{col}" stroke-width="{3 if bright else 2}" '
                   f'fill="none"/><circle cx="200" cy="{y}" r="3" fill="{col}"/><circle cx="320" cy="{y}" r="3" '
                   f'fill="{col}"/>'
                   f'<rect x="320" y="{y - 12}" width="190" height="24" rx="5" fill="none" stroke="{txt}"/>'
                   f'<text x="415" y="{y + 4}" fill="{txt}" font-size="11.5" text-anchor="middle" '
                   f'font-family="sans-serif">{_esc(w.to)}</text>')
        if w.note and bright:
            out.append(f'<text x="260" y="{y - 6}" fill="{FG}" font-size="9.5" text-anchor="middle" '
                       f'font-family="sans-serif">{_esc(w.note[:28])}</text>')
        out.append('</g>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}">{"".join(out)}</svg>'
