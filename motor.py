"""Independent OSC pulse worker. Lease expires even if capture or main loop stalls."""

import ctypes as C
import json, threading, socket, time, sys, queue
from pathlib import Path
import psutil
from app.brujula.instance_osc import input_port, packet

ROOT = Path(__file__).resolve().parent


def main():
    source = json.loads(sys.stdin.readline())
    proc = psutil.Process(source["pid"])
    pin = json.loads((ROOT / "observer.local.json").read_text())
    port = pin["port"]
    if proc.create_time() != source["birth"] or proc.exe().casefold() != pin["exe"].casefold():
        return
    args = proc.cmdline()
    if "--no-vr" not in args or "--profile=" + str(pin["profile"]) not in args:
        return

    def valid():
        if not proc.is_running() or proc.create_time() != source["birth"]:
            return False
        rows = [
            dict(pid=c.pid, ip=c.laddr.ip, port=c.laddr.port)
            for c in psutil.net_connections(kind="udp")
            if c.laddr and c.laddr.port == port
        ]
        return input_port(args, rows, proc.pid) == port

    if not valid():
        return
    user = C.WinDLL("user32")
    q = queue.Queue()

    def read():
        try:
            for line in sys.stdin:
                q.put(json.loads(line))
        finally:
            q.put(None)

    threading.Thread(target=read, daemon=True).start()
    print("ready", flush=True)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        while True:
            request = q.get()
            if request is None:
                return
            sprint = len(request) == 4 and request[3] == "run" and request[0] == "Vertical"
            lift = len(request) == 4 and request[3] == "wing" and request[0] == "Jump"
            if len(request) != 3 and not (sprint or lift):
                return
            axis, value, until = request[:3]
            if lift and (value != 1 or until - time.monotonic() > 0.13):
                return
            if not lift and (
                axis not in ("Vertical", "LookHorizontal", "LookVertical")
                or not 0 < abs(value) <= 0.8
                or (axis == "Vertical" and value < 0)
            ):
                return
            if axis == "LookVertical" and (abs(value) > 0.6 or until - time.monotonic() > 0.21):
                return
            if not 0 < until - time.monotonic() <= 0.43 or not valid():
                return

            def send(v):
                s.sendto(packet(axis, float(v), lift), ("127.0.0.1", port))

            stopped = False
            limit = time.monotonic() + (3.75 if sprint else 2.25)
            run_end = time.monotonic() + 1.4
            running = False
            try:
                while time.monotonic() < until and proc.is_running():
                    if (
                        any(user.GetAsyncKeyState(k) & 0x8000 for k in (0x77, 0x13))
                        or (ROOT / "STOP.local.flag").exists()
                    ):
                        break
                    if sprint and time.monotonic() < run_end:
                        running = True
                        s.sendto(packet("Run", 1, True), ("127.0.0.1", port))
                    elif running:
                        for _ in range(3):
                            s.sendto(packet("Run", 0, True), ("127.0.0.1", port))
                        running = False
                    send(0.95 if running else value)
                    try:
                        request = q.get(timeout=0.019)
                        if request is None:
                            return
                        if request == "stop":
                            stopped = True
                            break
                        if (
                            axis == "Vertical"
                            and isinstance(request, dict)
                            and set(request) in ({"renew", "until"}, {"renew", "until", "run"})
                        ):
                            now = time.monotonic()
                            if not (
                                now < until
                                and 0 < request["renew"] <= 0.8
                                and 0 < request["until"] - now <= 0.32
                            ):
                                break
                            if not valid() or time.monotonic() >= until:
                                break
                            if request.get("run") is not True:
                                run_end = 0.0
                            value = request["renew"]
                            until = min(limit, request["until"])
                            continue
                        return
                    except queue.Empty:
                        pass
            finally:
                if valid():
                    for _ in range(3):
                        send(0)
                        if sprint:
                            s.sendto(packet("Run", 0, True), ("127.0.0.1", port))
                        time.sleep(0.012)
            print("released", flush=True)
            if not stopped:
                while True:
                    late = q.get()
                    if late == "stop":
                        break
                    if not isinstance(late, dict) or "renew" not in late:
                        return


if __name__ == "__main__":
    main()
