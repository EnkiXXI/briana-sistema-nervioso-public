"""Short, observed VRChat desktop actions. No global key injection. F8 cancels."""

import subprocess, argparse, ctypes as C, json, math, time, sys, threading, re, hashlib
from pathlib import Path
from ctypes import wintypes as W
import cv2, psutil, numpy as np
import sense
from app.brujula.instance_osc import input_port
from app.brujula.pose_v2 import decode_dual
from app.brujula.wgc_capture import WindowCapture
from app.brujula.spatial_memory.runtime import window_identity
from app.brujula.native import Mutex

ROOT = Path(__file__).resolve().parent
U = C.WinDLL("user32")
U.IsIconic.argtypes = [W.HWND]
U.IsWindowVisible.argtypes = [W.HWND]
U.GetAsyncKeyState.restype = C.c_short
STOP = ROOT / "STOP.local.flag"


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def angle(v):
    return (v + 180) % 360 - 180


def stop():
    return STOP.exists() or any(U.GetAsyncKeyState(k) & 0x8000 for k in (0x77, 0x13))


def window(ident):
    found = []

    @C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def visit(w, _):
        title = C.create_unicode_buffer(64)
        if U.IsWindowVisible(w) and not U.IsIconic(w):
            U.GetWindowTextW(W.HWND(w), title, 64)
            if title.value == "VRChat" and window_identity(w) == ident[:2]:
                found.append(int(w))
        return True

    U.EnumWindows(visit, 0)
    require(len(found) == 1, "window unavailable or ambiguous")
    return found[0]


def bound(log, who):
    with log.open("rb") as f:
        f.seek(max(0, log.stat().st_size - 3000000))
        lines = f.read().decode("utf8", "replace")
    local = re.findall(r'Initialized PlayerAPI "([^"]+)" is local', lines)
    require(local and local[-1] == who, "player mismatch")
    entries = re.findall(
        r"\[Behaviour\] (Joining wrld_[^\r\n]+|OnLeftRoom[^\r\n]*|Destination set:[^\r\n]*)", lines
    )
    require(
        entries and entries[-1].startswith("Joining wrld_") and "~private(" in entries[-1],
        "not in verified private room",
    )
    return hashlib.sha256(entries[-1].encode()).hexdigest()


def support(status):
    r = status["ray_length_m"]
    if status["grounded"] is not True or status["speed_m_s"] is None:
        return "stance"
    if r["Floor"] is None or not 0.24 <= r["Floor"] <= 0.51:
        return "underfoot"
    if r["AheadFloor"] is None or not 1.49 <= r["AheadFloor"] <= 2.14:
        return "ledge_or_slope"
    if any(r[k] is not None and r[k] < 1.65 for k in ["Front", "FrontLeft", "FrontRight", "FrontLow"]):
        return "obstacle"
    if status["contacts"]:
        return "contact"
    return None


def check_raw(params, status):
    for key in ["Front", "FrontLeft", "FrontRight", "FrontLow"]:
        p = "SNA_Space_" + key
        if status["ray_length_m"][key] is None:
            require(
                params.get(p + "_Hit") is False
                and params.get(p + "_Ratio") == 1
                and sense.decode_packet(params[p + "_Packet"])["hit"] is None,
                "ambiguous front signal",
            )


def unique(proc):
    rows = [
        {"pid": c.pid, "ip": c.laddr.ip, "port": c.laddr.port}
        for c in psutil.net_connections(kind="udp")
        if c.laddr
    ]
    return input_port(proc.cmdline(), rows, proc.pid)


