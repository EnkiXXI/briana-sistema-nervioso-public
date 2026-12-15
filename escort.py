"""Rear following rehearsal. Observe only. No movement commands."""

import argparse
import math
import time
from pilot import Pilot, Mutex, check_raw, support, angle
from rear_trial import Rear


class Escort:
    """Relative size 1.0 is the desired spacing in the user's rear calibration."""

    def __init__(self):
        self.last = None
        self.streak = 0
        self.moving = False
        self.speed = 0.0

    def decide(self, row, stamp, now):
        if not (row and all(math.isfinite(x) for x in (*row, stamp, now)) and 0 <= now - stamp < 0.235):
            self.__init__()
            return "lost", 0.0
        score, size, x, y = row
        if score < 0.76 or not (0.46 <= size <= 1.65 and 0.23 < y < 0.78 and abs(x - 0.5) < 0.23):
            self.__init__()
            return "uncertain", 0.0
        if self.last:
            t, s, c = self.last
            if not 0 < stamp - t < 0.38 or abs(x - c) > 0.055 or not 0.74 < size / s < 1.32:
                self.__init__()
                return "discontinuity", 0.0
        self.last = stamp, size, x
        self.streak += 1
        if self.streak < 3:
            return "confirm", 0.0
        if abs(x - 0.5) > 0.055:
            self.speed = 0.0
            self.moving = False
            return "turn", math.copysign(min(0.12, max(0.05, abs(x - 0.5) * 0.85)), x - 0.5)
        if size >= 0.94 or (not self.moving and size > 0.79):
            self.speed = 0.0
            self.moving = False
            return "hold", 0.0
        self.moving = True
        self.speed = min(0.70, 0.30 + 1.35 * (0.94 - size), self.speed + 0.14 if self.speed else 0.37)
        return "walk", self.speed


def simulate(seconds):
    policy = Escort()
    model = Rear()
    lock = Mutex("Local\\BrianaSNAObserverMotor")
    p = None
    try:
        p = Pilot()
        deadline = time.monotonic() + seconds
        last_action = None
        while time.monotonic() < deadline:
            im, po, ts, d, raw = p.observe()
            if support(d) or d["speed_m_s"] > 0.05:
                break
            check_raw(raw, d)
            if abs(po["pitch"]) > 16 or abs(angle(po["camera_yaw"] - po["body_yaw"])) > 10:
                break
            row = model.estimate(im, policy.last[1] if policy.last else 1.0)
            action, amount = policy.decide(row, ts, time.monotonic())
            if action != last_action:
                print("simulation", action, amount, row, flush=True)
            last_action = action
    finally:
        try:
            if p:
                p.close()
        finally:
            lock.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=20)
    args = parser.parse_args()
    simulate(max(1, min(60, args.seconds)))
