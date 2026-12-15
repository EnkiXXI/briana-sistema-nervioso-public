"""Anonymous visual acquisition and short-lived appearance lock, never an identity name.

No files, devices, network or actuation. Confirmations use distinct capture stamps.
The original appearance stays fixed: an occluder must not teach us a new person.
"""
import math
import cv2
import numpy as np
from .targeting import iou

CROSS_IOU = .12      # crossing: boxes overlap this much (unchanged acquisition rule) ...
CROSS_INSIDE = 1/3   # ... or a third of the smaller box lies inside the other (IoU hides containment)


def crossing(a, b):
    """Two person boxes cross or contain each other. Separated people never do."""
    ix = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]); iy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0: return False
    return iou(a, b) > CROSS_IOU or ix * iy > CROSS_INSIDE * min(a[2] * a[3], b[2] * b[3])


def people(candidates,shape):
    h,w=shape[:2];out=[]
    for c in sorted(candidates,key=lambda x:x[4] if len(x)==5 else 0,reverse=True):
        if len(c)!=5 or not all(math.isfinite(v) for v in c):continue
        x,y,bw,bh,score=map(float,c)
        if score<.60 or bw<max(18,w*.025) or not h*.14<=bh<=h*.94:continue
        # ONNX regression can overshoot the bottom/right edge by a few pixels
        # (live close-up: y+h=541.73 in a 540px frame). Clip that rounding
        # error, not substantially off-screen people or malformed boxes.
        if not .65<=bh/bw<=4.8 or x<0 or y<0 or x+bw>w+4 or y+bh>h+4:continue
        box=(x,y,min(bw,w-x),min(bh,h-y),score)
        if not any(iou(box,b)>.65 for b in out):out.append(box)
    return out


def appearance(frame,box):
    x,y,w,h=map(int,box[:4]);H,W=frame.shape[:2]
    if min(w,h)<8 or x<0 or y<0 or x+w>W or y+h>H:return None
    # Central body, excluding most hands/tails and surrounding scenery.
    crop=frame[y+int(h*.12):y+int(h*.88),x+int(w*.18):x+int(w*.82)]
    if crop.size==0:return None
    crop=cv2.resize(crop,(32,48));hsv=cv2.cvtColor(crop,cv2.COLOR_BGR2HSV)
    # Color + lightness both matter for white/black or low-saturation costumes.
    a=cv2.calcHist([hsv],[0,1],None,[18,8],[0,180,0,256]).reshape(-1)
    b=cv2.calcHist([hsv],[2],None,[16],[0,256]).reshape(-1)
    return np.concatenate((a/(a.sum()+1e-6)*.65,b/(b.sum()+1e-6)*.35)).astype(np.float32)


def likeness(a,b):
    if a is None or b is None:return 0.
    return float(np.minimum(a,b).sum())


def body_parts(frame,box):
    """Coarse vertical color layout; unlike one histogram it rejects swapped outfits."""
    x,y,w,h=box[:4]
    return tuple(appearance(frame,(x,y+h*start,w,h*size))
                 for start,size in ((0.,.36),(.28,.40),(.60,.40)))


def part_likeness(a,b):
    return sum(likeness(x,y) for x,y in zip(a,b))/3


