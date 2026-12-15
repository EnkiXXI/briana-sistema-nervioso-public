"""Run one private goal without a Codex session, prompts, shared grant or media files."""

import argparse
import json
import time
from pilot import Pilot, require, stop
from reflex import PREFERENCES
from supervisor import GOALS, Supervisor
from cabina import read_grant


def run(goal, seconds, mode, arm):
    require(goal == "observe" or arm, "movement not authorized")
    require(3 <= seconds <= 120 and (goal != "excursion" or seconds >= 36), "invalid duration")
    supervisor = Supervisor(mode)
    info = supervisor.inspect()
    if info["mode"] != "local":
        return {
            "started": False,
            "profile": info,
            "next": "sna_view" if info["mode"] == "codex" else "hold",
        }
    require(not stop() and not read_grant(), "paused or another session armed")
    p = Pilot()
    try:
        p.observe()
        budget = seconds + 8
        deadline = time.monotonic() + budget
        authorization = dict(
            until=time.time() + budget, binding=list(p.ident), room=p.room, autonomy=True
        )
    finally:
        p.close()

    def lease():
        require(
            not stop() and not read_grant() and time.monotonic() < deadline - 0.45, "revoked or expired"
        )

    try:
        supervisor.start(goal, seconds, "local", authorization, lease)
        while supervisor.busy():
            supervisor.wait(1)
        return dict(profile=info, **supervisor.status())
    finally:
        supervisor.halt()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--goal", choices=GOALS, required=True)
    parser.add_argument("--seconds", type=int, default=45)
    parser.add_argument("--profile", choices=PREFERENCES, default="auto")
    parser.add_argument("--arm", action="store_true")
    args = parser.parse_args()
    result = run(args.goal, args.seconds, args.profile, args.arm)
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    if result.get("state") == "stopped":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
