"""Conservative automatic acquisition; no identity transfer after a lock."""
import math

def iou(a,b):
    x=max(a[0],b[0]);y=max(a[1],b[1])
    area=max(0,min(a[0]+a[2],b[0]+b[2])-x)*max(0,min(a[1]+a[3],b[1]+b[3])-y)
    return area/max(1,a[2]*a[3]+b[2]*b[3]-area)

class Acquisition:
    def __init__(self):self.reset()
    def reset(self):self.previous=None;self.count=0;self.stamp=None
    def update(self,candidates,shape,stamp):
        h,w=shape[:2]
        valid=[c for c in candidates if len(c)==5 and all(math.isfinite(v) for v in c)
               and c[4]>=.50 and c[2]>=12 and c[3]>=24 and c[3]<h*.95
               and c[3]/c[2]>1.15 and c[0]>=0 and c[1]>=0
               and c[0]+c[2]<=w and c[1]+c[3]<=h]
        valid.sort(key=lambda c:c[4],reverse=True)
        # A weak tree-shaped detection must not block a strong human indefinitely.
        # Multiple similarly plausible humans still require manual choice.
        if not valid or valid[0][4]<.68 or (len(valid)>1 and (valid[1][4]>=.65 or valid[0][4]-valid[1][4]<.18)):
            self.reset();return None
        c=valid[0]
        if self.stamp is not None and stamp<=self.stamp:return None
        continuous=(self.previous is not None and self.stamp is not None
                    and stamp-self.stamp<.8 and iou(c,self.previous)>.3)
        self.count=self.count+1 if continuous else 1
        self.previous=c;self.stamp=stamp
        return tuple(c[:4]) if self.count>=3 else None

def head_seed(body):
    x,y,w,h=body
    hw=min(w*.65,h*.30);hh=h*.25
    return (x+w*.5-hw*.5,y+h*.02,hw,hh)

def head_anchor(body,head,score):
    if head is None or score<.7:return None
    if not all(math.isfinite(v) for v in (*body,*head,score)):return None
    x,y,w,h=body;hx,hy,hw,hh=head
    if w<=0 or h<=0:return None
    ax=(hx+hw*.5-x)/w;ay=(hy+hh*.5-y)/h
    if .20<=ax<=.80 and .05<=ay<=.30 and .10<=hh/h<=.38 and .2<=hw/w<=.95:
        return (ax,ay)
    return None
