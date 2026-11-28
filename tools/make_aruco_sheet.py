"""Generate printable ArUco markers (DICT_4X4_50, ids 0-3) for table calibration.

Usage (from backend/):  uv run python ../tools/make_aruco_sheet.py [out_dir]
Print at 100% scale. Each black square must measure 50 mm (Layout.marker_size). Tape marker i so its
centre sits at Layout.markers[i] (table mm, origin at DUM-E's base axis, +y toward the user).
"""
import sys
from pathlib import Path

import cv2
import numpy as np

DPI = 300
SIDE_MM = 50
MARGIN_MM = 10


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "aruco_markers")
    out.mkdir(parents=True, exist_ok=True)
    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    px = round(SIDE_MM / 25.4 * DPI)
    m = round(MARGIN_MM / 25.4 * DPI)
    for i in range(4):
        img = cv2.aruco.generateImageMarker(d, i, px)
        canvas = np.full((px + 2 * m, px + 2 * m), 255, np.uint8)
        canvas[m:m + px, m:m + px] = img
        cv2.putText(canvas, f"id {i}", (m, px + 2 * m - 12), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
        path = out / f"marker_{i}.png"
        cv2.imwrite(str(path), canvas)
        print(f"wrote {path} ({SIDE_MM} mm at {DPI} dpi)")


if __name__ == "__main__":
    main()
