"""Arbor's synthetic desktop lab. No game, microphone, camera or actuator."""
import json
import math

import cv2
import numpy as np

from flight_replay import Director, Pose, segment
from hand_prompts import checked_button, result
from kart_eye import observe
from kart_nav import Race


def practice():
    labels = [(frozenset({"grab"}), stamp) for stamp in (0., .08, .16)]
    button = checked_button("grab", labels, now=.17)
    stale = checked_button("grab", labels, now=.7)
    held = result("grab", [{"drop"}, {"drop"}])

    # Use the real minimap reader on a blank window with a synthetic cursor.
    image = np.zeros((1032, 1920, 3), dtype=np.uint8)
    cv2.circle(image, (1480+79, 495+161), 10, (110,220,0), -1)
    cv2.circle(image, (1480+79, 495+161), 5, (0,0,240), -1)
    xy = observe(image)
    if xy is None:
        raise ValueError("synthetic cursor was not found")
    kart = Race()
    first = kart.step(0., *xy[:2], 180.)
    lost = kart.step(.05, None, None, None)

    # One twelve-metre rise and return. Seating ends after the last observation.
    rows = [Pose(i/20, 0., 12*math.sin(math.pi*min(i/120,1.))**2)
            for i in range(241)]
    director = Director()
    for p in rows:
        director.step(p,p.t,4.)
    stop = director.step(Pose(12.05,0.,0.,False),12.05,4.)
    return {
        "synthetic": True,
        "object": {"advice":button, "after":held, "expired":stale},
        "kart": {"xy":xy[:2], "first":first, "lost":lost},
        "flight": {**segment(rows), "unseated":stop},
    }


if __name__ == "__main__":
    print(json.dumps(practice(), indent=2))
