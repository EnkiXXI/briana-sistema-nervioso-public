"""Finite anonymous approach, not a human/statue classifier or a path planner.

Only repeated fresh blocked FORWARD attempts can retire a casual goal. Named,
manual, conversation, tactile and airborne ownership are excluded by caller.
Appearance deferral applies only to choosing another casual goal for 30 s;
the detector still reports every person to collision/attention safeguards.
"""
import math
from .anonymous import appearance,body_parts,likeness,part_likeness


class BlockedApproach:
    def __init__(self):self.reset()
    def reset(self):
        self.token=None;self.stamp=float('-inf');self.since=None;self.last_block=None;self.deferred=[]
        self.reframe_until=float('-inf')
    def scope(self,token):
        if token!=self.token:self.reset();self.token=token
    def observe(self,token,stamp,note,eligible):
        self.scope(token)
        if not math.isfinite(stamp) or stamp<=self.stamp:return False
        self.stamp=stamp
        if not eligible:self.since=self.last_block=None;return False
        when=(note or {}).get('stamp');blocked=(note or {}).get('blocked')
        if not (blocked and type(when) in (int,float) and math.isfinite(when) and 0<=stamp-when<=.4):
            if self.last_block is None or stamp-self.last_block>.5:self.since=self.last_block=None
            return False
        if self.last_block is None or stamp-self.last_block>.5:self.since=stamp
        self.last_block=stamp
        return self.since is not None and stamp-self.since>=3.
    def defer(self,frame,box,stamp):
        ref=appearance(frame,box);parts=body_parts(frame,box)
        if ref is not None:self.deferred=(self.deferred+[(stamp+30.,ref,parts)])[-4:]
        self.since=self.last_block=None
        # Field replay: pitch levelling changes the crop enough to defeat a
        # colour-layout match, causing reacquisition in <2 seconds. Allow one
        # finite recovery interval before CHOOSING any anonymous companion.
        # Detector, collision, flight and named/manual target lists are intact.
        self.reframe_until=stamp+6.
    def choices(self,frame,candidates,stamp):
        if stamp<self.reframe_until:return []
        self.deferred=[x for x in self.deferred if stamp<x[0]]
        if not self.deferred:return list(candidates)
        out=[]
        for c in candidates:
            ref=appearance(frame,c);parts=body_parts(frame,c)
            if not any(likeness(a,ref)>=.85 and part_likeness(b,parts)>=.75 for _,a,b in self.deferred):out.append(c)
        return out


def stalled_progress(progress,now):
    p=progress or {};stamp=p.get('stamp')
    return bool(p.get('motion')=='stall' and p.get('confidence')=='high'
                and type(stamp) in (int,float) and math.isfinite(stamp) and 0<=now-stamp<=.35)


def approach_unavailable(note,spatial,now):
    """A terrestrial close collider vetoes choosing a NEW casual approach.

    Not a person filter and not a free-space test. Unknown/stale evidence adds
    no new veto; existing visual, motion and ownership checks still apply.
    """
    from .spatial_receiver import front_veto
    note=note or {};stamp=note.get('stamp')
    return bool(note.get('eligible') is True and type(stamp) in (int,float)
                and math.isfinite(stamp) and 0<=now-stamp<=.4
                and front_veto(spatial,now))
