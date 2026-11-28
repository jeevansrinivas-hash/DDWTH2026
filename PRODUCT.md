# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Hackathon judges come first. They watch the demo up close, around the laptop next to the workbench, and
need to understand it quickly.

Inside the product, the role being served is a person building an electronics project at that workbench.
The current planning prompt asks for short beginner explanations.

## Product Purpose

JARVIS & DUM-E is a camera-guided electronics assistant. JARVIS (software) reads a project and its manual,
detects parts, gives one step at a time with a schematic, and verifies each step with evidence. DUM-E (an
ESP32-S3 robot arm) points to parts, fetches them, and holds things for the builder.

The current success goal is a judged demo that its audience understands quickly.

## Positioning

The assistant gives physical help: DUM-E points to, fetches and holds real parts while JARVIS guides the
build.

## Operating Context

- The judged demo runs on a real arm, camera and project board.
- The UI runs in a browser on a laptop beside the workbench.
- A simulated camera, arm and project board follow the same protocols as the hardware and are used for
  development and rehearsal. Each can be switched to real hardware independently.
- The builder can type or speak, and replies can be read aloud.
- Curated demo flow: switch + LED kit, including a missing-part substitution, a wrong-pin diagnosis and a
  final function test.

## Capabilities and Constraints

- Project intake from a text request or an attached manual (PDF, text, photo).
- Part detection, parts checklist, step-by-step guidance with schematics and "why" explanations.
- Step states: waiting, pending, verified, failed, inconclusive. Each can carry evidence.
- Arm modes AUTO and MANUAL, with pause, release, re-home confirmation, joint jogging and E-stop handling.
- Activity logs.
- GPT is optional. Without an API key, offline mode covers the curated project, direct commands and canned
  part explanations.
- GPT requests task-level actions only. Deterministic code decides whether they are allowed, and GPT can
  never mark a step verified. Firmware owns limits, speed ramp, watchdog and E-stop.
- Stack in place: Python (FastAPI) backend, React + Vite + Tailwind frontend, WebSocket and REST.

Open hardware decisions (see README, "Hardware-dependent decisions still open"):

- Fourth servo role, and whether an elbow is needed.
- Measured geometry, joint limits and home pose.
- Whether grip confirmation by camera works with small parts.
- Hand detection on the real camera (needs MediaPipe).
- Camera resolution. Pin-level visual checks are not implemented; verification is functional.

## Brand Commitments

- Names: "JARVIS & DUM-E". JARVIS is the software, DUM-E is the arm.
- A STOP button, with the Esc shortcut, stays visible and reachable.
- Voice input and read-aloud output stay.
- Simulator and fault-injection controls stay in the UI for rehearsal.

## Evidence on Hand

- Curated project and manual: `projects/switch_led/`.
- Backend tests, including a simulated end-to-end demo: `backend/tests/`.
- Serial protocol: `docs/protocol.md`. Firmware: `firmware/`.
- Marker sheet, image collection and detector training tools: `tools/`.
- The repository holds no testimonials, user research, benchmarks, or photos and video of the hardware. Do
  not invent them, and do not state that a real-hardware behaviour works without a test showing it.

## Product Principles

1. A judge at the laptop can tell what is happening, and what happens next, at a glance.
2. DUM-E's physical help is the visible centre of the experience.
3. Stopping the arm is always one action away.
4. Show only what is true: "verified" rests on evidence, and simulated parts are marked as simulated.
