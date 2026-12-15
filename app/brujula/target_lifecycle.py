"""Explicit new anonymous selection after prolonged loss, not reidentification.

Manual/profile targets never expire here. A fresh candidate must survive six
observations over two seconds AFTER eight seconds without the old target.
26760: other people no longer veto the release just by being in view or
comparable in size; any figure that CROSSES the candidate (anonymous.crossing),
an old appearance that recovery could accept, an off-centre candidate, a stale
source or a live track still do. Choice among separated people and the pending
preference are AnonymousLock.acquire's.
No files, devices, or inferred identity names.
"""
import math
from .anonymous import AnonymousLock, crossing
from .tracking_continuity import tracked_people
from .targeting import iou


class NewTargetGate:
    def __init__(self):
        self.last_seen=None;self.stamp=float('-inf');self.candidate=AnonymousLock()

    def reset(self):
        self.__init__()

    def observe(self,lock,frame,candidates,stamp,*,eligible,tracking):
        if not math.isfinite(stamp) or stamp<=self.stamp:
            self.candidate.reset();return None
        self.stamp=stamp
        if not eligible or tracking:
            self.last_seen=stamp;self.candidate.reset();return None
        if self.last_seen is None:self.last_seen=stamp
        if candidates is None:return None
        # Only an appearance that recovery can actually accept renews its
        # priority. Partial color overlap must not veto both recovery and a
        # new selection forever (e.g. two different black/red costumes).
        known=tracked_people(candidates,frame.shape)
        for box in known:
            color,parts=lock.similarity(frame,box)
            if color>=.67 and parts>=.55:
                self.last_seen=stamp;self.candidate.reset();return None
        if stamp-self.last_seen<8.:
            self.candidate.reset();return None
        proposal=self.candidate.acquire(frame,candidates,stamp)
        # Reuse acquisition's geometry/appearance checks but require a longer
        # confirmation window. Do not commit its four-frame internal lock yet.
        self.candidate.reference=None
        c=self.candidate.previous
        if c is None or self.candidate.stamp!=stamp:
            return None   # nobody counted now: cleared, or a short detector dropout acquire tolerates
        # No expiry into a crossing, a cropped figure or a peripheral bystander.
        # Crossing figures block even at low detector confidence; separated
        # people (comparable or not) do not.
        if any(iou(other,c)<.65 and crossing(other,c) for other in known):
            self.candidate.reset();return None
        if abs((c[0]+c[2]/2)/frame.shape[1]-.5)>.28:
            self.candidate.reset();return None
        if proposal is not None and self.candidate.count>=6 and stamp-self.candidate.first>=2.:
            self.candidate.reset();self.last_seen=stamp
            return proposal
        return None
