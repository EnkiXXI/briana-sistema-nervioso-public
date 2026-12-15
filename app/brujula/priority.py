"""Reviewed avatar gallery, never human identity/authority. No actuation or learning.

The worker has one pending capture, no queue of historical positions. A match is
only a proposal; the engine checks source/selection revisions and freshness again.

0.1.9: latency/outcome telemetry (p50/p95 of capture age at result and of
inference), explicit reject reasons, reuse of fresh engine detections, native
crops, and bounded retry with backoff after transient worker failures.
"""
import hashlib, json, math, threading, time
from collections import deque, Counter
from pathlib import Path
from dataclasses import dataclass
import cv2
import numpy as np
from .targeting import iou

FRESH_S = .4               # total capture age allowed (unchanged from 0.1.8)
SUBMIT_INTERVAL_S = .25
INIT_RETRIES = 3
JOB_ERRORS_MAX = 6
BACKOFF_BASE_S = .5          # job retry: base * 2**n, capped at 30 s
INIT_BACKOFF_S = 2.         # model load retry: base ** attempt, capped at 30 s


@dataclass
class GalleryMatch:
    box: tuple
    score: float
    sample: dict


class PriorityGate:
    """Three distinct sightings; brief loss holds identity, never stale motion."""
    def __init__(self):self.reset();self.rejects=Counter();self.last_digest=None
    def reset(self):
        self.previous=None;self.count=0;self.stamp=float('-inf');self.first=0.;self.last_reject=None;self.last_input=float('-inf')
    def update(self, match, stamp, now, eligible=True, outcome=None, digest=None):
        if not eligible or not math.isfinite(stamp) or not 0<=now-stamp<FRESH_S:
            reason='not_eligible' if not eligible else 'stale'
            self.reset();self.last_reject=reason;self.rejects[reason]+=1;return None
        if stamp<=self.last_input:
            self.last_reject='replayed';self.rejects['replayed']+=1;return None
        self.last_input=stamp
        # 26821 review: a capture path that re-delivers the SAME image with a new stamp
        # (PrintWindow of a frozen/minimised window) is one sighting, not three. It is
        # neither counted nor a reset; an animated live scene never repeats exactly.
        if digest is not None and digest==self.last_digest:
            self.last_reject='repeated_frame';self.rejects['repeated_frame']+=1;return None
        if digest is not None:self.last_digest=digest
        if match is None:
            # An explicitly empty detector pass is not a conflicting appearance.
            # Preserve sightings briefly, but return NO target or motion on a gap.
            # Ambiguous/no_match/unknown results reset, as before.
            if outcome=='no_candidates' and self.previous is not None and stamp-self.stamp<.8:
                self.last_reject='detection_gap';return None
            self.reset();self.last_input=stamp;return None
        same=self.previous is not None and stamp-self.stamp<1.8 and iou(match.box,self.previous.box)>.25
        if not same:self.count=0;self.first=stamp
        self.count+=1;self.previous=match;self.stamp=stamp;self.last_reject=None
        return match if self.count>=3 and stamp-self.first>=.5 else None


def eligible(engine):
    ascent=getattr(engine,'visual_ascent',None)
    return (engine.enabled and engine.pilot.mode=='Automático'
            and engine.target_origin!='manual' and not engine.profile_search
            and not (engine.profile_id and engine.profile_auto)
            and not engine.native_control.chat and not engine.native_control.active and not engine.native_control.intent
            and not engine.hand_hold.owns_motion and not engine.wing_flight.owns_motion
            and not (ascent is not None and ascent.owns_motion)
            and not engine.interaction.soft_paused and not engine.interaction.engaged)


def frame_digest(frame):
    """Exact-content fingerprint of a capture (repeated delivery detector, not similarity)."""
    try:
        return hashlib.blake2b(np.ascontiguousarray(frame).tobytes(),digest_size=16).hexdigest()
    except Exception:
        return None


def world_scope(engine):
    """Opaque world/instance token of the VERIFIED Steam log (None in GFN or when unknown).
    A world change invalidates every sighting from the previous world even within 1.8 s."""
    token=getattr(getattr(engine,'pose',None),'space_token',None)
    return token[0] if isinstance(token,tuple) and token else None


def percentile(values, q):
    values=sorted(v for v in values if v is not None and math.isfinite(v))
    if not values:return None
    k=(len(values)-1)*q;lo=math.floor(k);hi=math.ceil(k)
    return values[lo]+(values[hi]-values[lo])*(k-lo)


