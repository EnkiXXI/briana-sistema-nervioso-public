"""Conservative local exploration. Turn to inspect, then sample before each step."""

import math
import time
import json
import argparse
import cv2
import numpy as np
from pilot import Mutex, Pilot, ROOT, angle, check_raw, require, support


def features(frame):
    # Compare road texture immediately ahead to progressively more distant strips.
    small = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    ref = lab[125:143, 132:188]
    base = np.median(ref, axis=(0, 1))
    diff = (lab - base) * np.array([0.4, 1, 1])
    match = np.linalg.norm(diff, axis=2) < 12.0
    regions = [match[100:116, x - 24 : x + 24].mean() for x in (100, 160, 220)]
    return [round(float(v), 3) for v in regions]


def evaluate(obs):
    im, po, stamp, st, raw = obs
    rays = st["ray_length_m"]
    reason = support(st)
    try:
        check_raw(raw, st)
    except RuntimeError:
        reason = "uncertain"
    values = features(im)
    if abs(po["pitch"]) > 16:
        reason = "pitch"
    if values[1] < 0.48:
        reason = reason or "surface_change"
    return dict(
        yaw=round(po["camera_yaw"], 2),
        surface=values,
        blocked=reason,
        rays=rays,
        root_y=po["root_y"],
        score=round(0.7 * values[1] + 0.15 * sum(values[::2]), 3),
    )


def face(p, yaw):
    for k in range(8):
        obs = p.observe()
        err = angle(yaw - obs[1]["camera_yaw"])
        if abs(err) <= 5:
            return obs
        r = p.pulse(
            "LookHorizontal", math.copysign(0.75, err), min(0.32, max(0.055, abs(err) / 103)), obs
        )
        require(abs(r["change"]) > 0.1 and r["change"] * err > 0, "no directional feedback")
    raise RuntimeError("turn did not converge")


def scan(p):
    obs = p.observe()
    original = obs[1]["camera_yaw"]
    views = []
    progress = 0.0
    for _ in range(16):
        v = evaluate(obs)
        views.append(v)
        if progress >= 330:
            break
        r = p.pulse("LookHorizontal", 0.75, 0.30, obs)
        require(5 < r["change"] < 65, "uncertain yaw")
        progress += r["change"]
        obs = p.observe()
    require(progress >= 320, "incomplete sweep")
    face(p, original)
    return views


def choose(views, preferred, used):
    valid = [v for v in views if not v["blocked"]]
    require(valid, "no candidate")

    def utility(v):
        return (
            v["score"]
            - 0.0025 * abs(angle(v["yaw"] - preferred))
            - 0.25 * sum(abs(angle(y - v["yaw"])) < 25 for y in used)
        )

    return max(valid, key=utility)


def survey(p, steps):
    p.prepare()
    origin = p.observe()[1]["camera_yaw"]
    route = dict(version=1, estimates_only=True, t0=time.time(), start=origin, scans=[], steps=[])

    def save():
        route["displacement_estimate_m"] = p.delta.round(3).tolist()
        route["travel_estimate_m"] = round(p.distance, 3)
        route["actions"] = p.history
        path = ROOT / "route.local.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(route, indent=2))
        temp.replace(path)

    try:
        views = scan(p)
        route["scans"].append(views)
        save()
        if not steps:
            return
        target = choose(views, origin, [])
        print("selected", target, flush=True)
        face(p, target["yaw"])
        for _ in range(steps):
            obs = p.observe()
            mark = evaluate(obs)
            if mark["blocked"]:
                print("hold:", mark["blocked"])
                break
            move = p.pulse("Vertical", 0.60, 0.355, obs)
            mark.update(offset=p.delta.round(3).tolist(), travel=move["travel_estimate_m"])
            route["steps"].append(mark)
            save()
            if move["halt"] or move["travel_estimate_m"] < 0.07:
                break
        p.view()
    finally:
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--steps", type=int, default=0, choices=range(13))
    parser.add_argument("--arm", action="store_true", required=True)
    args = parser.parse_args()
    m = Mutex("Local\\BrianaSNAObserverMotor")
    p = Pilot()
    try:
        survey(p, args.steps)
    finally:
        p.close()
        m.close()
