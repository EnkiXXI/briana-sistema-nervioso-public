"""Close partial-view handling, not face recognition or a distance estimate.

Night Church field case: a confirmed anonymous track shrank to a large head,
which the height-only walking controller interpreted as someone farther away.
Only large, broad or substantially clipped views are held. Small winged bodies
remain eligible for the existing acquisition/pursuit policies.
"""
import math


def close_partial(box, shape):
    if box is None or len(box) < 4 or len(shape) < 2:
        return False
    H, W = shape[:2]
    x, y, w, h = box[:4]
    if not all(math.isfinite(v) for v in (x,y,w,h,H,W)) or min(w,h,H,W)<=0:
        return False
    broad = w >= W*.33 and h >= H*.20 and h/w < 1.35
    clipped = w >= W*.25 and h >= H*.80 and (y <= H*.015 or y+h >= H*.985)
    return bool(broad or clipped)


def distance_guard(axes, box, shape):
    """Stop approach only; retain gaze and allow a separate contact retreat."""
    return (min(0., axes[0]), axes[1], axes[2]) if close_partial(box, shape) else axes


class UpperFraming:
    """Bounded framing hint for a large torso clipped at the upper edge.

Hysteresis retains upper framing as the missing top enters the image. No claim
about eyes, head identity or altitude; caller smooths it and gates evidence.
"""
    def __init__(self): self.reset()
    def reset(self): self.active=False
    def update(self, box, shape, confidence):
        if not math.isfinite(confidence) or confidence < .7 or not close_partial(box, shape):
            self.reset(); return None
        H,W=shape[:2];x,y,w,h=box[:4]
        if self.active and h < H*.50: self.reset()
        if not self.active and y <= H*.015 and h >= H*.60:
            self.active=True
        return (.5,.20) if self.active else None
