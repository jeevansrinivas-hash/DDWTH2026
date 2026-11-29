"""All tunable numbers live here. Values marked [HW] are provisional until the arm is built."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines from the project's .env. Real environment variables win, and blank values are
    skipped so an empty line (e.g. OPENAI_BASE_URL=) never overrides a library default."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and value and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ROOT / ".env")
_load_dotenv(ROOT.parent / ".env")  # also accept a .env one folder up (e.g. next to the cloned repo)

PROJECTS_DIR = ROOT / "projects"
DATA_DIR = Path(os.getenv("JARVIS_DATA_DIR", str(ROOT / "backend" / "data")))
FRONTEND_DIST = ROOT / "frontend" / "dist"


def _env(name: str, default: str) -> str:
    v = os.getenv(name)
    return v if v not in (None, "") else default


@dataclass
class ArmGeometry:
    """Option A from the plan: base + shoulder position the claw, two claw servos. [HW]"""
    shoulder_height: float = 255.0  # base 55 mm + upright 200 mm
    arm_length: float = 345.0
    claw_length: float = 60.0
    claw_tilt_deg: float = 45.0  # claw mounted tilted down so it meets the table near-vertically
    base_min_deg: float = -75.0  # phi: 0 = straight toward the user, + = to the user's left of arm (+x)
    base_max_deg: float = 75.0
    shoulder_min_deg: float = -30.0  # theta: angle of the arm below horizontal
    shoulder_max_deg: float = 75.0
    keepout_phi: tuple[float, float] = (-75.0, -10.0)  # base angles that sweep over the build area


@dataclass
class ServoMap:
    j0_center: float = 90.0  # base servo angle at phi = 0
    j1_horizontal: float = 90.0  # shoulder servo angle at theta = 0
    claw_open: float = 80.0
    claw_closed: float = 15.0
    roll_center: float = 90.0
    limits: list = field(default_factory=lambda: [[15, 165], [60, 165], [10, 85], [0, 180]])
    home_phi: float = 50.0
    home_theta: float = -10.0


@dataclass
class Layout:
    """Table frame: origin at the base axis, +y toward the user, +x to the right (camera view), mm."""
    table_x: tuple[float, float] = (-400.0, 400.0)
    table_y: tuple[float, float] = (-150.0, 450.0)
    pad_phis: tuple[float, ...] = (25.0, 40.0, 55.0, 70.0)
    pad_grip_height: float = 5.0
    pad_radius: float = 30.0
    handoff_phi: float = 8.0
    handoff_height: float = 100.0
    build_zone: tuple[float, float, float, float] = (-330.0, 130.0, -90.0, 390.0)  # x1, y1, x2, y2
    hover_height: float = 50.0
    marker_size: float = 50.0
    markers: dict = field(default_factory=lambda: {
        0: (-360.0, -120.0), 1: (360.0, -120.0), 2: (360.0, 420.0), 3: (-360.0, 420.0)})


@dataclass
class VisionCfg:
    detect_fps: float = 12.0
    min_conf: float = 0.6
    stable_frames: int = 15
    stable_move_mm: float = 6.0
    track_match_mm: float = 30.0
    track_timeout_s: float = 1.0
    count_window_s: float = 1.0
    frame_w: int = 960  # sim camera size
    frame_h: int = 720
    px_per_mm: float = 1.2


@dataclass
class ArmCfg:
    speed: int = 50  # % of max joint speed
    grip_check_s: float = 0.8
    claw_check: bool = True  # require seeing the part in the claw (sim: yes; tune for real camera)
    pick_tolerance_mm: float = 15.0
    approach_clearance: float = 60.0
    lift_clearance: float = 80.0
    hold_reminder_s: float = 120.0
    hand_clear_s: float = 1.0
    hand_guard_mm: float = 80.0
    move_timeout_s: float = 20.0


@dataclass
class Settings:
    camera: str = field(default_factory=lambda: _env("JARVIS_CAMERA", "sim"))  # sim | auto | 0, 1, ...
    detector: str = field(default_factory=lambda: _env("JARVIS_DETECTOR", "auto"))  # auto|sim|yolo|world|gpt|none
    gpt_detect_secs: float = field(default_factory=lambda: float(_env("JARVIS_GPT_DETECT_SECS", "3")))
    world_weights: str = field(default_factory=lambda: _env("JARVIS_WORLD_MODEL", "yolov8s-worldv2.pt"))
    world_extra: str = field(default_factory=lambda: _env("JARVIS_WORLD_EXTRA", ""))  # extra part names, comma list
    # GPU detector finds parts, the vision model names them (and their exact model) from close-up crops
    identify: bool = field(default_factory=lambda: _env("JARVIS_IDENTIFY", "on").lower() not in ("off", "0", "no"))
    vision_model: str = field(default_factory=lambda: _env("JARVIS_VISION_MODEL", ""))  # default: OPENAI_MODEL
    yolo_weights: str = field(default_factory=lambda: _env(
        "JARVIS_YOLO_WEIGHTS", str(DATA_DIR / "models" / "parts.pt")))
    arm_port: str = field(default_factory=lambda: _env("JARVIS_ARM", "sim"))  # "sim" or COMx
    board_port: str = field(default_factory=lambda: _env("JARVIS_BOARD", "sim"))
    # auto: draw a virtual arm on the live camera when the arm is simulated and the camera is real
    virtual_arm_setting: str = field(default_factory=lambda: _env("JARVIS_VIRTUAL_ARM", "auto"))  # auto|on|off
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL", "gpt-5-mini"))
    sim_speed: float = field(default_factory=lambda: float(_env("JARVIS_SIM_SPEED", "1.0")))
    host: str = field(default_factory=lambda: _env("JARVIS_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("JARVIS_PORT", "8000")))
    style: str = "teacher"
    geo: ArmGeometry = field(default_factory=ArmGeometry)
    servo: ServoMap = field(default_factory=ServoMap)
    layout: Layout = field(default_factory=Layout)
    vision: VisionCfg = field(default_factory=VisionCfg)
    arm: ArmCfg = field(default_factory=ArmCfg)

    @property
    def virtual_arm(self) -> bool:
        v = self.virtual_arm_setting.strip().lower()
        if v in ("on", "1", "true", "yes"):
            return True
        if v in ("off", "0", "false", "no"):
            return False
        return self.arm_port == "sim" and self.camera != "sim"

    @property
    def any_sim(self) -> bool:
        return "sim" in (self.camera, self.arm_port, self.board_port)