class AnonymousLock:
    def __init__(self):self.reset()
    def reset(self):
        self.reference=None;self.previous=None;self.pending_ref=None
        self.views=[];self.part_reference=None;self.learn_count=0;self.learn_box=None
        self.pending_parts=None;self.acquisition_stamp=float('-inf');self.pending_small=None
        self.learn_stamp=float('-inf');self.recovery_stamp=float('-inf')
        self.geometry=None
        self.reset_recovery()
        self.stamp=None;self.first=None;self.count=0;self.last_verified=float('-inf');self.last_checked=None
        self.reason='Buscando una persona nueva';self.pending=False

    def reset_recovery(self):
        self.recovery_box=None;self.recovery_count=0;self.recovery_first=None

    def similarity(self,frame,box):
        ref=appearance(frame,box);parts=body_parts(frame,box)
        if self.reference is None:return 0.,0.
        # Every view remains tethered to the immutable first reference. No
        # recursive learning from recovered candidates or from an occluder.
        scores=[(likeness(self.reference,ref),part_likeness(self.part_reference,parts))]
        scores.extend((likeness(a,ref),part_likeness(p,parts)) for a,p in self.views)
        return max(scores,key=lambda s:min(s[0],s[1]))

    def recover(self,frame,candidates,stamp):
        """Search only detector people, never the background; three fresh confirmations."""
        self.last_verified=float('-inf')
        if self.reference is None:return None
        if not math.isfinite(stamp) or stamp<=max(self.recovery_stamp,self.last_checked or float('-inf')):
            self.reset_recovery();return None
        old_stamp=self.recovery_stamp;self.recovery_stamp=stamp;self.last_checked=stamp
        # Recovery already has an appearance identity. Do not impose the
        # near/large/confident requirements used to choose a stranger.
        from .tracking_continuity import tracked_people
        options=tracked_people(candidates,frame.shape);ranked=[]
        for c in options:
            color,parts=self.similarity(frame,c)
            # Spatial layout AND color must agree. A lone stranger is not enough.
            if color>=.67 and parts>=.55 and self.recovery_geometry(c,frame.shape):ranked.append((.6*color+.4*parts,c))
        ranked.sort(key=lambda pair:pair[0],reverse=True)
        if not ranked or (len(ranked)>1 and ranked[0][0]-ranked[1][0]<.10):
            self.reset_recovery();self.reason='Buscando mi referencia · apariencia ausente o ambigua';return None
        c=ranked[0][1]
        if any(other is not c and iou(other,c)>.12 for other in options):
            self.reset_recovery();self.reason='Cruce de personas: esperando separación';return None
        same=(self.recovery_box is not None and stamp-old_stamp<1.1 and iou(c,self.recovery_box)>.30)
        if not same:self.recovery_count=0;self.recovery_first=stamp
        self.recovery_count+=1;self.recovery_box=c
        self.reason=f'Recuperando mi referencia · {min(3,self.recovery_count)}/3'
        if self.recovery_count<3 or stamp-self.recovery_first<.65:return None
        self.last_verified=stamp;self.reset_recovery()
        self.remember_geometry(c,frame.shape)
        self.reason='Referencia recuperada · misma apariencia, sin identidad asignada'
        return tuple(c[:4])

    def remember_geometry(self,box,shape):
        self.geometry=(box[3]/shape[0],box[2]/max(1.,box[3]))

    def recovery_geometry(self,box,shape):
        # A small fence silhouette recovered as a five-times-taller statue in
        # the live shrine trial. Colour alone cannot authorize that jump.
        # Compare with the last corroborated view, updated during continuous
        # following, not forever with the original apparent distance.
        if self.geometry is None:return True
        height,aspect=self.geometry
        # Preserve distant-person recovery: shrinking is not this failure mode.
        return (0<(box[3]/shape[0])/max(.001,height)<=2.5
                and .5<=(box[2]/max(1.,box[3]))/max(.001,aspect)<=2.)

    def clear_confirmation(self):
        self.previous=None;self.pending_ref=None;self.stamp=None;self.first=None
        self.pending_parts=None;self.pending_small=None
        self.count=0;self.pending=False

    def acquire(self,frame,candidates,stamp,*,reviewed=()):
        if self.reference is not None:return None
        if not math.isfinite(stamp):self.clear_confirmation();return None
        if stamp<=self.acquisition_stamp:return None
        self.acquisition_stamp=stamp
        h,w=frame.shape[:2];options=people(candidates,frame.shape)
        # Only the explicitly crop-reviewed path admits a small stranger. The
        # default geometry, appearance checks and four fresh samples stay intact.
        if reviewed:
            from .distant import figures
            provisional=figures(candidates,frame.shape,confidence=.25,nearby=True)
            verified=figures(reviewed,frame.shape,confidence=.72,nearby=True)
            if len(provisional)==1 and len(verified)==1 and iou(provisional[0],verified[0])>=.45:
                if not any(iou(verified[0],c)>.65 for c in options):options.append(verified[0])
        def rank(c):
            center=1-min(1,abs((c[0]+c[2]/2)/w-.5)*2)
            size=min(1,c[3]/h/.65)
            return .45*center+.35*size+.20*c[4]
        options.sort(key=rank,reverse=True)
        if not options:
            # A single detector dropout does not erase real confirmations. It
            # does not count as one either, and expires before a person can be
            # selected from an old sighting.
            if self.previous is not None and 0<stamp-self.stamp<.8:
                self.reason='Confirmando persona nueva · esperando detección fresca';return None
            self.clear_confirmation();self.reason='Sin figura humana suficientemente clara';return None
        # 26760: a rank tie between SEPARATED people no longer blocks. The pending
        # candidate keeps priority while it stays continuous (same thresholds, its
        # previous box optionally moved by a strong measured own-camera rotation);
        # otherwise the top rank starts a new confirmation. Crossing still blocks.
        from .elevation import small_gray
        small=small_gray(frame);anchors=[]
        if self.previous is not None and stamp-self.stamp<.9:
            anchors.append(self.previous)
            if self.pending_small is not None:
                from .tracking_continuity import ego_shift
                e=ego_shift(self.pending_small,small,[self.previous,*options],frame.shape)
                if e is not None and e[2]:
                    p=self.previous;anchors.append((p[0]+e[0],p[1]+e[1],p[2],p[3]))
        def continues(c,ref,parts):
            for p in anchors:
                nearby=(abs(c[0]+c[2]/2-p[0]-p[2]/2)<max(p[2]*1.5,w*.18)
                        and abs(c[1]+c[3]/2-p[1]-p[3]/2)<h*.20
                        and .5<c[3]/p[3]<2.)
                if ((iou(c,p)>.30 and likeness(ref,self.pending_ref)>=.58)
                        or (nearby and likeness(ref,self.pending_ref)>=.72
                            and part_likeness(parts,self.pending_parts)>=.60)):
                    return True
            return False
        chosen=None
        for o in options if anchors else ():
            o_ref=appearance(frame,o);o_parts=body_parts(frame,o)
            if continues(o,o_ref,o_parts):chosen=(o,o_ref,o_parts,True);break
        if chosen is None:
            c=options[0];chosen=(c,appearance(frame,c),body_parts(frame,c),False)
        c,ref,parts,continuous=chosen
        if any(o is not c and crossing(o,c) for o in options):
            self.clear_confirmation();self.reason='Cruce de personas: esperando separación';return None
        if not continuous:self.first=stamp;self.count=0;self.pending_ref=ref;self.pending_parts=parts
        self.count+=1;self.previous=c;self.stamp=stamp;self.pending=True;self.pending_small=small
        self.reason=f'Persona nueva: confirmando {min(4,self.count)}/4'
        if self.count<4 or stamp-self.first<.50:return None
        self.reference=self.pending_ref.copy();self.last_verified=stamp;self.last_checked=stamp;self.pending=False
        self.part_reference=self.pending_parts
        self.remember_geometry(c,frame.shape)
        self.reason='Persona nueva elegida · referencia temporal'
        return tuple(c[:4])

    def check(self,frame,box,candidates,stamp):
        """Detector corroborates tracker; crossing/appearance mismatch revokes walking."""
        # Every rejected check revokes the grace window, even if appearance still
        # resembles the owner. Replaying an old capture cannot restore it.
        prior_verified=self.last_verified
        self.last_verified=float('-inf')
        if self.reference is None:return False
        if not math.isfinite(stamp) or (self.last_checked is not None and stamp<=self.last_checked):
            self.reason='Esperando una captura nueva para corroborar'
            return False
        self.last_checked=stamp
        options=people(candidates,frame.shape)
        matches=[c for c in options if iou(c,box)>.35 and self.similarity(frame,c)[0]>=.57]
        if len(matches)!=1:
            self.reason='Recuperando mi referencia; no elijo otra persona';return False
        c=matches[0]
        if any(other is not c and iou(other,c)>.12 for other in options):
            self.reason='Cruce de personas: esperando separación';return False
        if self.similarity(frame,box)[0]<.50:
            self.reason='Apariencia distinta: frenando para recuperar';return False
        # Learn at most six distinct views only after sustained, isolated,
        # corroborated tracking with agreement to the immutable original.
        ref=appearance(frame,c);parts=body_parts(frame,c)
        eligible=(len(options)==1 and iou(c,box)>.60 and c[4]>=.75
                  and likeness(self.reference,ref)>=.72
                  and part_likeness(self.part_reference,parts)>=.60)
        continuous=(eligible and 0<stamp-prior_verified<.85 and self.learn_box is not None
                    and iou(c,self.learn_box)>.45)
        self.learn_count=self.learn_count+1 if continuous else int(eligible)
        self.learn_box=c if eligible else None
        if self.learn_count>=3 and stamp-self.learn_stamp>1.5:
            if all(likeness(a,ref)<.96 for a,_ in self.views):
                self.views.append((ref.copy(),parts));self.views=self.views[-6:]
            self.learn_stamp=stamp
        self.remember_geometry(c,frame.shape)
        self.last_verified=stamp;self.reason='Siguiendo persona nueva · identidad sin nombre';return True

    def recent(self,frame,box,stamp):
        return (self.reference is not None and 0<=stamp-self.last_verified<.85
                and self.similarity(frame,box)[0]>=.50)


def can_acquire(enabled,mode,opt_in,has_session,profile_search,strict_profile):
    return bool(enabled and mode=='Automático' and opt_in and not has_session and not profile_search and not strict_profile)
