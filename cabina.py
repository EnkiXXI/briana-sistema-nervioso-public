"""Test-session MCP server. Explicit local time-limited arming, no OS control."""

import base64, contextlib, io, secrets
from explore import evaluate
from supervisor import Supervisor, GOALS
from reflex import PREFERENCES
import time
import json
import re
import sys
import argparse
import sense
import cv2
from pilot import Mutex, Pilot, ROOT, angle, require, stop, support

TOKEN = ROOT / "arm.local.json"


def grant(seconds, approach=False, autonomy=False, profile="auto"):
    require(1 <= seconds <= 600, "duration")
    require(not stop(), "paused")
    p = Pilot()
    try:
        p.observe()
        obj = dict(
            until=time.time() + seconds,
            binding=list(p.ident),
            room=p.room,
            nonce=secrets.token_hex(12),
            approach=approach,
            autonomy=autonomy,
            profile=profile,
        )
        TOKEN.write_text(json.dumps(obj))
    finally:
        p.close()


def read_grant():
    if TOKEN.exists():
        token = json.loads(TOKEN.read_text())
        if 0 < token["until"] - time.time() <= 600:
            return token
    return None


def spec(name, desc, attrs=None):
    return dict(
        name=name,
        description=desc,
        inputSchema=dict(
            type="object", properties=attrs or {}, additionalProperties=False, required=list(attrs or {})
        ),
        annotations=dict(
            readOnlyHint=(not attrs and name != "sna_stop") or name == "sna_wait",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        ),
    )


CHOICES = ("step", "turn_left", "turn_right", "look_up", "look_down", "approach")
TOOLS = [
    spec("sna_profile", "Mide recursos y latencia de la visión local sin mover el avatar."),
    spec(
        "sna_goal",
        "Objetivo local temporal en sala privada. Requiere permiso de autonomía. Consulta el resultado en sna_state.",
        dict(
            goal=dict(type="string", enum=list(GOALS)),
            seconds=dict(type="integer", minimum=3, maximum=120),
            request_id=dict(type="string", pattern="^[a-zA-Z0-9_-]{1,60}$"),
        ),
    ),
    spec(
        "sna_wait",
        "Espera hasta 20 segundos al resultado local. No devuelve capturas ni inicia acciones.",
        dict(seconds=dict(type="integer", minimum=0, maximum=20)),
    ),
    spec(
        "sna_state", "Resumen del objetivo, estado, rendimiento y eventos recientes. No envía imágenes."
    ),
    spec("sna_stop", "Cancela el objetivo local de esta sesión y comprueba la detención."),
    spec("sna_sense", "Estado corporal reciente, sin imagen."),
    spec(
        "sna_view",
        "Vista de la ventana del avatar en instancia privada y estado. No identifica al interlocutor.",
    ),
    spec(
        "sna_pulse",
        "Acción acotada con vista reciente y permiso temporal. El mismo id consulta el recibo. approach exige permiso local extra y un avatar de frente ya centrado. No corre.",
        dict(
            request_id=dict(type="string", pattern="^[a-zA-Z0-9_-]{1,60}$"),
            action=dict(type="string", enum=list(CHOICES)),
            view_id=dict(type="string"),
        ),
    ),
]


