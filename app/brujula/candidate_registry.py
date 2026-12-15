"""Passive registry of PENDING person candidates with a dated TTL and region cooldown (26760, Glosa).

Purpose: an uncertain figure (attention hint, acquisition / release / recovery pending)
must not hold the body forever. Each pending figure gets ONE confirmation window that
starts at its first fresh observation and is never extended. When it expires without
confirmation, its image region is put on cooldown: a new pending choice inside that
region is reported as not selectable until the cooldown ends.

What this module does NOT do (by contract):
  * It never removes a figure from the detections. An ignored/cooled-down figure is
    still a person for obstacle, crossing, contact and flight checks: ``present()``
    always lists every fresh figure, cooled-down or not. Integration must veto a CHOICE
    (e.g. clear the pending confirmation), never filter the candidate list that
    crossing checks use.
  * It never assigns identity, never confirms anyone and never emits actions.
  * It does not touch the frozen acquisition modules (anonymous / target_lifecycle).

Freshness rules:
  * Scope = an opaque token (generation, selection revision, origin, ...). Any change
    clears everything: nothing from another source/selection/origin counts.
  * Only NEW captures count: a stamp <= the last accepted stamp is ignored (it neither
    starts, refreshes nor extends anything). A capture older than ``max_age_s`` at
    observation time is ignored too.
  * A pending figure that is not seen for more than ``max_gap_s`` is dropped (gap, no
    cooldown) but its window is remembered as a ghost until it would have expired: if
    it reappears in the same region it RESUMES the original window. A flickering
    detector therefore cannot restart (prolong) the pending hold.
  * A pending choice inside a cooled-down region is not started (event, not an error).
  * Regions, ghosts AND pending boxes follow the camera only through a MEASURED image
    shift (e.g. ego_shift). When the camera/body moved and no shift was measured, all of
    them are discarded rather than guessed: an old box could otherwise be associated
    with a different person after a turn. (A discarded pending gets a NEW window if
    it is seen again; that requires the camera to move without measurement, which a
    pending hold itself prevents.)

Use: this limits ONLY waiting/attention on uncertain figures (``may_wait``). It never
gates a confirmed recovery (the caller just calls ``confirmed``), never removes people
from obstacle/veto lists, never deletes detections.

Pure Python, imports only math. Boxes are (x, y, w, h[, score]) in frame pixels.
"""
import math

PENDING_TTL_S = 3.0      # one confirmation window per figure, from its first fresh observation
COOLDOWN_S = 15.0        # an expired region is not selectable for this long
MAX_GAP_S = .8           # unseen longer than this -> dropped, never extended
MAX_AGE_S = .4           # capture age accepted at observation time
MATCH_IOU = .30          # same pending figure across consecutive observations


def _iou(a, b):
    ix = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]); iy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0: return 0.
    inter = ix * iy
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)


def _box(b):
    if b is None or len(b) < 4: return None
    v = tuple(float(x) for x in b[:4])
    if not all(math.isfinite(x) for x in v) or v[2] <= 0 or v[3] <= 0: return None
    return v


def _shift(box, dx, dy):
    return (box[0] + dx, box[1] + dy, box[2], box[3])


