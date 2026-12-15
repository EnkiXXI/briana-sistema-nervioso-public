"""Low-altitude VRChat flight for the private, pinned desktop avatar."""

import argparse
import itertools
import json
import re
import socket
import time
from contextlib import ExitStack
from pathlib import Path

import sense
from app.brujula.flight_budget import CLOSE_STABLE_S, PULSE_WINDOW_S, PULSES_PER_MIN
from app.brujula.native_posture import packet
from pilot import ROOT, Mutex, angle, check_raw, require, support, unique
from roam import Movie, RoamingPilot, solo

MODE = "Briana/WingsMode"
POSE = "Go/VRCEmote"
clock = time.monotonic


def manifest(p):
    tree = p.fetch_avatar()
    require(sense.unpack(tree)[0] == p.cfg["avatar_sha256"], "avatar mismatch")
    avatar = tree["CONTENTS"]["change"]["VALUE"][0]
    require(re.fullmatch(r"avtr_[a-f0-9-]{36}", avatar), "invalid avatar")
    root = Path.home() / "AppData/LocalLow/VRChat/VRChat/OSC"
    copies = list(root.glob("*/Avatars/" + avatar + ".json"))
    require(copies, "missing avatar manifest")
    for path in copies:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))["parameters"]
        for name in [MODE, POSE]:
            expected = {"address": "/avatar/parameters/" + name, "type": "Int"}
            require(
                [r.get("input") for r in rows if r["name"] == name] == [expected],
                "ambiguous flight mapping",
            )


def reserve(path, now):
    # The motor mutex serializes read/update across separate CLI invocations.
    history = json.loads(path.read_text()) if path.exists() else []
    recent = [t for t in history if now - t < PULSE_WINDOW_S]
    require(len(recent) < PULSES_PER_MIN, "pulse window exhausted")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(recent + [now]))
    tmp.replace(path)


def height(a, base):
    dy = a["y"] - base["y"]
    require(
        a["scale"] == base["scale"] and abs(a["cam"] - base["cam"] - dy) < 0.13, "pose discontinuity"
    )
    require(-0.08 <= dy <= 2, "relative altitude limit")
    return dy


def grounded(a, base):
    return (
        not a["support"]
        and a["ground"] is True
        and a["speed"] < 0.04
        and abs(height(a, base)) <= 0.07
        and abs(a["floor"] - base["floor"]) < 0.025
        and abs(a["ahead"] - base["ahead"]) < 0.06
    )


def ready(a):
    return a["mode"] == a["cmd"] == 3 and a["pose"] == 123 and a["wing"] and a["grip"] and a["free"]


def corridor(a, base):
    h = height(a, base)
    return (
        0.55 < h < 1.75
        and a["speed"] is not None
        and a["speed"] < 2
        and a["open"]
        and abs(a["pitch"]) < 5
        and abs(a["alignment"]) < 10
        and abs(angle(a["yaw"] - base["yaw"])) < 8
        and a["floor"] is not None
        and abs(a["floor"] - base["floor"] - h) < 0.13
        and a["ahead"] is not None
        and abs(a["ahead"] - base["ahead"] - 1.42 * h) < 0.25
    )


def throttle(power, speed):
    return min(0.27, max(0.18, power + 0.045 * (1.45 - speed)))


class Hover:
    """Learn net lift after each isolated pulse and center its sawtooth on target."""

    def __init__(self, target, seconds):
        require(0.6 <= target <= 1.5 and 2 <= seconds <= 10, "invalid envelope")
        self.target = target
        self.seconds = seconds
        self.gain = 0.34
        self.count = 0
        self.pending = None
        self.hold = None

    def decide(self, t, h):
        if self.hold is not None and t - self.hold >= self.seconds:
            return "return"
        if self.pending:
            when, initial = self.pending
            if t - when < 0.4:
                return "wait"
            delta = h - initial
            require(t - when <= 0.8 and 0.12 < delta < 0.54, "unexpected lift")
            self.gain = 0.5 * self.gain + 0.5 * (delta + 0.16 * max(0, t - when - 0.3))
            self.pending = None
        if (
            self.hold is None
            and abs(self.target - h) <= 0.19
            and h >= self.target - 0.5 * self.gain + 0.025
        ):
            self.hold = t
        if h < self.target - 0.5 * self.gain + 0.025:
            require(self.count < 12 and h + self.gain < 1.85, "pulse limit")
            self.count += 1
            self.pending = t, h
            return "lift"
        return "wait"


