"""One continuous, local flight over open ground. Camera and lift use expiring pulses."""

import argparse
import json
import math
import socket
import subprocess
import sys
import time
from contextlib import ExitStack

import sense
from app.brujula.flight_budget import CLOSE_STABLE_S, PULSE_WINDOW_S, PULSES_PER_MIN
from wings import (
    MODE,
    POSE,
    ROOT,
    Flight,
    Movie,
    Mutex,
    RoamingPilot,
    angle,
    clock,
    ready,
    require,
    reserve,
    solo,
)


def bend(t, start, end, strength):
    return strength * max(0, min(1, (t - start) / 2, (end - t) / 2))


def course(t, seconds, h, high=False):
    rate = (
        bend(t, 0, 20, 10)
        + bend(t, 19, 43, 8)
        - bend(t, 41, 62, 10)
        - bend(t, 63, 86, 8)
        + bend(t, 85, 113, 11)
        + bend(t, 112, 133, 6)
    )
    if high:
        rate = (
            bend(t, 1, 24, 5)
            + bend(t, 23, 54, 4)
            + bend(t, 52, 80, 5.5)
            + bend(t, 88, 112, 6)
            + bend(t, 111, 134, 5.5)
        )
    r = 0 if abs(rate) < 0.12 else math.copysign(0.5 + abs(rate) / 800, rate)
    f = (0.7 if high else 0.54) * min(1, max(0, (t - 1.5) * 0.75), max(0, (seconds - t) * 0.65))
    f *= max(0, min(1, (h - 0.35) / 0.85))
    return f, r


def available(path):
    now = time.time()
    return (
        not path.exists()
        or sum(now - t < PULSE_WINDOW_S + 0.1 for t in json.loads(path.read_text())) < PULSES_PER_MIN
    )


class Stream:
    def __init__(self, p, seconds):
        self.p = p
        self.proc = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "roam_motor.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.write({"pid": p.ident[0], "birth": p.ident[1], "seconds": seconds + 8})
        require(self.proc.stdout.readline().strip() == "ready", "stream unavailable")

    def write(self, cmd):
        self.proc.stdin.write(json.dumps(cmd) + "\n")
        self.proc.stdin.flush()

    def update(self, f, r, ts):
        self.p.check()
        now = clock()
        require(0 <= now - ts < 0.215, "expired view")
        self.write([f, r, min(now + 0.23, ts + 0.32)])
        require(self.proc.stdout.readline().strip() not in ("", "released"), "expired stream")

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=3)


