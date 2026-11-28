"""Fine-tune a small YOLO model on the labelled parts dataset and export weights for the backend.

Usage (from backend/, after `uv sync --extra vision`):
    uv run python ../tools/train_detector.py --data ../dataset/data.yaml --epochs 60

data.yaml (YOLO format) must list the class names exactly as in jarvis/catalog.py, e.g.
    path: ../dataset
    train: images/train
    val: images/val
    names: [esp32_board, breadboard, led, resistor, push_button, slide_switch, jumper_wire, buzzer, relay_module]

The best weights are copied to backend/data/models/parts.pt, the default JARVIS_YOLO_WEIGHTS.
Check per-class recall in the printed metrics: any class below 0.8 should only be fetched from a pickup pad
with user confirmation (see the plan, section 4).
"""
import argparse
import shutil
from pathlib import Path

from jarvis.catalog import PARTS


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--model", default="yolo11n.pt", help="pretrained starting point")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--imgsz", type=int, default=1280, help="large: parts are small in the frame")
    a = ap.parse_args()

    from ultralytics import YOLO

    model = YOLO(a.model)
    model.train(data=a.data, epochs=a.epochs, imgsz=a.imgsz, batch=-1, patience=15)
    metrics = model.val()
    names = model.names
    unknown = [n for n in names.values() if n not in PARTS]
    if unknown:
        print(f"WARNING: classes not in jarvis/catalog.py (will be unsupported): {unknown}")
    for i, r in enumerate(metrics.box.r):
        print(f"recall {names[i]:>14}: {r:.2f}{'  <-- below 0.8' if r < 0.8 else ''}")
    best = Path(model.trainer.best)
    dest = Path(__file__).resolve().parents[1] / "backend" / "data" / "models" / "parts.pt"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(best, dest)
    print(f"copied {best} -> {dest}")


if __name__ == "__main__":
    main()
