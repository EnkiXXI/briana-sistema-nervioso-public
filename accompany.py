"""Follow only the selected visual reference with an independent fresh image per decision."""

import math
import time
import json
import argparse
import cv2
from pathlib import Path
from pilot import Mutex, Pilot, ROOT, require, support
from app.brujula import vision
from app.brujula.avatar_appearance import AppearanceGallery
from app.brujula.priority import PriorityGate, frame_digest
from app.brujula.targeting import iou


def decision(box, mode):
    x, y, w, h = box
    if h < 0.10 or min(w, h) <= 0 or h > 0.82:
        return "hold", 0.0
    error = x + w * 0.5 - 0.5
    if abs(error) > 0.06:
        return "look", max(-0.20, min(0.20, error * 0.68))
    if mode == "follow" and h < 0.54 and y + h < 0.80:
        return "walk", min(0.40, max(0.12, (0.56 - h) * 2.25))
    return "hold", 0.0


def run(mode, seconds, gpu=True, manual=None, max_steps=12):
    data = json.loads((ROOT / "trial.local.json").read_text(encoding="utf-8-sig"))
    vision.ROOT = Path(data["resources"])
    detector = vision.Detector(gpu)
    gallery = AppearanceGallery(
        Path(data.get("gallery", vision.ROOT / "assets/companion-priority")), gpu, detector
    )
    tracker = vision.Tracker(gpu)
    gate = PriorityGate()
    print("ready", gallery.encoder.provider, flush=True)
    m = Mutex("Local\\BrianaSNAObserverMotor")
    p = Pilot()
    frames = 0
    proposals = 0
    confirmed = 0
    actions = 0
    last_seen = None
    try:
        if mode != "observe":
            p.prepare()
        end = time.monotonic() + seconds
        ref = None
        steps = 0
        while time.monotonic() < end and actions < 20 and p.distance < 5 and steps < max_steps:
            if last_seen is not None and time.monotonic() - last_seen > 6:
                print("target lost", flush=True)
                break
            im, po, ts, d, raw = p.observe()
            f = cv2.resize(im, (960, 516), interpolation=cv2.INTER_AREA)
            if manual is not None and not frames:
                x, y, w, h = manual
                require(
                    0 <= x < x + w <= 1 and 0 <= y < y + h < 0.89 and min(w, h) > 0.035,
                    "invalid selection",
                )
                ref = (x * 960, y * 516, w * 960, h * 516)
                anchor = gallery.rank(f, detector.detect(f), native=im, scale=im.shape[1] / 960)
                if not anchor or iou(anchor.box, ref) < 0.45 or time.monotonic() - ts >= 0.235:
                    continue
                tracker.select(f, ref)
                ref_vector = gallery.encoder.encode(
                    [f[int(y * 516) : int((y + h) * 516), int(x * 960) : int((x + w) * 960)]]
                )[0]
                tracker.update(f)
                tracker.select(f, ref)
                frames = 1
                continue
            frames += 1
            if manual is not None:
                box, score = tracker.update(f)
                x, y, w, h = map(int, box)
                crop = f[max(0, y) : y + h, max(0, x) : x + w]
                sim = float(gallery.encoder.encode([crop])[0] @ ref_vector) if crop.size else 0.0
                ok = (
                    score >= 0.72
                    and sim >= 0.77
                    and iou(box, ref) > 0.18
                    and time.monotonic() - ts < 0.24
                )
                if not ok:
                    print("lost", score, sim, flush=True)
                    break
                ref = box
                proposals += 1
                if frames < 3:
                    continue
            else:
                candidates = detector.detect(f)
                match = gallery.rank(f, candidates, native=im, scale=im.shape[1] / f.shape[1])
                proposals += len(candidates)
                passed = gate.update(
                    match, ts, time.monotonic(), outcome=gallery.last_outcome, digest=frame_digest(f)
                )
                if match:
                    print(
                        "candidate",
                        round(match.score, 2),
                        gate.count,
                        round((match.box[0] + match.box[2] * 0.5) / 960, 2),
                        round(match.box[3] / 516, 2),
                        flush=True,
                    )
                elif frames % 10 == 0:
                    print("gap", gallery.last_outcome, flush=True)
                if not passed:
                    continue
                box = passed.box
            confirmed += 1
            last_seen = ts
            x, y, w, h = box
            choice, amount = decision((x / 960, y / 516, w / 960, h / 516), mode)
            if time.monotonic() - ts >= 0.235 or mode == "observe":
                continue
            if choice == "look":
                p.pulse("LookHorizontal", math.copysign(0.75, amount), abs(amount), (im, po, ts, d, raw))
            elif choice == "walk" and not support(d):
                p.pulse("Vertical", 0.76 if amount >= 0.30 else 0.58, amount, (im, po, ts, d, raw))
                steps += 1
            elif choice == "hold" and steps and mode == "follow":
                break
            else:
                continue
            actions += 1
            gate.reset()
        print(
            json.dumps(
                dict(
                    frames=frames,
                    proposals=proposals,
                    locked_frames=confirmed,
                    actions=actions,
                    distance=round(p.distance, 2),
                )
            ),
            flush=True,
        )
    finally:
        p.close()
        m.close()


if __name__ == "__main__":
    q = argparse.ArgumentParser()
    q.add_argument("mode", choices=["observe", "look", "follow"])
    q.add_argument("--arm", action="store_true")
    q.add_argument("--seconds", type=int, default=8)
    q.add_argument("--max-steps", type=int, choices=range(1, 13), default=12)
    q.add_argument("--box", type=float, nargs=4)
    args = q.parse_args()
    require(args.mode == "observe" or args.arm, "local consent required")
    run(args.mode, min(120, max(2, args.seconds)), manual=args.box, max_steps=args.max_steps)
