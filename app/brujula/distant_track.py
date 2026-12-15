"""One bounded magnified corroboration of an EXISTING track.

The crop is a search hint, never a positive person/identity. Scores come from
the real detector, then the unchanged appearance continuity policy decides.
No extrapolation, no new identity, no moving on a remembered observation.
"""
import math
from .distant import crop_bounds, figures
from .targeting import iou

def review_track(frame, candidates, detector, box, age):
    info = dict(reason='sin revisión de seguimiento', extra_inferences=0, reviewed=[], crop=None)
    if box is None or not 0 <= age <= .5 or not all(math.isfinite(v) for v in box[:4]):
        return candidates, info
    x,y,w,h = box[:4]; H,W = frame.shape[:2]
    if not (10 <= w and 24 <= h < H*.50 and x>W*.02 and y>H*.05 and x+w<W*.98 and y+h<H*.94):
        return candidates, info
    # Do not reinterpret a competing full-frame person as our target.
    nearby = [c for c in candidates if iou(c,box)>.15]
    if len(nearby)>1:
        return candidates, info
    # Medium stylised bodies with wings may be weak at full-frame scale.
    # One tighter review, only for a recent existing track; never acquire from
    # a geometric head guess or invent confidence. A strong native person needs
    # no extra inference. Keep the original distant crop below .14H.
    medium=h>=H*.14
    if medium and any(c[4]>=.72 for c in nearby):
        return candidates, info
    if medium:
        side=min(max(W,H),max(112,math.ceil(max(h,w)*1.8)))
        left=max(0,min(W-side,int(x+w/2-side/2)))
        top=max(0,min(H-side,int(y+h/2-side/2)))
        right,bottom=min(W,left+side),min(H,top+side)
    else:
        left,top,right,bottom=crop_bounds(box,frame.shape)
    info.update(extra_inferences=1,crop=[left,top,right,bottom])
    local=figures(detector.detect(frame[top:bottom,left:right]),(bottom-top,right-left,3),confidence=.35 if medium else .72,nearby=True)
    if len(local)!=1 or local[0][4]<.72:
        info['reason']='recorte ambiguo o sin figura';return candidates,info
    c=local[0];mapped=(c[0]+left,c[1]+top,*c[2:])
    if (iou(mapped,box)<.4 or not .65 <= mapped[3]/h <= 1.55 or not .55 <= mapped[2]/w <= 1.8):
        info['reason']='recorte no coincide con trayectoria';return candidates,info
    # Never turn native evidence below the acquisition geometry into a person.
    if not figures([mapped],frame.shape,confidence=.72):
        info['reason']='figura demasiado pequeña';return candidates,info
    info.update(reason='recorte real para continuidad; identidad aún por corroborar',reviewed=[mapped])
    return [c for c in candidates if iou(c,mapped)<=.4]+[mapped],info
