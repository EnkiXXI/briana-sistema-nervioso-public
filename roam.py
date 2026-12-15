"""Private desktop run. Route selection, body feedback and video run locally."""

import argparse, ctypes, json, math, os, re, subprocess, sys, threading, time
from app.brujula.pose_v2 import decode_v2
import numpy as np
import cv2
import sense
import http.client
from pilot import Pilot, Mutex, ROOT, bound, check_raw, angle, require, support, stop

clock = time.perf_counter
mono = time.monotonic


def occupants(p):
    require(bound(p.log, p.who) == p.room, "room changed")
    with p.log.open("rb") as f:
        f.seek(max(0, p.log.stat().st_size - 3000000))
        chunk = f.read().decode("utf8", "replace").rsplit("[Behaviour] Joining wrld_", 1)[-1]
    present = set()
    for kind, name in re.findall(r"\[Behaviour\] OnPlayer(Joined|Left) ([^\r\n]+)", chunk):
        if kind == "Joined":
            present.add(name)
        else:
            present.discard(name)
    require(any(name.split(" (usr_")[0].strip() == p.who for name in present), "local player absent")
    return frozenset(present)


def solo(p):
    require(len(occupants(p)) == 1, "room not solo")


class RoamingPilot(Pilot):
    """Keep one loopback connection and validate every fresh response as before."""

    channel = None

    def fetch_avatar(self):
        if self.channel is None:
            self.channel = http.client.HTTPConnection("127.0.0.1", self.ident[2], timeout=0.17)
        self.channel.request("GET", "/avatar", headers={"Connection": "keep-alive"})
        reply = self.channel.getresponse()
        require(reply.status == 200, "OSCQuery failure")
        data = reply.read(sense.LIMIT + 1)
        if reply.will_close:
            self.channel.close()
            self.channel = None
        require(len(data) <= sense.LIMIT, "response too large")
        return json.loads(data)

    def close(self):
        if self.channel:
            self.channel.close()
        super().close()


class Movie:
    def __init__(self, p, folder):
        self.p = p
        self.n = 0
        self.unique = 0
        self.error = None
        self.cancel = threading.Event()
        self.path = folder / "Recorrido.mp4"
        self.cmd = [
            os.environ.get("FFMPEG_EXE", "ffmpeg"),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            "1472x828",
            "-r",
            "30",
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p4",
            "-rc",
            "vbr",
            "-cq",
            "18",
            "-b:v",
            "9M",
            "-maxrate",
            "18M",
            "-bufsize",
            "20M",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(self.path),
        ]
        self.proc = subprocess.Popen(
            self.cmd, stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW
        )
        self.start = clock()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        previous = None
        try:
            while not self.cancel.wait(max(0, self.start + self.n / 30 - clock())):
                if stop():
                    break
                with self.p.cap.cv:
                    current = self.p.cap.latest
                    seq = self.p.cap.seq
                require(current and 0 <= mono() - current[1] < 0.28, "no current video")
                im = current[0]
                require(im.shape == (1032, 1920, 3), "unexpected capture")
                self.proc.stdin.write(np.ascontiguousarray(im[34:862, 216:1688]).data)
                self.n += 1
                if seq != previous:
                    self.unique += 1
                previous = seq
                require(clock() - self.start - self.n / 30 < 0.75, "encoder behind")
        except Exception as e:
            self.error = e
        finally:
            self.proc.stdin.close()

    def close(self):
        self.cancel.set()
        self.thread.join(4)
        require(not self.thread.is_alive() and self.proc.wait(10) == 0, "encoder failure")
        if self.error:
            raise self.error


def scene(im):
    # Grass, gravel and flower beds in this world. Prefer continuous, open ground.
    image = cv2.resize(im[530:856, 140:1780], (240, 96), interpolation=cv2.INTER_AREA)
    b, g, r = cv2.split(image.astype(np.float32))
    grass = (g > b + 9) & (g > r - 15) & (g > 47) & (r < 198)
    gravel = (r > b + 4) & (r > b + 0.9 * (g - b)) & (r < 205) & (g > 73) & (r - g < 38) & (g - b < 25)
    dark = (g < 48) & (r < 65)

    def sectors(m):
        return np.array([m[6:63, x : x + 40].mean() for x in range(0, 240, 40)])

    free = sectors(grass | gravel) - 1.5 * sectors(dark)
    path = sectors(gravel & ~grass)
    return free, path, float((grass | gravel)[56:, 86:154].mean())