class CandidateRegistry:
    def __init__(self, pending_ttl_s=PENDING_TTL_S, cooldown_s=COOLDOWN_S, max_gap_s=MAX_GAP_S,
                 max_age_s=MAX_AGE_S, match_iou=MATCH_IOU):
        self.pending_ttl_s = pending_ttl_s; self.cooldown_s = cooldown_s; self.max_gap_s = max_gap_s
        self.max_age_s = max_age_s; self.match_iou = match_iou
        self.token = None; self.reset('init')

    def reset(self, reason='reset'):
        self.pending = []      # dicts: box, first, last, count
        self.ghosts = []       # dropped pending windows: box, first (resume, never restart)
        self.regions = []      # dicts: box, until, since
        self.figures = []      # latest fresh figures (all of them), for present()
        self.figures_stamp = None
        self.last_stamp = float('-inf'); self.events = []; self.reason = reason

    # ------------------------------------------------------------------ input
    def observe(self, token, stamp, *, pending=(), figures=(), now=None, shift=None, moving=False):
        """One fresh capture.

        pending : boxes the caller currently treats as pending choices (may be empty)
        figures : every person-like box of this capture (obstacles; never filtered here)
        now     : monotonic time of the call (staleness check); defaults to stamp
        shift   : (dx, dy) measured image shift of the background since the previous
                  accepted capture (camera rotation), or None if not measured
        moving  : the camera/body was commanded to move since the previous capture
        Returns the list of events produced by this capture (also kept in .events).
        """
        events = []
        if token != self.token:
            if self.token is not None: events.append(dict(event='scope_changed'))
            self.reset('contexto cambiado'); self.token = token
        now = stamp if now is None else now
        if not (isinstance(stamp, (int, float)) and math.isfinite(stamp)):
            self.events = [dict(event='ignored', reason='sello inválido')]; return self.events
        if stamp <= self.last_stamp:
            self.events = [dict(event='ignored', reason='captura repetida o desordenada')]; return self.events
        if not 0 <= now - stamp <= self.max_age_s:
            self.events = [dict(event='ignored', reason='captura obsoleta')]; return self.events
        self.last_stamp = stamp
        # Regions follow only a measured background shift; unmeasured motion discards them.
        if shift is not None and all(isinstance(v, (int, float)) and math.isfinite(v) for v in shift[:2]):
            dx, dy = shift[0], shift[1]
            self.regions = [dict(r, box=_shift(r['box'], dx, dy)) for r in self.regions]
            for p in self.pending: p['box'] = _shift(p['box'], dx, dy)
            self.ghosts = [dict(g, box=_shift(g['box'], dx, dy)) for g in self.ghosts]
        elif moving and (self.regions or self.ghosts or self.pending):
            events.append(dict(event='regions_discarded', reason='movimiento sin desplazamiento medido',
                               n=len(self.regions) + len(self.ghosts), pending=len(self.pending)))
            self.regions = []; self.ghosts = []; self.pending = []
        self.regions = [r for r in self.regions if stamp < r['until']]
        self.ghosts = [g for g in self.ghosts if stamp - g['first'] < self.pending_ttl_s]
        self.figures = [b for b in (_box(f) for f in figures) if b is not None]; self.figures_stamp = stamp
        seen = []
        for raw in pending:
            b = _box(raw)
            if b is None: continue
            match = max(self.pending, key=lambda p: _iou(p['box'], b), default=None)
            if match is not None and _iou(match['box'], b) > self.match_iou and match not in seen:
                match['box'] = b; match['last'] = stamp; match['count'] += 1; seen.append(match)
            elif any(_iou(r['box'], b) > self.match_iou for r in self.regions):
                events.append(dict(event='pending_refused', box=b, reason='región en enfriamiento'))
            else:
                ghost = max(self.ghosts, key=lambda g: _iou(g['box'], b), default=None)
                if ghost is not None and _iou(ghost['box'], b) > self.match_iou:
                    self.ghosts.remove(ghost)
                    entry = dict(box=b, first=ghost['first'], last=stamp, count=ghost['count'] + 1)
                    events.append(dict(event='pending_resumed', box=b, first=ghost['first']))
                else:
                    entry = dict(box=b, first=stamp, last=stamp, count=1)
                    events.append(dict(event='pending_started', box=b, stamp=stamp))
                self.pending.append(entry); seen.append(entry)
        keep = []
        for p in self.pending:
            if p not in seen and stamp - p['last'] > self.max_gap_s:
                events.append(dict(event='pending_dropped', box=p['box'], reason='hueco sin observación nueva'))
                self.ghosts.append(dict(box=p['box'], first=p['first'], count=p['count']))
                continue
            if stamp - p['first'] >= self.pending_ttl_s:
                self.regions.append(dict(box=p['box'], since=stamp, until=stamp + self.cooldown_s))
                events.append(dict(event='candidate_expired', box=p['box'], first=p['first'], observations=p['count'],
                                   cooldown_until=stamp + self.cooldown_s))
                continue
            keep.append(p)
        self.pending = keep
        self.events = events
        return events

    def confirmed(self, box, stamp):
        """A confirmed choice or a confirmed recovery: no longer uncertain.

        Ends its pending window without cooldown and lifts any cooldown/ghost that
        overlaps it (a confirmed person is never held back by an old expiry)."""
        b = _box(box)
        if b is None: return False
        before = len(self.pending) + len(self.regions) + len(self.ghosts)
        self.pending = [p for p in self.pending if _iou(p['box'], b) <= self.match_iou]
        self.regions = [r for r in self.regions if _iou(r['box'], b) <= self.match_iou]
        self.ghosts = [g for g in self.ghosts if _iou(g['box'], b) <= self.match_iou]
        return len(self.pending) + len(self.regions) + len(self.ghosts) < before

    # ----------------------------------------------------------------- output
    def may_wait(self, box, stamp):
        """May the body still WAIT/LOOK (attention hold, stop-to-confirm) for this figure?

        False once its dated window expired or inside a cooldown region. Only for holds:
        never an obstacle/veto test, never a gate on a confirmed recovery."""
        return self.selectable(box, stamp)

    def any_wait_allowed(self, boxes, stamp):
        """Is any of these pending figures still allowed to hold the body? (wait/attention only)"""
        return any(self.may_wait(b, stamp) for b in boxes)

    def selectable(self, box, stamp):
        """May this box be CHOSEN as a pending/new candidate now? (Never an obstacle test.)"""
        b = _box(box)
        if b is None: return False
        for r in self.regions:
            if stamp < r['until'] and _iou(r['box'], b) > self.match_iou:
                return False
        for p in self.pending:
            if _iou(p['box'], b) > self.match_iou and stamp - p['first'] >= self.pending_ttl_s:
                return False
        return True

    def present(self, stamp, max_age_s=None):
        """Every fresh figure of the last capture, INCLUDING cooled-down ones (obstacles/people)."""
        max_age_s = self.max_age_s if max_age_s is None else max_age_s
        if self.figures_stamp is None or not 0 <= stamp - self.figures_stamp <= max_age_s:
            return []
        return list(self.figures)

    def remaining(self, box, stamp):
        """Seconds left in this figure's confirmation window, or None if it is not pending."""
        b = _box(box)
        for p in self.pending:
            if b is not None and _iou(p['box'], b) > self.match_iou:
                return max(0., self.pending_ttl_s - (stamp - p['first']))
        return None

    def status(self, stamp):
        return dict(token=self.token, pending=[dict(box=p['box'], age_s=round(stamp - p['first'], 3), observations=p['count'])
                                               for p in self.pending],
                    cooldown=[dict(box=r['box'], left_s=round(r['until'] - stamp, 3)) for r in self.regions if stamp < r['until']],
                    figures=len(self.present(stamp)), last_events=list(self.events), reason=self.reason,
                    note='enfriamiento solo para ELEGIR; toda figura sigue siendo persona/obstáculo')