class Pilot:
    def __init__(self):
        self.cfg = json.loads(sense.PIN.read_text())
        self.ident = sense.process_for(self.cfg["port"], self.cfg["profile"], self.cfg["exe"])
        self.proc = psutil.Process(self.ident[0])
        self.h = window(self.ident)
        self.port = unique(self.proc)
        require(self.port == self.cfg["port"], "wrong port")
        args = self.proc.cmdline()
        self.log = Path(args[args.index("-logFile") + 1])
        self.local = json.loads((ROOT / "trial.local.json").read_text(encoding="utf-8-sig"))
        self.who = self.local["player"]
        self.room = bound(self.log, self.who)
        self.cfg_stamp = sense.PIN.stat().st_mtime_ns
        self.worker = None
        self.cap = WindowCapture(self.h, window_identity, available=lambda w: not U.IsIconic(w))
        self.last_tick = None
        self.history = []
        self.distance = 0.0
        self.delta = np.zeros(2)
        self.cancel = threading.Event()
        self.watch = threading.Thread(target=self.watch_keys, daemon=True)
        self.watch.start()

    def watch_keys(self):
        while not self.cancel.wait(0.018):
            if stop():
                self.cancel.set()

    def check(self):
        require(not self.cancel.is_set() and not stop(), "paused")
        require(window_identity(self.h) == self.ident[:2] and not U.IsIconic(self.h), "window changed")
        require(sense.PIN.stat().st_mtime_ns == self.cfg_stamp, "binding changed")
        if getattr(self, "lease", None) is not None:
            self.lease()

    def fetch_avatar(self):
        return sense.fetch(self.ident[2], '/avatar')

    def status(self):
        self.check()
        before = time.monotonic()
        digest, params = sense.unpack(self.fetch_avatar())
        require(digest == self.cfg["avatar_sha256"], "avatar changed")
        for attempt in range(3):
            try:
                phase, data = sense.decode(params)
                break
            except sense.Unavailable as e:
                if str(e) != "mixed_phases" or attempt == 2:
                    raise
                time.sleep(0.012)
                digest, params = sense.unpack(self.fetch_avatar())
                require(digest == self.cfg["avatar_sha256"], "avatar changed")
        require(time.monotonic() - before < 0.18, "slow body")
        return before, phase, data, params

    def frame(self):
        deadline = time.monotonic() + 2.8
        while time.monotonic() < deadline:
            self.check()
            im, ts = self.cap.read(2.3)
            po = decode_dual(im, ts)
            if (
                po.get("valid")
                and po.get("camera_yaw") is not None
                and po["tick"] != self.last_tick
                and time.monotonic() - ts < 0.18
            ):
                self.last_tick = po["tick"]
                return im, po, ts
        raise RuntimeError("stale pose")

    def observe(self):
        self.check()
        require(self.room == bound(self.log, self.who), "room changed")
        t0, phase, _, _ = self.status()
        im, po, ts = self.frame()
        for _ in range(10):
            t, n, data, params = self.status()
            if phase != n:
                break
            time.sleep(0.018)
        sense.verify((phase, t0), (n, t))
        if time.monotonic() - ts > 0.17:
            im, po, ts = self.frame()
        require(abs(ts - t) < 0.24, "asynchronous observations")
        return im, po, ts, data, params

    def command(self, value):
        if value != "stop":
            self.check()
            require(bound(self.log, self.who) == self.room, "room changed")
        self.worker.stdin.write(json.dumps(value) + "\n")
        self.worker.stdin.flush()

    def prepare(self):
        if self.worker is not None:
            return
        self.lock = Mutex("Local\\BrianaGFNVirtualPad")
        self.worker = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "motor.py")],
            cwd=ROOT,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.command(dict(pid=self.ident[0], birth=self.ident[1]))
        require(self.worker.stdout.readline().strip() == "ready", "motor failed to bind")

    def pulse(self, axis, strength, duration, obs=None):
        require(
            axis in ("Vertical", "LookHorizontal", "LookVertical")
            and 0 < duration <= 0.42
            and 0 < abs(strength) <= 0.8,
            "bounds",
        )
        if axis == "LookVertical":
            require(duration <= 0.20 and abs(strength) <= 0.6, "pitch bounds")
        if axis == "Vertical":
            require(strength > 0, "no blind backing")
        self.prepare()
        im, po, ts, data, params = obs or self.observe()
        if axis == "LookVertical":
            require(po.get("pitch") is not None and abs(po["pitch"]) < 30, "pitch unavailable or steep")
        if axis == "Vertical":
            require(not support(data), support(data))
            check_raw(params, data)
            require(
                abs(po["pitch"]) < 19 and abs(angle(po["camera_yaw"] - po["body_yaw"])) < 12,
                "gaze alignment",
            )
        require(data["speed_m_s"] is not None and data["speed_m_s"] < 0.1, "external motion")
        require(
            unique(self.proc) == self.port and bound(self.log, self.who) == self.room, "target changed"
        )
        require(0 <= time.monotonic() - ts < 0.25, "frame expired")
        self.check()
        start = time.monotonic()
        self.command([axis, strength, start + duration])
        stopped = False
        speeds = [(start, 0.0)]
        prevphase = None
        last = time.monotonic()
        try:
            while time.monotonic() - start < duration + 0.65:
                t, n, row, raw = self.status()
                if n != prevphase:
                    prevphase = n
                    last = t
                if t - last > 0.23:
                    raise RuntimeError("body phase stopped")
                v = row["speed_m_s"]
                require(v is not None and v <= 4, "unexpected speed")
                speeds.append((t, v))
                if axis == "Vertical":
                    if support(row) and not stopped:
                        self.command("stop")
                        stopped = True
                    check_raw(raw, row)
                if t - start > duration + 0.15 and v < 0.04:
                    break
                time.sleep(0.019)
        finally:
            if not stopped:
                self.command("stop")
            require(self.worker.stdout.readline().strip() == "released", "neutral unverified")
        self.check()
        im2, post, t2, after, _ = self.observe()
        require(after["speed_m_s"] is not None and after["speed_m_s"] < 0.05, "stop not verified")
        measured = sum((y[0] - x[0]) * (x[1] + y[1]) * 0.5 for x, y in zip(speeds, speeds[1:]))
        bearing = math.radians(po["camera_yaw"])
        if axis == "Vertical":
            self.delta += np.array([math.sin(bearing), math.cos(bearing)]) * measured
            self.distance += measured
        report = dict(
            axis=axis,
            seconds=duration,
            level=strength,
            yaw0=round(po["camera_yaw"], 2),
            yaw=round(post["camera_yaw"], 2),
            change=round(angle(post["camera_yaw"] - po["camera_yaw"]), 2),
            peak=max(x[1] for x in speeds),
            speed_after=after["speed_m_s"],
            travel_estimate_m=round(measured, 3),
            root_y=post["root_y"],
            grounded=after["grounded"],
            floor=after["ray_length_m"]["Floor"],
            ahead=after["ray_length_m"]["AheadFloor"],
            halt=support(after),
        )
        if axis == "LookVertical":
            report.update(pitch0=po["pitch"], pitch=post["pitch"])
        self.history.append(report)
        print(json.dumps(report), flush=True)
        return report

    def close(self):
        self.cancel.set()
        try:
            self.cap.close()
        finally:
            if self.worker is not None:
                self.worker.stdin.close()
                self.worker.wait(timeout=3)
                self.lock.close()

    def view(self):
        im, po, ts, data, _ = self.observe()
        cv2.imwrite(
            str(ROOT / "view.local.jpg"), cv2.resize(im, (900, int(im.shape[0] * 900 / im.shape[1])))
        )
        print(
            json.dumps(dict(yaw=po["camera_yaw"], pitch=po["pitch"], root_y=po["root_y"], **data)),
            flush=True,
        )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["view", "reference", "step", "turn"])
    p.add_argument("--arm", action="store_true")
    args = p.parse_args()
    require(args.action in ("view", "reference") or args.arm, "explicit local arming required")
    mutex = Mutex("Local\\BrianaSNAObserverMotor")
    pilot = Pilot()
    try:
        if args.action == "reference":
            im, *_ = pilot.observe()
            require(im.shape == (1032, 1920, 3), "reference requires 1920 x 1032")
            ok, buf = cv2.imencode(".png", im)
            require(ok, "cannot encode reference")
            with (ROOT / "calibration.local.png").open("xb") as f:
                f.write(buf.tobytes())
            print("calibration.local.png")
            return
        pilot.view()
        if args.action == "step":
            pilot.pulse("Vertical", 0.55, 0.30)
        if args.action == "turn":
            pilot.pulse("LookHorizontal", 0.35, 0.18)
        if args.action != "view":
            pilot.view()
    finally:
        pilot.close()
        mutex.close()


if __name__ == "__main__":
    main()
