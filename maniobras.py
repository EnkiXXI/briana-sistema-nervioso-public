"""Pure decision helpers for VRChat. No controller, network or audio access."""
from dataclasses import dataclass
from math import isfinite
from happo_nav import delta


@dataclass(frozen=True)
class PoolLevels:
    # World Y for the original training pool, not a depth sensor.
    enter: float = 1.30
    kick_min: float = .65
    kick_max: float = .78
    dry: float = 1.73
    deck: float = 1.85

    def __post_init__(self):
        levels = (self.kick_min, self.kick_max, self.enter, self.dry, self.deck)
        if not all(map(isfinite, levels)) or not all(a < b for a,b in zip(levels,levels[1:])):
            raise ValueError("calibrate pool levels")


@dataclass(frozen=True)
class Swim:
    phase: str
    forward: bool = False
    jump: bool = False
    swimming: bool = False


class Pool:
    def __init__(self, levels=PoolLevels()):
        self.levels = levels
        self.start = self.last = self.entered = self.edge = self.kick = None
        self.end = None

    def step(self, t, now, y, speed=None, low=None, grounded=False):
        if self.end:
            return self.end
        if (not all(map(isfinite, (t, now, y))) or not 0 <= now-t < .26
                or any(v is not None and (not isfinite(v) or v < 0) for v in (speed, low))
                or (self.last is not None and not 0 < t-self.last < .30)):
            self.end = Swim("lost")
            return self.end
        self.last = t
        if self.start is None:
            self.start = t
        if t-self.start >= 38 or (self.edge is not None and t-self.edge >= 19):
            self.end = Swim("timeout")
            return self.end
        c = self.levels
        if self.entered is None:
            if y >= c.enter:
                return Swim("approach", True)
            self.entered = t
        elapsed = t-self.entered
        if self.edge is None:
            if ((elapsed > .8 and low is not None and low < .34) or
                    (elapsed > 1.85 and speed is not None and speed < .12)):
                self.edge = t
            else:
                return Swim("swim", True, False, True)
        if self.kick is None and c.kick_min <= y < c.kick_max:
            self.kick = t
        dt = t-self.kick if self.kick is not None else 0
        if dt > 1.33 and y > c.deck and grounded is True:
            self.end = Swim("deck")
            return self.end
        if dt > 1.95 and y < c.enter:
            self.kick = None
        jump = .38 <= dt < .61 or .72 < dt < .9 or 1.13 < dt < 1.3
        return Swim("exit", .72 < dt < 1.94, jump, y <= c.dry)


def drone_segment(rows):
    """Compare world Y, pitch and cumulative yaw over a single seated interval."""
    if len(rows) < 2:
        raise ValueError("insufficient samples")
    last = None
    turn = 0.
    for t, y, pitch, yaw, seated in rows:
        if (seated is not True or not all(map(isfinite, (t,y,pitch,yaw)))
                or not (0 <= yaw < 360 and abs(pitch) <= 90)):
            raise ValueError("invalid cockpit sample")
        if last:
            change = delta(yaw, last[1])
            if not 0 < t-last[0] < .32 or abs(change) > 45:
                raise ValueError("discontinuous cockpit trace")
            turn += change
        last = t, yaw
    heights = [r[1] for r in rows]
    return dict(seconds=round(rows[-1][0]-rows[0][0],3),
                vertical_change=round(heights[-1]-heights[0],3),
                vertical_span=round(max(heights)-min(heights),3),
                max_pitch=max(abs(r[2]) for r in rows), turn=round(turn,2))
