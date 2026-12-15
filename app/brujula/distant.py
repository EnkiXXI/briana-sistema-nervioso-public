"""Bounded full-frame proposal -> magnified crop review, never identity.

Reuses the existing detector, at most one extra inference per initial search
frame. Coordinates stay in the original image. No devices, model downloads,
synthetic confidence boosts or independent-evidence claims.
"""
import math
import time
from .targeting import iou


def figures(candidates, shape, confidence=.40, nearby=False):
    h, w = shape[:2]
    out = []
    for c in candidates:
        if len(c) != 5 or not all(math.isfinite(v) for v in c):
            continue
        x, y, bw, bh, score = map(float, c)
        if nearby and bh>=h*.14 and bw>0 and bh>0:
            left,top=max(0,x),max(0,y);right,bottom=min(w,x+bw),min(h,y+bh)
            # Keep a mostly visible close avatar; reject major off-screen boxes.
            if right<=left or bottom<=top or (right-left)*(bottom-top)<bw*bh*.85:continue
            x,y,bw,bh=left,top,right-left,bottom-top
        if (score < confidence or bw < max(10, w*.012)
                or not max(28, h*.06) <= bh <= h*(1. if nearby else .94)
                or not .65 <= bh/bw <= 4.8
                or x < 0 or y < 0 or x+bw > w+4 or y+bh > h+4):
            continue
        c = (x, y, min(bw, w-x), min(bh, h-y), score)
        if not any(iou(c, other) > .65 for other in out):
            out.append(c)
    return out


def crop_bounds(box, shape):
    h, w = shape[:2]
    x, y, bw, bh = box[:4]
    # Context on all sides; scale with actual dimensions, not a tiny atlas strip.
    side = min(max(w, h), max(112, math.ceil(max(bh*2.8, bw*3.5))))
    left = max(0, min(w-side, int(x+bw/2-side/2)))
    top = max(0, min(h-side, int(y+bh/2-side/2)))
    return (left, top, min(w, left+side), min(h, top+side))


def review(frame, candidates, detector, nearby=False):
    start = time.perf_counter()
    result = dict(reason='sin figura lejana aislada', extra_inferences=0,
                  reviewed=[], crop=None, ms=0.)
    options = figures(candidates, frame.shape,confidence=.25 if nearby else .40,nearby=nearby)
    if len(options) != 1:
        if len(options) > 1:
            result['reason'] = 'figuras competidoras: sin revisión lejana'
        return result
    candidate = options[0]
    close=candidate[3]>=frame.shape[0]*.14
    if close:
        from .anonymous import people
        if not nearby or people([candidate],frame.shape):return result
    # Exclude HUD strips and clipped silhouettes from distant auto-acquisition.
    if not close and (candidate[1] < frame.shape[0]*.05 or candidate[1]+candidate[3] > frame.shape[0]*.94):
        return result
    if close:
        # Tight context changes the detector scale, including near avatars.
        x,y,bw,bh=candidate[:4];h,w=frame.shape[:2]
        left,top=max(0,int(x-bw*.3)),max(0,int(y-bh*.12))
        right,bottom=min(w,math.ceil(x+bw*1.3)),min(h,math.ceil(y+bh*1.12))
    else:left, top, right, bottom = crop_bounds(candidate, frame.shape)
    result.update(crop=[left, top, right, bottom], extra_inferences=1)
    detected = detector.detect(frame[top:bottom, left:right])
    local = figures(detected, (bottom-top, right-left, 3),confidence=.25 if nearby else .40,nearby=nearby)
    # A second person in the magnified region is ambiguity, not corroboration.
    if len(local) == 1:
        c = local[0]
        mapped = (c[0]+left, c[1]+top, *c[2:])
        eligible = figures([mapped], frame.shape, confidence=.72,nearby=nearby)
        if (eligible and iou(mapped, candidate) >= .45
                and .65 <= mapped[3]/candidate[3] <= 1.55
                and .55 <= mapped[2]/candidate[2] <= 1.8):
            result['reviewed'] = eligible
    result['reason'] = ('figura revisada en recorte: confirmar capturas' if result['reviewed']
                        else 'recorte no corrobora una figura única')
    result['ms'] = round((time.perf_counter()-start)*1000, 3)
    return result
