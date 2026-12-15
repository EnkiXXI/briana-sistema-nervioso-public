"""Bounded multi-scale proposals for the reviewed-avatar comparator only.

No identity, tracking, movement, cached detections or generic-person acquisition.
Coordinates and confidence come from actual current-frame detector outputs.
"""
import time
import cv2
import numpy as np


def scan(frame, candidates, detector, native=None, scale=1., deadline=None, clock=time.monotonic):
    original=list(candidates)
    info=dict(extra_inferences=0,reason='no_native')
    if native is None:return original,info
    H,W=native.shape[:2];h0,w0=frame.shape[:2]
    if not np.isfinite(scale) or scale<=0 or min(H,W,h0,w0)<32:return original,info
    # A claimed scale must agree with both dimensions; never upsample fake evidence.
    sx=W/w0;sy=H/h0
    if abs(sx-sy)>.02 or abs(scale-sx)>.02:return original,dict(info,reason='scale_mismatch')
    stop=clock()+.12 if deadline is None else min(clock()+.12,deadline)
    h=round(H*.65);w=round(W*.65);extra=[]
    for x,y in ((0,0),(W-w,0),(0,H-h),(W-w,H-h)):
        if clock()>=stop:break
        found=detector.detect(native[y:y+h,x:x+w]);info['extra_inferences']+=1
        for c in found:
            if len(c)!=5 or not all(np.isfinite(c)):continue
            a,b,bw,bh,q=c
            # Reject truncation at tile seams; full-frame candidates remain unchanged.
            if q<.30 or min(bw,bh)<=0 or a<3 or b<3 or a+bw>w-3 or b+bh>h-3:continue
            extra.append(((a+x)/sx,(b+y)/sy,bw/sx,bh/sy,q))
    valid=[c for c in original+extra if len(c)==5 and all(np.isfinite(c)) and min(c[2:4])>0]
    if not extra:return original,dict(info,reason='no_extra')
    keep=cv2.dnn.NMSBoxes([list(c[:4]) for c in valid],[float(c[4]) for c in valid],.30,.45)
    merged=[valid[int(i)] for i in np.asarray(keep).reshape(-1)]
    return merged,dict(info,reason='reviewed',proposals=len(extra))
