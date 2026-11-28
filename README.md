# JARVIS & DUM-E

A camera-guided electronics assistant. **JARVIS** (software) reads your project and manual, detects parts,
gives one step at a time with a schematic, and verifies each step with evidence. **DUM-E** (an ESP32-S3
robot arm) points to parts, fetches them, and holds things for you.

Everything runs on a **simulated workbench** by default: a simulated camera, arm and project board that use
the same protocols as the real hardware. Software work and demo rehearsal don't need to wait for the arm.

## Quick start (Windows, VS Code)

Prerequisites: [uv](https://docs.astral.sh/uv/), Node.js 20+, Git.

```powershell
# backend (Python 3.12 is installed by uv automatically)
cd backend
uv sync
uv run pytest            # 18 tests, including the full demo script against the simulator
uv run jarvis            # http://127.0.0.1:8000  (serves the built UI if frontend/dist exists)

# frontend (second terminal)
cd frontend
npm install
npm run dev              # http://localhost:5173  (proxies /api, /ws, /video.mjpg to :8000)
# or: npm run build      # then just use http://127.0.0.1:8000
```

GPT is optional. Without `OPENAI_API_KEY`, JARVIS runs in offline mode: the curated switch + LED project,
direct commands ("fetch the LED", "hold this wire", "release", "stop") and canned part explanations.
With a key, GPT interprets other projects, answers questions, identifies unknown parts from image crops,
and requests arm actions through validated tools.

```powershell
$env:OPENAI_API_KEY = "sk-..."
$env:OPENAI_MODEL = "gpt-5-mini"   # any chat model with vision + tool calling
```

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `JARVIS_CAMERA` | `sim` | `sim` or an OpenCV camera index (`0`, `1`, ...) |
| `JARVIS_DETECTOR` | `auto` | `auto` (sim for sim camera, else YOLO), `sim`, `yolo`, `none` |
| `JARVIS_YOLO_WEIGHTS` | `backend/data/models/parts.pt` | trained detector weights |
| `JARVIS_ARM` | `sim` | `sim` or the DUM-E serial port, e.g. `COM5` |
| `JARVIS_BOARD` | `sim` | `sim` or the project-board serial port, e.g. `COM6` |
| `JARVIS_SIM_SPEED` | `1.0` | speed-up factor for the simulated arm |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | unset / `gpt-5-mini` | GPT |

Each piece switches to real hardware independently. For example, a real arm with a simulated camera:
`$env:JARVIS_ARM="COM5"`.

## Rehearsing the demo in the simulator

1. Open the UI. Click **Load demo kit** (or type a request and attach `projects/switch_led/manual.md`).
2. Step 1 (ESP32 present) verifies from the camera. Switch the mode to **AUTO** (bottom bar).
3. DUM-E fetches the resistor from pad P1 and holds it at the handoff pad. Say or click **Release**.
4. In the **Simulator** panel, *Install / rewire* the resistor. The step verifies and DUM-E fetches the LED.
5. **Unexpected situation (missing part):** select *push button* and click **Remove from table**. JARVIS flags it
   and offers the slide switch with the reason. Click **Use slide switch**.
6. Release and install the LED on GPIO 25. The blink check correlates GPIO 25 with the camera.
7. DUM-E fetches the slide switch. Install it on **GPIO 33** and click **Press / toggle switch**:
   *"Your switch is on GPIO 33, not GPIO 32"*. Rewire to 32 and press again: verified.
8. Final test: toggle the switch until 3/3 cycles light the LED. Click **Open Logs** to show the full trail.

Other faults to rehearse: *Hand over part* (check pauses as "view blocked"), *Fail next grip* (one retry),
*Drop arm comms 2 s* (watchdog freeze, then re-home with confirmation), *Press E-stop*.

## Architecture

```
Browser (React + Vite + Tailwind) ──WebSocket (state, chat, detections, logs) + REST──┐
                                                                                       │
Python backend (FastAPI, uv) ◄─────────────────────────────────────────────────────────┘
  camera (OpenCV / sim) → detector (YOLO / sim) → Workspace tracker (table mm, zones, stable, counts)
  VerificationEngine  ← project board link (JSON lines)  → step status + evidence
  Session ↔ Assistant (GPT: intake, chat, identify; task-level tools only)
  ArmController → planner.validate_* (deterministic) → ArmLink (JSON lines, heartbeat) → ESP32-S3
```

GPT decides **what** to do ("fetch the slide switch"). Python decides **whether** it's allowed: identity,
confidence, stable position, pickup zone, reach ring, hands, mode. The firmware owns limits, the speed ramp,
the watchdog and the E-stop. GPT can never mark a step verified. See `docs/protocol.md` for the serial protocol.

| Path | What |
|---|---|
| `backend/jarvis/session.py` | orchestrator: project, steps, missing parts, auto-fetch, chat |
| `backend/jarvis/arm/` | kinematics, validator, controller, simulator |
| `backend/jarvis/vision/` | camera, detector, workspace tracking, calibration, sim scene |
| `backend/jarvis/verify/` | verification engine, project-board simulator |
| `backend/jarvis/ai/` | GPT wrapper, intake, command fast path |
| `firmware/dume_arm/` | ESP32-S3 arm firmware |
| `firmware/project_verifier/` | firmware for the user's project board (pin reads and blinks) |
| `projects/switch_led/` | curated demo project and manual |
| `tools/` | marker sheet, image collection, detector training |

## Bringing up real hardware

1. **Firmware.** In the Arduino IDE (ESP32 board package), install the **ESP32Servo** and **ArduinoJson v7**
   libraries. Flash `firmware/dume_arm` to the ESP32-S3 and `firmware/project_verifier` to the project
   ESP32. Power the servos from a separate 5-6 V, 3 A+ supply with a common ground and a 1000 µF capacitor.
   Wire the E-stop to cut servo power, with a second contact to GPIO 15 (NC to GND).
2. **Table.** `uv run python ../tools/make_aruco_sheet.py`, print at 100%, tape markers 0-3 at the
   positions in `Layout.markers` (`backend/jarvis/config.py`). Mark pads P1-P4 on the reach ring (the UI's
   arm view shows them). Then Settings → **Calibrate table**.
3. **Detector.** `uv sync --extra vision`, collect images with `tools/collect_images.py`, label them in YOLO
   format with the class names from `jarvis/catalog.py`, then train with `tools/train_detector.py`.
4. **Arm calibration.** In MANUAL mode: Settings → Arm calibration → P1, jog the claw tip onto the pad dot,
   **Record**. Repeat for P2-P4, then **Fit offsets** (saved to `backend/data/calibration.json`).

## Hardware-dependent decisions still open [HW]

- **Fourth servo role.** The code assumes option A from the plan (base + shoulder position the claw, with a
  claw open/close servo and a claw roll servo). Pickup works only on the ring at about 299 mm. If experiment E1
  shows grips fail there, add an elbow: update `ArmGeometry` and `Kinematics`. Everything above `Kinematics` is
  unchanged.
- **Geometry, limits, home pose** in `config.py` and the firmware constants are from the sketch. Re-measure
  after the build.
- **Grip confirmation** requires seeing the part in the claw (`ArmCfg.claw_check`). If the real camera can't
  see small parts in the claw, set it to `False`: pad-empty-and-not-dropped then counts as success.
- **Hand detection** on the real camera needs MediaPipe (`--extra vision`). Without it, occlusion handling
  and the hand guard are disabled, and a warning is logged.
- **Camera resolution.** The plan's numbers assume 1080p from about 70 cm. Pin-level visual checks are not
  implemented; verification is functional, using the project board.
