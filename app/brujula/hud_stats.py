"""Decode counters for the avatar HUD transports (touch, grip, wings). 0.1.9.

Pure bookkeeping: no device access and no influence on decisions. Lets replay
and telemetry answer "how often did the indicator fail, and for how long".
"""
from collections import deque


class HudStats:
    def __init__(self, name):
        self.name = name
        self.reset()

    def reset(self):
        self.frames = 0
        self.failures = 0
        self.streak = 0
        self.max_streak = 0
        self.last_ok = None
        self.max_gap = 0.
        self.outages = 0          # ok -> failure transitions
        self.recent = deque(maxlen=300)  # (stamp, ok) for rate over the last ~10 s

    def record(self, ok, stamp):
        self.frames += 1
        self.recent.append((stamp, bool(ok)))
        if ok:
            if self.last_ok is not None:
                self.max_gap = max(self.max_gap, stamp - self.last_ok)
            self.last_ok = stamp
            self.streak = 0
        else:
            if self.streak == 0 and self.last_ok is not None:
                self.outages += 1
            self.failures += 1
            self.streak += 1
            self.max_streak = max(self.max_streak, self.streak)

    def recent_failure_rate(self, now, window=10.):
        rows = [ok for stamp, ok in self.recent if 0 <= now - stamp <= window]
        return (rows.count(False) / len(rows)) if rows else None

    def as_dict(self, now=None):
        d = dict(hud=self.name, frames=self.frames, failures=self.failures, streak=self.streak,
                 max_streak=self.max_streak, outages=self.outages, max_gap_s=round(self.max_gap, 3))
        if now is not None:
            rate = self.recent_failure_rate(now)
            d['failure_rate_10s'] = None if rate is None else round(rate, 3)
        return d
