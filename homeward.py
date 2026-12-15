"""Return to an estimated origin. Only the in-memory trajectory of this session is used."""

import math
import cv2
import numpy as np
from pilot import angle, require


def landmark(frame):
    # No HUD, cursor or sky. Retain only local descriptors during a mission.
    crop = cv2.resize(frame[340:844, 140:1720], (790, 252), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    mask = np.full(gray.shape, 255, dtype=np.uint8)
    mask[75:100, 388:435] = 0
    pts, desc = cv2.ORB_create(nfeatures=800, fastThreshold=11).detectAndCompute(gray, mask)
    return np.array([p.pt for p in pts], np.float32), desc


def compare(a, b):
    left, x = a
    right, y = b
    if x is None or y is None or min(len(x), len(y)) < 12:
        return dict(matches=0, similar=False)
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(x, y, k=2)
    unique = {
        i.trainIdx: i.queryIdx for i, j in pairs if i.distance < 0.72 * j.distance and i.distance < 58
    }
    if len(unique) < 12:
        return dict(matches=len(unique), similar=False)
    delta = right[list(unique)] - left[list(unique.values())]
    offset = np.median(delta, axis=0)
    good = np.linalg.norm(delta - offset, axis=1) < 9
    n = int(good.sum())
    spread = np.ptp(right[list(unique)][good, 0]) if n else 0
    return dict(
        matches=n,
        similar=bool(
            n >= 18 and n >= 0.45 * len(unique) and spread > 180 and np.linalg.norm(offset) < 55
        ),
    )


class ReturnPath:
    def __init__(self, seconds):
        self.outbound = min(18.0, (seconds - 20) * 0.36)
        self.start_yaw = None
        self.start_view = None
        self.route = None
        self.done = False
        self.settled = 0
        self.report = {}
        self.max_range = 0.0
        self.home = False
        self.best = float("inf")
        self.progress = 0.0

    def begin(self, im, yaw):
        self.start_yaw = yaw
        self.start_view = landmark(im)

    def control(self, obs, xy, points, elapsed, proposal):
        im, po, _, d, _ = obs
        yaw = po["camera_yaw"]
        if self.start_view is None:
            self.begin(im, yaw)
        radius = float(np.linalg.norm(xy))
        self.max_range = max(radius, self.max_range)
        if self.route is None and elapsed < self.outbound:
            return proposal
        if self.route is None:
            require(self.max_range > 2.0, "outbound too short")
            self.route = [np.zeros(2)]
            for pos in points[1:]:
                if np.linalg.norm(pos - self.route[-1]) > 2.7:
                    self.route.append(pos.copy())
            self.progress = elapsed
        if proposal[2] not in ("walk", "curve"):
            # Upstream obstacle or terrain veto always wins.
            return proposal
        while len(self.route) > 1 and np.linalg.norm(self.route[-1] - xy) < 1.25:
            self.route.pop()
            self.best = float("inf")
            self.progress = elapsed
        delta = self.route[-1] - xy
        remaining = float(np.linalg.norm(delta))
        if len(self.route) == 1 and remaining < 0.58:
            self.home = True
        if self.home:
            err = angle(self.start_yaw - yaw)
            if abs(err) > 1.9:
                self.settled = 0
                return 0.0, math.copysign(0.56 if abs(err) > 12 else 0.522, err), "restore_heading"
            if d["speed_m_s"] < 0.05:
                self.settled += 1
            else:
                self.settled = 0
            if self.settled >= 4:
                self.report = dict(
                    estimated_error_m=round(radius, 2),
                    max_range_m=round(self.max_range, 2),
                    heading_error_deg=round(abs(err), 2),
                    view=compare(self.start_view, landmark(im)),
                )
                self.done = True
            return 0.0, 0.0, "arrive"
        if remaining < self.best - 0.12:
            self.progress = elapsed
            self.best = remaining
        require(elapsed - self.progress < 12, "return path blocked")
        err = angle(math.degrees(math.atan2(*delta)) - yaw)
        turn = math.copysign(0.56 if abs(err) > 14 else 0.53, err) if abs(err) > 3 else 0.0
        if abs(err) > 23:
            return 0.0, turn, "turn_back"
        speed = 0.68 if remaining > 1.55 else 0.49 if remaining > 0.92 else 0.36
        return speed, turn, "return"
