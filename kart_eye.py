import cv2
import numpy as np


def observe(frame):
    if frame is None or frame.shape != (1032, 1920, 3) or frame.dtype != np.uint8:
        return None
    l, t, w, h = 231, 221, 363, 287
    box = frame[495:850, 1480:1900]
    green = cv2.inRange(box, (72, 130, 0), (205, 255, 56))
    red = cv2.inRange(box, (0, 0, 150), (65, 74, 255))
    pts = []
    for c in cv2.findContours(red, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, r, s = cv2.boundingRect(c)
        if not (6 <= r <= 29 and 6 <= s <= 29):
            continue
        x += r // 2
        y += s // 2
        x0, y0 = max(x - 17, 0), max(y - 17, 0)
        gy, gx = np.nonzero(green[y0 : y + 18, x0 : x + 18])
        if len(gx) < 8:
            continue
        a, b, ww, hh = cv2.boundingRect(np.column_stack((gx, gy)).astype("int32"))
        if 14 < ww < 33 and 13 < hh < 31:
            pts.append((len(gx) + 100, x0 + a + ww / 2, y0 + b + hh / 2))
        elif len(gx) > 14:
            pts.append((min(90, len(gx)), x, y))
    if not pts:
        return None
    _, xx, yy = max(pts)
    return (round(xx, 2), round(yy, 2), l, t, w, h)
