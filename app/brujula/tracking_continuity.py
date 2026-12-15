"""Fuse an existing visual track with detector evidence, not new-person selection.

No prediction-only walking: every accepted update needs a fresh image and either
a usable tracker update or a current, appearance-matched detector correction.
Missing detections are not contradictions; crossings and jumps are.

26760 (Glosa, reproduced on The Black Cat recordings): the geometric continuity
test is in SCREEN pixels, but our own camera turns (lateral orientation +-0.9,
search turns) move a world-fixed person exactly like the background (-161 px box
vs -173 px background; +295 vs +288). The reference box is therefore carried with
the MEASURED background displacement between evaluated frames (phase correlation,
target and HUD masked; coarse fallback for large 5 fps turns; a weak estimate only
when the tracker moved the same way). Continuity holds if EITHER the original
screen test (unchanged reference: a target held still by our own head tracking)
OR the carried test passes, so every case accepted before is still accepted.
A measurement is STRONG only if the left and right halves of the masked
background agree (own rotation moves all of it; a large moving object or crowd
moves one part) and the shift explains the change (aligned residual clearly lower
than the unaligned one, which rejects most periodic false peaks such as windows).
Anything else is weak and carries only when the tracker moved the same way.
Every current detection is masked too. The first pair after a seed has no
previous frame and is never compensated. Unreliable or textureless measurements
carry nothing. Leaving the view is still a loss: compensation keeps a reference
in place, it does not create evidence. Nothing else changes:
appearance, crossing, detector corroboration and the 3 s person lease are intact;
compensation never creates a box, a score or a person.
"""
import math
from .targeting import iou

STRONG_PERSON_LEASE_S = 3.0
EGO_MAX_GAP_S = .6          # carry the reference only across short gaps between evaluated frames
EGO_FINE_RESPONSE = .10
EGO_COARSE_RESPONSE = .30
EGO_WEAK_RESPONSE = .08     # a weak measurement counts only if the tracker moved the same way
EGO_AGREE_PX = 25.          # ... within max(25 px, 15 % of the shift)
EGO_HALVES_PX = 20.         # strong needs both halves within max(20 px, 20 %)
EGO_EXPLAINS = .85          # aligned residual must be < 85 % of the unaligned residual
EGO_MAX_FRAC = .6           # a measured shift beyond 60 % of the image is not trusted
EXIT_EDGE = .20             # last accepted centre within 20 % of a side: exit towards it
EXIT_CLOSE = .40            # ... and "close" when its height was >= 40 % of the image


def _phase(prev, cur, mask, fine_response, coarse_response):
    """(dx, dy, strong_level) in small-image px from one masked region, or None."""
    import cv2
    import numpy as np
    from .elevation import background_shift, SMALL
    r = background_shift(prev, cur, mask)
    if r is not None and r[2] >= fine_response:
        return r[0], r[1], True
    weak = (r[0], r[1]) if r is not None and r[2] >= EGO_WEAK_RESPONSE else None
    size = (SMALL[0] // 2, SMALL[1] // 2)
    a = cv2.resize(prev, size, interpolation=cv2.INTER_AREA); b = cv2.resize(cur, size, interpolation=cv2.INTER_AREA)
    m = cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST)
    if m.mean() >= .25:
        fa = float(a[m > 0].mean()); fb = float(b[m > 0].mean())
        A = np.where(m > 0, a, fa).astype(np.float32); B = np.where(m > 0, b, fb).astype(np.float32)
        if float(A[m > 0].std()) >= 2. and float(B[m > 0].std()) >= 2.:
            (cx, cy), resp = cv2.phaseCorrelate(A, B, cv2.createHanningWindow(size, cv2.CV_32F))
            if resp >= coarse_response: return cx * 2, cy * 2, True
            if resp >= EGO_WEAK_RESPONSE: return cx * 2, cy * 2, False
    return (weak[0], weak[1], False) if weak is not None else None


