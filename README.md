# Octo

A camera-guided electronics assistant. **Octo** (software) reads your project and manual, detects parts,
gives one step at a time with a schematic, and verifies each step with evidence. **The arm** (an ESP32-S3
robot arm) points to parts, fetches them, and holds things for you.

Everything runs on a **simulated workbench** by default: a simulated camera, arm and project board that use
the same protocols as the real hardware. Software work and demo rehearsal don't need to wait for the arm.

## Easiest start: one click, with your phone as the camera (Iriun)

1. Put your API key in a `.env` file (copy `.env.example`). It can sit in this folder or one folder up.
2. Open **Iriun Webcam** on your phone and on the laptop, and point the phone at the table from above.
3. Double-click **`start.bat`**. The first run installs everything (a few minutes), then the browser opens at
   http://127.0.0.1:8000.

`start.bat` picks the camera named "Iriun". Use `start.bat auto` for any webcam, `start.bat 0` / `start.bat 1`
for a camera number, or `start.bat sim` for the simulated workbench. You can also switch cameras in Settings.

### Table calibration (no markers needed)

Under the camera view:

- **Auto-calibrate** finds the table outline with computer vision and lays a 50 mm grid over it. If all four
  table corners aren't visible it says so; if computer vision can't find it, the vision model is asked for the
  corners as a backup. (Four ArUco markers, if present, are still used first: they're the most precise.)
- **Click corners** if auto doesn't fit: click the four table corners in any order.
- **Set arm base**: click where the arm's base stands. All positions are measured in mm from there; the arm uses them.
- **Mark spot**: click any spot (a parts bin, a drop-off point). It's saved with its mm position.
- **Turn grid** if the arm's side of the table comes out wrong.
- In **Settings**, enter the table's real width and depth so the millimetres are true.

The calibration keeps a reference picture of the table. About twice a second the live view is matched against
it, so if the phone is nudged or moved, the grid, arm base and marked spots stay on the same physical places.
If the view changes too much (or is blocked), it shows "lost the table" and the arm won't reach for parts until
it re-locks or you calibrate again. Everything is saved in `backend/data/` and reloaded at the next start.

### Identifying parts (fast, on your GPU)

`start.bat` installs the GPU vision packages the first time (PyTorch with CUDA, about 3 GB). Detection then runs
locally on your NVIDIA GPU, many times a second, with no per-frame cost. The app picks, in order:

1. **Your own trained detector** (`backend/data/models/parts.pt`): most accurate. See below.
2. **YOLO-World**: finds parts from their names with no training (LED, resistor, servo motor, ultrasonic sensor,
   ...). Add names with `JARVIS_WORLD_EXTRA="fan,LCD screen"`. Its first start downloads about 370 MB.
3. **The online vision model** (needs the API key): a frame every few seconds (`JARVIS_GPT_DETECT_SECS`).

With an API key, the GPU detector (1 or 2) only finds *where* parts are; the AI vision model then names each new
object from a sharp, zoomed-in crop, reading printed text to get the exact model ("1602 LCD with I2C backpack",
"SG90 micro servo", "HC-SR04"). Each object is asked about once, several per request, so it stays quick and cheap.
Until then a box shows "identifying..." and the arm won't act on it; things that aren't parts are hidden. Use a
stronger vision model with `JARVIS_VISION_MODEL=...`, or turn this off with `JARVIS_IDENTIFY=off`.

The bar under the camera shows which one is running, and the Logs say whether it's on the GPU.
"What is this?" on a selected part still asks the online model.

### Presenting without the robot arm (virtual arm)

If the real arm isn't connected (`JARVIS_ARM` left at `sim`) and a real camera is in use, the arm is drawn on the
live camera instead: standing at the arm base you set, reaching the real parts the camera found, and holding each
one up at the hand-off spot (the yellow circle). Calibrate the table first, so it knows where everything is.

- It starts in AUTO: at each step it shows you that step's parts, one at a time. Press **Release** (or say
  "release") once you've picked up the real one. "Show me the LED" / the step's buttons work too.
- It still follows the real arm's safety rules: it won't reach into the build area, waits if a hand is near the
  part (needs hand detection), and stops reaching if the camera loses the table. STOP and Pause work the same.
- Force it on or off with `JARVIS_VIRTUAL_ARM=on|off`. Untick "Show virtual arm" to hide the drawing.

### Live simulation (digital twin)

The Camera panel has three views: **Camera**, **Simulation** and **Both**. The simulation is the same
top-down view as the original simulator, but built from your real table: every part the camera finds is
drawn at its real position and size, with its name and model, and the arm (real or virtual) moves in it as
it fetches. A part the arm is holding leaves the table and rides in the claw. It updates live, so move a
part on the table and it moves in the simulation. It needs the table calibrated first (it says so if not).
The stream is `/twin.mjpg` if you want it on its own screen.

