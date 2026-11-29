"""FastAPI app: REST commands, WebSocket event stream, MJPEG camera feed."""
from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager

import cv2
import uvicorn
from fastapi import Body, FastAPI, File, Form, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .arm.planner import Verdict
from .config import FRONTEND_DIST, Settings
from .schematic import switch_led_svg
from .session import Session

S: Session | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global S
    S = Session(Settings())
    await S.start()
    yield
    await S.stop()


app = FastAPI(title="Octo", lifespan=lifespan)


def _v(v: Verdict) -> JSONResponse:
    return JSONResponse(v.as_dict(), status_code=200 if v.ok else 409)


@app.get("/api/state")
async def state():
    return S.snapshot(include_chat=True)


@app.get("/api/logs")
async def logs():
    return S.log.entries()


@app.post("/api/project")
async def project(text: str = Form(""), file: UploadFile | None = File(None)):
    data = await file.read() if file is not None else None
    await S.start_project(text, file.filename if file is not None else None, data)
    return {"ok": True}


@app.post("/api/project/demo")
async def project_demo():
    from .config import PROJECTS_DIR
    data = (PROJECTS_DIR / "switch_led" / "manual.md").read_bytes()
    await S.start_project("Help me build the switch and LED kit.", "manual.md", data)
    return {"ok": True}


@app.post("/api/step/look")
async def step_look():
    return _v(await S.check_wiring())


@app.post("/api/project/ideas")
async def project_ideas():
    return _v(await S.suggest_projects())


@app.post("/api/project/reset")
async def project_reset():
    S.reset_project()
    return {"ok": True}


@app.post("/api/chat")
async def chat(body: dict = Body(...)):
    await S.handle_chat(str(body.get("text", "")))
    return {"ok": True}


@app.post("/api/arm/{action}")
async def arm(action: str, body: dict = Body(default={})):
    c = S.ctrl
    cls, tid = body.get("cls"), body.get("track_id")
    if action == "stop":
        c.stop("ui")
        return _v(Verdict(True, "ok", "Stopped."))
    actions = {
        "pause": c.pause, "resume": c.resume, "release": c.request_release, "grip": c.request_grip,
        "hold": c.request_hold, "continue": c.request_continue,
        "home": lambda: c.request_home(bool(body.get("confirm"))),
        "point": lambda: S.act_point(cls, tid),
        "fetch": lambda: S.act_fetch(cls, tid),
        "jog": lambda: c.request_joint(int(body.get("joint", 0)), delta=float(body.get("delta", 0))),
        "set": lambda: c.request_joint(int(body.get("joint", 0)), value=float(body.get("value", 90))),
        "claw": lambda: c.request_joint(2, value=S.S.servo.claw_open if body.get("open") else S.S.servo.claw_closed),
    }
    if action not in actions:
        return _v(Verdict(False, "bad_action", f"Unknown arm action {action}"))
    return _v(actions[action]())


@app.post("/api/mode")
async def mode(body: dict = Body(...)):
    v = S.ctrl.set_mode(str(body.get("mode", "")))
    S.log.add("cmd", f"Mode -> {S.ctrl.mode}")
    return _v(v)


@app.post("/api/settings")
async def settings(body: dict = Body(...)):
    return _v(S.update_settings(body))


@app.post("/api/step/confirm")
async def step_confirm():
    return _v(S.confirm_step())


@app.post("/api/step/recheck")
async def step_recheck():
    return _v(S.recheck())


@app.post("/api/offer/{decision}")
async def offer(decision: str):
    return _v(S.accept_offer() if decision == "accept" else S.decline_offer())


@app.post("/api/identify")
async def identify(body: dict = Body(...)):
    return _v(await S.identify(int(body.get("track_id", -1))))


@app.post("/api/identify/confirm")
async def identify_confirm(body: dict = Body(...)):
    return _v(S.confirm_identify(int(body.get("track_id", -1)), str(body.get("cls", ""))))


@app.post("/api/calibrate/table")
async def calibrate_table():
    return _v(await S.calibrate_table())


@app.post("/api/calibrate/manual")
async def calibrate_manual(body: dict = Body(...)):
    return _v(await S.calibrate_manual(body.get("corners") or []))


@app.post("/api/calibrate/base")
async def calibrate_base(body: dict = Body(default={})):
    return _v(S.calibrate_base(body.get("point")))


