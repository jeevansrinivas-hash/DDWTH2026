"""Capture training images from the real overhead camera (same stand, height and lighting as the demo).

Usage (from backend/):  uv run python ../tools/collect_images.py --camera 0 --out ../dataset/images
Keys: SPACE save frame, A toggle auto-save every 2 s, Q quit.
Aim for 60-100 images per part class: vary position, rotation, clutter, partial occlusion, lights on/off.
Label with Roboflow or Label Studio in YOLO format, class names exactly as in jarvis/catalog.py.
"""
import argparse
import time
from pathlib import Path

import cv2


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--out", default="../dataset/images")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(a.camera, cv2.CAP_DSHOW)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, a.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, a.height)
    auto, last, n = False, 0.0, len(list(out.glob("*.jpg")))
    while True:
        ok, frame = cap.read()
        if not ok:
            print("camera read failed")
            break
        view = cv2.resize(frame, (960, int(960 * frame.shape[0] / frame.shape[1])))
        cv2.putText(view, f"{n} saved  auto={'on' if auto else 'off'}  [space] save [a] auto [q] quit",
                    (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        cv2.imshow("collect", view)
        k = cv2.waitKey(1) & 0xFF
        save = k == ord(" ") or (auto and time.time() - last > 2.0)
        if k == ord("a"):
            auto = not auto
        if k == ord("q"):
            break
        if save:
            path = out / f"img_{time.strftime('%Y%m%d_%H%M%S')}_{n:04d}.jpg"
            cv2.imwrite(str(path), frame)
            n += 1
            last = time.time()
    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
