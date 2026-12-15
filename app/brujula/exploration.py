"""Image-space corridor advice, adapted from Navegadora's connected floor bands.

Appearance continuity is NOT depth or a collision map. Unknown terrain causes
a camera scan, not an assumed clear route. Used only for target-free roaming.
"""
import cv2
import numpy as np
from .hud_layout import bands

BLOCKED_WINDOW_S=4.   # fresh blocked observation before trying the other side
FRESH_GAP_S=.5        # only gaps up to this count as continuous observation


class SceneExplorer:
    def __init__(self):self.reset()
    def reset(self):
        self.stamp=float('-inf');self.previous=None;self.still_since=None
        self.result=None;self.token=None;self.visits=[0,0,0];self.last_choice=0.
        self.blocked_turn=None;self.next_turn=1;self.blocked_episodes=0;self.blocked_observed=0.;self.blocked_flips=0

    def observe(self,frame,stamp,axes=(0,0,0),layout=None,token=None):
        if token!=self.token:self.reset();self.token=token
        if stamp<=self.stamp:return self.result
        if stamp-self.stamp<.12:return self.result
        old=self.stamp;self.stamp=stamp
        small=cv2.resize(frame,(160,90),interpolation=cv2.INTER_AREA)
        lab=cv2.cvtColor(small,cv2.COLOR_BGR2LAB).astype(np.float32)
        visible=np.ones((90,160),np.uint8)
        for x,y,w,h in bands(layout,.005):
            visible[int(y*90):min(90,int((y+h)*90)+1),int(x*160):min(160,int((x+w)*160)+1)]=0
        # A robust, visible foreground sample; dark/textureless views abstain.
        seed=lab[80:88,72:101];valid=visible[80:88,72:101].astype(bool)
        lanes=[0.,0.,0.]
        if valid.sum()>=50:
            color=np.median(seed[valid],axis=0)
            spread=np.median(np.linalg.norm((seed[valid]-color)*[.55,1,1],axis=1))
            contrast=float(np.std(lab[49:87,:,0][visible[49:87].astype(bool)]))
            if 30<color[0]<245 and spread<22 and contrast>3:
                delta=(lab-color)*[.55,1,1]
                mask=((np.linalg.norm(delta,axis=2)<24)&(visible>0)).astype(np.uint8)
                mask[:49]=0
                _,labels=cv2.connectedComponents(mask)
                support=labels[80:88,72:101][valid];ids,counts=np.unique(support[support>0],return_counts=True)
                supported=ids[counts>=8];mask=np.isin(labels,supported)
                for i,(a,b) in enumerate(((29,61),(64,96),(99,131))):
                    # 0.1.11: a band hidden by the active HUD is not evidence of
                    # an obstacle. Judge each lane on its visible bands only
                    # (each still >=65 % visible) and require at least two of
                    # three; the compact lower strip used to zero the left lane.
                    ratios=[]
                    for top,bottom in ((65,71),(71,78),(78,85)):
                        seen=visible[top:bottom,a:b].astype(bool)
                        if seen.mean()>=.65:ratios.append(float(mask[top:bottom,a:b][seen].mean()))
                    if len(ratios)<2:
                        # 26803: a fixed HUD band (spatial panel over the right lane) hides the lower
                        # bands. Use the next band up, still with >=65 % VISIBLE pixels: observed
                        # evidence only, nothing assumed behind the HUD; the 0.82 lane rule is unchanged.
                        seen=visible[59:65,a:b].astype(bool)
                        if seen.mean()>=.65:ratios.append(float(mask[59:65,a:b][seen].mean()))
                    lanes[i]=min(ratios) if len(ratios)>=2 else 0.
        gray=cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
        stalled=False
        if self.previous is not None and 0<stamp-old<.5 and axes[0]>.1 and abs(axes[1])<.05:
            delta=cv2.absdiff(gray,self.previous)[25:78,32:128]
            if float(delta.mean())<.7:
                if self.still_since is None:self.still_since=stamp
                stalled=stamp-self.still_since>=1.2
            else:self.still_since=None
        else:self.still_since=None
        self.previous=gray
        clear=[i for i,v in enumerate(lanes) if v>=.82]
        if stalled:clear=[i for i in clear if i!=1]
        choice=max(clear,key=lambda i:lanes[i]-.04*self.visits[i]+(.05 if i==1 else 0)) if clear else None
        if choice is not None and stamp-self.last_choice>2.:
            self.visits[choice]+=1;self.last_choice=stamp
            self.visits=[min(5,v) for v in self.visits]
        # 0.1.11: no confirmed lane -> turn toward the clearly better side lane;
        # otherwise alternate the side on each new blocked episode (never a
        # fixed right turn). The side is kept while the episode lasts.
        if choice is None:
            if self.blocked_turn is None:
                if abs(lanes[0]-lanes[2])>=.10:self.blocked_turn=-1 if lanes[0]>lanes[2] else 1
                else:self.blocked_turn=self.next_turn;self.next_turn=-self.next_turn
                self.blocked_episodes+=1;self.blocked_observed=0.
            elif 0<stamp-old<=FRESH_GAP_S:
                # Bounded by freshly observed time, not frames: after a full
                # window without any lane, try the other side (no per-frame flip).
                self.blocked_observed+=stamp-old
                if self.blocked_observed>=BLOCKED_WINDOW_S:
                    self.blocked_turn=-self.blocked_turn;self.blocked_observed=0.;self.blocked_flips+=1
            turn=self.blocked_turn
        else:
            self.blocked_turn=None;self.blocked_observed=0.;turn=-1 if choice==0 else 1 if choice==2 else 0
        self.result=dict(stamp=stamp,lanes=tuple(lanes),choice=choice,stalled=stalled,turn=turn,
                         blocked_s=round(self.blocked_observed,2),
                         reason='pasillo visual' if choice is not None else 'suelo no confirmado',metric_depth=False)
        return self.result


def steer(axes,scene,now,camera_floor,scan_started=0.):
    """Revocable short segments; never reverse into an unobserved space."""
    if scene is None or not 0<=now-scene['stamp']<.4:return (0.,0.,0.)
    choice=scene['choice']
    if choice==1 and not scene['stalled']:return (min(.55,axes[0]),0.,0.)
    # Scenes from 0.1.10 callers have no 'turn': keep their previous rule.
    direction=scene.get('turn') or (-1 if choice==0 else 1)
    return (0.,direction*camera_floor if (now-scan_started)%.45<.12 else 0.,0.)