class Flight:
    def __init__(self, p, sock):
        self.p = p
        self.sock = sock
        self.start = clock()
        self.trace = []
        self.stage = "baseline"

    def sample(self):
        _, po, ts, d, r = self.p.observe()
        solo(self.p)
        key = "SNA_Space_Ceiling"
        clear = (
            r[key + "_Hit"] is False
            and r[key + "_Ratio"] == 1
            and sense.decode_packet(r[key + "_Packet"])["hit"] is None
        )
        a = {
            "t": round(clock() - self.start, 3),
            "stage": self.stage,
            "y": po["root_y"],
            "cam": po["camera_y"],
            "scale": po["scale"],
            "pitch": po["pitch"],
            "yaw": po["camera_yaw"],
            "alignment": angle(po["camera_yaw"] - po["body_yaw"]),
            "open": all(
                d["ray_length_m"][key] is None or d["ray_length_m"][key] > 3.5
                for key in ("Front", "FrontLeft", "FrontRight", "FrontLow")
            ),
            "ground": d["grounded"],
            "floor": d["ray_length_m"]["Floor"],
            "floor_raw": r["SNA_Space_Floor_Distance"],
            "ahead": d["ray_length_m"]["AheadFloor"],
            "free": clear,
            "mode": d["wings"]["mode"],
            "cmd": r[MODE],
            "pose": r[POSE],
            "wing": d["wings"]["prepared"],
            "grip": d["grip"]["Prepared"],
            "vy": r["VelocityY"],
            "speed": d["speed_m_s"],
            "floating": r["Go/Float"],
            "support": support(d),
        }
        self.trace.append(a)
        self.ts = ts
        require(
            not d["contacts"] and not d["grip"]["Armed"] and not d["wings"]["armed"], "tactile input"
        )
        if self.stage in ("baseline", "glide", "hold", "climb"):
            check_raw(r, d)
        return a

    def check(self):
        solo(self.p)
        require(
            unique(self.p.proc) == self.p.port and 0 <= clock() - self.ts < 0.25,
            "target or data changed",
        )
        self.p.check()

    def posture(self, name, value):
        require(
            (name == MODE and value in (0, 1, 2, 3)) or (name == POSE and value in (0, 123)),
            "unknown pose",
        )
        self.check()
        self.sock.sendto(packet(name, value, "Int"), ("127.0.0.1", self.p.port))
        self.stage = f"{name}={value}"
        deadline = clock() + 3
        n = 0
        while clock() < deadline:
            a = self.sample()
            match = (
                a["mode"] == a["cmd"] == value
                if name == MODE
                else a["pose"] == value and a["wing"] == a["grip"] == (value == 123)
            )
            n = n + 1 if match else 0
            if n >= 3:
                print(self.stage, flush=True)
                return a
        raise RuntimeError("posture not confirmed " + self.stage)

    def glide(self, a):
        """One short, renewable advance over verified level ground."""
        self.stage = "glide"
        start = clock()
        expiry = start
        active = False
        power = 0.24
        peak = 0
        try:
            while clock() - start < 1.2:
                require(ready(a) and corridor(a, self.base), "glide stopped")
                self.check()
                now = clock()
                if active:
                    require(now < expiry, "expired glide")
                    if now - start > 0.2:
                        power = throttle(power, a["speed"])
                    peak = max(peak, a["speed"])
                    self.p.command({"renew": power, "until": now + 0.245})
                else:
                    self.p.command(["Vertical", power, now + 0.245])
                    active = True
                a["power"] = round(power, 3)
                expiry = now + 0.245
                a = self.sample()
        finally:
            if active:
                self.release()
        require(peak > 0.25, "no forward response")
        self.stage = "hold"

    def release(self):
        self.p.command("stop")
        require(self.p.worker.stdout.readline().strip() == "released", "release")

    def fly(self, target, seconds, glide):
        controller = Hover(target, seconds)
        self.stage = "climb"
        last = clock()
        deadline = clock() + seconds + 7
        while clock() < deadline:
            a = self.sample()
            require(ready(a) and clock() - last < 0.55, "lift inhibited")
            h = height(a, self.base)
            require(a["speed"] is not None, "missing speed")
            if (
                a["floor"] is None
                or abs(a["floor"] - self.base["floor"] - h) > 0.10
                or a["speed"] > 0.08
            ):
                continue
            now = clock()
            last = now
            action = controller.decide(now, h)
            if controller.hold is not None:
                a["stage"] = self.stage = "hold"
            if action == "return":
                require(not glide, "no stable glide window")
                return
            if action == "lift":
                reserve(ROOT / "wing-budget.local.json", time.time())
                self.check()
                a["impulse"] = controller.count
                self.p.command(["Jump", 1, clock() + 0.12, "wing"])
                try:
                    time.sleep(0.13)
                finally:
                    self.release()
            elif (
                glide
                and controller.hold is not None
                and controller.pending is None
                and h >= target - 0.02
                and now - controller.hold < seconds - 1.5
            ):
                self.glide(a)
                last = clock()
                glide = False
        raise RuntimeError("insufficient stable readings")

    def run(self, target, seconds, glide):
        manifest(self.p)
        self.p.prepare()
        for _ in range(4):
            a = self.sample()
            require(
                a["free"]
                and not a["support"]
                and a["speed"] < 0.04
                and a["mode"] == a["cmd"] == a["pose"] == 0
                and not a["wing"]
                and not a["grip"],
                "not resting",
            )
        self.base = a
        require(all(grounded(row, a) for row in self.trace), "unstable takeoff surface")
        print(self.stage, flush=True)
        try:
            self.posture(MODE, 2)
            self.posture(MODE, 3)
            self.posture(POSE, 123)
            time.sleep(0.4)
            self.fly(target, seconds, glide)
        finally:
            self.land()

    def land(self):
        self.stage = "return"
        stable = prev = None
        anchor = None
        deadline = clock() + 25
        while clock() < deadline:
            a = self.sample()
            if prev is None or a["t"] - prev > 0.35 or anchor is None or abs(a["y"] - anchor) > 0.02:
                stable = None
            prev = a["t"]
            if grounded(a, self.base):
                if stable is None:
                    stable = a["t"]
                    anchor = a["y"]
                if a["t"] - stable >= CLOSE_STABLE_S:
                    if a["pose"] == 123 or a["wing"] or a["grip"]:
                        self.posture(POSE, 0)
                    require(grounded(self.trace[-1], self.base), "lost ground")
                    folded = self.posture(MODE, 1)
                    require(grounded(folded, self.base), "lost ground")
                    final = self.posture(MODE, 0)
                    require(
                        grounded(final, self.base)
                        and final["pose"] == 0
                        and not final["wing"]
                        and not final["grip"],
                        "landing not verified",
                    )
                    return
            else:
                stable = None
        raise RuntimeError("ground not confirmed, posture retained")


