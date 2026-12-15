"""Single-process, private-room audio adapter. No recording or UI control."""

import math
import time
import json
import os
import sys
import threading
import psutil
import argparse
import sense
import numpy as np
from pathlib import Path
from pilot import Mutex, ROOT, bound, require, stop
import importlib.util
import sounddevice as sd

# Only load the bundled public Python modules. The optional directory holds
# wheels for a separate Windows environment, without routing helpers or UIA.
sys.path.insert(0, str(ROOT / "app"))
from brujula.gfn_audio_windows import BRIDGE
from brujula.local_audio_windows import inventory
from brujula.native_voice_windows import pair_from, default_endpoints
from brujula.native_voice_format import Formats
from brujula.native_voice import formats_aligned
from brujula.audio_io import AudioDiscontinuity


class SessionInspector:
    def __init__(self):
        import comtypes
        from pycaw.pycaw import AudioUtilities
        from pycaw.api.audiopolicy import IAudioSessionControl2
        from pycaw.utils import AudioSession

        self.com = comtypes
        self.utilities = AudioUtilities
        self.session_iid = IAudioSessionControl2
        self.session_type = AudioSession
        self.com.CoInitialize()

    def close(self):
        self.com.CoUninitialize()


def read_pair(i):
    pair = pair_from(i)
    formats = Formats()
    fmt = [formats.read(pair[n]["id"]) for n in (0, 1)]
    require(all(formats_aligned(fmt[0][k], fmt[1][k]) for k in ("mix", "device")), "format mismatch")
    return pair


def inspect_only():
    i = SessionInspector()
    try:
        prior = default_endpoints(i)
        pair = read_pair(i)
        live_sessions(i, pair)()
        print("virtual_pair_and_sessions_ok", default_endpoints(i) == prior)
    finally:
        i.close()


def live_sessions(inspector, pair):
    """Retain the five bound endpoint managers, enumerate their live sessions anew."""
    watched = []
    for d in inspector.utilities.GetAllDevices(device_state=1):
        name = d.FriendlyName or ""
        if d.id.lower() in (pair[0]["id"], pair[1]["id"]) or name.startswith(
            ("Voicemeeter VAIO3 Input (", "CABLE Output (", "CABLE Input (")
        ):
            watched.append(
                (
                    d.AudioSessionManager,
                    d.id.lower(),
                    name,
                    inspector.utilities.GetEndpointDataFlow(d.id, 1),
                )
            )
    require(len(watched) == 5, "ambiguous monitored endpoints")

    def read():
        rows = []
        for manager, key, name, flow in watched:
            sessions = manager.GetSessionEnumerator()
            for index in range(sessions.GetCount()):
                session = inspector.session_type(
                    sessions.GetSession(index).QueryInterface(inspector.session_iid)
                )
                if session.State != 1 or not session.ProcessId:
                    continue
                rows.append(
                    dict(
                        pid=session.ProcessId,
                        flow=flow,
                        endpoint=key,
                        device=name,
                        muted=bool(session.SimpleAudioVolume.GetMute()),
                    )
                )
        return rows

    return read


