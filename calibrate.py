"""Offline, local-only calibration from one reviewed private game capture."""

import argparse
from pathlib import Path
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent


def crop(image, box, rear):
    if image is None or image.shape != (1032, 1920, 3):
        raise ValueError("Use a BGR game capture of 1920 x 1032")
    x, y, w, h = box
    if min(x, y) < 0 or x + w > 1920 or y + h > 1032 or min(w, h) < 32:
        raise ValueError("Selection outside the capture or too small")
    tw, th = (77, 102) if rear else (344, 396)
    if not 0.85 < w / tw < 1.15 or not 0.85 < h / th < 1.15:
        raise ValueError(f"Check framing. Expected approximately {tw} x {th} pixels")
    patch = image[y : y + h, x : x + w].copy()
    if cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).std() < 15:
        raise ValueError("Insufficient contrast")
    return patch


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["front", "rear"])
    parser.add_argument("capture", type=Path)
    parser.add_argument("box", nargs=4, type=int, metavar="pixel")
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    rear = args.mode == "rear"
    image = cv2.imread(str(args.capture))
    patch = crop(image, args.box, rear)
    path = ROOT / ("back.local.npz" if rear else "shape.local.npz")
    if path.exists() and not args.replace:
        parser.error("Reference already exists. Use --replace after reviewing both images.")
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as stream:
        np.savez_compressed(stream, crown=patch)
    tmp.replace(path)
    print("Saved only the selection:", path.name, patch.shape)
