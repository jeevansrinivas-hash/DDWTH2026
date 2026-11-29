"""Marker-free table calibration: finding the table, manual corners, and staying locked when the camera moves."""
import asyncio
import time

import cv2
import numpy as np

from jarvis.config import Layout, Settings
from jarvis.session import Session
from jarvis.vision.calibration import Calibration, _apply, find_surface_quad, order_quad


def make_scene(corners, size=(1280, 720), seed=0, color=(150, 180, 205)):
    """Floor + an 800 x 600 mm textured table (1 px = 1 mm before warping) with a few parts on it.
    Returns the image and M: table mm (from its top-left corner) -> image px."""
    W, H = size
    r = np.random.default_rng(seed)
    img = cv2.GaussianBlur(r.normal(70, 18, (H, W, 3)).clip(0, 255).astype(np.uint8), (3, 3), 0)
    tex = (np.full((600, 800, 3), color, float) + r.normal(0, 8, (600, 800, 1))).clip(0, 255).astype(np.uint8)
    for _ in range(40):
        y = int(r.uniform(0, 600))
        cv2.line(tex, (0, y), (800, y + int(r.uniform(-20, 20))), tuple(int(c - 25) for c in color), 1)
    for _ in range(8):
        x, y = int(r.uniform(80, 700)), int(r.uniform(80, 500))
        cv2.rectangle(tex, (x, y), (x + int(r.uniform(15, 60)), y + int(r.uniform(10, 40))),
                      tuple(int(c) for c in r.uniform(0, 255, 3)), -1)
    M = cv2.getPerspectiveTransform(np.float32([[0, 0], [800, 0], [800, 600], [0, 600]]), np.float32(corners))
    warped = cv2.warpPerspective(tex, M, (W, H))
    inside = cv2.warpPerspective(np.full((600, 800), 255, np.uint8), M, (W, H)) > 0
    img[inside] = warped[inside]
    return img, M


CORNERS = [[260, 120], [1030, 140], [1180, 650], [110, 630]]


def move_camera(img, angle=7, scale=0.93, dx=60, dy=-35):
    R = cv2.getRotationMatrix2D((img.shape[1] / 2, img.shape[0] / 2), angle, scale)
    R[0, 2] += dx
    R[1, 2] += dy
    return cv2.warpAffine(img, R, (img.shape[1], img.shape[0]), borderValue=(70, 70, 70)), np.vstack([R, [0, 0, 1]])


def test_finds_table_corners():
    for seed, corners in enumerate([CORNERS, [[300, 80], [980, 60], [1100, 600], [200, 640]],
                                    [[150, 200], [900, 150], [1200, 560], [300, 700]]]):
        for color in ((150, 180, 205), (225, 225, 225), (60, 60, 60)):
            img, _ = make_scene(corners, seed=seed, color=color)
            q, msg = find_surface_quad(img)
            assert q is not None, msg
            assert np.max(np.hypot(*(q - order_quad(corners)).T)) < 5


def test_refuses_table_that_runs_out_of_view():
    img, _ = make_scene([[-100, 100], [1400, 80], [1400, 800], [-100, 800]])
    q, msg = find_surface_quad(img)
    assert q is None and "corners" in msg


def test_grid_and_spots_stay_put_when_camera_moves(tmp_path):
    img, M = make_scene(CORNERS)
    cal = Calibration(tmp_path / "c.json", Layout())
    cal.set_surface(img, find_surface_quad(img)[0], "auto")
    phys = (500, 200)  # mm from the table's top-left corner
    u, v = _apply(M, [phys])[0]
    x0, y0 = cal.px_to_table(u, v)
    assert abs(x0 - 100) < 4 and abs(y0 - 250) < 4  # default arm base: 400 from left, 450 from top
    cal.add_spot(u, v, "LED")

    moved, A = move_camera(img)
    assert cal.track(moved) and cal.tracking == "locked"
    u2, v2 = _apply(A @ M, [phys])[0]
    x1, y1 = cal.px_to_table(u2, v2)
    assert np.hypot(x1 - x0, y1 - y0) < 4
    assert np.hypot(*(np.array(cal.spots_table()[0]["px"]) - (u2, v2))) < 4

    reloaded = Calibration(tmp_path / "c.json", Layout())  # survives a restart
    assert reloaded.ok and reloaded.source == "auto" and reloaded.spots[0]["name"] == "LED"
    reloaded.track(moved)
    assert np.hypot(*(np.array(reloaded.px_to_table(u2, v2)) - (x0, y0))) < 4

    other, _ = make_scene([[100, 100], [600, 90], [650, 500], [90, 520]], seed=9, color=(40, 90, 40))
    for _ in range(3):
        cal.track(other)
    assert cal.tracking == "lost" and not cal.usable
    cal.track(moved)
    assert cal.tracking == "locked" and cal.usable


def test_base_size_and_rotation(tmp_path):
    img, M = make_scene(CORNERS)
    cal = Calibration(tmp_path / "c.json", Layout())
    cal.set_surface(img, order_quad(CORNERS), "manual")
    bu, bv = _apply(M, [(100, 50)])[0]
    cal.set_base(bu, bv)  # arm base 100 mm from left, 50 mm from top
    assert np.allclose(cal.px_to_table(bu, bv), (0, 0), atol=1)
    x, y = cal.px_to_table(*_apply(M, [(300, 250)])[0])
    assert abs(x - 200) < 2 and abs(y - -200) < 2
    cal.set_size(400, 300)  # it was really a 400 x 300 mm mat: distances halve
    x, y = cal.px_to_table(*_apply(M, [(300, 250)])[0])
    assert abs(x - 100) < 2 and abs(y - -100) < 2
    before = cal.px_to_table(*_apply(M, [(300, 250)])[0])
    cal.rotate()
    assert cal.size == (300.0, 400.0)
    assert np.allclose(cal.px_to_table(bu, bv), (0, 0), atol=1)  # a clicked base stays where it was clicked
    assert not np.allclose(cal.px_to_table(*_apply(M, [(300, 250)])[0]), before, atol=5)


