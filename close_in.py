"""Bounded approach to an already selected, stationary, front-facing avatar."""

import argparse, math, time
from pilot import Pilot, Mutex, support, require, angle, check_raw, unique
from range_trial import Front


def plan(row, previous=None, sprint=False):
    if not row or not all(map(math.isfinite, row)):
        return "lost", 0, 0
    score, scale, x, y = row
    near_limit = 0.10 if sprint and score >= 0.78 else 0.18
    if (
        score < 0.68
        or not near_limit <= scale <= 1.3
        or abs(x - 0.5) > 0.065
        or abs(y - (0.63 - 0.165 * scale)) > 0.085
    ):
        return "uncertain", 0, 0
    if previous and (
        abs(x - previous[2]) > 0.045 or scale < previous[1] * 0.86 or scale > previous[1] * 1.85
    ):
        return "changed", 0, 0
    if scale >= 0.89:
        return "arrived", 0, 0
    # About 0.9 m at the reference framing for this calibration only.
    remaining = 0.90 * (1 / scale - 1)
    strength = 0.77 if remaining > 0.55 else 0.58 if remaining > 0.24 else 0.46
    speed = 2.22 * strength - 0.22
    return "forward", strength, min(0.405, max(0.08, (remaining - 0.065) / speed))


def alignment(row, sprint=False):
    if not row or not all(map(math.isfinite, row)):
        return None
    c, s, x, y = row
    if (
        c < 0.68
        or not (0.10 if sprint and c >= 0.78 else 0.18) <= s < 0.86
        or abs(x - 0.5) > 0.34
        or abs(y - (0.63 - 0.165 * s)) > 0.085
    ):
        return None
    if abs(x - 0.5) < 0.021:
        return 0.0
    return math.copysign(min(0.15, max(0.046, abs(x - 0.5) * 0.94)), x - 0.5)


def face_first(p, m, sprint=False):
    prev = None
    turns = 0
    for _ in range(12):
        obs = p.observe()
        im, po, ts, d, _ = obs
        require(im.shape[:2] == (1032, 1920) and d["speed_m_s"] < 0.05, "not stationary")
        row = m.estimate(im[170:885, 578:1342], prev[1] if prev else None)
        if row is None or row[0] < 0.68:
            sides = []
            for left in (118, 1038):
                hit = m.estimate(im[170:885, left : left + 764], prev[1] if prev else None)
                if hit and hit[0] >= 0.68:
                    c, s, x, y = hit
                    sides.append((c, s, x + (left - 578) / 1920, y))
            row = sides[0] if len(sides) == 1 else None
        turn = alignment(row, sprint)
        print("orient", row, turn, flush=True)
        if turn is None:
            return False
        if not prev or abs(row[2] - prev[2]) > 0.015 or abs(row[1] - prev[1]) > 0.08:
            prev = row
            continue
        if time.monotonic() - ts >= 0.22:
            continue
        if turn == 0:
            return True
        if turns >= 3:
            return False
        p.pulse(
            "LookHorizontal", math.copysign(0.75 if abs(turn) > 0.065 else 0.53, turn), abs(turn), obs
        )
        turns += 1
        prev = None
    return False


def finish_gaze(p, m):
    for axis in ("LookHorizontal", "LookVertical"):
        for attempt in range(2):
            obs = p.observe()
            im, po, ts, d, raw = obs
            row = m.estimate(im[170:885, 578:1342])
            if not row or row[0] < 0.68 or not 0.62 <= row[1] <= 1.27 or d["contacts"]:
                return
            horizontal = axis == "LookHorizontal"
            delta = (row[2] - 0.5) if horizontal else (0.512 - row[3])
            print("gaze", axis, row, delta, flush=True)
            if abs(delta) < (0.016 if horizontal else 0.034):
                break
            if abs(delta) > 0.13:
                return
            if time.monotonic() - ts > 0.21:
                continue
            power = 0.6 if horizontal else 0.44
            duration = min(0.14, max(0.044, abs(delta) * (1.08 if horizontal else 0.88)))
            p.pulse(axis, math.copysign(power, delta), duration, obs)
            break
    p.view()