**Capture, then simulate.** Press **Capture into simulation** and the parts the camera sees are copied into a
simulated table. Then click a part and click a spot, and the simulated arm picks it up and puts it there (or press
**Fetch to hand-off**, or say "fetch the LED"). The parts really move in the simulation, the real arm stays
still, and the arm's real limits still apply: it won't take parts out of the build area or reach past its range.
**Reset** puts everything back as captured, **Recapture** takes a new snapshot, **Back to live** returns to the
camera.

### Choosing a project, and the checks along the way

- **What can I build with these parts?** Octo looks at the parts on the table and suggests projects (offline:
  the switch + LED build). Pick one to plan it.
- When planning, it lists missing parts, offers substitutes it can see, and suggests better parts ("tips").
- Each step shows a wiring diagram (the curated demo has full schematics; other projects get a connection list,
  with earlier steps' wires dimmed) and **Safety for this step** notes.
- **Wrong part:** a part in the build area that the project doesn't use is highlighted and called out.
- **Wrong wiring:** the project board checks the pins electrically (this is what verifies a step). "Check my wiring
  (photo)" adds an AI second opinion from the camera; it can point out mistakes but never marks a step done.
- **Safety rules** are fixed in code, not left to the AI: power off before rewiring, no 5V/3V3 to GND, 3.3 V-only
  pins, LED polarity and resistor, separate supplies for servos and motors, the HC-SR04's 5 V Echo pin. A plan that
  would short the supply gets a STOP note, and anything using mains (wall) voltage is refused.

### Training your own detector

1. Open **Training photos** (left column). Put parts on the table and press **Save photo**, or tick
   "Save one every 6 s" and keep moving parts around. Each photo is labelled by the vision model; check the
   preview and press **Remove last** if its boxes are wrong.
2. Aim for about 80 photos of each part type: different places, angles, lighting, some clutter.
3. Double-click **`train.bat`**. On a laptop RTX GPU, 300 to 500 photos take roughly 15 to 40 minutes
   (on CPU: hours). It prints how well each part is recognised, then installs the model.
4. Restart with `start.bat`: the trained detector is used automatically.

Photos are kept in `dataset/` (not committed). Add more any time and run `train.bat` again.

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

GPT is optional. Without `OPENAI_API_KEY`, Octo runs in offline mode: the curated switch + LED project,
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
| `JARVIS_CAMERA` | `sim` (`iriun` via start.bat) | `sim`, `auto` (find a webcam), a camera index (`0`, `1`, ...), or part of a camera name (`iriun`) |
| `JARVIS_DETECTOR` | `auto` | `auto` (sim camera: sim; real camera: trained YOLO, else YOLO-World, else the vision model), `sim`, `yolo`, `world`, `gpt`, `none` |
| `JARVIS_WORLD_EXTRA` | unset | extra part names for YOLO-World, comma-separated |
| `JARVIS_GPT_DETECT_SECS` | `3` | seconds between vision-model part checks |
| `JARVIS_YOLO_WEIGHTS` | `backend/data/models/parts.pt` | trained detector weights |
| `JARVIS_ARM` | `sim` | `sim` or the arm serial port, e.g. `COM5` |
| `JARVIS_BOARD` | `sim` | `sim` or the project-board serial port, e.g. `COM6` |
| `JARVIS_SIM_SPEED` | `1.0` | speed-up factor for the simulated arm |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | unset / `gpt-5-mini` | GPT |

Each piece switches to real hardware independently. For example, a real arm with a simulated camera:
`$env:JARVIS_ARM="COM5"`.

## Rehearsing the demo in the simulator

1. Open the UI. Click **Load demo kit** (or type a request and attach `projects/switch_led/manual.md`).
2. Step 1 (ESP32 present) verifies from the camera. Switch the mode to **AUTO** (bottom bar).
3. The arm fetches the resistor from pad P1 and holds it at the handoff pad. Say or click **Release**.
4. In the **Simulator** panel, *Install / rewire* the resistor. The step verifies and the arm fetches the LED.
5. **Unexpected situation (missing part):** select *push button* and click **Remove from table**. Octo flags it
   and offers the slide switch with the reason. Click **Use slide switch**.
6. Release and install the LED on GPIO 25. The blink check correlates GPIO 25 with the camera.
7. The arm fetches the slide switch. Install it on **GPIO 33** and click **Press / toggle switch**:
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
2. **Table.** Under the camera: **Auto-calibrate** (or **Click corners**), then **Set arm base**, and enter the
   table size in Settings (see "Table calibration" above). Markers are optional.
3. **Detector.** Save photos in the app's Training photos panel, then run `train.bat` (see above).
   Hand detection for the hand guard needs MediaPipe: `uv sync --extra vision --extra hands`.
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