class FakeCamera:
    name = "fake"
    index = 9
    label = "Fake cam (9)"
    error = None

    def __init__(self, frame):
        self.frame = frame

    async def start(self):
        pass

    async def stop(self):
        pass

    def latest(self):
        return self.frame, time.time()


def test_session_auto_manual_and_spots(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    img, M = make_scene(CORNERS)

    async def go():
        S = Session(Settings(camera="auto", detector="none"), persist=False)
        S.camera = S.engine.camera = FakeCamera(img)
        await S.start()
        try:
            assert not S.snapshot()["calibration"]["spots"]
            v = await S.calibrate_table()
            assert v.ok and S.calib.source == "auto", v.message
            snap = S.snapshot()
            ov = snap["calib_overlay"]
            assert len(ov["quad"]) == 4 and len(ov["grid"]) > 10 and len(ov["points"]["build"]) == 4
            assert "pads" not in ov["points"] and len(ov["hinv"]) == 3  # virtual arm: no pickup pads
            assert snap["layout"]["table_x"] == [-400.0, 400.0]
            u, v2 = _apply(M, [(400, 450)])[0]
            assert S.add_spot([u, v2], "screwdriver").ok
            assert S.snapshot()["calibration"]["spots"][0]["name"] == "screwdriver"
            assert (await S.calibrate_manual([[0, 0], [1, 1], [2, 2], [3, 3]])).ok is False
            assert (await S.calibrate_manual(CORNERS)).ok and S.calib.source == "manual"
            assert S.set_surface_size(1000, 500).ok and S.snapshot()["layout"]["table_x"] == [-500.0, 500.0]
            assert S.rotate_grid().ok and S.reset_calibration().ok and not S.calib.ok
        finally:
            await S.stop()

    asyncio.run(go())


def test_training_photos(tmp_path, monkeypatch):
    from jarvis.vision.dataset import TrainingData
    from jarvis.vision.types import Detection

    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    img, _ = make_scene(CORNERS)

    class OneBox:
        name = "fake"

        async def detect(self, frame):
            return [Detection("led", 0.9, (10, 20, 50, 60))], []

    async def go():
        S = Session(Settings(camera="auto", detector="none"), persist=False)
        S.camera = S.engine.camera = FakeCamera(img)
        S.detector = OneBox()
        S.dataset = TrainingData(tmp_path / "dataset")
        assert (await S.capture_training()).ok
        assert (await S.capture_training()).ok
        st = S.snapshot()["dataset"]
        assert st["photos"] == 2 and st["parts"] == {"led": 2}
        assert S.dataset.preview()[:2] == b"\xff\xd8"  # a JPEG with the boxes drawn
        assert S.undo_training().ok and S.snapshot()["dataset"]["photos"] == 1

    asyncio.run(go())


def test_grid_appears_by_itself(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    img, _ = make_scene(CORNERS)

    async def go():
        S = Session(Settings(camera="auto", detector="none"), persist=False)
        S.camera = S.engine.camera = FakeCamera(img)
        await S.start()
        try:
            for _ in range(40):
                await asyncio.sleep(0.1)
                if S.calib.ok:
                    break
            assert S.calib.ok and S.calib.source == "auto"
            assert S.snapshot()["calib_overlay"]["grid"]
            S.reset_calibration()  # after a reset it waits for the user instead of snapping back
            await asyncio.sleep(1.5)
            assert not S.calib.ok
        finally:
            await S.stop()

    asyncio.run(go())


def test_grid_ignores_wobble_but_follows_a_nudge_and_can_be_locked(tmp_path):
    """Camera noise, exposure flicker and a hand moving on the table must not move the grid; a real small
    nudge of the camera moves it once it has settled; a locked grid never moves."""
    img, _ = make_scene(CORNERS)
    cal = Calibration(tmp_path / "c.json")
    cal.set_surface(img, CORNERS, "auto")
    G0 = cal.G.copy()
    rng = np.random.default_rng(1)
    for i in range(6):
        f = img.astype(np.int16) + rng.normal(0, 6, img.shape).astype(np.int16) + (i % 3 - 1) * 8  # noise, exposure
        f = np.clip(f, 0, 255).astype(np.uint8)
        cv2.rectangle(f, (500 + 30 * i, 300), (620 + 30 * i, 420), (120, 150, 200), -1)  # a hand moving across
        cal.track(f)
        assert np.allclose(cal.G, G0), f"grid moved on frame {i}"
    for dx, dy in [(2, -1), (-3, 2), (1, 3), (-2, -2), (3, 0), (0, -3)]:  # a phone camera shaking by a few px
        shaken, _ = move_camera(img, angle=0, scale=1.0, dx=dx, dy=dy)
        cal.track(shaken)
        assert np.allclose(cal.G, G0), f"grid moved on shake {dx}, {dy}"
    nudged, _ = move_camera(img, angle=0, scale=1.0, dx=9, dy=0)  # a small, real nudge
    moved = [cal.track(nudged) for _ in range(3)]
    assert moved == [False, False, True]
    corners = _apply(np.linalg.inv(cal.G), cal.quad_ref)
    assert abs(float(np.mean(corners[:, 0] - np.array(CORNERS)[:, 0])) - 9) < 2
    cal.set_locked(True)
    G1 = cal.G.copy()
    far, _ = move_camera(img)
    assert not cal.track(far) and np.allclose(cal.G, G1)
    again = Calibration(tmp_path / "c.json")
    again.load()
    assert again.grid_locked
