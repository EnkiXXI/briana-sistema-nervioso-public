"""Offline port of the VRChat cockpit experiment. No keyboard or OSC access."""
import argparse
import json
from dataclasses import dataclass
from math import isfinite, sin, pi
from pathlib import Path


@dataclass(frozen=True)
class Pose:
    t: float
    bank: float
    y: float
    seated: bool = True


class Director:
    """One instance per continuous segment. Values are avatar coordinates."""
    def __init__(self):
        self.last = self.anchor = None
        self.vy = 0.0
        self.roll_at = self.pitch_at = float("-inf")
        self.stopped = False

    def step(self, p, now, goal, bank=0.0):
        if (self.stopped or p.seated is not True
                or not all(isfinite(x) for x in (now, goal, bank, p.t, p.bank, p.y))
                or abs(p.bank) > 180 or abs(bank) > 85
                or not 0 <= now-p.t < .30
                or (self.last and not 0 < p.t-self.last.t < .30)):
            self.stopped = True
            return "stop"
        self.last = p
        if self.anchor is None:
            self.anchor = p
            return "wait"
        dt = p.t-self.anchor.t
        if dt > .17:
            self.vy = .5*self.vy + .5*(p.y-self.anchor.y)/dt
            self.anchor = p
        if abs(bank-p.bank) > 3.6 and p.t > self.roll_at:
            self.roll_at = p.t+.55
            return "bank_left" if bank > p.bank else "bank_right"
        target = max(-23., min(24., (goal-p.y)*.19))
        error = target-self.vy
        if p.t > self.pitch_at and abs(error) > 2.25:
            self.pitch_at = p.t+(.11 if abs(error) > 12 else .265)
            return "pitch_up" if error > 0 else "pitch_down"
        return "wait"


def segment(rows):
    """Summarize a single hop only. Never infer wheel contact from height alone."""
    if len(rows) < 2:
        raise ValueError("insufficient observations")
    start = rows[0]
    prev = None
    peak = 0.
    hold = None
    for p in rows:
        if (p.seated is not True or not all(isfinite(x) for x in (p.t,p.bank,p.y))
                or abs(p.bank)>180 or prev and not 0 < p.t-prev.t < .30):
            raise ValueError("broken segment")
        dy = p.y-start.y
        peak = max(peak, dy)
        if peak >= 1 and abs(dy) < .25 and abs(p.bank) < 3.6:
            if hold is None:
                hold = p.t
        else:
            hold = None
        prev = p
    return dict(rise_m=round(peak,2), stable_return_s=round(prev.t-hold,2) if hold is not None else 0.)


def replay(rows, goal):
    from collections import Counter
    pilot=Director()
    return dict(Counter(pilot.step(p,p.t,goal) for p in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, help="local JSON list of t, bank, y, seated objects")
    parser.add_argument("--goal", type=float, default=4.)
    args=parser.parse_args()
    if args.path:
        data=json.loads(args.path.read_text(encoding="utf-8-sig"))
        rows=[Pose(t=r["t"], bank=r["bank"], y=r["y"], seated=r["seated"]) for r in data]
    else:
        rows=[Pose(i/20,0.,12*sin(pi*min(1,i/120))**2) for i in range(241)]
    print(json.dumps(dict(synthetic=not args.path, summary=segment(rows), advice=replay(rows,args.goal))))


if __name__=="__main__":
    main()
