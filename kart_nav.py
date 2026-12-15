import math

import numpy as np

waypoints = np.array(
    [
        (79, 161),
        (60, 135),
        (39, 104),
        (36, 91),
        (43, 77),
        (66, 60),
        (94, 48),
        (120, 45),
        (145, 50),
        (164, 61),
        (185, 74),
        (205, 70),
        (223, 70),
        (239, 78),
        (244, 91),
        (233, 111),
        (226, 130),
        (229, 145),
        (239, 161),
        (259, 169),
        (277, 167),
        (296, 155),
        (326, 130),
        (344, 127),
        (361, 134),
        (366, 145),
        (356, 158),
        (317, 176),
        (298, 188),
        (276, 210),
        (257, 222),
        (242, 222),
        (230, 213),
        (218, 194),
        (206, 188),
        (174, 197),
        (137, 198),
        (117, 204),
        (102, 222),
        (105, 245),
        (130, 271),
        (156, 302),
        (170, 310),
        (189, 309),
        (205, 298),
        (207, 282),
        (189, 248),
        (172, 233),
        (158, 229),
        (132, 226),
        (113, 207),
        (79, 161),
    ],
    float,
)


def course():
    from scipy.interpolate import CubicSpline

    lengths = np.r_[0, np.cumsum(np.linalg.norm(np.diff(waypoints, axis=0), axis=1))]
    return CubicSpline(lengths, waypoints, bc_type="periodic")(
        np.linspace(0, lengths[-1], round(lengths[-1]), endpoint=False)
    )


def wrap(deg):
    return (deg + 180) % 360 - 180


class Race:
    def __init__(self):
        self.road = course()
        self.i = 0
        self.laplen = len(self.road)
        self.miss = 0

        self.last = 0
        self.lastyaw = None
        self.rate = 0
        self.steer = 0
        self.deviation = 0

    def step(self, ts, x, y, yaw):
        """Seconds, map pixels and camera degrees in. Return steer, throttle, brake or None to end."""
        if any(v is None or not math.isfinite(v) for v in (ts, x, y, yaw)):
            self.miss += 1
            return (self.steer, 0, 0) if self.miss <= 19 else None
        here = np.array([x, y])
        ids = np.arange(self.i - 6, self.i + 18)
        dst = np.linalg.norm(self.road[ids % self.laplen] - here, axis=1)
        best = dst.argmin()
        if dst[best] > 18:
            self.miss += 1
            return (self.steer, 0, 0) if self.miss <= 10 else None
        self.miss = 0
        self.deviation = float(dst[best])
        self.i = max(self.i, int(ids[best]))
        if self.lastyaw is not None and ts > self.last:
            rate = wrap(yaw - self.lastyaw) / (ts - self.last)
            self.rate = 0.64 * self.rate + 0.36 * min(145, max(-145, rate))
        self.last = ts
        self.lastyaw = yaw

        def error(a):
            dx, dy = self.road[(self.i + a) % self.laplen] - here
            return wrap(math.degrees(math.atan2(dy * 1.12, dx)) - 54 - yaw)

        phase = self.i % self.laplen
        err = error(13)
        turn = wrap(error(23) - err)
        if 217 <= phase <= 257:
            turn = wrap(error(31) - err)
        target = max(-1, min(1, (err + turn * 0.4 - self.rate * 0.125) / 21))
        self.steer = round(0.46 * self.steer + 0.54 * target, 3)
        throttle = (
            0.99
            if abs(turn) < 16 and abs(err) < 20
            else 0.52
            if abs(err) < 37
            else 0.25
        )
        if 222 <= phase < 256:
            throttle = min(0.22, throttle)
        return self.steer, throttle, 0
