"""Read local numeric driving logs without opening VRChat or sending controls."""
import argparse
import json
import math
from pathlib import Path
from statistics import median

from happo_nav import Bridge


def path(rows):
    """Local dead reckoning. Never use the resulting XY as a world coordinate."""
    x, y, total = 0., 0., 0.
    previous = None
    for row in rows:
        if "cmd" not in row:
            continue
        if previous is not None:
            dt = row["stamp"] - previous["stamp"]
            if (0 < dt < .32 and previous.get("kmh") is not None
                    and row.get("kmh") is not None and row["yaw"] is not None):
                distance = dt * (row["kmh"] + previous["kmh"]) / 7.2
                total += distance
                x += math.sin(math.radians(row["yaw"])) * distance
                y -= math.cos(math.radians(row["yaw"])) * distance
        previous = row
        yield [round(x, 2), round(y, 2), row["t"], row.get("kmh"), row["height"],
               row["cmd"], *[row["rays"].get(k) for k in ("FrontLeft","Front","FrontRight","FrontLow","Floor","AheadFloor","Ceiling")],
               round(total,1),row.get("bridge"),row.get("reason")]


def report(records, output):
    series = [list(path(r["samples"])) for r in records]
    data = [s for s in series if sum(p[3] is not None for p in s)>50]
    if not data:
        raise ValueError("No calibrated runs")
    template = Path(__file__).with_name("happo_report.html").read_text(encoding="utf8")
    output.write_text(template.replace("/*RUNS*/[]", json.dumps(data,allow_nan=False).replace("<",r"\u003c")),encoding="utf8")


def summary(record):
    rows = [r for r in record["samples"] if "cmd" in r]
    if not rows:
        return None
    gate = Bridge()
    distance = covered = 0.
    valid = []
    for i, row in enumerate(rows):
        gate.observe(row["stamp"], row["height"], row["yaw"])
        kmh = row.get("kmh")
        if kmh is None:
            continue
        valid.append(kmh)
        if i == 0 or rows[i-1].get("kmh") is None:
            continue
        dt = row["stamp"] - rows[i-1]["stamp"]
        if 0 < dt < .32:
            distance += dt*(kmh+rows[i-1]["kmh"])/7.2
            covered += dt
    hits = {name: sum(r["rays"].get(name) is not None for r in rows)
            for name in ("Front", "FrontLow", "FrontLeft", "FrontRight")}
    return dict(seconds=rows[-1]["t"], observations=len(rows),
                direction=gate.result, ray_samples=hits,
                kmh_median=median(valid) if valid else None,
                speed_seconds=round(covered, 2), estimated_metres=round(distance, 1) if covered else None,
                ending=rows[-1].get("reason") or "no_recorded_reason",
                final_zero=record["samples"][-1]["stopped"])



def review_descent(record):
    """Compare brake commands on the recorded approach to Subaru."""
    from happo_nav import Descent, Lane
    if record.get('steps', [])[:1] != ['descent']:
        return None
    pilot = Lane()
    pilot.descent = Descent()
    original = updated = total = 0
    for row in record['samples']:
        if 'cmd' not in row:
            continue
        if row.get('bridge') or row['height'] is None or row['height'] < 18:
            break
        pose = dict(camera_yaw=row['yaw'], root_y=row['height'], tick=row['tick'], valid=True)
        key, stop = pilot.decide(pose, row['stamp'], row['stamp'], row['points'],
                                 row['rays'], row['speed'], row['t'], row.get('kmh'))
        if 24.5 < row['height'] <= 26.5:
            original += int('s' in row['cmd'])
            updated += int('s' in key)
            total += 1
        if stop:
            break
    if total:
        return dict(run=record['run'], frames=total, old_brake=original, new_brake=updated)


def ascent_mode(record):
    """A restart on the bridge can miss the first gate."""
    return record.get('steps', [])[:1] == ['uphill']


def review_ascent(record, folder, seconds=3.4, *, recorded=False):
    """Rerun decisions on the last windshield samples, without opening the game."""
    import cv2
    from happo_nav import Lane, Uphill
    run = record["run"]
    if not run.isdecimal():
        raise ValueError("invalid run")
    image = cv2.imread(str(folder/(run+".jpg")))
    if image is None:
        raise ValueError("missing windshield strip")
    tiles = image.reshape(-1,173,750,3)
    pilot = Lane()
    pilot.uphill = Uphill()
    decisions = []
    for row, view in zip(record["samples"][-len(tiles):],tiles):
        if "cmd" not in row or not (ascent_mode(record) or row.get("bridge")=="outbound"):
            continue
        pose = dict(camera_yaw=row["yaw"],root_y=row["height"],tick=row["tick"],valid=True)
        points = row["points"] if recorded else pilot.road(view,pose)
        cmd,reason = pilot.decide(pose,row["stamp"],row["stamp"],points,row["rays"],
                                  row["speed"],row["t"],row.get("kmh"))
        decisions.append((row["t"],row["cmd"],cmd,reason))
    if not decisions:
        return None
    batch = [item for item in decisions if decisions[-1][0]-item[0]<=seconds]
    return dict(run=run,input="points" if recorded else "jpeg",frames=len(batch),seconds=round(batch[-1][0]-batch[0][0],3),
                old_right=sum("d" in item[1] for item in batch),
                new_right=sum("d" in item[2] for item in batch),
                new_left=sum("a" in item[2] for item in batch),
                old_gas=sum("w" in item[1] for item in batch),
                new_gas=sum("w" in item[2] for item in batch),
                first_stop=next((item[0] for item in decisions if item[3]),None),
                stops=sum(bool(item[3]) for item in batch))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ascent",action="store_true")
    parser.add_argument("--subaru",action="store_true")
    parser.add_argument("--report",action="store_true")
    parser.add_argument("log", type=Path, nargs="?",
                        default=Path(__file__).parent/"evidence"/"happogahara"/"runs.jsonl")
    args = parser.parse_args()
    with args.log.open(encoding="utf8") as stream:
        records=[json.loads(line) for line in stream]
        for record in records:
            stats = summary(record)
            if stats:
                print(json.dumps(stats))
                if args.subaru:
                    comparison=review_descent(record)
                    if comparison:
                        print(json.dumps(comparison))
                if args.ascent and (ascent_mode(record) or any(row.get("bridge")=="outbound" for row in record["samples"])):
                    for recorded in (False,True):
                        print(json.dumps(review_ascent(record, args.log.parent,recorded=recorded)))
        if args.report:
            report(records,args.log.with_name("recorridos.local.html"))
