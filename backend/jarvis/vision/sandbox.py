"""Captured simulation: a snapshot of the real table that the arm can be tried on.

Press "Capture" and every part the camera sees is copied, at its real position and size, into a simulated
table. From then on nothing depends on the camera: the arm (simulated, never the real arm) can fetch parts to the
hand-off, carry them to any spot you click, and put them down, and the parts really move in the simulation.
"Reset" puts everything back the way it was captured; "Back to live" returns to the camera.
"""
from __future__ import annotations

import asyncio
import copy
import math
import time
from dataclasses import dataclass
from typing import Callable

from ..catalog import PARTS, name_of
from .twin import TwinPart, TwinState


@dataclass
class SimItem:
    id: int
    cls: str
    x: float
    y: float
    w: float
    h: float
    detail: str = ""

    @property
    def name(self) -> str:
        return name_of(self.cls) + (f" ({self.detail})" if self.detail else "")


class Sandbox:
    SPEED = 420.0  # mm/s, claw travel speed
    SAFE_Z = 150.0  # travel height

    def __init__(self, parts: list[TwinPart], base: TwinState, reach: tuple[float, float],
                 say: Callable[[str, str], None] = lambda m, k="say": None,
                 on_change: Callable[[], None] = lambda: None, speed: float = 1.0) -> None:
        self.base = base  # table size, build area, hand-off and spots, as captured
        self.reach = reach
        self.say, self.on_change, self.speed = say, on_change, speed
        self.items = [SimItem(i + 1, p.cls, p.x, p.y, p.w, p.h, p.detail) for i, p in enumerate(parts)]
        self._original = copy.deepcopy(self.items)
        self.captured_at = time.time()
        self.rest = (60.0, 280.0, 170.0)  # folded over the table, in front of the base
        self.tip = list(self.rest)
        self.claw_open = False
        self.holding: SimItem | None = None
        self.selected: int | None = None
        self.status = "idle"
        self.moves = 0  # finished pick-and-place actions, for the status line
        self._task: asyncio.Task | None = None

    # ---- queries ---------------------------------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def item(self, iid: int | None) -> SimItem | None:
        return next((it for it in self.items if it.id == iid), None)

    def find(self, cls: str) -> SimItem | None:
        """The nearest part of that type still on the table (closest to the base, like the real arm picks)."""
        cands = [it for it in self.items if it.cls == cls]
        return min(cands, key=lambda it: math.hypot(it.x, it.y)) if cands else None

    def at(self, x: float, y: float) -> SimItem | None:
        hits = [it for it in self.items if abs(it.x - x) <= max(it.w / 2, 12) + 6 and abs(it.y - y) <= max(it.h / 2, 12) + 6]
        return min(hits, key=lambda it: it.w * it.h) if hits else None  # the smallest one on top

    def in_build(self, x: float, y: float) -> bool:
        bx1, by1, bx2, by2 = self.base.build_zone
        return bx1 <= x <= bx2 and by1 <= y <= by2

    def on_table(self, x: float, y: float) -> bool:
        (x0, x1), (y0, y1) = self.base.table_x, self.base.table_y
        return x0 <= x <= x1 and y0 <= y <= y1

    def _reach_problem(self, x: float, y: float) -> str | None:
        r = math.hypot(x, y)
        lo, hi = self.reach
        if r < lo:
            return f"that's {r:.0f} mm from the arm's base, too close to reach"
        if r > hi:
            return f"that's {r:.0f} mm from the arm's base, past its {hi:.0f} mm reach"
        return None

    # ---- actions (each returns ok, message) -------------------------------------------------------------------
    def fetch(self, iid: int) -> tuple[bool, str]:
        it = self.item(iid)
        if it is None:
            return False, "That part isn't in the simulation."
        if self.busy:
            return False, "The arm is still moving in the simulation."
        if self.holding:
            return False, f"The arm is already holding the {self.holding.name}. Release or place it first."
        if self.in_build(it.x, it.y):
            return False, f"The {it.name} is in the build area. The arm never takes parts out of your build."
        why = self._reach_problem(it.x, it.y)
        if why:
            return False, f"Can't fetch the {it.name}: {why}."
        self.selected = it.id
        self._run(f"fetch {it.cls}", self._pick_and_go(it, self.base.handoff, place=False))
        return True, f"Simulating: fetching the {it.name} to the hand-off."

    def move(self, iid: int, x: float, y: float) -> tuple[bool, str]:
        it = self.item(iid)
        if it is None:
            return False, "That part isn't in the simulation."
        if self.busy:
            return False, "The arm is still moving in the simulation."
        if self.holding and self.holding is not it:
            return False, f"The arm is holding the {self.holding.name}. Place or release it first."
        if not self.on_table(x, y):
            return False, "That spot is off the table."
        checks = [(x, y, "that spot")] + ([] if self.holding is it else [(it.x, it.y, f"the {it.name}")])
        for px, py, what in checks:
            why = self._reach_problem(px, py)
            if why:
                return False, f"Can't move it: for {what}, {why}."
        if self.holding is not it and self.in_build(it.x, it.y):
            return False, f"The {it.name} is in the build area. The arm never takes parts out of your build."
        self.selected = it.id
        if self.holding is it:
            self._run(f"place {it.cls}", self._carry_and_place(it, (x, y)))
        else:
            self._run(f"move {it.cls}", self._pick_and_go(it, (x, y), place=True))
        where = "into the build area" if self.in_build(x, y) else f"to ({x:.0f}, {y:.0f}) mm"
        return True, f"Simulating: moving the {it.name} {where}."

    def release(self) -> tuple[bool, str]:
        if self.busy:
            return False, "The arm is still moving in the simulation."
        if not self.holding:
            return False, "The arm isn't holding anything in the simulation."
        it = self.holding
        self._run("release", self._put_down(it, (self.tip[0], self.tip[1]), go_home=True))
        return True, f"Released the {it.name} at the hand-off."

    def home(self) -> tuple[bool, str]:
        if self.busy:
            return False, "The arm is still moving in the simulation."
        self._run("home", self._go(*self.rest, False, "home"))
        return True, "Sending the simulated arm home."

    def stop(self) -> None:
        if self.busy:
            self._task.cancel()
        self.status = "stopped"
        self.on_change()

    def reset(self) -> tuple[bool, str]:
        self.stop()
        self.items = copy.deepcopy(self._original)
        self.holding, self.selected, self.claw_open, self.moves = None, None, False, 0
        self.tip, self.status = list(self.rest), "idle"
        self.on_change()
        return True, "Simulation reset to the captured table."

    def click(self, x: float, y: float) -> tuple[bool, str]:
        """Click a part to select it; with a part selected (or held), click anywhere to move it there."""
        if self.holding:
            return self.move(self.holding.id, x, y)
        hit = self.at(x, y)
        if hit is not None:
            if hit.id == self.selected:
                self.selected = None
                self.on_change()
                return True, f"Deselected the {hit.name}."
            self.selected = hit.id
            self.on_change()
            return True, (f"Selected the {hit.name}. Click a spot on the table to move it there, or press "
                          "\"Fetch to hand-off\".")
        if self.selected is None:
            return False, "Click a part first."
        return self.move(self.selected, x, y)

    # ---- motion ------------------------------------------------------------------------------------------------
    def _run(self, label: str, coro) -> None:
        async def wrap():
            try:
                await coro
            except asyncio.CancelledError:
                pass
            finally:
                if self.status not in ("stopped",):
                    self.status = "holding" if self.holding else "idle"
                self.on_change()

        self.status = label
        self._task = asyncio.get_running_loop().create_task(wrap())
        self.on_change()

    async def _go(self, x: float, y: float, z: float, claw_open: bool, label: str) -> None:
        self.status = label
        self.claw_open = claw_open
        sx, sy, sz = self.tip
        d = math.dist((sx, sy, sz), (x, y, z))
        n = max(1, int(d / (self.SPEED * self.speed) / 0.03))
        for i in range(1, n + 1):
            k = i / n
            k = k * k * (3 - 2 * k)  # ease in and out
            self.tip = [sx + (x - sx) * k, sy + (y - sy) * k, sz + (z - sz) * k]
            if self.holding:
                self.holding.x, self.holding.y = self.tip[0], self.tip[1]
            await asyncio.sleep(0.03)
        self.on_change()

    def _grip_z(self, it: SimItem) -> float:
        return PARTS.get(it.cls, {}).get("grip_h", 10.0)

    async def _pick(self, it: SimItem) -> None:
        z = self._grip_z(it)
        await self._go(self.tip[0], self.tip[1], self.SAFE_Z, self.claw_open, "raise")
        await self._go(it.x, it.y, self.SAFE_Z, True, "over the part")
        await self._go(it.x, it.y, z, True, "descend")
        self.claw_open = False
        self.status = "grip"
        await asyncio.sleep(0.3)
        self.holding = it
        await self._go(it.x, it.y, self.SAFE_Z, False, "lift")

    async def _pick_and_go(self, it: SimItem, dest: tuple[float, float], place: bool) -> None:
        await self._pick(it)
        if place:
            await self._carry_and_place(it, dest)
            return
        await self._go(dest[0], dest[1], 60.0, False, "to hand-off")
        self.status = "holding"
        self.say(f"(Simulation) Holding the {it.name} at the hand-off. Say \"release\" or click a spot to put it "
                 "somewhere.", "say")

    async def _carry_and_place(self, it: SimItem, dest: tuple[float, float]) -> None:
        await self._go(self.tip[0], self.tip[1], self.SAFE_Z, False, "raise")
        await self._go(dest[0], dest[1], self.SAFE_Z, False, "carry")
        await self._put_down(it, dest, go_home=True)

    async def _put_down(self, it: SimItem, dest: tuple[float, float], go_home: bool) -> None:
        await self._go(dest[0], dest[1], self._grip_z(it), False, "lower")
        self.claw_open = True
        self.status = "release"
        await asyncio.sleep(0.25)
        self.holding = None
        it.x, it.y = dest
        self.moves += 1
        self.selected = None
        await self._go(dest[0], dest[1], self.SAFE_Z, True, "clear")
        if go_home:
            await self._go(*self.rest, False, "home")

    # ---- view --------------------------------------------------------------------------------------------------
    def view(self, elbow_for: Callable) -> TwinState:
        b = self.base
        parts = [TwinPart(it.cls, it.x, it.y, it.w, it.h, it.detail, selected=it.id == self.selected, sid=it.id)
                 for it in self.items if it is not self.holding]
        tip = tuple(self.tip)
        age = int(time.time() - self.captured_at)
        when = f"{age // 60} min ago" if age >= 60 else "just now"
        return TwinState(b.table_x, b.table_y, b.build_zone, b.handoff, True, parts, [], b.spots, tip,
                         elbow_for(tip), self.claw_open, self.holding.cls if self.holding else None,
                         self.holding.detail if self.holding else "", self.status, True,
                         f"{self.moves} moves", mode="sim", caption=f"SIMULATION: captured {when}",
                         reach=self.reach)

    def snapshot(self) -> dict:
        sel = self.item(self.selected)
        return {"active": True, "busy": self.busy, "status": self.status, "parts": len(self.items),
                "selected": {"id": sel.id, "name": sel.name} if sel else None,
                "holding": self.holding.name if self.holding else None, "moves": self.moves,
                "captured_at": self.captured_at}