def gaze_only(p, m):
    end = time.monotonic() + 85
    prev = None
    prior = None
    last = time.monotonic()
    turns = 0
    travel = 0.0
    left = 578
    while time.monotonic() < end and time.monotonic() - last < 6 and turns < 24 and travel < 140:
        im, po, ts, d, raw = obs = p.observe()
        if d["contacts"] or d["speed_m_s"] is None or d["speed_m_s"] > 0.05:
            break
        require(im.shape[:2] == (1032, 1920), "camera size")
        row = m.estimate(im[170:885, left : left + 764], prior)
        if not row or row[0] < 0.68 or not 0.18 < row[1] < 1.24:
            left = {578: 118, 118: 1038, 1038: 578}[left]
            prev = None
            prior = None
            continue
        row = (*row[:2], row[2] + (left - 578) / 1920, row[3])
        if time.monotonic() - ts > 0.24:
            prior = row[1]
            prev = None
            continue
        last = time.monotonic()
        prior = row[1]
        if not prev or abs(prev[2] - row[2]) > 0.06 or abs(prev[1] - row[1]) > 0.14:
            prev = row
            continue
        prev = row
        x, y = row[2] - 0.50, 0.513 - row[3]
        if abs(x) > 0.025:
            axis = "LookHorizontal"
            level = 0.72 if abs(x) > 0.055 else 0.54
            amount = math.copysign(min(0.135, max(0.047, abs(x) * 0.95)), x)
        elif 0.048 < abs(y) < 0.24 and abs(po["pitch"]) < 23:
            axis = "LookVertical"
            level = 0.44
            amount = math.copysign(min(0.145, max(0.044, abs(y) * 0.84)), y)
        else:
            continue
        if time.monotonic() - ts > 0.21:
            continue
        r = p.pulse(axis, math.copysign(level, amount), abs(amount), obs)
        left = 578
        turns += 1
        travel += abs(r["change"]) + abs(r.get("pitch", 0) - r.get("pitch0", 0))
        prev = None
    print("gaze ended", turns, round(travel, 2), flush=True)
    p.view()


def await_retreat(p, m):
    end = time.monotonic() + 60
    prev = None
    near = far = 0
    while time.monotonic() < end:
        im, po, ts, d, raw = p.observe()
        require(not support(d) and d["speed_m_s"] < 0.05, "unsafe start")
        row = m.estimate(im[170:885, 578:1342], prev[1] if prev else None)
        if not row or row[0] < 0.68 or abs(row[2] - 0.5) > 0.062 or time.monotonic() - ts > 0.25:
            near = far = 0
            prev = None
            continue
        if prev and abs(prev[2] - row[2]) > 0.04:
            near = far = 0
            prev = None
            continue
        prev = row
        if row[1] > 0.85:
            near += 1
            far = 0
            if near == 3:
                print("ready", row, flush=True)
        elif near >= 3 and 0.30 < row[1] < 0.70:
            far += 1
            if far >= 2:
                print("retreat", row, flush=True)
                return row
    print("expired", flush=True)


def repeat_walk(p, m):
    end = time.monotonic() + 100
    starts = 0
    seen = 0
    prev = None
    last = time.monotonic()
    while time.monotonic() < end and starts < 5:
        im, po, ts, d, raw = p.observe()
        require(
            im.shape[:2] == (1032, 1920) and not support(d) and d["speed_m_s"] < 0.05, "unsafe start"
        )
        row = m.estimate(im[170:885, 578:1342], prev[1] if prev else None)
        if (
            not row
            or row[0] < 0.68
            or not 0.24 <= row[1] < 1.26
            or abs(row[2] - 0.5) > 0.062
            or time.monotonic() - ts > 0.245
        ):
            seen = 0
            prev = None
            if time.monotonic() - last > 6:
                print("lost", row, flush=True)
                break
            continue
        last = time.monotonic()
        if prev and abs(prev[2] - row[2]) > 0.032:
            seen = 0
        prev = row
        if row[1] > 0.69:
            if seen != -1:
                print("holding", row, flush=True)
            seen = -1
            continue
        seen = max(0, seen) + 1
        if seen < 3:
            continue
        print("start", starts + 1, row, flush=True)
        continuous(p, m, False, row)
        starts += 1
        seen = 0
        prev = None
        last = time.monotonic()
        finish_gaze(p, m)
    print("session complete", starts, flush=True)


