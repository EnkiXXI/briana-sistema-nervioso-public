"""Bounded, synchronous steering for Happogahara. No input on import."""
import math
import time

ALLOWED = frozenset("adwseq")


def plan(steps):
    out = []
    for step in steps:
        name, duration = step.split(":")
        keys = frozenset(name) if name != "-" else frozenset()
        if not name or keys - ALLOWED or {"w", "s"} <= keys or {"a", "d"} <= keys:
            raise ValueError("invalid control")
        seconds = float(duration)
        if not math.isfinite(seconds) or not .03 <= seconds <= 2:
            raise ValueError("invalid duration")
        if keys & set("eq") and (len(keys) != 1 or seconds > .18):
            raise ValueError("shift separately")
        out.append((keys, seconds))
    if not out or sum(s for _, s in out) > 8:
        raise ValueError("invalid horizon")
    return out


def drive(steps, guard, edge, sample, clock=time.monotonic, sleep=time.sleep, *, steering=None):
    """Maintain common keys through pedal changes. Always release on cancellation."""
    steps = plan(steps)
    held = set()
    try:
        for idx, (base, seconds) in enumerate(steps):
            start = clock()
            end = start + seconds
            while clock() < end:
                guard()
                elapsed = clock() - start
                target = base
                if steering is not None:
                    direction = steering(idx, elapsed)
                    if direction not in ("a", "d", "") or base.intersection("ad"):
                        raise ValueError("invalid steering")
                    if direction and not base.intersection("eq"):
                        target = base | {direction}
                if clock() >= end:
                    break
                for key in sorted(held - target):
                    edge(key, False)
                    held.remove(key)
                for key in sorted(target - held):
                    guard()
                    held.add(key)
                    edge(key, True)
                sample(idx, clock() - start)
                sleep(max(0, min(.008, end - clock())))
    finally:
        failures = set()
        for key in sorted(held):
            try:
                edge(key, False)
            except Exception:
                failures.add(key)
        if failures:
            raise RuntimeError("check key release: " + str(failures))
