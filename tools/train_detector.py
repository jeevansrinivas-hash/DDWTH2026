"""Train your own YOLO parts detector on the GPU and install it for the app.

Easiest: save training photos in the app (Training photos panel), then double-click train.bat.

From backend/ (after `uv sync --extra vision`):
    uv run --extra vision python ../tools/train_detector.py                    # photos saved by the app
    uv run --extra vision python ../tools/train_detector.py --data my.yaml      # your own YOLO-format dataset

App photos live in dataset/images (*.jpg) with dataset/labels (*.json, class names as words). They are
converted to a YOLO dataset in dataset/yolo (numbered classes, about 15% held back to check accuracy).
The best weights are copied to backend/data/models/parts.pt; the app uses them automatically next start.
On a laptop RTX GPU, ~300-500 photos x 100 epochs takes roughly 15-40 minutes. On CPU it takes hours.
"""
import argparse
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build_yolo_dataset(src: Path, out: Path, min_examples: int = 3) -> tuple[Path, dict]:
    """dataset/images + dataset/labels (json) -> YOLO folders and data.yaml. Returns (yaml path, class counts)."""
    labels = sorted(p for p in (src / "labels").glob("*.json") if (src / "images" / f"{p.stem}.jpg").exists())
    if not labels:
        sys.exit(f"No training photos in {src}. Save some from the app first (Training photos panel).")
    items, counts = [], Counter()
    for p in labels:
        d = json.loads(p.read_text(encoding="utf-8"))
        items.append((p.stem, d))
        counts.update(part["cls"] for part in d["parts"])
    names = [c for c, n in counts.most_common() if n >= min_examples]
    dropped = {c: n for c, n in counts.items() if n < min_examples}
    if not names:
        sys.exit("No part type has enough examples yet. Save more photos.")
    index = {c: i for i, c in enumerate(names)}
    if out.exists():
        shutil.rmtree(out)
    for split in ("train", "val"):
        (out / "images" / split).mkdir(parents=True)
        (out / "labels" / split).mkdir(parents=True)
    n_val = 0
    for k, (stem, d) in enumerate(items):
        split = "val" if (k % 7 == 3 or (k == len(items) - 1 and n_val == 0)) else "train"
        n_val += split == "val"
        shutil.copy(src / "images" / f"{stem}.jpg", out / "images" / split / f"{stem}.jpg")
        w, h = float(d["w"]), float(d["h"])
        lines = []
        for part in d["parts"]:
            if part["cls"] not in index:
                continue
            x1, y1, x2, y2 = part["box"]
            lines.append(f"{index[part['cls']]} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} "
                         f"{(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
        (out / "labels" / split / f"{stem}.txt").write_text("\n".join(lines), encoding="utf-8")
    yaml = out / "data.yaml"
    yaml.write_text(f"path: {out.as_posix()}\ntrain: images/train\nval: images/val\nnames: {json.dumps(names)}\n",
                    encoding="utf-8")
    print(f"{len(items)} photos ({len(items) - n_val} train, {n_val} check), {len(names)} part types:")
    for c in names:
        print(f"  {c:>20}: {counts[c]}")
    if dropped:
        print(f"Skipped (fewer than {min_examples} examples): {dropped}")
    return yaml, dict(counts)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", help="your own YOLO data.yaml (default: photos saved by the app)")
    ap.add_argument("--photos", default=str(ROOT / "dataset"), help="folder the app saves training photos in")
    ap.add_argument("--model", default="yolo11s.pt", help="pretrained start: yolo11n.pt is faster, yolo11s.pt "
                                                         "is more accurate on small parts")
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--imgsz", type=int, default=1280, help="large, because parts are small in the frame")
    a = ap.parse_args()

    import torch
    from ultralytics import YOLO

    if torch.cuda.is_available():
        device = 0
        print(f"Training on the GPU: {torch.cuda.get_device_name(0)}")
    else:
        device = "cpu"
        print("WARNING: no CUDA GPU visible to PyTorch, training on the CPU. This takes hours, not minutes.")
        print("         Run start.bat once so it installs the GPU build of PyTorch, then try again.")

    data = Path(a.data) if a.data else build_yolo_dataset(Path(a.photos), Path(a.photos) / "yolo")[0]
    model = YOLO(a.model)
    model.train(data=str(data), epochs=a.epochs, imgsz=a.imgsz, batch=-1 if device == 0 else 4, patience=20,
                device=device, project=str(ROOT / "runs"), name="parts", exist_ok=True)
    metrics = model.val()
    names = model.names
    for i, r in enumerate(metrics.box.r):
        print(f"recall {names[i]:>20}: {r:.2f}{'  <-- below 0.8: save more photos of this' if r < 0.8 else ''}")
    best = Path(model.trainer.best)
    dest = ROOT / "backend" / "data" / "models" / "parts.pt"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(best, dest)
    print(f"\nDone. Installed {best} -> {dest}\nRestart JARVIS (start.bat) to use your trained detector.")


if __name__ == "__main__":
    main()