def continuous(p, m, sprint=False, initial=None):
    prev = initial
    active = False
    expiry = 0.0
    start = None
    deadline = time.monotonic() + 7
    reason = "timeout"
    peak = 0.0
    final = None
    try:
        while time.monotonic() < deadline:
            obs = p.observe()
            im, po, ts, d, raw = obs
            require(
                im.shape[:2] == (1032, 1920)
                and abs(po["pitch"] - 8) < 6
                and abs(angle(po["camera_yaw"] - po["body_yaw"])) < 10,
                "view changed",
            )
            require(not support(d), str((support(d), d)))
            require(d["speed_m_s"] < (3.9 if sprint else 2.0), "speed " + str(d["speed_m_s"]))
            check_raw(raw, d)
            if not active:
                require(d["speed_m_s"] < 0.05, "not stationary")
            row = m.estimate(im[170:885, 578:1342], prev[1] if prev else None)
            peak = max(peak, d["speed_m_s"])
            if (
                not active
                and initial
                and row
                and prev
                and 0.50 < row[1] / prev[1] < 0.86
                and abs(row[2] - prev[2]) < 0.03
            ):
                prev = None
            adjusted = (*row[:3], row[3] - (po["pitch"] - 8) * 0.015) if row else None
            choice, _, _ = plan(adjusted, prev, sprint)
            print("track", choice, row, d["speed_m_s"], flush=True)
            if choice != "forward":
                reason = choice
                break
            if prev is None and not active:
                prev = row
                heading = po["camera_yaw"]
                continue
            if not active:
                heading = po["camera_yaw"]
            require(abs(angle(heading - po["camera_yaw"])) < 3, "external turn")
            if prev and (abs(prev[2] - row[2]) > 0.032 or row[1] > prev[1] * 1.36):
                reason = "abrupt_change"
                break
            prev = row
            if not active:
                require(unique(p.proc) == p.port, "port changed")
            p.check()
            now = time.monotonic()
            if now - ts > 0.245 or now < ts:
                reason = "expired_frame"
                break
            if active and (now > expiry - 0.025 or now - start >= (3.5 if sprint else 2.0)):
                reason = "lease_limit"
                break
            power = min(0.78, max(0.35, 0.20 + 0.69 * (1 / row[1] - 1)))
            expiry = now + min(0.30, max(0.115, 0.95 * (1 / row[1] - 1)))
            if not active:
                sprint = sprint and row[1] <= 0.21 and row[0] >= 0.78 and abs(row[2] - 0.5) < 0.025
                p.command(["Vertical", power, expiry] + (["run"] if sprint else []))
                active = True
                start = now
                print("sprint", sprint, flush=True)
            else:
                p.command(
                    dict(
                        renew=power,
                        until=expiry,
                        run=sprint and row[1] < 0.30 and abs(row[2] - 0.5) < 0.048,
                    )
                )
    finally:
        if active:
            p.command("stop")
            require(p.worker.stdout.readline().strip() == "released", "release failed")
            time.sleep(0.20)
            last = p.observe()
            require(last[3]["speed_m_s"] < 0.05, "still moving")
            final = m.estimate(last[0][170:885, 578:1342])
            print("stopped", last[3]["speed_m_s"], "scale", final, flush=True)
    return dict(started=active, peak_m_s=peak, reason=reason, stopped=active, final_visual=final)


def run(smooth=False, align=False, sprint=False, retreat=False, repeat=False, gaze=False):
    m = Front()
    guard = Mutex("Local\\BrianaSNAObserverMotor")
    p = Pilot()
    try:
        p.prepare()
        if gaze:
            return gaze_only(p, m)
        if repeat:
            require(not sprint, "walking trial only")
            return repeat_walk(p, m)
        if retreat:
            require(not sprint, "walking trial only")
            initial = await_retreat(p, m)
            if initial:
                continuous(p, m, False, initial)
                finish_gaze(p, m)
            return
        if align and not face_first(p, m, sprint):
            print("alignment unconfirmed; holding", flush=True)
            return
        if smooth:
            continuous(p, m, sprint)
            return finish_gaze(p, m)
        end = time.monotonic() + 14
        prev = None
        streak = 0
        steps = 0
        yaw = None
        while time.monotonic() < end:
            obs = p.observe()
            im, po, ts, d, raw = obs
            require(im.shape[:2] == (1032, 1920), "unexpected camera size")
            if yaw is None:
                yaw = po["camera_yaw"]
            require(abs(angle(po["camera_yaw"] - yaw)) < 3 and abs(po["pitch"] - 8) < 4, "view changed")
            require(not support(d), support(d))
            row = m.estimate(im[170:885, 578:1342])
            action, power, seconds = plan(row, prev)
            print(action, row, flush=True)
            if action != "forward" or steps >= 4 or p.distance >= 1.3:
                break
            if time.monotonic() - ts >= 0.22:
                streak = 0
                continue
            if streak and (abs(row[1] - prev[1]) > 0.11 or abs(row[2] - prev[2]) > 0.025):
                streak = 0
            prev = row
            streak += 1
            if streak < 2:
                continue
            result = p.pulse("Vertical", power, seconds, obs)
            steps += 1
            streak = 0
            if result["halt"] or result["travel_estimate_m"] < 0.025:
                break
        print("total", steps, round(p.distance, 3), flush=True)
        p.view()
    finally:
        p.close()
        guard.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--arm", action="store_true", required=True)
    parser.add_argument("--smooth", action="store_true")
    parser.add_argument("--align", action="store_true")
    parser.add_argument("--sprint", action="store_true")
    parser.add_argument("--on-retreat", action="store_true")
    parser.add_argument("--repeat-walk", action="store_true")
    parser.add_argument("--gaze-only", action="store_true")
    args = parser.parse_args()
    run(args.smooth, args.align, args.sprint, args.on_retreat, args.repeat_walk, args.gaze_only)
