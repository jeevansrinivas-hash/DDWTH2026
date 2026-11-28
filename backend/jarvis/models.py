"""Project plan data model. GPT output and curated projects both end up as a validated ProjectPlan."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .catalog import BOARDS, PARTS, name_of

CheckType = Literal["part_present", "led_on_pin", "input_on_pin", "final_function", "manual"]


class Check(BaseModel):
    type: CheckType = "manual"
    cls: str | None = None
    pin: int | None = None
    in_pin: int | None = None
    out_pin: int | None = None


class Step(BaseModel):
    id: int
    title: str
    instruction: str
    explain: str = ""
    parts_needed: list[str] = Field(default_factory=list)
    check: Check = Field(default_factory=Check)
    schematic: str | None = None  # stage id understood by schematic.py


class PartReq(BaseModel):
    cls: str
    qty: int = 1
    spec: str | None = None
    supported: bool = True


class ProjectPlan(BaseModel):
    id: str = "custom"
    title: str
    summary: str = ""
    board: str = "esp32_devkitc"
    pins: dict[str, int] = Field(default_factory=dict)
    parts: list[PartReq] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    source: str = "curated"
    notes: list[str] = Field(default_factory=list)

    def substitute(self, missing: str, sub: str) -> None:
        old_name, new_name = name_of(missing), name_of(sub)
        for p in self.parts:
            if p.cls == missing:
                p.cls = sub
        for s in self.steps:
            s.parts_needed = [sub if c == missing else c for c in s.parts_needed]
            if s.check.cls == missing:
                s.check.cls = sub
            for attr in ("title", "instruction", "explain"):
                txt = getattr(s, attr)
                txt = txt.replace(old_name, new_name).replace(old_name.capitalize(), new_name.capitalize())
                setattr(s, attr, txt)
        self.notes.append(f"Substituted {new_name} for {old_name}.")


def sanitize_plan(plan: ProjectPlan) -> ProjectPlan:
    """Deterministic guard on GPT plans: unknown parts are flagged, impossible checks become manual."""
    board = BOARDS.get(plan.board) or BOARDS["esp32_devkitc"]
    plan.board = board.id
    for p in plan.parts:
        p.supported = p.cls in PARTS
    for i, s in enumerate(plan.steps):
        s.id = i + 1
        s.parts_needed = [c for c in s.parts_needed if c in PARTS]
        c = s.check
        ok = True
        if c.type == "part_present":
            ok = c.cls in PARTS
        elif c.type in ("led_on_pin", "input_on_pin"):
            ok = c.pin in board.safe_io
        elif c.type == "final_function":
            ok = c.in_pin in board.safe_io and c.out_pin in board.safe_io
        if not ok:
            s.check = Check(type="manual")
    return plan
