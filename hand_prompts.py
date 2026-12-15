"""Recognize local VRChat desktop prompts from user-calibrated HUD text regions."""

import time

import cv2

# Full 1920x1032 client area. Do not infer tool state from an input alone.
REGIONS = {
    "grab": (1560, 425, 134, 36),
    "use": (1560, 425, 90, 36),
    "place": (1560, 382, 100, 36),
    "blocked": (1560, 425, 245, 36),
    "single_drop": (1560, 425, 110, 36),
    "drop": (1560, 470, 110, 36),
}


def letters(frame, key, origin=(0, 0)):
    x, y, w, h = REGIONS[key]
    x, y = x - origin[0], y - origin[1]
    if x < 0 or y < 0 or x + w > frame.shape[1] or y + h > frame.shape[0]:
        raise ValueError("HUD not visible")
    gray = cv2.cvtColor(frame[y : y + h, x : x + w], cv2.COLOR_BGR2GRAY)
    return cv2.threshold(gray, 201, 255, cv2.THRESH_BINARY)[1]


def recognize(frame, templates, origin=(0, 0)):
    out = set()
    for label, ref in templates.items():
        query = letters(frame, label, origin)
        if query.shape != ref.shape or cv2.countNonZero(ref) < 90:
            continue
        score = cv2.matchTemplate(query, ref, cv2.TM_CCORR_NORMED)[0, 0]
        if score > 0.86:
            out.add("drop" if label == "single_drop" else label)
    return frozenset(out)


def permit(action, samples):
    if len(samples) < 3 or any(row != samples[-1] for row in samples[-3:]):
        return False
    state = samples[-1]
    return (
        action == "grab"
        and state == {"grab"}
        or action == "use"
        and state in ({"use"}, {"place", "drop"})
        or action == "drop"
        and state in ({"drop"}, {"place", "drop"})
    )


def checked_button(action, frames, now=None):
    """Require three recent, strictly ordered observations for one supervised pulse."""
    now = time.monotonic() if now is None else now
    if len(frames) < 3:
        return None
    labels, times = zip(*frames[-3:])
    if not now - 0.45 <= times[0] < times[1] < times[2] <= now or now - times[2] > 0.2:
        return None
    if not permit(action, labels):
        return None
    return {"grab": "GrabRight", "drop": "DropRight", "use": "UseRight"}[action]


def result(action, after):
    """UI evidence only. Losing the prompt alone never implies success."""
    if any("blocked" in row for row in after):
        return "blocked"
    if len(after) < 2 or after[-1] != after[-2]:
        return "unknown"
    state = after[-1]
    if action == "grab" and state in ({"drop"}, {"place", "drop"}):
        return "held"
    if action == "drop" and state == {"grab"}:
        return "grabbable_again"
    if action == "use" and state == {"use"}:
        return "use_available"
    return "unknown"