def ego_shift(prev, cur, boxes, shape):
    """(dx, dy, strong) background displacement in full-resolution px, or None.
    strong=False marks a weak measurement that needs independent agreement."""
    import cv2
    import numpy as np
    from .elevation import SMALL
    from .hud_layout import bands
    h, w = shape[:2]; sx, sy = SMALL[0] / w, SMALL[1] / h
    mask = np.ones((SMALL[1], SMALL[0]), np.float32)
    for b in boxes:
        if b is None: continue
        x, y, bw, bh = b[:4]
        mask[max(0, int((y - .1 * bh) * sy)):int((y + 1.1 * bh) * sy) + 1,
             max(0, int((x - .1 * bw) * sx)):int((x + 1.1 * bw) * sx) + 1] = 0
    for bx, by, bw_, bh_ in bands(None):
        mask[int(by * SMALL[1]):int((by + bh_) * SMALL[1]) + 1, int(bx * SMALL[0]):int((bx + bw_) * SMALL[0]) + 1] = 0
    mask[int(.88 * SMALL[1]):, :] = 0                     # bottom HUD row of the avatar panels
    whole = _phase(prev, cur, mask, EGO_FINE_RESPONSE, EGO_COARSE_RESPONSE)
    if whole is None: return None
    dx, dy, strong = whole
    if strong and math.hypot(dx, dy) >= 2.:
        # Own rotation moves the whole background: both halves must agree.
        # (Below 2 small-image px there is nothing to carry: skip the extra cost.)
        half = SMALL[0] // 2; left = mask.copy(); right = mask.copy()
        left[:, half:] = 0; right[:, :half] = 0
        parts = [_phase(prev, cur, m, EGO_FINE_RESPONSE, EGO_COARSE_RESPONSE) if m.mean() >= .15 else None
                 for m in (left, right)]
        tol = max(EGO_HALVES_PX * sx, .2 * math.hypot(dx, dy))
        strong = (all(p is not None for p in parts)
                  and all(math.hypot(p[0] - dx, p[1] - dy) <= tol for p in parts))
        # ... and the shift must explain the change (periodic false peaks do not).
        if strong:
            warped = cv2.warpAffine(prev, np.float32([[1, 0, dx], [0, 1, dy]]), (SMALL[0], SMALL[1]),
                                    borderMode=cv2.BORDER_REPLICATE)
            ex, ey = int(abs(dx)) + 2, int(abs(dy)) + 2
            valid = mask > 0
            valid[:, :ex] = valid[:, :ex] if dx <= 0 else False
            if dx < 0: valid[:, max(0, SMALL[0] - ex):] = False
            if dy > 0: valid[:ey, :] = False
            elif dy < 0: valid[max(0, SMALL[1] - ey):, :] = False
            if valid.mean() < .1:
                strong = False
            else:
                aligned = float(np.abs(cur - warped)[valid].mean()); static = float(np.abs(cur - prev)[valid].mean())
                strong = aligned < EGO_EXPLAINS * static
    dx, dy = dx / sx, dy / sy
    if abs(dx) > EGO_MAX_FRAC * w or abs(dy) > EGO_MAX_FRAC * h: return None
    return dx, dy, strong


def tracked_people(candidates, shape):
    h,w=shape[:2];out=[]
    for c in candidates:
        if len(c)!=5 or not all(math.isfinite(v) for v in c):continue
        x,y,bw,bh,score=map(float,c)
        if score<.35 or bw<10 or bh<max(20,h*.045) or not .55<bh/bw<5.5:continue
        # Known people can become small or partly leave the frame.
        if x<-.15*bw or y<-.15*bh or x+bw>w+.15*bw or y+bh>h+.15*bh:continue
        right=min(w,x+bw);bottom=min(h,y+bh);x=max(0,x);y=max(0,y)
        c=(x,y,right-x,bottom-y,score)
        if min(c[2:4])>=8 and not any(iou(c,p)>.65 for p in out):out.append(c)
    return out