@app.post("/api/calibrate/spot")
async def calibrate_spot(body: dict = Body(...)):
    p = body.get("point") or []
    if len(p) != 2:
        return _v(Verdict(False, "bad_point", "Click a spot on the camera image."))
    return _v(S.add_spot(p, str(body.get("name", ""))))


@app.post("/api/calibrate/spots/clear")
async def calibrate_spots_clear():
    return _v(S.clear_spots())


@app.post("/api/calibrate/lock")
async def calibrate_lock(body: dict = Body(default={})):
    on = bool(body.get("on", True))
    S.calib.set_locked(on)
    S.mark_dirty()
    return {"ok": True, "message": "Grid locked: it stays exactly where it is (for a camera on a fixed stand)."
            if on else "Grid unlocked: it follows the table again if the camera moves."}


@app.post("/api/calibrate/rotate")
async def calibrate_rotate():
    return _v(S.rotate_grid())


@app.post("/api/calibrate/size")
async def calibrate_size(body: dict = Body(...)):
    return _v(S.set_surface_size(body.get("width"), body.get("depth")))


@app.post("/api/calibrate/reset")
async def calibrate_reset():
    return _v(S.reset_calibration())


@app.post("/api/dataset/capture")
async def dataset_capture():
    return _v(await S.capture_training())


@app.post("/api/dataset/undo")
async def dataset_undo():
    return _v(S.undo_training())


@app.get("/api/dataset/last.jpg")
async def dataset_last():
    data = await asyncio.to_thread(S.dataset.preview)
    if data is None:
        return Response(status_code=404)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/cameras")
async def cameras():
    return S.cameras()


@app.post("/api/camera")
async def camera(body: dict = Body(...)):
    return _v(await S.switch_camera(str(body.get("camera", "auto"))))


@app.post("/api/calibrate/arm/{action}")
async def calibrate_arm(action: str, body: dict = Body(default={})):
    return _v(S.arm_calibration(action, body))


@app.post("/api/sim/{action}")
async def sim(action: str, body: dict = Body(default={})):
    return _v(S.sim_action(action, body))


@app.get("/api/wiring/{stage}.svg")
async def wiring(stage: int):
    svg = S.wiring_svg(stage - 1)
    if svg is None:
        return Response(status_code=404)
    return Response(svg, media_type="image/svg+xml")


@app.get("/api/schematic/{stage}.svg")
async def schematic(stage: int, sw: str = "push_button", s: int = 32, l: int = 25):  # noqa: E741
    return Response(switch_led_svg(stage, {"switch": s, "led": l}, sw), media_type="image/svg+xml")


@app.get("/video.mjpg")
async def video(request: Request):
    async def gen():
        last = 0.0
        while not await request.is_disconnected():
            frame, ts = S.camera.latest()
            if frame is None or ts == last:
                await asyncio.sleep(0.02)
                continue
            last = ts
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                b = buf.tobytes()
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(b)).encode()
                       + b"\r\n\r\n" + b + b"\r\n")

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/twin/{action}")
async def twin_action(action: str, body: dict = Body(default={})):
    return _v(S.sim_do(action, body))


@app.get("/twin.mjpg")
async def twin(request: Request):
    """The digital twin: the simulator's top-down view, built from what the real camera sees."""
    async def gen():
        last = time.monotonic()
        while not await request.is_disconnected():
            now = time.monotonic()
            img = await asyncio.to_thread(S.twin.render, S.twin_view(now - last))
            last = now
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ok:
                b = buf.tobytes()
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(b)).encode()
                       + b"\r\n\r\n" + b + b"\r\n")
            await asyncio.sleep(0.08)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    q = S.hub.register()
    await websocket.send_text(json.dumps({"type": "hello", "state": S.snapshot(include_chat=True)}, default=str))

    async def sender():
        while True:
            await websocket.send_text(await q.get())

    task = asyncio.create_task(sender())
    try:
        while True:
            msg = await websocket.receive_json()
            if msg.get("type") == "stop":  # lowest-latency stop path
                S.ctrl.stop("ui (ws)")
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        task.cancel()
        S.hub.unregister(q)


if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="ui")


def run() -> None:
    s = Settings()
    uvicorn.run("jarvis.main:app", host=s.host, port=s.port)