def stream_audio(module, pid, device, valid, check, seconds):
    """Keep WASAPI capture/render on a dedicated COM thread during endpoint scans."""
    import comtypes  # First import initializes COM on the calling thread.
    from brujula.process_loopback import ProcessLoopback

    cancel = threading.Event()
    deadline = time.monotonic() + seconds if seconds is not None else math.inf
    heartbeat = time.monotonic()
    failures = []
    reason = []

    def active():
        now = time.monotonic()
        if cancel.is_set():
            return False
        if now >= deadline:
            why = "time limit"
        elif now - heartbeat >= 3.5:
            why = "monitor timeout"
        elif not valid():
            why = "paused or client closed"
        else:
            return True
        if not reason:
            reason.append(why)
        cancel.set()
        return False

    def pump():
        initialized = False
        try:
            comtypes.CoInitializeEx(0)
            initialized = True
            cap = ProcessLoopback(module, pid, 48000, valid=active)
            try:
                with sd.RawOutputStream(
                    device=device, samplerate=48000, channels=2, dtype="int16", latency=0.06
                ) as out:
                    start = last = tick = time.perf_counter()
                    blocks = errors = underflows = 0
                    peak = gap = 0.0
                    while active():
                        try:
                            buf = cap.read()
                        except AudioDiscontinuity:
                            errors += 1
                            continue
                        if not buf:
                            time.sleep(0.002)
                            continue
                        x = np.frombuffer(buf, dtype="<i2")
                        peak = max(peak, float(np.max(np.abs(x.astype(np.int32)))) / 32768)
                        if not active():
                            break
                        underflows += int(out.write(np.repeat(x[:, None], 2, axis=1).tobytes()))
                        blocks += 1
                        now = time.perf_counter()
                        gap = max(gap, now - last)
                        last = now
                        if now - tick >= 2:
                            print(
                                "running",
                                blocks,
                                "elapsed",
                                round(now - start, 2),
                                "peak",
                                round(peak, 4),
                                "drops",
                                errors,
                                "underflows",
                                underflows,
                                "max_gap_ms",
                                round(gap * 1000),
                                flush=True,
                            )
                            tick = now
                            peak = gap = 0.0
                    out.abort()
            finally:
                cap.close()
        except Exception as ex:
            failures.append(ex)
        finally:
            cancel.set()
            if initialized:
                comtypes.CoUninitialize()

    worker = threading.Thread(target=pump, daemon=True)
    worker.start()
    try:
        while not cancel.wait(0.65) and active():
            t = time.perf_counter()
            check()
            delay = time.perf_counter() - t
            if delay > 0.3:
                print("slow monitor", round(delay, 3), flush=True)
            heartbeat = time.monotonic()
    finally:
        cancel.set()
        worker.join(timeout=3)
    require(not worker.is_alive(), "audio worker did not stop")
    if failures:
        raise failures[0]
    print("finished", reason, flush=True)