class TrackContinuity:
    def __init__(self):self.reset()

    def reset(self):
        self.prev_small=None;self.prev_small_stamp=None;self.ego=None;self.last_exit=None;self.carried=None
        self.accepted_at=float('-inf');self.masks=()
        self.box=None;self.stamp=float('-inf');self.confirmed=float('-inf')
        self.detector_missing=False
        self.crossing_box=None;self.crossing_carried=None;self.crossing_stamp=float('-inf')
        self.blocked=False;self.reason='Sin continuidad';self.reseed=None
        self.last_appearance=None;self.last_parts=None

    def seed(self,box,stamp,frame=None):
        """frame (optional, the image the seed box was taken from) lets the FIRST step be
        compensated too; without it the first pair is never carried (documented)."""
        self.reset();self.box=tuple(box[:4]);self.carried=self.box;self.stamp=stamp;self.confirmed=stamp
        if frame is not None and getattr(frame,'ndim',0)==3:
            try:
                from .elevation import small_gray
                self.prev_small=small_gray(frame);self.prev_small_stamp=stamp
            except Exception:
                self.prev_small=None

    def evaluate(self,lock,frame,box,score,candidates,stamp):
        self.reseed=None
        if (not math.isfinite(stamp) or stamp<=self.stamp or
            not math.isfinite(score) or box is None or
            not all(math.isfinite(v) for v in box) or min(box[2:])<8):
            self.blocked=True;self.reason='Captura repetida o rastreo inválido';return 0.
        previous=self.box;gap=stamp-self.stamp;self.stamp=stamp
        self.masks=tuple(c[:4] for c in (candidates or ()) if len(c)>=4)   # every current detection
        carried=self._carry(frame,stamp,box)
        if previous is None:
            self.reason='Esperando una referencia confirmada';return 0.
        def near(ref):
            x,y,w,h=box;px,py,pw,ph=ref
            return (0<gap<.85 and .45<h/max(1,ph)<2.2 and .35<w/max(1,pw)<2.8
                    and abs(x+w/2-px-pw/2)<max(pw*1.5,frame.shape[1]*.06)
                    and abs(y+h/2-py-ph/2)<max(ph*.8,frame.shape[0]*.06))
        # Original screen test, OR the same test against the reference carried with
        # the measured own-camera motion (world-fixed person while we turn).
        continuous=near(previous) or (carried is not None and carried!=previous and near(carried))
        color,parts=lock.similarity(frame,box)
        from .anonymous import appearance,body_parts,likeness,part_likeness
        current=appearance(frame,box);current_parts=body_parts(frame,box)
        prior=self.last_appearance if self.last_appearance is not None else lock.reference
        prior_parts=self.last_parts if self.last_parts is not None else lock.part_reference
        adjacent=(prior_parts is not None and likeness(prior,current)>=.65
                  and part_likeness(prior_parts,current_parts)>=.50)
        temporal=continuous and score>=.85 and adjacent and not self.blocked
        def accept():
            self.box=tuple(box);self.carried=self.box;self.last_appearance=current;self.last_parts=current_parts
            self.accepted_at=stamp;self.last_exit=None
        options=tracked_people(candidates,frame.shape) if candidates is not None else None
        if options is not None:
            self.detector_missing=True
            overlapping=[c for c in options if iou(c,box)>.25]
            crossing=(len(overlapping)>1 or any(iou(a,b)>.12 for a in overlapping for b in options if a is not b))
            if crossing:
                strong=[c for c in options if c[4]>=.60]
                certain=any(iou(a,box)>.25 and iou(a,b)>.12 for a in strong for b in strong if a is not b)
                repeated=(self.crossing_box is not None and 0<stamp-self.crossing_stamp<.85
                          and (iou(self.crossing_box,box)>.30
                               or (self.crossing_carried is not None and iou(self.crossing_carried,box)>.30)))
                self.crossing_box=tuple(box);self.crossing_carried=self.crossing_box;self.crossing_stamp=stamp
                if certain or repeated or self.blocked:
                    self.blocked=True;self.reason='Cruce de personas: esperando separación';return 0.
                # YOLO may split one turning avatar into a torso and a body.
                # One weak hypothesis is not yet a confirmed second person;
                # keep only an already fresh, strong track, without learning.
                if continuous and score>=.75 and color>=.55 and parts>=.40 and stamp-self.confirmed<.65:
                    accept();self.reason='Detector ambiguo · continuidad cauta';return .55
                self.reason='Detector ambiguo: esperando corroboración';return 0.
            self.crossing_box=None;self.crossing_carried=None
            if overlapping:
                c=overlapping[0];dc,dp=lock.similarity(frame,c)
                supported=(dc>=.55 and dp>=.40 and color>=.48 and parts>=.35)
                # A gradual turn can expose an entirely different palette on
                # the back. Match adjacent accepted frames while the tracker
                # stays strong and a single current person overlaps it. Never
                # use this to reacquire, cross people, or rewrite the gallery.
                temporal_detection=(temporal and len(overlapping)==1 and iou(c,box)>.50
                    and likeness(prior,appearance(frame,c))>=.60
                    and part_likeness(prior_parts,body_parts(frame,c))>=.45)
                supported=supported or temporal_detection
                if supported and continuous:
                    # The detector can repair a frozen, low-score box only with
                    # strong appearance and overlap. Never promote the stale box.
                    if score<.35:
                        if dc>=.67 and dp>=.55 and iou(c,box)>.5:
                            self.reseed=tuple(c[:4]);self.box=self.reseed;self.carried=self.reseed
                            self.confirmed=stamp;self.blocked=False
                            self.detector_missing=False
                            self.reason='Continuidad reparada con detección actual';return .60
                    else:
                        accept();self.confirmed=stamp;self.blocked=False
                        self.detector_missing=False
                        # Gallery learning retains its stricter immutable tether.
                        lock.check(frame,box,candidates,stamp)
                        self.reason=('Rastreo continuo · cambio de pose corroborado' if temporal_detection and (color<.48 or parts<.35)
                                     else 'Seguimiento corroborado · persona ya elegida');return score
                if dc<.40 or color<.40:
                    self.blocked=True;self.reason='Apariencia contradictoria: conservando referencia';return 0.
        if self.blocked or not continuous:
            self._note_exit(frame,stamp)
            self.reason='Continuidad interrumpida: recuperando referencia';return 0.
        age=stamp-self.confirmed
        # A tracker can follow a tree perfectly. Its confidence proves continuity,
        # NOT personhood. Bridge short detector misses, but never renew the person
        # lease from the track itself; a fresh overlapping person must renew it.
        if temporal and score>=.90 and color>=.48 and parts>=.35 and age<=STRONG_PERSON_LEASE_S:
            accept();self.reason='MixFormer continuo · objetivo elegido'
            return score
        # Soft detector dropout has a bounded lease. Lower tracker confidence
        # uses a shorter lease; no gallery learning during this interval.
        supported=((color>=.48 and parts>=.35 or temporal) and
                   ((score>=.65 and age<=2.) or (score>=.35 and age<=.65)))
        if supported:
            accept()
            if not self.detector_missing and age<=.6:
                self.reason='Seguimiento continuo · corroboración vigente';return score
            self.reason='Continuidad visual · detector pendiente'
            # A brief missed detection must not cancel an already strong
            # MixFormer track on every turn. Keep its score only with strong
            # current appearance, continuous geometry and recent corroboration.
            if score>=.85 and (color>=.65 and parts>=.50 or temporal) and age<=1.2:
                self.reason='Rastreo fuerte vigente · detector pendiente'
                return score
            return min(score,.69)
        self._note_exit(frame,stamp)
        self.reason=('Confirmación de persona vencida: buscando mi referencia' if age>STRONG_PERSON_LEASE_S
                     else 'Evidencia insuficiente: buscando mi referencia');return 0.

    def _carry(self,frame,stamp,box):
        """Carry a copy of the reference (and of a recent crossing box) with the measured
        own-camera motion. The original reference self.box is never moved."""
        self.ego=None;previous=self.carried
        try:
            from .elevation import small_gray
            cur=small_gray(frame)
        except Exception:
            return previous
        prev,prev_stamp=self.prev_small,self.prev_small_stamp
        self.prev_small,self.prev_small_stamp=cur,stamp
        if previous is None or prev is None or prev.shape!=cur.shape or not 0<stamp-prev_stamp<=EGO_MAX_GAP_S:
            return previous
        shift=ego_shift(prev,cur,tuple(b for b in (previous,self.box,box) if b is not None)+self.masks,frame.shape)
        if shift is None:return previous
        dx,dy,strong=shift
        if not strong:
            # Weak background estimate: trust it only when the tracker moved the same
            # way (two independent measurements agreeing), never on its own.
            if box is None:return previous
            mx=(box[0]+box[2]/2)-(previous[0]+previous[2]/2);my=(box[1]+box[3]/2)-(previous[1]+previous[3]/2)
            if math.hypot(mx-dx,my-dy)>max(EGO_AGREE_PX,.15*math.hypot(dx,dy)) or math.hypot(dx,dy)<EGO_AGREE_PX:
                return previous
        self.ego=(round(dx,1),round(dy,1),'fuerte' if strong else 'débil+rastreador')
        moved=(previous[0]+dx,previous[1]+dy,previous[2],previous[3])
        h,w=frame.shape[:2];cx,cy=moved[0]+moved[2]/2,moved[1]+moved[3]/2
        if not (0<=cx<=w and 0<=cy<=h):
            # The carried reference left the image: the person left the view. That is
            # a loss; re-entry belongs to the formal recovery (stricter appearance,
            # three fresh confirmations), never to a reference drifting back.
            self.carried=None
            return None
        self.carried=moved
        if self.crossing_carried is not None:
            c=self.crossing_carried;self.crossing_carried=(c[0]+dx,c[1]+dy,c[2],c[3])
        return moved

    def _note_exit(self,frame,stamp):
        """Contract for the search (engine): side and closeness of the LAST ACCEPTED box.
        Fixed at the first rejection after an acceptance (lost_at) and dated by that
        acceptance (last_seen); further rejections never renew it. Cleared on accept."""
        if self.box is None or self.last_exit is not None or not math.isfinite(self.accepted_at):return
        h,w=frame.shape[:2];x,y,bw,bh=self.box;cx=(x+bw/2)/w
        side='left' if cx<EXIT_EDGE else 'right' if cx>1-EXIT_EDGE else None
        self.last_exit=dict(lost_at=stamp,last_seen=self.accepted_at,side=side,close=bool(bh/h>=EXIT_CLOSE),
                            box=tuple(round(v,1) for v in self.box))
