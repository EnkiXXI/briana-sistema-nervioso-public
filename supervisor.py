"""Local autonomous goals. One driver and one latest status, never a frame queue."""

import ctypes, math, re, threading, time
from collections import Counter, deque
import numpy as np
from pilot import Mutex, require, stop
from reflex import Profile
from roam import Navigator, RoamingPilot, live, occupants, mono

from homeward import ReturnPath

GOALS = ("excursion", "explore", "observe", "look", "follow")


class Overload(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


class Presence:
    """Only a veto. Steering must independently pass the current rays, pose and scene."""

    def __init__(self, eyes, capture):
        self.eyes = eyes
        self.capture = capture
        self.done = threading.Event()
        self.latest = None
        self.failed = False
        self.brake_until = -1.0
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def _watch(self):
        seq = -1
        try:
            while not self.done.is_set():
                with self.capture.cv:
                    self.capture.cv.wait_for(
                        lambda: self.capture.seq != seq or self.done.is_set(), timeout=0.15
                    )
                    if self.done.is_set():
                        return
                    if self.capture.seq == seq:
                        continue
                    seq = self.capture.seq
                    current = self.capture.latest
                if current is None:
                    self.latest = None
                    self.done.wait(0.01)
                    continue
                im, stamp = current
                if im.shape != (1032, 1920, 3) or not 0 <= mono() - stamp < 0.125:
                    self.latest = None
                    continue
                t = time.perf_counter()
                e = self.eyes.see(im, stamp)
                ms = (time.perf_counter() - t) * 1000
                if e.people:
                    self.brake_until = mono() + 0.7
                self.latest = (stamp, e, round(ms, 2))
                self.done.wait(max(0, 0.076 - ms / 1000))
        except Exception:
            self.failed = True

    def read(self):
        if self.failed:
            raise Overload("vision unavailable")
        latest = self.latest
        if latest is None or not 0 <= mono() - latest[0] < 0.17:
            return None
        return latest

    def close(self):
        self.done.set()
        with self.capture.cv:
            self.capture.cv.notify_all()
        self.thread.join(1.5)
        if self.thread.is_alive():
            raise Overload("vision did not close")


class Behavior(Navigator):
    def __init__(self, goal, eyes, seconds=60):
        super().__init__()
        require(goal in GOALS, "unknown goal")
        self.returning = ReturnPath(seconds) if goal == "excursion" else None
        self.goal = "explore" if self.returning else goal
        self.done = False
        self.eyes = eyes
        self.bound = None
        self.kind = "pending"
        self.last_box = None
        self.inference_ms = 0.0
        self.monitor = None
        self.presence_age = None
        self.twists = 0.0
        self.last_seen = None
        self.pressure = deque(maxlen=15)
        self.eyes.gate.reset()
        self.eyes.gate.last_digest = None

    def prime(self, obs):
        if self.returning:
            self.returning.begin(obs[0], obs[1]["camera_yaw"])
            require(obs[3]["speed_m_s"] < 0.05, "nonstationary origin")

    def guard(self, p):
        members = occupants(p)
        expected = {"explore": (1,), "observe": (1, 2), "look": (2,), "follow": (2,)}[self.goal]
        require(len(members) in expected, "unexpected occupancy")
        if self.bound is None:
            self.bound = members
        require(self.bound == members, "occupants changed")
        if self.monitor is None and self.goal == "explore":
            self.monitor = Presence(self.eyes, p.cap)

    def close(self):
        if self.monitor:
            self.monitor.close()

    def decide(self, obs, dt, elapsed):
        previous = self.last_yaw
        f, r, state = super().decide(obs, dt, elapsed)
        im, po, ts, d, raw = obs
        if previous is not None:
            self.twists += abs((po["camera_yaw"] - previous + 180) % 360 - 180)
        if state not in ("walk", "curve") and self.goal != "explore":
            self.eyes.gate.reset()
            self.last_box = None
            self.kind = "blocked"
            return 0.0, 0.0, state
        if self.goal == "explore":
            sample = self.monitor.read()
            if not sample:
                self.kind = "waiting"
                self.power = self.turn = 0.0
                self.pressure.append(True)
                if sum(self.pressure) >= 4:
                    raise Overload("stale visual monitor")
                return 0.0, 0.0, "wait_visual"
            last, e, self.inference_ms = sample
            self.presence_age = round((mono() - last) * 1000, 1)
        else:
            start = time.perf_counter()
            try:
                e = self.eyes.see(im, ts, recognize=True)
            except Exception as ex:
                raise Overload("vision unavailable") from ex
            self.inference_ms = round(1000 * (time.perf_counter() - start), 2)
        self.kind = e.kind
        age = mono() - ts
        self.pressure.append(self.inference_ms > 75 or age > 0.135)
        if sum(self.pressure) >= 4 or not 0 <= age < 0.15:
            raise Overload("visual budget exceeded")
        if self.goal == "observe":
            return 0.0, 0.0, "observing"
        if self.goal == "explore":
            # A figure in a solo room could be a new arrival, an NPC or a mirror.
            if e.people or self.monitor.brake_until > mono():
                self.power = self.turn = 0.0
                return 0.0, 0.0, "yield"
            if self.returning:
                action = self.returning.control(obs, self.xy, self.points, elapsed, (f, r, state))
                self.done = self.returning.done
                f, r, state = action
            if e.kind == "distant":
                f = min(f, 0.57)
            return f, r, state
        return self.follow(e, elapsed, d["speed_m_s"])

    def follow(self, e, elapsed, speed):
        if e.kind != "reference" or e.people != 1 or e.box is None:
            self.last_box = None
            if elapsed - (self.last_seen or 0) > 6:
                raise RuntimeError("reference lost")
            return 0.0, 0.0, "await_reference"
        x, y, w, h = e.box
        center = x + w * 0.5
        if not all(map(math.isfinite, e.box)) or not (
            0.105 <= h < 0.79 and w > 0 and 0.03 < y and y + h < 0.831
        ):
            self.last_box = None
            return 0.0, 0.0, "framing"
        self.last_seen = elapsed
        prev = self.last_box
        self.last_box = (center, h, elapsed)
        if (
            not prev
            or abs(center - prev[0]) > 0.07
            or not 0.74 < h / prev[1] < 1.28
            or not 0 < elapsed - prev[2] < 0.32
        ):
            return 0.0, 0.0, "confirm"
        err = center - 0.5
        if abs(err) > 0.055:
            require(self.twists < 300, "turn budget")
            return 0.0, math.copysign(0.54, err) if speed < 0.12 else 0.0, "align"
        if self.goal == "look" or h >= 0.48 or y + h > 0.80:
            return 0.0, 0.0, "hold"
        return min(0.66, 0.37 + 1.1 * (0.48 - h)), 0.0, "follow"


class Supervisor:
    def __init__(self, preference="auto", factory=Profile):
        self.preference = preference
        self.factory = factory
        self.profile = None
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.job = None
        self.stats = {"state": "idle"}
        self.history = {}
        self.events = deque(maxlen=8)

    def busy(self):
        return self.job is not None and self.job.is_alive()

    def inspect(self):
        with self.lock:
            if self.profile is None:
                self.profile = self.factory(self.preference)
            return self.profile.info.copy()

    def status(self):
        with self.lock:
            return dict(
                **self.stats,
                active=self.busy(),
                events=list(self.events),
                mode=self.profile.info["mode"] if self.profile else "unmeasured",
            )

    def wait(self, seconds):
        require(type(seconds) is int and 0 <= seconds <= 20, "invalid wait")
        job = self.job
        if job and job.is_alive():
            job.join(seconds)
        return self.status()

    def halt(self):
        self.cancel.set()
        job = self.job
        if job and job.is_alive():
            job.join(2.0)
        return self.status()

    def start(self, goal, seconds, key, grant, lease):
        require(
            goal in GOALS and type(seconds) is int and 3 <= seconds <= 120, "invalid goal or duration"
        )
        require(goal != "excursion" or seconds >= 36, "excursion needs 36 seconds")
        require(isinstance(key, str) and re.fullmatch("[A-Za-z0-9_-]{1,60}", key), "bad request id")
        with self.lock:
            if key in self.history:
                require(self.history[key] == (goal, seconds), "request id already used")
                return dict(replayed=True, request_id=key, latest=self.status())
            require(not self.busy(), "goal already active")
            require(grant and grant.get("autonomy") is True, "autonomy not enabled")
            lease()
            info = self.inspect()
            if info["mode"] != "local":
                return dict(
                    started=False,
                    mode=info["mode"],
                    reason=info["reason"],
                    next="sna_view" if info["mode"] == "codex" else "hold",
                )
            lease()
            require(grant["until"] > time.time() + seconds + 3, "renew local grant first")
            self.cancel.clear()
            self.history[key] = (goal, seconds)
            self.events.clear()
            self.stats = dict(state="starting", goal=goal, request_id=key, decisions=0, distance_m=0.0)
            self.job = threading.Thread(
                target=self._run, args=(goal, seconds, grant, lease), daemon=True
            )
            self.job.start()
            return dict(
                started=True, request_id=key, goal=goal, seconds=seconds, mode="local", state="starting"
            )

    def _run(self, goal, seconds, grant, lease):
        mutex = p = ctrl = None
        metrics = []
        counts = Counter()
        ages = []
        finish = "completed"
        reason = "duration"
        verified = False

        def check():
            if self.cancel.is_set():
                raise Cancelled("cancelled")
            lease()

        def event(row):
            metrics.append((row["capture_ms"], row["logic_ms"], ctrl.inference_ms))
            counts[row["state"]] += 1
            if ctrl.presence_age is not None:
                ages.append(ctrl.presence_age)
            with self.lock:
                if not self.events or self.events[-1][1] != row["state"]:
                    self.events.append((round(row["s"], 1), row["state"]))
                self.stats.update(
                    state="running",
                    action=row["state"],
                    visual=ctrl.kind,
                    decisions=len(metrics),
                    distance_m=row["distance"],
                    speed_m_s=row["speed"],
                    elapsed_s=round(row["s"], 2),
                )

        try:
            check()
            mutex = Mutex("Local\\BrianaSNAObserverMotor")
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000002)
            p = RoamingPilot()
            require(p.room == grant["room"] and p.ident == tuple(grant["binding"]), "binding changed")
            p.lease = check
            ctrl = Behavior(goal, self.profile.eyes, seconds)
            live(
                p,
                seconds,
                False,
                goal != "observe",
                None,
                controller=ctrl,
                event=event,
                log=lambda *a, **kw: None,
            )
            if ctrl.returning:
                if ctrl.done:
                    reason = "estimated_origin"
                    with self.lock:
                        self.stats["return_check"] = ctrl.returning.report
                else:
                    finish = "stopped"
                    reason = "return incomplete"
        except Cancelled:
            finish = "stopped"
            reason = "cancelled"
        except Overload as ex:
            finish = "stopped"
            reason = str(ex)
            with self.lock:
                self.profile.fallback("runtime_budget")
        except Exception as ex:
            finish = "stopped"
            reason = str(ex) if type(ex) == RuntimeError and len(str(ex)) <= 50 else type(ex).__name__
        finally:
            try:
                if ctrl:
                    ctrl.close()
            except Overload:
                self.profile.fallback("visual timeout")
                finish, reason = "stopped", "visual timeout"
            try:
                if p:
                    p.lease = None
                    if not stop():
                        time.sleep(0.22)
                        vel = p.status()[2]["speed_m_s"]
                        verified = vel is not None and vel < 0.05
                    if not verified and finish == "completed":
                        finish, reason = "stopped", "velocity unverified"
            except Exception:
                if finish == "completed":
                    finish, reason = "stopped", "velocity unavailable"
            finally:
                try:
                    if p:
                        p.close()
                except Exception:
                    finish, reason = "stopped", "capture cleanup"
                finally:
                    if mutex:
                        mutex.close()
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
                    with self.lock:
                        self.stats.update(
                            state=finish,
                            reason=reason,
                            stationary_verified=verified,
                            actions=dict(counts),
                        )
                        if verified:
                            self.stats["speed_m_s"] = 0.0
                        if ages:
                            self.stats["presence_median_age_ms"] = round(float(np.median(ages)), 1)
                        if metrics:
                            self.stats["median_ms"] = dict(
                                zip(
                                    (
                                        "capture_to_dispatch"
                                        if goal != "observe"
                                        else "capture_to_decision",
                                        "logic",
                                        "perception",
                                    ),
                                    np.round(np.median(metrics, axis=0), 2).tolist(),
                                )
                            )