class Navigator:
    def __init__(self):
        self.xy = np.zeros(2)
        self.points = []
        self.distance = self.last_choice = self.power = self.turn = 0.0
        self.last_yaw = self.target = self.old_v = None
        self.blocked = False
        self.clear = 0
        self.avoid_dir = 1
        self.last_ground = 0.0
        self.pivot_goal = 0.0
        self.last_hazard = -50.0
        self.pivot = 0.0
        self.last_change = -10.0

    def decide(self, obs, dt, elapsed):
        im, po, ts, d, raw = obs
        yaw = po["camera_yaw"]
        speed = d["speed_m_s"]
        require(
            speed is not None and speed < 2.3 and d["grounded"] and not d["contacts"],
            "unexpected motion or contact",
        )
        require(abs(po["pitch"]) < 14 and abs(angle(yaw - po["body_yaw"])) < 16, "orientation")
        require(0 <= mono() - ts < 0.155 and 0 < dt < 0.31, "stale sensor fusion")
        if self.last_yaw is not None:
            require(abs(angle(yaw - self.last_yaw)) < 22, "unexpected change")
            dx = 0.5 * (speed + self.old_v) * dt
            bearing = math.radians(self.last_yaw + 0.5 * angle(yaw - self.last_yaw))
            self.xy += dx * np.array([math.sin(bearing), math.cos(bearing)])
            self.distance += dx
        self.last_yaw = yaw
        self.old_v = speed
        if not self.points or np.linalg.norm(self.xy - self.points[-1]) > 0.8:
            self.points.append(self.xy.copy())
        limit = support(d)
        require(limit not in ("stance", "contact"), "unstable ground")
        if limit == "underfoot":
            require(elapsed - self.last_ground < 0.65, "no stable floor")
            self.power = self.turn = 0.0
            return 0.0, 0.0, "verify_floor"
        self.last_ground = elapsed
        try:
            check_raw(raw, d)
        except (RuntimeError, KeyError):
            limit = "uncertain"
        free, road, near = scene(im)
        rays = d["ray_length_m"]
        if (
            min(
                [
                    rays[k]
                    for k in ("Front", "FrontLow", "FrontLeft", "FrontRight")
                    if rays[k] is not None
                ]
                + [99]
            )
            < 2.05
        ):
            limit = "obstacle"
        if near < 0.32 or free[2:4].mean() < 0.16:
            limit = limit or "surface"
        if limit:
            if not self.blocked:
                left = (rays["FrontLeft"] or 10) + free[:2].mean()
                right = (rays["FrontRight"] or 10) + free[-2:].mean()
                self.avoid_dir = 1 if right >= left else -1
                self.pivot_goal = (
                    52
                    if elapsed - self.last_hazard < 3 or limit in ("obstacle", "uncertain", "surface")
                    else 0.0
                )
                self.last_hazard = elapsed
                self.pivot = yaw
                self.last_change = elapsed
            self.blocked = True
            self.clear = 0
        elif self.blocked:
            self.clear += 1
        if self.blocked:
            require(elapsed - self.last_change < 8, "no safe route")
            if limit and elapsed - self.last_change > 0.24:
                self.pivot_goal = max(self.pivot_goal, 38.0)
            if self.clear < 3 or abs(angle(yaw - self.pivot)) < self.pivot_goal:
                self.power = 0.0
                self.turn = (
                    self.avoid_dir * 0.56 if speed < 0.15 and (limit or self.pivot_goal > 0) else 0.0
                )
                return self.power, self.turn, limit or "reorient"
            self.blocked = False
            self.target = yaw
            self.last_choice = self.distance - 4.0
        # Replan ahead of the current location. Short horizon keeps the route local.
        if self.target is None or self.distance - self.last_choice >= 7.5:
            offsets = np.array([-52, -32, -11, 11, 32, 52])
            headings = np.radians(offsets + yaw)
            endpoints = self.xy + 7 * np.stack((np.sin(headings), np.cos(headings)), axis=-1)
            gap = np.linalg.norm(endpoints[:, None, :] - np.array(self.points), axis=2).min(axis=1)
            # Penalize revisits and encourage a change of direction on an open plain.
            rating = 0.64 * free + road * 0.6 + 0.20 * gap
            rating += np.array([0.08, 0.15, 0, 0, 0.15, 0.08])
            if len(self.points) > 26:
                rating -= 0.115 * np.linalg.norm(endpoints, axis=1)
            idx = int(np.argmax(rating))
            self.target = yaw + float(offsets[idx])
            self.last_choice = self.distance
        delta = angle(self.target - yaw)
        desired = math.copysign(min(0.56, 0.514 + 0.002 * abs(delta)), delta) if abs(delta) > 4 else 0.0
        self.turn = desired
        if abs(self.turn) < 0.055:
            self.turn = 0.0
        aim = 0.765 if abs(delta) < 21 else 0.55
        if elapsed < 0.35:
            aim = 0.0
        self.power = min(aim, self.power + dt * 1.8)
        return self.power, self.turn, "curve" if abs(delta) > 4 else "walk"