def run(seconds, connect, wait=0, receive_only=False):
    require(not receive_only or connect, "receive-only requires --connect")
    require(
        seconds is not None or (connect and receive_only and not wait),
        "call lifetime needs an active receive-only call",
    )
    cfg = json.loads(sense.PIN.read_text())
    local = json.loads((ROOT / "trial.local.json").read_text(encoding="utf-8-sig"))
    require(not stop(), "paused")
    ident = sense.process_for(cfg["port"], cfg["profile"], cfg["exe"])
    pid = ident[0]
    p = psutil.Process(pid)
    args = p.cmdline()
    log = Path(args[args.index("-logFile") + 1])
    room = bound(log, local["player"])

    def valid():
        return p.is_running() and p.create_time() == ident[1] and not stop()

    def auth():
        require(valid() and bound(log, local["player"]) == room, "room changed")
        dig, data = sense.unpack(sense.fetch(ident[2], "/avatar"))
        require(dig == cfg["avatar_sha256"], "avatar changed")
        return data.get("MuteSelf")

    i = SessionInspector()
    try:
        defaults = default_endpoints(i)
        pair = read_pair(i)
        spec = importlib.util.spec_from_file_location("sna_audio", BRIDGE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        focused = None

        def routing():
            rows = focused() if focused else inventory(i)
            game = [r for r in rows if r["pid"] == pid and not r["muted"]]
            require(
                any(
                    r["device"].startswith("Voicemeeter VAIO3 Input (") and r["flow"] == 0 for r in game
                ),
                "game playback",
            )
            require(
                any(r["device"].startswith("CABLE Output (") and r["flow"] == 1 for r in game),
                "game mic",
            )
            readers = [r for r in rows if r["flow"] == 1 and r["endpoint"] == pair[1]["id"]]
            require(
                all(psutil.Process(r["pid"]).name().lower() == "chatgpt.exe" for r in readers),
                "Steam mic in use",
            )
            require(
                not any(
                    r["flow"] == 1 and r["device"].startswith("CABLE Output (") and r["pid"] != pid
                    for r in rows
                ),
                "other cable reader",
            )
            senders = [r for r in rows if r["device"].startswith("CABLE Input (") and r["flow"] == 0]
            if receive_only:
                # Leave existing game mic and render sessions untouched. Isolate
                # only the return from the chosen VRChat process to this call.
                require(
                    not any(
                        r["flow"] == 0 and r["endpoint"] == pair[0]["id"] and r["pid"] != os.getpid()
                        for r in rows
                    ),
                    "Steam output in use",
                )
                # Ignore a separate render client only if explicitly allowed by the local installation.
                other = [r for r in senders if not any(r["pid"] == s["pid"] for s in readers)]
                allowed = {
                    os.path.normcase(str(Path(x).resolve()))
                    for x in local.get("allowed_cable_renderers", [])
                }
                require(
                    all(os.path.normcase(psutil.Process(r["pid"]).exe()) in allowed for r in other),
                    "unexpected cable sender",
                )
                senders = [r for r in senders if any(r["pid"] == s["pid"] for s in readers)]
            require(
                all(psutil.Process(r["pid"]).name().lower() == "chatgpt.exe" for r in senders),
                "other cable sender",
            )
            return rows, readers, senders

        if wait:
            require(connect, "wait requires --connect")
            deadline = time.monotonic() + wait
            print("waiting for native call", flush=True)
            while True:
                require(valid() and bound(log, local["player"]) == room, "stopped or room changed")
                rows, readers, senders = routing()
                if (
                    len(readers) == 1
                    and not readers[0]["muted"]
                    and any(r["pid"] == readers[0]["pid"] and r["flow"] == 0 for r in rows)
                ):
                    break
                if time.monotonic() >= deadline:
                    print("call timeout", flush=True)
                    return
                time.sleep(0.5)
        rows, readers, senders = routing()
        targets = [
            j
            for j, d in enumerate(sd.query_devices())
            if d["name"] == pair[0]["name"]
            and sd.query_hostapis()[d["hostapi"]]["name"] == "Windows WASAPI"
            and d["max_output_channels"] == 2
            and d["default_samplerate"] == 48000
        ]
        require(len(targets) == 1, "Steam output missing")
        print(
            "preflight",
            dict(muted=auth(), call_mic=bool(readers), call_output=bool(senders)),
            flush=True,
        )
        if connect:
            require(
                len(readers) == 1 and not readers[0]["muted"],
                "Select Steam Streaming Microphone in native call",
            )
            cp = psutil.Process(readers[0]["pid"])
            require(
                cp.name().lower() == "chatgpt.exe" and "openai.codex_" in cp.exe().lower(),
                "wrong capture client",
            )
            cable = [
                d.id.lower()
                for d in i.utilities.GetAllDevices(device_state=1)
                if d.FriendlyName.startswith("CABLE Input (")
            ]
            require(len(cable) == 1, "ambiguous endpoint")
            outputs = [r for r in rows if r["pid"] == cp.pid and r["flow"] == 0]
            require(len(outputs) == 1 and not outputs[0]["muted"], "no unique call render")
            require(outputs[0]["endpoint"] == cable[0], "select CABLE Input for call playback first")
            _, readers, senders = routing()
            require(len(senders) == 1 and senders[0]["pid"] == cp.pid, "no verified call output")
            require(auth() is False, "game mic muted")
        else:
            require(not readers and not senders, "test requires unused virtual pair")
        focused = live_sessions(i, pair)

        def check():
            muted = auth()
            rows, readers, senders = routing()
            if connect:
                require(
                    muted is False
                    and cp.is_running()
                    and len(readers) == len(senders) == 1
                    and readers[0]["pid"] == senders[0]["pid"] == cp.pid
                    and not readers[0]["muted"]
                    and not senders[0]["muted"],
                    "route changed or muted",
                )
            else:
                require(not readers, "new mic consumer")

        check()
        stream_audio(module, pid, targets[0], valid, check, seconds)
    finally:
        print("defaults_unchanged", defaults == default_endpoints(i), flush=True)
        i.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--connect", action="store_true")
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--wait", type=int, default=0)
    parser.add_argument("--receive-only", action="store_true")
    parser.add_argument(
        "--until-hangup",
        action="store_true",
        help="Only for an already active receive-only call. Stop when this call closes.",
    )
    parser.add_argument(
        "--inspect", action="store_true", help="Read device formats only. No stream is opened."
    )
    flags = parser.parse_args()
    if flags.inspect:
        inspect_only()
        raise SystemExit(0)
    lock = Mutex("Local\\Briana_NativeLocal_27541")
    try:
        run(
            None if flags.until_hangup else min(900, max(2, flags.seconds)),
            flags.connect,
            min(300, max(0, flags.wait)),
            flags.receive_only,
        )
    finally:
        lock.close()