class Tour(Flight):
    active_until = None

    def sample(self):
        for attempt in range(3):
            try:
                return super().sample()
            except sense.Unavailable as e:
                if str(e) not in ("no_fresh_phase", "mixed_phases", "sampling_gap") or attempt == 2:
                    raise

    def pulse(self, axis, value, duration):
        self.check()
        self.active_until = clock() + duration
        self.p.command([axis, value, self.active_until] + (["wing"] if axis == "Jump" else []))

    def release_if_ready(self, force=False):
        if self.active_until and (force or clock() >= self.active_until):
            self.release()
            self.active_until = None

    def fly(self, target, seconds, glide):
        require(glide, "tour requires horizontal flight")
        self.stage = "climb"
        high = target > 14
        drive = Stream(self.p, seconds)
        start = clock()
        last = start
        valid_floor = start
        lift = -10
        h0 = None
        prev = self.base
        pitch_t = -1
        budget = ROOT / "wing-budget.local.json"
        blocked = 0
        count = 0
        try:
            while clock() - start < seconds:
                a = self.sample()
                self.release_if_ready()
                t = clock() - start
                dt = clock() - last
                last = clock()
                dy = a["y"] - self.base["y"]
                require(
                    dt < 0.48
                    and a["scale"] == self.base["scale"]
                    and abs(a["cam"] - self.base["cam"] - dy) < 0.22,
                    "pose discontinuity",
                )
                require(
                    -4 < dy < 32
                    and abs(a["y"] - prev["y"]) < 0.85
                    and abs(angle(a["yaw"] - prev["yaw"])) < 32,
                    "pose jump",
                )
                prev = a
                require(
                    ready(a) and a["speed"] is not None and a["speed"] < 5.5 and abs(a["pitch"]) < 30,
                    "airspace",
                )
                if a["floor"] is None:
                    require(clock() - valid_floor < 0.35, "terrain signal lost")
                    continue
                valid_floor = clock()
                h = a["floor"] - self.base["floor"]
                a.update(h=h, elapsed=t)
                require(-0.1 <= h < 34, "floor range")
                if h0 is not None and t - lift > 0.45:
                    require(a["y"] - h0 > 0.09, "no rise")
                    h0 = None
                f, r = course(t, seconds, h, high)
                if not a["open"]:
                    blocked = t + 3
                if t < blocked:
                    f = 0
                    r = 0.525
                # Fly high on the first and second ridge, then glide down.
                goal = min(target, max(0.3, (seconds - t) * 0.16 + 0.3))
                if high:
                    goal = min(target, max(0.3, (seconds - t) * 0.22))
                want = dy < goal and t < seconds - 5 and available(budget)
                drive.update(f, r, self.ts)
                a.update(f=f, r=r)
                aim = -7 if dy > 4 and t < seconds - 5 else 1
                if high:
                    aim = 14 if t < 39 and dy < target - 1 else (-13 if dy > 9 else -5 if dy > 3 else 1)
                    if t > seconds - 4:
                        aim = 1
                if self.active_until is None and t - pitch_t > 0.75 and abs(a["pitch"] - aim) > 3.5:
                    pitch_t = t
                    self.pulse("LookVertical", math.copysign(0.46, aim - a["pitch"]), 0.12)
                elif want and h0 is None and self.active_until is None and t - lift >= 0.47:
                    reserve(budget, time.time())
                    count += 1
                    self.pulse("Jump", 1, 0.12)
                    a["impulse"] = 1
                    h0 = a["y"]
                    lift = t
                if len(self.trace) % 35 == 0:
                    print(
                        round(t, 1),
                        round(h, 2),
                        round(dy, 2),
                        round(a["yaw"], 2),
                        a["speed"],
                        round(a["pitch"], 1),
                        count,
                        a["open"],
                        flush=True,
                    )
        finally:
            try:
                drive.close()
            finally:
                self.release_if_ready(True)

    def supported(self, a):
        # The landing zone may have a different elevation from the takeoff zone.
        return (
            a["ground"] is True
            and a["speed"] is not None
            and a["speed"] < 0.04
            and a["floor"] is not None
            and abs(a["floor"] - self.base["floor"]) < 0.035
            and a["ahead"] is not None
            and 1.25 < a["ahead"] < 2.6
            and a["scale"] == self.base["scale"]
        )

    def land(self):
        self.stage = "return"
        stable = None
        anchor = None
        prev = None
        deadline = clock() + 145
        while clock() < deadline:
            a = self.sample()
            if not self.supported(a):
                stable = None
                continue
            if stable is None or a["t"] - prev > 0.38 or abs(a["y"] - anchor) > 0.02:
                stable = a["t"]
                anchor = a["y"]
            prev = a["t"]
            if prev - stable >= CLOSE_STABLE_S:
                if a["pose"] == 123 or a["wing"] or a["grip"]:
                    self.posture(POSE, 0)
                require(self.supported(self.trace[-1]), "lost support before folding")
                require(self.supported(self.posture(MODE, 1)), "lost support before stowing")
                final = self.posture(MODE, 0)
                require(
                    final["pose"] == 0
                    and self.supported(final)
                    and not final["wing"]
                    and not final["grip"]
                    and abs(final["y"] - anchor) < 0.05,
                    "landing",
                )
                return
        raise RuntimeError("no stable landing")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True, action="store_true")
    ap.add_argument("--seconds", type=int, default=13)
    ap.add_argument("--height", type=float, default=3.2)
    args = ap.parse_args()
    require(8 <= args.seconds <= 135 and 2 <= args.height <= 24, "route bounds")
    with ExitStack() as stack:
        stack.callback(Mutex("Local\\BrianaSNAObserverMotor").close)
        p = RoamingPilot()
        stack.callback(p.close)
        solo(p)
        p.observe()
        folder = ROOT / "evidence" / ("sky-" + str(time.time_ns()))
        folder.mkdir(parents=True)
        print(folder, flush=True)
        f = Tour(p, stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)))
        movie = Movie(p, folder)
        stack.callback(movie.close)
        f.start = clock()
        try:
            f.run(args.height, args.seconds, True)
        finally:
            (folder / "track.json").write_text(json.dumps(f.trace))
            print("frames", movie.n, movie.unique, flush=True)


if __name__ == "__main__":
    main()