class PriorityWorker:
    def __init__(self,root,matcher_factory=None):
        self.root=Path(root);self.lock=threading.Lock();self.pending=None;self.result=None
        self.stop=threading.Event();self.wake=threading.Event();self.last_submit=0.
        self.available=(self.root/'gallery.json').is_file();self.error='';self.ms=0.
        self.matcher_factory=matcher_factory;self.taken_outcome=None;self.taken_digest=None
        self.timings=deque(maxlen=200);self.outcomes=Counter();self.errors=0;self.backoff_until=0.
        self.stale_before_inference=0;self.reused_detections=0;self.dropped_over_budget=0
        if self.available:
            self.thread=threading.Thread(target=self.run,daemon=True,name='avatar-priority');self.thread.start()
    def due(self):
        """Whether a submit now would be accepted (rate limit, backoff, availability)."""
        now=time.monotonic()
        return bool(self.available and now-self.last_submit>=SUBMIT_INTERVAL_S and now>=self.backoff_until)
    def submit(self,frame,stamp,token,candidates=None,native=None,scale=1.):
        now=time.monotonic()
        if not self.available or now-self.last_submit<SUBMIT_INTERVAL_S or now<self.backoff_until:return False
        job=dict(frame=frame.copy(),stamp=stamp,token=token,submitted=now,
                 candidates=list(candidates) if candidates is not None else None,
                 native=native.copy() if native is not None else None,scale=scale)
        with self.lock:self.pending=job
        self.last_submit=now;self.wake.set();return True
    def take(self):
        with self.lock:
            r=self.result;self.result=None
            self.taken_outcome=r[4] if r is not None else None
            self.taken_digest=r[5] if r is not None and len(r)>5 else None
        return r[:4] if r is not None else None
    def clear(self):
        with self.lock:self.pending=None;self.result=None
    def stats(self):
        rows=list(self.timings)
        age=[r['result_age_ms'] for r in rows];infer=[r['inference_ms'] for r in rows]
        return dict(samples=len(rows),result_age_p50_ms=percentile(age,.5),result_age_p95_ms=percentile(age,.95),
                    inference_p50_ms=percentile(infer,.5),inference_p95_ms=percentile(infer,.95),
                    over_budget=sum(1 for a in age if a is not None and a>=FRESH_S*1000),
                    stale_before_inference=self.stale_before_inference,reused_detections=self.reused_detections,
                    dropped_over_budget=self.dropped_over_budget,
                    outcomes=dict(self.outcomes),errors=self.errors,error=self.error)
    def _matcher(self):
        if self.matcher_factory:return self.matcher_factory()
        from .avatar_appearance import AppearanceGallery
        return AppearanceGallery(self.root)
    def run(self):
        matcher=None
        for attempt in range(1,INIT_RETRIES+1):
            try:matcher=self._matcher();self.error='';break
            except Exception as exc:
                self.error=type(exc).__name__+': '+str(exc)
                if attempt==INIT_RETRIES or self.stop.wait(min(30.,INIT_BACKOFF_S**attempt)):
                    self.available=False;return
        errors=0
        while not self.stop.is_set():
            self.wake.wait(.5);self.wake.clear()
            with self.lock:job=self.pending;self.pending=None
            if job is None:continue
            start=time.monotonic()
            if start-job['stamp']>=FRESH_S:
                self.stale_before_inference+=1;continue
            digest=frame_digest(job['frame'])
            try:
                if job['candidates'] is not None:self.reused_detections+=1
                # Optional extra-scale search uses the original capture budget.
                # Loading/warm-up may still overrun: engine freshness rejects it.
                matcher.capture_deadline=job['stamp']+FRESH_S-.03
                match=matcher.find(job['frame'],job['candidates'],job['native'],job['scale'])
                outcome=getattr(matcher,'last_outcome','match' if match else 'no_match')
                errors=0;self.error=''
            except Exception as exc:
                errors+=1;self.errors+=1;self.error=type(exc).__name__+': '+str(exc)
                # Transient failure: bounded exponential backoff, never a hot loop.
                self.backoff_until=time.monotonic()+min(30.,BACKOFF_BASE_S*2.**errors)
                if errors>=JOB_ERRORS_MAX:self.available=False;return
                self.stop.wait(min(30.,BACKOFF_BASE_S*2.**errors));continue
            done=time.monotonic();self.ms=(done-start)*1000
            self.outcomes[outcome]+=1
            self.timings.append(dict(submit_age_ms=(job['submitted']-job['stamp'])*1000,wait_ms=(start-job['submitted'])*1000,
                                     inference_ms=self.ms,result_age_ms=(done-job['stamp'])*1000,outcome=outcome))
            if done-job['stamp']>=FRESH_S:
                # 26821 review: an inference that overran the capture budget (e.g. the extra
                # tile scan) carries NO current evidence. Publishing it made the gate reset on
                # 'stale' and erase real sightings that a detection gap would have kept. It is
                # treated like a frame never submitted: no count, no reset, never motion.
                self.dropped_over_budget+=1;self.outcomes['dropped_over_budget']+=1;continue
            with self.lock:self.result=(match,job['frame'],job['stamp'],job['token'],outcome,digest)