class Session:
    def __init__(self):
        self.last = None
        self.results = {}
        self.grant = read_grant()
        self.supervisor = Supervisor((self.grant or {}).get("profile", "auto"))
        self.deadline = time.monotonic() + max(0, self.grant["until"] - time.time()) if self.grant else 0

    def run(self, name, args):
        require(isinstance(args, dict), "arguments")
        if name == "sna_wait" and set(args) == {"seconds"}:
            return self.supervisor.wait(args["seconds"]), None
        if name == "sna_state" and not args:
            return self.supervisor.status(), None
        if name == "sna_stop" and not args:
            self.last = None
            return self.supervisor.halt(), None
        if name == "sna_profile" and not args:
            return self.supervisor.inspect(), None
        if name == "sna_goal":
            require(set(args) == {"goal", "seconds", "request_id"}, "arguments")

            def lease():
                require(
                    not stop()
                    and self.grant
                    and read_grant() == self.grant
                    and time.monotonic() + 0.45 < self.deadline,
                    "paused or expired",
                )

            self.last = None
            return self.supervisor.start(
                args["goal"], args["seconds"], args["request_id"], self.grant, lease
            ), None
        if name == "sna_sense" and not args:
            return sense.observe(), None
        if name == "sna_pulse":
            require(not self.supervisor.busy(), "goal active")
            require(set(args) == {"action", "request_id", "view_id"}, "arguments")
            key = args["request_id"]
            action = args["action"]
            require(re.fullmatch("[A-Za-z0-9_-]{1,60}", key) and action in CHOICES, "arguments")
            if key in self.results:
                old, result = self.results[key]
                require(old == args, "id in use")
                return dict(result, replayed=True), None
            require(
                self.grant and read_grant() == self.grant and time.monotonic() < self.deadline,
                "not armed",
            )
            if action == "approach":
                require(self.grant.get("approach") is True, "approach not enabled")
            prior = self.last
            self.last = None
            require(
                prior and prior[0] == args["view_id"] and 0 <= time.monotonic() - prior[1] < 8,
                "fresh view required",
            )
            self.results[key] = (args, dict(state="not_confirmed"))
        else:
            require(name == "sna_view" and not args, "not supported")
        mutex = Mutex("Local\\BrianaSNAObserverMotor")
        p = None
        try:
            p = Pilot()
            if name == "sna_pulse":
                p.prepare()
            obs = p.observe()
            im, po, ts, data, raw = obs
            if name == "sna_view":
                token = secrets.token_hex(12)
                self.last = (token, ts, po["camera_yaw"], p.room, p.ident)
                result = dict(
                    view_id=token,
                    camera_yaw=po["camera_yaw"],
                    pitch=po["pitch"],
                    state=data,
                    requires_local_grant=True,
                    ground=evaluate(obs),
                )
                jpg = cv2.imencode(".jpg", cv2.resize(im, (960, 516)), [cv2.IMWRITE_JPEG_QUALITY, 82])[1]
                return result, base64.b64encode(jpg).decode()
            require(
                self.grant["room"] == p.room == prior[3]
                and tuple(self.grant["binding"]) == p.ident == prior[4],
                "source changed",
            )
            require(
                abs(angle(po["camera_yaw"] - prior[2])) < 5 and time.monotonic() - prior[1] < 8,
                "changed",
            )
            require(time.monotonic() + 0.6 < self.deadline and read_grant() == self.grant, "expired")

            def lease():
                require(
                    time.monotonic() + 0.45 < self.deadline and read_grant() == self.grant, "expired"
                )

            p.lease = lease
            if action == "step":
                require(not evaluate(obs)["blocked"], "floor or surface")
                report = p.pulse("Vertical", 0.56, 0.27, obs)
            elif action in ("look_up", "look_down"):
                report = p.pulse("LookVertical", 0.45 if action == "look_up" else -0.45, 0.085, obs)
            elif action == "approach":
                from close_in import continuous, plan, Front

                require(time.monotonic() + 5 < self.deadline, "expired")
                require(im.shape[:2] == (1032, 1920) and not support(data), "view or floor")
                front = Front()
                anchor = front.estimate(im[170:885, 578:1342])
                require(
                    plan(anchor)[0] == "forward" and time.monotonic() - ts < 0.25, "uncertain target"
                )
                report = continuous(p, front, False, anchor)
            else:
                report = p.pulse("LookHorizontal", 0.75 if action == "turn_right" else -0.75, 0.14, obs)
            receipt = dict(state="observed", request_id=key, report=report)
            self.results[key] = (args, receipt)
            return receipt, None
        finally:
            if p:
                p.close()
            mutex.close()

    def handle(self, method, params):
        if method == "initialize":
            init = sense.rpc(method, params)
            init["serverInfo"]["name"] = "sna-private-trial"
            return init
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "ping":
            return {}
        require(method == "tools/call", "unsupported")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                r, pic = self.run(params["name"], params.get("arguments", {}))
            blocks = [dict(type="text", text=json.dumps(r, allow_nan=False))]
            if pic:
                blocks.append(dict(type="image", mimeType="image/jpeg", data=pic))
            return dict(content=blocks)
        except Exception as e:
            msg = str(e) if type(e) == RuntimeError and len(str(e)) < 55 else type(e).__name__
            return dict(
                content=[dict(type="text", text=json.dumps(dict(confirmed=False, reason=msg)))],
                isError=True,
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--grant-seconds", type=int)
    parser.add_argument("--allow-approach", action="store_true")
    parser.add_argument("--allow-autonomy", action="store_true")
    parser.add_argument("--profile", choices=PREFERENCES, default="auto")
    args = parser.parse_args()
    if args.grant_seconds is not None:
        return grant(args.grant_seconds, args.allow_approach, args.allow_autonomy, args.profile)
    client = Session()
    try:
        for line in sys.stdin:
            if len(line) > 65536:
                return
            try:
                req = json.loads(line)
            except ValueError:
                continue
            if not isinstance(req, dict):
                continue
            if "id" not in req:
                continue
            try:
                out = dict(result=client.handle(req["method"], req.get("params") or {}))
            except Exception:
                out = dict(error=dict(code=-32601, message="unsupported"))
            print(json.dumps(dict(out, jsonrpc="2.0", id=req["id"])), flush=True)
    finally:
        client.supervisor.halt()


if __name__ == "__main__":
    main()
