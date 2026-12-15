"""Read-only telemetry audit for Tsumuri Kart. No VRChat or gamepad access."""

import argparse
import json
from pathlib import Path

import numpy as np

from kart_nav import Race


def analyze(rows, replay=False):
    """Reports logged controller times only. Race times come from the in-game HUD."""
    if len(rows) < 2 or any(len(r) != 13 for r in rows):
        raise ValueError("Expected at least two 13-field route samples")
    timing = np.array([[r[0], r[1], r[9]] for r in rows], dtype=float)
    if (
        not np.isfinite(timing).all()
        or np.any(np.diff(timing[:, :2], axis=0) < 0)
        or timing[-1, 0] <= timing[0, 0]
        or np.any(timing[:, 2] < 0)
    ):
        raise ValueError("Invalid sample timings")
    observed = [r for r in rows if all(v is not None for v in r[2:5])]
    if not observed:
        raise ValueError("No usable observations")
    result = {
        "rows": len(rows),
        "arrow_detections": sum(r[2] is not None for r in rows),
        "with_yaw_and_position": len(observed),
        "recorded_hz": round((len(rows) - 1) / (timing[-1, 0] - timing[0, 0]), 2),
        "decision_ms_p50_p95_max": np.percentile(timing[:, 2], [50, 95, 100])
        .round(3)
        .tolist(),
        "median_and_p95_offset_map_px": np.percentile(
            [r[12] for r in observed], [50, 95]
        )
        .round(2)
        .tolist(),
        "largest_gap_ms": round(1000 * np.diff(timing[:, 1]).max(), 2),
    }
    if replay:
        driver = Race()
        differences = []
        error = []
        for i, r in enumerate(rows):
            move = driver.step(r[1], *r[2:5])
            if move is None:
                result["stopped_at_index"] = i
                break
            delta = np.abs(np.array(move) - r[5:8])
            error.append(delta)
            if driver.i != r[11] or np.max(delta) > 0.00101:
                differences.append(i)
        result.update(
            replayed=len(error),
            progress=int(driver.i),
            laplen=driver.laplen,
            mismatches=len(differences),
            first_mismatch=differences[0] if differences else None,
            max_abs_input_delta=np.max(error, axis=0).round(4).tolist()
            if error
            else None,
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path)
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Compare current controller with a v4 trajectory, using recorded observations",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            analyze(json.loads(args.route.read_text(encoding="utf-8")), args.replay),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