def report(rows, target):
    y0 = rows[0]["y"]
    cruise = [a for a in rows if a["stage"] in ("hold", "glide")]
    h = [a["y"] - y0 for a in cruise]
    travel = sum(
        (b["t"] - a["t"]) * (a["speed"] + b["speed"]) * 0.5
        for a, b in itertools.pairwise(rows)
        if "glide" in (a["stage"], b["stage"])
    )
    return {
        "target": target,
        "seconds": round(cruise[-1]["t"] - cruise[0]["t"], 2),
        "mean": round(sum(h) / len(h), 3),
        "low": round(min(h), 3),
        "high": round(max(h), 3),
        "pulses": sum("impulse" in a for a in rows),
        "glide_estimate_m": round(travel, 2),
        "final_mode": rows[-1]["mode"],
        "final_y_delta": round(rows[-1]["y"] - y0, 3),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--arm", action="store_true", required=True)
    parser.add_argument("--height", type=float, default=1.15)
    parser.add_argument("--seconds", type=float, default=6)
    parser.add_argument("--glide", action="store_true")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    Hover(args.height, args.seconds)
    require(not args.glide or (args.height >= 1 and args.seconds >= 5), "glide needs more height/time")
    with ExitStack() as stack:
        stack.callback(Mutex("Local\\BrianaSNAObserverMotor").close)
        p = RoamingPilot()
        stack.callback(p.close)
        f = Flight(p, stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)))
        stamp = time.time_ns()
        trace_path = ROOT / f"wings-{stamp}.local.json"
        try:
            if args.record:
                solo(p)
                p.observe()
                folder = ROOT / "evidence" / ("wings-" + str(stamp))
                folder.mkdir(parents=True)
                movie = Movie(p, folder)
                stack.callback(movie.close)
                f.start = clock()
                print(folder, flush=True)
            f.run(args.height, args.seconds, args.glide)
            print(json.dumps(report(f.trace, args.height)))
        finally:
            trace_path.write_text(json.dumps(f.trace, indent=1))


if __name__ == "__main__":
    main()
