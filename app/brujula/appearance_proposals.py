"""Small-person crop proposals ONLY for the identity comparator.

No anonymous acquisition, identity, synthetic confidence, or actuation here.
Uses the original frame coordinates. The caller still enforces capture age.
"""
import math
import time
from .targeting import iou


def refine(frame,candidates,detector,native=None,scale=1.,clock=time.perf_counter):
    h,w=frame.shape[:2];src=frame if native is None else native
    sh,sw=src.shape[:2]
    if not math.isfinite(scale) or scale<=0:return list(candidates),0
    s=min(scale,sw/max(1,w),sh/max(1,h)) if native is not None else 1.
    out=list(candidates);n=0;start=clock()
    # At most TWO existing small proposals; never tile the entire image or
    # discard one person simply because another person is visible.
    small=[c for c in candidates if len(c)==5 and all(math.isfinite(v) for v in c)
           and c[4]>=.30 and c[2]*s>=16 and 40<=c[3]*s and c[3]<h*.14
           and .45<=c[3]/max(1,c[2])<=5 and c[0]>=0 and c[1]>=0
           and c[0]+c[2]<=w and c[1]+c[3]<=h]
    for c in sorted(small,key=lambda c:c[4],reverse=True)[:2]:
        if n and clock()-start>.10:break
        x,y,bw,bh=c[:4];side=min(max(sw,sh),max(112,max(bw,bh)*s*2.8))
        left=max(0,int(min(sw-side,(x+bw/2)*s-side/2)))
        top=max(0,int(min(sh-side,(y+bh/2)*s-side/2)))
        right=min(sw,int(left+side));bottom=min(sh,int(top+side))
        if right<=left or bottom<=top:continue
        detected=detector.detect(src[top:bottom,left:right]);n+=1
        mapped=[]
        for d in detected:
            if len(d)!=5 or not all(math.isfinite(v) for v in d):continue
            q=((d[0]+left)/s,(d[1]+top)/s,d[2]/s,d[3]/s,d[4])
            if (q[4]>=.30 and min(q[2:4])>0 and q[0]>=0 and q[1]>=0
                and q[0]+q[2]<=w and q[1]+q[3]<=h and iou(q,c)>=.40
                and .6<=q[3]/bh<=1.6 and .5<=q[2]/bw<=2):mapped.append(q)
        if len(mapped)==1:
            q=mapped[0]
            # Prefer the reviewed box only when detector evidence improved.
            if q[4]>c[4]:
                out=[old for old in out if iou(old,c)<.65];out.append(q)
    return out,n
