"""Short-lived streaming OSC worker for roaming. No menus, no jumping, no sprint."""

import json, queue, socket, sys, threading, time
from pathlib import Path
import ctypes as C
import psutil
from app.brujula.instance_osc import input_port, packet

ROOT = Path(__file__).resolve().parent


def valid_order(order, now):
    if not isinstance(order, list) or len(order) != 3:
        return False
    f, r, t = order
    return (
        all(type(x) in (int, float) for x in order)
        and 0 <= f <= 0.78
        and abs(r) <= 0.56
        and 0 < t - now <= 0.245
    )


def main():
    source = json.loads(sys.stdin.readline())
    proc = psutil.Process(source["pid"])
    pin = json.loads((ROOT / "observer.local.json").read_text())
    port = pin["port"]
    args = proc.cmdline()
    if (
        proc.create_time() != source["birth"]
        or proc.exe().casefold() != pin["exe"].casefold()
        or "--no-vr" not in args
        or "--profile=" + str(pin["profile"]) not in args
        or not 1 <= source["seconds"] <= 150
    ):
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
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:

        def send(f, r):
            for axis, v in [("Vertical", f), ("LookHorizontal", r)]:
                s.sendto(packet(axis, v), ("127.0.0.1", port))

        end = time.monotonic() + source["seconds"]
        expiry = 0
        f = r = 0.0
        print("ready", flush=True)
        try:
            while time.monotonic() < end:
                if (
                    any(user.GetAsyncKeyState(k) & 0x8000 for k in (0x77, 0x13))
                    or (ROOT / "STOP.local.flag").exists()
                ):
                    break
                try:
                    order = q.get(timeout=0.012)
                except queue.Empty:
                    if expiry and time.monotonic() >= expiry:
                        if valid():
                            for _ in range(3):
                                send(0, 0)
                        expiry = 0
                    continue
                if order is None or order == "stop" or not valid():
                    break
                now = time.monotonic()
                if not valid_order(order, now) or now >= end:
                    break
                f, r, expiry = order
                send(f, r)
                print(time.perf_counter(), flush=True)
        finally:
            if valid():
                for _ in range(4):
                    send(0, 0)
                    time.sleep(0.012)
            print("released", flush=True)


if __name__ == "__main__":
    main()