def transitional(d, raw, previous):
    # Native hit still present, sampled hit present too. Only wait for phase
    # agreement on a small discrepancy within a previously verified flat patch.
    # No new movement order while waiting. A missing hit cancels immediately.
    if not previous or support(d) != "ledge_or_slope" or d["contacts"]:
        return False
    rays = d["ray_length_m"]
    if rays["AheadFloor"] is not None or not 1.62 < previous < 2.02:
        return False
    try:
        check_raw(raw, d)
        if any(
            rays[k] != None and rays[k] < 2.05 for k in ("Front", "FrontLow", "FrontLeft", "FrontRight")
        ):
            return False
        head = "SNA_Space_AheadFloor_"
        pkt = sense.decode_packet(raw[head + "Packet"])
        return (
            raw[head + "Hit"] is True
            and pkt["hit"] is True
            and abs(raw[head + "Ratio"] - pkt["ratio"]) < 0.008
            and abs(raw[head + "Distance"] - previous) < 0.05
        )
    except (KeyError, TypeError, RuntimeError):
        return False


def live(p, seconds, record, armed, folder, *, controller=None, event=None, log=print):
    require(not record or (controller is None and folder is not None), "standalone recording only")
    guard = controller.guard if controller is not None else solo
    guard(p)
    first = p.observe()
    if controller is not None:
        controller.prime(first)
    del first
    nav = controller if controller is not None else Navigator()
    worker = movie = lock = None
    rows = []
    reason = "duration"
    try:
        if armed:
            lock = Mutex("Local\\BrianaGFNVirtualPad")
            worker = subprocess.Popen(
                [sys.executable, "-B", str(ROOT / "roam_motor.py")],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

            def send(v):
                worker.stdin.write(json.dumps(v) + "\n")
                worker.stdin.flush()

            send(dict(pid=p.ident[0], birth=p.ident[1], seconds=seconds + 6))
            require(worker.stdout.readline().strip() == "ready", "motor unavailable")
        t0, prev, state, _ = p.status()
        require(state["speed_m_s"] < 0.05, "already moving")
        p.frame()
        guard(p)
        if record:
            movie = Movie(p, folder)
        start = last = clock()
        last_move = start
        last_floor = None
        rechecked = 0
        while clock() - start < seconds:
            if movie and movie.error:
                raise movie.error
            # Wait for a new phase *before* selecting the latest WGC image.
            t, n, status, raw = p.status()
            if n == prev:
                require(mono() - t0 < 0.26, "frozen sensor")
                time.sleep(0.009)
                continue
            # Native ray values can update just before the phase packet.
            # Only act on a coherent reading, including during transitions.
            retry = clock() + 0.102
            waiting = False
            while transitional(status, raw, last_floor) and clock() < retry:
                waiting = True
                t, n, status, raw = p.status()
            if waiting and not support(status):
                rechecked += 1
            last_floor = status["ray_length_m"]["AheadFloor"] if not support(status) else None
            sense.verify((prev, t0), (n, t))
            prev = n
            t0 = t
            while True:
                im, ts = p.cap.read(0.18)
                pose = decode_v2(im, "v2_5x72")
                require(pose.get("valid") and pose.get("camera_yaw") is not None, "pose unavailable")
                if pose["tick"] != p.last_tick:
                    p.last_tick = pose["tick"]
                    break
                require(mono() - t < 0.14, "nonadvancing camera")

            require(im.shape == (1032, 1920, 3) and abs(t - ts) < 0.155, "body/image skew")
            now = clock()
            dt = now - last
            last = now
            f, r, mode = nav.decide((im, pose, ts, status, raw), dt, now - start)
            guard(p)
            p.check()
            if armed and f > 0.45 and status["speed_m_s"] < 0.09:
                require(now - last_move < 1.2, "stuck")
            else:
                last_move = now
            if now - start > seconds - 0.65:
                f = min(f, max(0, (seconds - 0.22 - (now - start)) * 1.6))
                r = 0.0
                mode = "finish"
            age = mono() - ts
            lag = mono() - t
            require(0 <= age < 0.16 and 0 <= lag < 0.17, "decision too late")
            ready = clock()
            if worker:
                send([f, r, min(mono() + 0.218, ts + 0.27, t + 0.27)])
                ack = float(worker.stdout.readline())
            else:
                ack = ready
            rows.append(
                dict(
                    s=round(now - start, 4),
                    x=round(nav.xy[0], 3),
                    z=round(nav.xy[1], 3),
                    floor=status["ray_length_m"]["Floor"],
                    ahead=status["ray_length_m"]["AheadFloor"],
                    distance=round(nav.distance, 3),
                    yaw=round(pose["camera_yaw"], 2),
                    speed=status["speed_m_s"],
                    state=mode,
                    forward=round(f, 3),
                    turn=round(r, 3),
                    dt=round(dt * 1000, 2),
                    capture_ms=round((age + ack - ready) * 1000, 2),
                    body_ms=round((lag + ack - ready) * 1000, 2),
                    logic_ms=round((ready - now) * 1000, 2),
                    osc_ms=round((ack - ready) * 1000, 2),
                )
            )
            if event is not None:
                event(rows[-1])
            if controller is not None and controller.done:
                require(f == r == 0, "unexpected completion")
                reason = "goal"
                break
            if len(rows) == 1 or rows[-2]["state"] != mode or len(rows) % 60 == 0:
                log(
                    round(now - start, 1),
                    mode,
                    round(nav.distance, 1),
                    round(pose["camera_yaw"]),
                    status["speed_m_s"],
                    flush=True,
                )
    except BaseException as e:
        reason = str(e)
        raise
    finally:
        try:
            if worker:
                if worker.poll() is None:
                    try:
                        send("stop")
                    except BrokenPipeError:
                        pass
                worker.stdin.close()
                worker.wait(3)
            if lock:
                lock.close()
        finally:
            if movie:
                time.sleep(0.35)
                movie.close()
            result = dict(
                resynced=locals().get("rechecked", 0),
                reason=reason,
                armed=armed,
                frames=movie.n if movie else 0,
                fresh=movie.unique if movie else 0,
                rows=rows,
            )
            if folder is not None:
                (folder / "ruta.json").write_text(json.dumps(result, indent=1))
            if rows:
                log(
                    "median/p95 ms",
                    {
                        k: np.round(np.percentile([v[k] for v in rows], [50, 95]), 1).tolist()
                        for k in ("dt", "capture_ms", "body_ms", "logic_ms", "osc_ms")
                    },
                )
            log(
                "resynced",
                result["resynced"],
                "reason",
                reason,
                "distance",
                round(nav.distance, 2),
                "frames",
                result["frames"],
                result["fresh"],
            )
        if armed and not stop():
            time.sleep(0.23)
            final_speed = p.status()[2]["speed_m_s"]
            log("final speed", final_speed)
            require(final_speed is not None and final_speed < 0.05, "stop not verified")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, choices=range(3, 141), default=12)
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    cv2.setNumThreads(2)
    folder = ROOT / "evidence" / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=False)
    print(folder, flush=True)
    m = Mutex("Local\\BrianaSNAObserverMotor")
    p = None
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000002)
        p = RoamingPilot()
        live(p, args.seconds, args.record, args.arm, folder)
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        if p:
            p.close()
        m.close()
