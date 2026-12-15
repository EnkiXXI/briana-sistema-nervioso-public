"""Model selection and visual evidence. No network, recording or actuation."""

from dataclasses import dataclass
import json, os, subprocess, time
from pathlib import Path
import cv2
import numpy as np
import psutil
from app.brujula import vision
from app.brujula.avatar_appearance import AppearanceGallery
from app.brujula.priority import PriorityGate, frame_digest

ROOT = Path(__file__).resolve().parent
PREFERENCES = ("auto", "local", "codex")
MIN_RAM = 2048
MIN_VRAM = 3072
MAX_P95 = 75.0


def resources():
    free = None
    try:
        exe = Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"
        value = subprocess.check_output(
            [str(exe), "--id=0", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=3,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        free = int(value.strip())
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, AttributeError):
        pass
    return int(psutil.virtual_memory().available // 1048576), free


@dataclass(frozen=True)
class Evidence:
    people: int
    kind: str
    box: tuple | None = None
    score: float = 0.0


def in_path(b):
    # Presence is distinct from a crossing. Keep the entire near field,
    # but do not brake for small low-scoring peripheral silhouettes.
    x, y, w, h, confidence = b
    # Coordinates are calibrated to the 960 x 516 preview for this world.
    # A high score is not a distance. Distant shapes near the horizon
    # slow travel; only a near footprint or a large silhouette vetoes it.
    foot = y + h
    return (
        h >= 115
        or (x + w >= 375 and x <= 585 and (h >= 86 or foot >= 332))
        or (confidence >= 0.8 and foot >= 312 and h >= 65)
    )


class Eyes:
    def __init__(self):
        cfg = json.loads((ROOT / "trial.local.json").read_text(encoding="utf-8-sig"))
        vision.ROOT = Path(cfg["resources"])
        self.detector = vision.Detector(True)
        self.gallery = AppearanceGallery(
            Path(cfg.get("gallery", vision.ROOT / "assets/companion-priority")), True, self.detector
        )
        if self.gallery.encoder.provider != "CUDAExecutionProvider":
            raise RuntimeError("provider")
        self.gate = PriorityGate()

    def benchmark(self):
        # Time both paths even in an empty room. Fixed random input, no captures.
        rng = np.random.default_rng(42)
        sample = rng.integers(0, 256, (516, 960, 3), dtype=np.uint8)
        times = []
        for i in range(14):
            t = time.perf_counter()
            self.detector.detect(sample)
            self.gallery.score([sample[90:410, 260:430]])
            if i >= 3:
                times.append((time.perf_counter() - t) * 1000)
        return round(float(np.percentile(times, 95)), 1)

    def see(self, image, stamp, recognize=False):
        preview = cv2.resize(image, (960, 516), interpolation=cv2.INTER_AREA)
        preview[435:] = 0
        preview[:13] = 0
        preview[:105, 865:] = 0
        # Crop HUD rows out of the detector input instead of leaving black stripes.
        boxes = [
            (x, y + 13, w, h, c)
            for x, y, w, h, c in self.detector.detect(preview[13:435])
            if c >= 0.30 and h >= 22
        ]
        if not recognize:
            blocking = sum(in_path(b) for b in boxes)
            distant = any(b[0] + b[2] >= 375 and b[0] <= 585 for b in boxes)
            return Evidence(
                blocking,
                "presence" if blocking else "distant" if distant else "peripheral" if boxes else "empty",
            )
        # Use a second scale for central figures that YOLO misses at full width.
        # If two plausible candidates remain, hold. Never rank strangers by proximity.
        boxes = [b for b in boxes if b[3] >= 52 or b[4] >= 0.65]
        if not boxes and time.monotonic() - stamp < 0.085:
            boxes = [
                (x + 245, y + 13, w, h, c)
                for x, y, w, h, c in self.detector.detect(preview[13:435, 245:715])
                if c >= 0.30 and h >= 52 and x > 3 and x + w < 467
            ]
        count = len(boxes)
        # Never turn an anonymous person proposal into a follow target.
        if count != 1:
            self.gate.reset()
            return Evidence(count, "multiple" if count else "empty")
        x, y, w, h, _ = boxes[0]
        if not (x >= 0 and y >= 13 and x + w <= 959 and y + h < 434):
            self.gate.reset()
            return Evidence(1, "cropped")
        match = self.gallery.rank(preview, boxes, native=image, scale=image.shape[1] / 960)
        locked = self.gate.update(
            match,
            stamp,
            time.monotonic(),
            outcome=self.gallery.last_outcome,
            digest=frame_digest(preview),
        )
        if not locked:
            return Evidence(1, "confirm" if match else "unmatched")
        x, y, w, h = locked.box
        return Evidence(1, "reference", (x / 960, y / 516, w / 960, h / 516), float(locked.score))


class Profile:
    def __init__(self, preference="auto", factory=Eyes, probe=resources):
        if preference not in PREFERENCES:
            raise ValueError("unknown profile")
        self.eyes = None
        self.info = dict(requested=preference, mode="codex", reason="explicit", vision="on_request")
        if preference == "codex":
            return
        ram, gpu = probe()
        self.info.update(ram_free_mib=ram, vram_free_mib=gpu)
        if ram < MIN_RAM or gpu is None or gpu < MIN_VRAM:
            self.fallback("resource_budget")
            return
        try:
            eyes = factory()
            p95 = eyes.benchmark()
            self.info.update(benchmark_p95_ms=p95)
            if not 0 < p95 <= MAX_P95:
                self.fallback("inference_budget")
                return
            self.eyes = eyes
            self.info.update(mode="local", reason="measured", vision="YOLOX + DINOv2 / CUDA")
        except Exception as e:
            self.fallback("vision_" + type(e).__name__)

    def fallback(self, reason):
        self.eyes = None
        self.info.update(
            mode="hold" if self.info["requested"] == "local" else "codex",
            reason=reason,
            vision="on_request",
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=PREFERENCES, default="auto")
    print(json.dumps(Profile(parser.parse_args().profile).info))
