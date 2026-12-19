"""SNA read-only bridge. No input injection, screenshots, credentials or UDP binding."""

import argparse
import continuidad
import hashlib
import http.client
import json
import math
from pathlib import Path
import socket
import sys
import time

from app.brujula.body_link import Contract, decode_value
from app.brujula.spatial_receiver import RANGES
from app.brujula.spatial_packet import decode_packet

CONTRACT = Contract()
PIN = Path(__file__).with_name("observer.local.json")
TOOL = "sna_sense"
LIMIT = 2_000_000


class Unavailable(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Unavailable(reason)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def fetch(port, path):
    # No proxies, redirects or address supplied by a tool call.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.6)
    try:
        conn.request("GET", path)
        reply = conn.getresponse()
        require(reply.status == 200, "query_failed")
        data = reply.read(LIMIT + 1)
        require(len(data) <= LIMIT, "oversize")
        return json.loads(data)
    finally:
        conn.close()


def unpack(tree):
    root = tree["CONTENTS"]
    avatar = root["change"]["VALUE"][0]
    require(isinstance(avatar, str) and avatar.startswith("avtr_"), "unknown_avatar")
    params = {}
    stack = [root["parameters"]]
    while stack:
        node = stack.pop()
        if "CONTENTS" in node:
            stack.extend(node["CONTENTS"].values())
        elif node.get("VALUE"):
            key = node["FULL_PATH"].removeprefix("/avatar/parameters/")
            params[key] = node["VALUE"][0]
    return hashlib.sha256(avatar.encode()).hexdigest(), params


def process_for(port, profile, exe):
    import psutil

    matches = []
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower() != "vrchat.exe":
            continue
        try:
            args = proc.cmdline()
            if proc.exe().casefold() != exe.casefold() or "--no-vr" not in args:
                continue
            if [a for a in args if a.startswith("--profile=")] != [f"--profile={profile}"]:
                continue
            osc = [a for a in args if a.startswith("--osc=")]
            if len(osc) != 1 or not osc[0].startswith(f"--osc={port}:127.0.0.1:"):
                continue
            rows = proc.net_connections(kind="inet")
            if not any(c.type == socket.SOCK_DGRAM and c.laddr.port == port for c in rows):
                continue
            listeners = [
                c.laddr.port for c in rows if c.status == "LISTEN" and c.laddr.ip == "127.0.0.1"
            ]
            for listener in listeners:
                try:
                    host = fetch(listener, "/?HOST_INFO")
                    if host.get("OSC_PORT") == port and host.get("OSC_TRANSPORT") == "UDP":
                        matches.append((proc.pid, proc.create_time(), listener))
                except (OSError, ValueError, http.client.HTTPException):
                    continue
        except (psutil.Error, OSError):
            continue
    require(len(matches) == 1, "no_unique_desktop_client")
    return matches[0]


def decode(params):
    values, phases = {}, set()
    for key, field in CONTRACT.by_id.items():
        sample = decode_value(params.get(field["packet"]))
        require(sample is not None, "invalid_body_packet")
        phase, ratio = sample
        phases.add(phase)
        values[key] = CONTRACT.value(key, ratio)
    require(values["Contract"] == CONTRACT.control["contract_value"], "wrong_contract")
    rays = {}
    for name in RANGES:
        prefix = "SNA_Space_" + name + "_"
        sample = decode_packet(params.get(prefix + "Packet"))
        require(sample is not None, "invalid_ray_packet")
        phases.add(sample["frame"])
        ratio, distance = params.get(prefix + "Ratio"), params.get(prefix + "Distance")
        hit = params.get(prefix + "Hit")
        # These native values and the animation sampler can be from different ticks.
        # Never promote a miss, an end-of-range reading or a disagreement to free space.
        ok = (
            hit is True
            and sample["hit"] is True
            and number(ratio)
            and 0 <= ratio < 1
            and abs(sample["ratio"] - ratio) < 0.002
            and number(distance)
            and distance >= 0
        )
        rays[name] = round(distance, 4) if ok else None
    require(len(phases) == 1, "mixed_phases")
    contacts = [
        CONTRACT.by_id[key]["states"][0]["layer"].split()[-1]
        for key in CONTRACT.touch_ids
        if values[key]
    ]
    speed = params.get("VelocityMagnitude")
    eye = params.get("EyeHeightAsMeters")
    grounded = params.get("Grounded")
    return phases.pop(), dict(
        contacts=contacts,
        grip={k[2:]: bool(values[k]) for k in CONTRACT.group_fields["grip"] if not k.startswith("G_V")},
        wings=dict(
            mode=int(values["W_B0"] + 2 * values["W_B1"]),
            prepared=bool(values["W_Prepared"]),
            armed=bool(values["W_Armed"] and not values["W_Grip"]),
        ),
        grounded=grounded if type(grounded) is bool else None,
        speed_m_s=round(speed, 3) if number(speed) and speed >= 0 else None,
        eye_height_m=round(eye, 3) if number(eye) and eye > 0 else None,
        ray_length_m=rays,
        transport_mode=int(values["Mode"]),
        motor_authority=False,
        route_verified=False,
    )


def verify(first, second):
    before, start = first
    current, end = second
    require(0 < end - start <= 0.35, "sampling_gap")
    require(0 < (current - before) % 16 < 8, "no_fresh_phase")


def sample(cfg, discover=process_for, get=fetch):
    args = (cfg["port"], cfg["profile"], cfg["exe"])
    ident = discover(*args)
    first = None
    deadline = time.monotonic() + 0.75
    last = "no_complete_frame"
    while time.monotonic() < deadline:
        stamp = time.monotonic()
        digest, params = unpack(get(ident[2], "/avatar"))
        require(digest == cfg["avatar_sha256"], "avatar_changed")
        try:
            phase, result = decode(params)
            if first is None:
                first = phase, stamp
            else:
                verify(first, (phase, stamp))
                break
        except Unavailable as exc:
            last = str(exc)
        time.sleep(0.056)
    else:
        raise Unavailable(last)
    require(ident == discover(*args), "process_changed")
    age = time.monotonic() - stamp
    require(age < 0.25, "slow_query")
    return dict(
        live=True,
        sampled_unix_ms=round(time.time() * 1000),
        read_ms=round(age * 1000),
        phase=phase,
        **result,
    )


def observe():
    try:
        return sample(json.loads(PIN.read_text(encoding="utf8")))
    except Unavailable as exc:
        reason = str(exc)
    except Exception as exc:
        reason = type(exc).__name__
    return dict(live=False, reason=reason, motor_authority=False)


def rpc(method, p):
    if method == "initialize":
        return dict(
            protocolVersion=p.get("protocolVersion", "2025-03-26"),
            capabilities={"tools": {}},
            serverInfo=dict(name="sna-observer", version="0.2.0"),
        )
    if method == "ping":
        return {}
    if method == "tools/list":
        return {
            "tools": [
                dict(
                    name=TOOL,
                    description="Instantánea corporal local. Un rayo nulo no demuestra paso libre. No identifica personas ni concede movimiento. Volver a consultar tras actuar.",
                    inputSchema=dict(type="object", properties={}, additionalProperties=False),
                    annotations=dict(
                        readOnlyHint=True,
                        destructiveHint=False,
                        idempotentHint=True,
                        openWorldHint=False,
                    ),
                ),
                continuidad.tool()
            ]
        }
    if method == "tools/call" and p.get("name") == "sna_guide":
        args = p.get("arguments", {})
        if not isinstance(args, dict) or args.keys() - {"actividad"} or ("actividad" in args and args["actividad"] is None):
            raise ValueError("unsupported")
        result = continuidad.guide(args.get("actividad"))
        return dict(content=[dict(type="text", text=json.dumps(result, allow_nan=False))])
    if method == "tools/call" and p.get("name") == TOOL and p.get("arguments", {}) == {}:
        return dict(content=[dict(type="text", text=json.dumps(observe(), allow_nan=False))])
    raise ValueError("unsupported")


def serve():
    for line in sys.stdin:
        request = {}
        try:
            if len(line) > 65536:
                break
            request = json.loads(line)
            if not isinstance(request, dict) or "id" not in request:
                continue
            response = {"result": rpc(request["method"], request.get("params") or {})}
        except Exception:
            response = {"error": dict(code=-32602, message="Unsupported request")}
        print(json.dumps(dict(jsonrpc="2.0", id=request.get("id"), **response)), flush=True)


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--bind", metavar="VRCHAT_EXE")
    modes.add_argument("--once", action="store_true")
    parser.add_argument("--profile", type=int)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.bind:
        if args.profile is None or not args.port or not 1024 <= args.port <= 65535:
            parser.error("Specify --profile and --port")
        cfg = dict(port=args.port, profile=args.profile, exe=str(Path(args.bind).resolve(strict=True)))
        proc = process_for(cfg["port"], cfg["profile"], cfg["exe"])
        cfg["avatar_sha256"], _ = unpack(fetch(proc[2], "/avatar"))
        result = sample(cfg)
        tmp = PIN.with_suffix(".local.tmp")
        tmp.write_text(json.dumps(cfg), encoding="utf8")
        tmp.replace(PIN)
        print(json.dumps(result))
    elif args.once:
        print(json.dumps(observe()))
    else:
        serve()


if __name__ == "__main__":
    main()
