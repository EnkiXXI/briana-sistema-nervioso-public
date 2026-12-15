"""Own screen-fixed layer recognised by OBSERVED camera turns. 26736 addendum (Glosa).

Field: with the VRChat facial mirror ON (Companion: needed for flight, personal OR facial)
the detector sees Briana's own miniature at the top right (live bbox
879.5,42.1,41.7,51.0 on 960x540) and acquisition stops every tour for a
«figura en examen». This is NOT a fixed-corner mask: a region is never excluded
blindly, a real person may stand there, and the layer may move or be resized.

Evidence. A detection belongs to a layer fixed to the SCREEN when, between two
NEW observations of the same box, the camera demonstrably turned while the box
did not move:
  * image odometry: phase correlation of the background (HUD bands and every
    detection box masked) between consecutive processed frames, integrated only
    over an unbroken chain (gap <= MAX_STEP_GAP_S, response >= MIN_RESPONSE);
    displacement >= MIN_SHIFT_PX; or
  * measured Pose pitch: change >= MIN_PITCH_DEG between samples of one continuous
    Pose segment (works on textureless sky, where image odometry abstains);
and the box stayed within STILL_PX(+STILL_FRAC*h) of where it was FIRST seen, with
the same size (SIZE_TOL) and a similar appearance (APPEAR_MIN, deliberately
moderate: the mirror content changes with head pose and transparency).
A layer is CONFIRMED after EVENTS such events in at least DIRECTIONS distinct
directions/axes (x+, x-, y+, y-, pitch+, pitch-) spanning MIN_SPAN_S.

Conservative rules.
  * A still box with a still camera is never evidence (no turn, no event).
  * A box near the horizontal centre (HELD_BAND) gets no events: our own head
    tracking can hold a followed world target still there while the camera turns.
  * A protected box (current Companion priority track) is never removed nor learned,
    on EVERY route: the Engine publishes it with set_protect(), and filter()
    applies it also to PersonStream results (explicit protect= wins).
  * matches() is classification only (no state change) for routes that run
    their own detector, e.g. the Companion comparator's fallback: a NEW priority
    acquisition onto a confirmed own layer is refused by the Engine.
  * Unknown/learning candidates are KEPT: they keep blocking exploration.
  * A box at the same place with another size/appearance is a different
    candidate and is kept (new figure in the same corner).
  * A hypothesis whose box later moves WITH the world is dropped.
  * Everything (layers, odometry, Pose history) resets on a new generation
    (source) or frame resolution, and on a Pose discontinuity other than a gap
    or a Pose scale change (avatar reload). A result from an OLDER generation or
    an out-of-order frame never mutates the shared state and filters nothing.
  * Reference signatures are frozen: collected at event times while learning,
    never updated after confirmation, so gradual drift cannot carry a new
    similar figure into the layer.
  * Evidence must be one chain: events older than EVIDENCE_WINDOW_S are dropped
    and a learning hypothesis unseen for OBS_GAP_S loses its events.
  * A confirmed layer unseen for EXPIRE_S is forgotten and must be re-learned.
  * No probes: it only uses turns that happen anyway (search, tour, manual).

Second route, for intermittent/variable detections (live: 2 YOLOX hits in 63
frames, 37x69 then 40x56, translucent mirror). The detector cannot be asked to see
the layer on every observation, so the WIDGET itself is verified from pixels:
  * on every measured camera step (fine phase correlation, or a coarse 160x90
    fallback for large turns at 5 fps), each textured pixel votes «stayed still»
    (|I-I_prev| small while the background prediction is wrong) or «moved with the
    world"; HUD bands and the border band without a valid prediction never vote;
  * a REGION is verified where pixels stayed still in >= 2 directions and never
    moved with the world (votes decay with a 60 s half-life); it must be compact,
    outside the HUD zone (bottom 12 %) and outside the central HELD_BAND (a
    followed figure held still by our head tracking would also vote «still»);
  * a detection is removed by a region only if it really OVERLAPS verified region
    pixels (>= REGION_OVERLAP_PX inside the box, never mere proximity), lies
    almost entirely (REGION_INSIDE) within the region grown by the region's own
    size, at most REGION_WORLD_MAX of its pixels moved with the world (a real
    person behind a translucent widget moves with the world), the region's still
    pixels match their learned values NOW (replaced content keeps the detection),
    and it is the ONLY detection associated with that region in this result
    (person/widget ambiguity keeps both). Unknown/learning still blocks;
  * votes decay on every frame (60 s half-life) and a region counts only while a
    measured turn re-verified its pixels within REGION_TTL_S: without new turns
    (or across a gap) it expires by itself and the detection blocks again.
Tradeoff (explicit): calibrated on two real mirror detections only (still 4-8 %,
world 3-6 % of their pixels; Companion 0.2 % / 22 %). A real person standing exactly
behind the widget, not yet seen moving with the world, can be dropped from the
count while centred there.

Shared: the Engine owns one instance; PersonStream (acquisition, people count,
distant-figure crop review) and the tracking detector (corroboration, priority,
attention) filter through it, so every consumer sees the same detections.
Pure policy apart from cv2 on a 320x180 copy; thread-safe; no device/file/network.
"""
import math
import threading
from collections import deque
import cv2
import numpy as np
from .elevation import small_gray, background_shift, SMALL
from .hud_layout import bands as hud_bands
from .anonymous import appearance, likeness
from .targeting import iou

MIN_SHIFT_PX = 12.
MIN_PITCH_DEG = 5.
MIN_RESPONSE = .10
STILL_PX = 3.
STILL_FRAC = .04
SIZE_TOL = .08
APPEAR_MIN = .55
EVENTS = 3
DIRECTIONS = 2
MIN_SPAN_S = 1.0
MAX_STEP_GAP_S = .6
POSE_MATCH_S = .15
POSE_GAP_S = .5
EXPIRE_S = 20.
EVIDENCE_WINDOW_S = 30.
OBS_GAP_S = 1.5
REF_SIGS = 4
HELD_BAND = .18
MAX_HYPOTHESES = 12
PROTECT_S = 1.0          # a published protected box is honoured this long
COARSE_RESPONSE = .30    # 160x90 fallback for large steps (live 5 fps turns: 68-213 px)
VOTE_MARGIN = 10.        # prediction error difference (gray levels) for a pixel vote
VOTE_STILL = 8.
VOTE_HALF_LIFE_S = 60.
REGION_MIN_PX = 40       # small-image pixels (320x180)
REGION_MAX_FRAC = .25
REGION_ASPECT = 4.       # HUD bars are >= 8; the live partial widget strip was 3.2 (one sample)
REGION_HUD_ZONE = .88    # regions reaching below this fraction of the height are HUD territory
REGION_WORLD_MAX = .10
REGION_TEMPLATE_DIFF = 12.
REGION_TTL_S = 30.
REGION_OVERLAP_PX = 6    # live mirror boxes contained 10-13 region pixels
REGION_INSIDE = .85      # live mirror boxes were 0.89-1.0 inside the grown region


def _center(b):
    return (b[0] + b[2] / 2., b[1] + b[3] / 2.)


class _Hypothesis:
    __slots__ = ('ref', 'sigs', 'anchor', 'events', 'first', 'last', 'confirmed', 'confirmed_at', 'note')

    def __init__(self, box, sig, obs):
        self.ref = tuple(float(v) for v in box[:4]); self.sigs = [sig]; self.anchor = obs
        self.events = []; self.first = obs['stamp']; self.last = obs['stamp']
        self.confirmed = False; self.confirmed_at = None; self.note = 'aprendiendo'

    def same(self, box, sig):
        x, y, w, h = self.ref
        cx, cy = _center(self.ref); bx, by = _center(box)
        tol = STILL_PX + STILL_FRAC * h
        return (abs(bx - cx) <= tol and abs(by - cy) <= tol
                and abs(box[2] - w) <= SIZE_TOL * w and abs(box[3] - h) <= SIZE_TOL * h
                and sig is not None and max(likeness(sig, s) for s in self.sigs) >= APPEAR_MIN)

    def dirs(self):
        return sorted({e[1] for e in self.events})


class ScreenOverlay:
    def __init__(self):
        self.lock = threading.Lock()
        self.token = None
        self.prev = None; self.prev_stamp = None
        self.seg = 0; self.cum = (0., 0.)
        self.pose = deque(maxlen=120); self.pose_seg = 0; self.pose_last = None; self.pose_scale = None
        self.hyps = []
        self.last_obs = float('-inf')
        self.removed = 0; self.transitions = deque(maxlen=32)
        self.protected = None; self.protected_at = None
        self._clear_votes()
        self.reason = 'sin observaciones'

    # ------------------------------------------------------------ inputs
    def note_pose(self, now, status):
        """Control loop, every tick: measured pitch with its own continuity segment."""
        p = status or {}
        age = p.get('age_s'); v = p.get('values') or {}
        ok = (p.get('valid') and p.get('tick_live') and p.get('capture_recent')
              and isinstance(age, (int, float)) and 0 <= age <= .4)
        try:
            pitch = float(v.get('pitch_deg')) if ok else None
            scale = float(v.get('scale')) if ok else None
        except (TypeError, ValueError):
            pitch = scale = None
        with self.lock:
            if p.get('observer_state') == 'discontinuity' and p.get('observer_reason') != 'gap':
                # Reload, teleport or scale change: the own layers may have changed too.
                self._forget('Pose: discontinuidad (%s)' % p.get('observer_reason'))
            if pitch is None or not math.isfinite(pitch):
                return
            if scale is not None and self.pose_scale is not None and abs(scale - self.pose_scale) > .01:
                self._forget('Pose: cambio de escala')
            self.pose_scale = scale
            stamp = now - age
            if self.pose_last is None or stamp - self.pose_last > POSE_GAP_S:
                self.pose_seg += 1
            if self.pose and stamp <= self.pose[-1][0]:
                return
            self.pose.append((stamp, pitch, self.pose_seg)); self.pose_last = stamp

    def _pitch_at(self, stamp):
        best = None
        for s, p, seg in self.pose:
            if abs(s - stamp) <= POSE_MATCH_S and (best is None or abs(s - stamp) < abs(best[0] - stamp)):
                best = (s, p, seg)
        return best

    def _clear_votes(self):
        self.votes = {d: np.zeros((SMALL[1], SMALL[0]), np.float32) for d in ('x+', 'x-', 'y+', 'y-')}
        self.world = np.zeros((SMALL[1], SMALL[0]), np.float32)
        self.template = np.zeros((SMALL[1], SMALL[0]), np.float32)
        self.still_at = np.full((SMALL[1], SMALL[0]), -np.inf, np.float64)
        self.vote_at = None; self.regions = []; self.cur_small = None

    def _forget(self, reason):
        """Drop every layer and break both motion chains (odometry and Pose)."""
        if any(h.confirmed for h in self.hyps) or self.regions:
            self.transitions.append(dict(event='reset', reason=reason))
        self._clear_votes()
        self.hyps = []; self.prev = None; self.seg += 1; self.cum = (0., 0.)
        self.pose.clear(); self.pose_seg += 1; self.pose_last = None
        self.reason = reason

    def _reset(self, token, reason):
        self._forget(reason)
        self.token = token; self.prev_stamp = None; self.last_obs = float('-inf'); self.pose_scale = None

    def _odometry(self, frame, stamp, boxes):
        h, w = frame.shape[:2]
        mask = np.ones((SMALL[1], SMALL[0]), np.float32); sx, sy = SMALL[0] / w, SMALL[1] / h
        for b in boxes:
            x, y, bw, bh = b[:4]
            mask[max(0, int((y - .15 * bh) * sy)):int((y + 1.15 * bh) * sy) + 1,
                 max(0, int((x - .15 * bw) * sx)):int((x + 1.15 * bw) * sx) + 1] = 0
        for bx, by, bw_, bh_ in hud_bands(None):
            mask[int(by * SMALL[1]):int((by + bh_) * SMALL[1]) + 1, int(bx * SMALL[0]):int((bx + bw_) * SMALL[0]) + 1] = 0
        cur = small_gray(frame)
        prev, prev_stamp = self.prev, self.prev_stamp
        self.prev, self.prev_stamp = cur, stamp; self.cur_small = cur
        self._decay(stamp)
        if prev is None or not 0 < stamp - prev_stamp <= MAX_STEP_GAP_S:
            self.seg += 1; return
        r = background_shift(prev, cur, mask)
        if r is None or not r[2] >= MIN_RESPONSE:
            r = self._coarse_shift(prev, cur, mask)
        if r is None:
            self.seg += 1; return                         # textureless/unreliable: chain broken
        self.cum = (self.cum[0] + r[0] / sx, self.cum[1] + r[1] / sy)
        if max(abs(r[0] / sx), abs(r[1] / sy)) >= MIN_SHIFT_PX:
            self._vote(prev, cur, r[0], r[1], stamp)

    @staticmethod
    def _coarse_shift(prev, cur, mask):
        """Half-resolution phase correlation: twice the range for large 5 fps turns."""
        size = (SMALL[0] // 2, SMALL[1] // 2)
        a = cv2.resize(prev, size, interpolation=cv2.INTER_AREA); b = cv2.resize(cur, size, interpolation=cv2.INTER_AREA)
        m = cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST)
        if m.mean() < .25:
            return None
        fa = float(a[m > 0].mean()); fb = float(b[m > 0].mean())
        A = np.where(m > 0, a, fa).astype(np.float32); B = np.where(m > 0, b, fb).astype(np.float32)
        if float(A[m > 0].std()) < 2. or float(B[m > 0].std()) < 2.:
            return None
        (dx, dy), resp = cv2.phaseCorrelate(A, B, cv2.createHanningWindow(size, cv2.CV_32F))
        return (dx * 2, dy * 2, resp) if resp >= COARSE_RESPONSE else None

    def _decay(self, stamp):
        if self.vote_at is not None and stamp > self.vote_at:
            k = .5 ** ((stamp - self.vote_at) / VOTE_HALF_LIFE_S)
            for v in self.votes.values(): v *= k
            self.world *= k
            if self.regions:
                self._regions_update(stamp)
        self.vote_at = stamp

    def _vote(self, prev, cur, dx, dy, stamp):
        W, H = SMALL
        warped = cv2.warpAffine(prev, np.float32([[1, 0, dx], [0, 1, dy]]), (W, H), borderMode=cv2.BORDER_REPLICATE)
        valid = np.ones((H, W), bool)
        for bx, by, bw_, bh_ in hud_bands(None):
            valid[int(by * H):int((by + bh_) * H) + 1, int(bx * W):int((bx + bw_) * W) + 1] = False
        ex, ey = int(abs(dx)) + 2, int(abs(dy)) + 2       # no valid world prediction there
        if dx > 0: valid[:, :ex] = False
        else: valid[:, max(0, W - ex):] = False
        if dy > 0: valid[:ey, :] = False
        else: valid[max(0, H - ey):, :] = False
        rs = np.abs(cur - prev); rw = np.abs(cur - warped)
        still = (rw - rs > VOTE_MARGIN) & (rs < VOTE_STILL) & valid
        moved = (rs - rw > VOTE_MARGIN) & (rw < VOTE_STILL) & valid
        d = ('x+' if dx > 0 else 'x-') if abs(dx) >= abs(dy) else ('y+' if dy > 0 else 'y-')
        self.votes[d][still] += 1.; self.world[moved] += 1.; self.template[still] = cur[still]
        self.still_at[still] = stamp
        self._regions_update(stamp)

    def _regions_update(self, stamp):
        W, H = SMALL
        dirs = sum((v >= .5).astype(np.int32) for v in self.votes.values())
        total = sum(self.votes.values())
        static = ((dirs >= 2) & (total >= 1.5) & (self.world < .5)
                  & (self.still_at >= stamp - REGION_TTL_S)).astype(np.uint8)   # >= 2 recent votes, re-verified
        n, lab, stats, _ = cv2.connectedComponentsWithStats(static, 8)
        regions = []
        for i in range(1, n):
            x, y, w, h, area = (int(v) for v in stats[i])
            cx = (x + w / 2.) / W
            if (area < REGION_MIN_PX or w > REGION_MAX_FRAC * W or h > REGION_MAX_FRAC * H
                    or max(w / h, h / w) > REGION_ASPECT or (y + h) / H > REGION_HUD_ZONE
                    or abs(cx - .5) < HELD_BAND):
                continue
            regions.append(dict(box=(x, y, w, h), pixels=(lab == i), area=area))
        if [r['box'] for r in regions] != [r['box'] for r in self.regions]:
            for r in regions:
                if r['box'] not in [o['box'] for o in self.regions]:
                    self.transitions.append(dict(event='region_verified', box=[v * 3 for v in r['box']], pixels=r['area']))
            for o in self.regions:
                if o['box'] not in [r['box'] for r in regions]:
                    self.transitions.append(dict(event='region_expired', box=[v * 3 for v in o['box']]))
        self.regions = regions

    def _region_of(self, frame, b):
        """Verified widget region explaining detection b, or None."""
        if not self.regions or self.cur_small is None:
            return None
        W, H = SMALL; fh, fw = frame.shape[:2]; sx, sy = W / fw, H / fh
        x0, y0 = max(0, int(b[0] * sx)), max(0, int(b[1] * sy))
        x1, y1 = min(W, int(math.ceil((b[0] + b[2]) * sx))), min(H, int(math.ceil((b[1] + b[3]) * sy)))
        if x1 <= x0 or y1 <= y0:
            return None
        world = float((self.world[y0:y1, x0:x1] >= .5).mean())
        area = float((x1 - x0) * (y1 - y0))
        for r in self.regions:
            x, y, w, h = r['box']; g = max(w, h)
            if int(r['pixels'][y0:y1, x0:x1].sum()) < REGION_OVERLAP_PX:
                continue                                  # proximity is never enough
            inside = (max(0, min(x1, x + w + g) - max(x0, x - g)) * max(0, min(y1, y + h + g) - max(y0, y - g))) / area
            if inside < REGION_INSIDE or world > REGION_WORLD_MAX:
                continue
            diff = float(np.median(np.abs(self.cur_small[r['pixels']] - self.template[r['pixels']])))
            if diff <= REGION_TEMPLATE_DIFF:
                return r
        return None

    def set_protect(self, box, stamp):
        """Engine: current Companion priority track (or None), shared by every route."""
        with self.lock:
            self.protected = None if box is None else tuple(float(v) for v in box[:4]); self.protected_at = stamp

    def _protect(self, protect, stamp):
        if protect is not None:
            return protect
        if self.protected is not None and self.protected_at is not None and abs(stamp - self.protected_at) <= PROTECT_S:
            return self.protected
        return None

    def matches(self, frame, stamp, generation, box):
        """Does this box match a CONFIRMED own layer of the current context? No mutation."""
        if frame is None or getattr(frame, 'ndim', 0) != 3 or box is None:
            return False
        with self.lock:
            if (generation, tuple(frame.shape[:2])) != self.token:
                return False
            protect = self._protect(None, stamp)
            if protect is not None and iou(box, protect) >= .3:
                return False
            sig = appearance(frame, box)
            if any(h.confirmed and stamp - h.last <= EXPIRE_S and h.same(box, sig) for h in self.hyps):
                return True
            cur, self.cur_small = self.cur_small, small_gray(frame)
            try:
                return self._region_of(frame, box) is not None
            finally:
                self.cur_small = cur

    # ------------------------------------------------------------ main entry
    def filter(self, frame, stamp, generation, candidates, reviewed=None, protect=None):
        """Observe this detection result and return (kept_candidates, kept_reviewed, info).
        Only boxes matching a CONFIRMED screen-fixed layer are removed."""
        candidates = list(candidates or []); reviewed = list(reviewed or [])
        if frame is None or getattr(frame, 'ndim', 0) != 3:
            return candidates, reviewed, dict(removed=[], confirmed=0, reason='sin imagen')
        with self.lock:
            token = (generation, tuple(frame.shape[:2]))
            if token != self.token and self.token is not None and (
                    (isinstance(generation, (int, float)) and isinstance(self.token[0], (int, float))
                     and generation < self.token[0])
                    or (self.prev_stamp is not None and stamp <= self.prev_stamp)):
                # A late result of an older generation/resolution: never mutate the
                # shared state, never remove anything (unknown keeps blocking).
                return candidates, reviewed, dict(removed=[], confirmed=0, reason='resultado tardío de otro contexto')
            if token != self.token:
                self._reset(token, 'nueva fuente/generación o resolución: capas propias por re-aprender')
            protect = self._protect(protect, stamp)
            all_boxes = [c for c in candidates if len(c) >= 4]
            for r in reviewed:
                if len(r) >= 4 and not any(iou(r, c) > .6 for c in all_boxes):
                    all_boxes.append(r)
            fresh = self.prev_stamp is None or stamp > self.prev_stamp
            if fresh:
                self._odometry(frame, stamp, all_boxes + [h.ref for h in self.hyps])
            sigs = [appearance(frame, b) for b in all_boxes]
            if fresh and stamp > self.last_obs:
                self.last_obs = stamp
                self._learn(frame, stamp, all_boxes, sigs, protect)
            now_conf = [h for h in self.hyps if h.confirmed and stamp - h.last <= EXPIRE_S]
            if not fresh and self.regions:
                self.cur_small = small_gray(frame)

            def overlay(b):
                if protect is not None and iou(b, protect) >= .3:
                    return None
                sig = appearance(frame, b)
                return next((h for h in now_conf if h.same(b, sig)), None) or self._region_of(frame, b)
            verdict = {}
            for b in candidates + reviewed:
                if len(b) >= 4 and id(b) not in verdict:
                    verdict[id(b)] = overlay(b)
            # One raw proposal can be returned again by crop review. Identical
            # geometry across the two routes is ONE observation, not evidence of
            # two people. Only unique one-to-one pairs within one pixel qualify;
            # never collapse two detections in one route or merely overlapping boxes.
            canonical = {k: k for k in verdict}
            def duplicate(a, b):
                return len(a) >= 4 and len(b) >= 4 and all(abs(float(a[i])-float(b[i])) <= 1. for i in range(4))
            for r in reviewed:
                matches = [c for c in candidates if duplicate(c, r)]
                if len(matches) == 1 and sum(duplicate(matches[0], q) for q in reviewed) == 1:
                    canonical[id(r)] = id(matches[0])
            # Distinct people/widget ambiguity still keeps every detection.
            region_hits = {}
            for k, v in verdict.items():
                if isinstance(v, dict):
                    region_hits.setdefault(id(v), set()).add(canonical[k])
            for k, v in list(verdict.items()):
                if isinstance(v, dict) and len(region_hits[id(v)]) > 1:
                    verdict[k] = None
            kept, kept_rev, removed = [], [], []
            for c in candidates:
                (removed if verdict.get(id(c)) else kept).append(c)
            for r in reviewed:
                (removed if verdict.get(id(r)) else kept_rev).append(r)
            self.removed += len(removed)
            info = dict(removed=[[round(float(v), 1) for v in b[:4]] for b in removed],
                        confirmed=len(now_conf), learning=len(self.hyps) - len(now_conf), regions=len(self.regions))
            return kept, kept_rev, info

    def _learn(self, frame, stamp, boxes, sigs, protect):
        W = frame.shape[1]
        pitch = self._pitch_at(stamp)
        obs = dict(stamp=stamp, seg=self.seg, cum=self.cum, pitch=pitch)
        for h in list(self.hyps):
            if stamp - h.last > EXPIRE_S:
                if h.confirmed:
                    self.transitions.append(dict(event='expired', box=list(h.ref), reason='no vista %.0f s' % EXPIRE_S))
                self.hyps.remove(h)
            elif not h.confirmed and stamp - h.last > OBS_GAP_S and h.events:
                h.events = []; h.note = 'evidencia interrumpida: sin observación %.1f s' % OBS_GAP_S
        for b, sig in zip(boxes, sigs):
            if sig is None:
                continue
            h = next((h for h in self.hyps if h.same(b, sig)), None)
            if h is None:
                self._moved_with_world(b, obs)
                if len(self.hyps) >= MAX_HYPOTHESES:
                    self.hyps.remove(min(self.hyps, key=lambda h: (h.confirmed, h.last)))
                self.hyps.append(_Hypothesis(b, sig, obs))
                continue
            if not h.confirmed and stamp - h.last > OBS_GAP_S:
                h.events = []; h.anchor = obs
            h.last = stamp
            a = h.anchor
            held = abs(_center(b)[0] / W - .5) < HELD_BAND
            protected = protect is not None and iou(b, protect) >= .3
            if held or protected:
                h.anchor = obs; h.note = 'zona de seguimiento propio' if held else 'pista prioritaria protegida'
                continue
            dx, dy = obs['cum'][0] - a['cum'][0], obs['cum'][1] - a['cum'][1]
            event = None
            if a['seg'] == obs['seg'] and max(abs(dx), abs(dy)) >= MIN_SHIFT_PX:
                event = ('x' if abs(dx) >= abs(dy) else 'y') + ('+' if (dx if abs(dx) >= abs(dy) else dy) > 0 else '-')
            elif (a['pitch'] and obs['pitch'] and a['pitch'][2] == obs['pitch'][2]
                  and abs(obs['pitch'][1] - a['pitch'][1]) >= MIN_PITCH_DEG):
                event = 'pitch' + ('+' if obs['pitch'][1] > a['pitch'][1] else '-')
            if event:
                h.events.append((stamp, event)); h.anchor = obs
                h.events = [e for e in h.events if stamp - e[0] <= EVIDENCE_WINDOW_S]
                if not h.confirmed and len(h.sigs) < REF_SIGS:
                    h.sigs.append(sig)                       # frozen once confirmed
                if (not h.confirmed and len(h.events) >= EVENTS and len(h.dirs()) >= DIRECTIONS
                        and h.events[-1][0] - h.events[0][0] >= MIN_SPAN_S):
                    h.confirmed = True; h.confirmed_at = stamp; h.note = 'capa fija de pantalla observada'
                    self.reason = 'capa propia confirmada por giros observados'
                    self.transitions.append(dict(event='confirmed', box=list(h.ref), events=len(h.events), dirs=h.dirs()))
            elif a['seg'] != obs['seg'] and not (a['pitch'] and obs['pitch'] and a['pitch'][2] == obs['pitch'][2]):
                h.anchor = obs                               # no usable motion chain from the old anchor

    def _moved_with_world(self, box, obs):
        """A detection overlapping a hypothesis but displaced like the background:
        that hypothesis was a world object, never a screen layer."""
        bx, by = _center(box)
        for h in list(self.hyps):
            if iou(box, h.ref) < .2 and math.dist(_center(h.ref), (bx, by)) > max(h.ref[2], h.ref[3]) * 1.5:
                continue
            a = h.anchor
            if a['seg'] != obs['seg']:
                continue
            dx, dy = obs['cum'][0] - a['cum'][0], obs['cum'][1] - a['cum'][1]
            mag = math.hypot(dx, dy)
            if mag < MIN_SHIFT_PX:
                continue
            mx, my = bx - _center(h.ref)[0], by - _center(h.ref)[1]
            if math.hypot(mx - dx, my - dy) <= .5 * mag:
                if h.confirmed:
                    self.transitions.append(dict(event='invalidated', box=list(h.ref), reason='se movió con el mundo'))
                self.hyps.remove(h)

    # ------------------------------------------------------------ reporting
    def pop_transitions(self):
        with self.lock:
            out = list(self.transitions); self.transitions.clear(); return out

    def status_dict(self):
        with self.lock:
            return dict(confirmed=[dict(box=[round(v, 1) for v in h.ref], events=len(h.events), dirs=h.dirs(),
                                        since=h.confirmed_at, last_seen=h.last) for h in self.hyps if h.confirmed],
                        learning=[dict(box=[round(v, 1) for v in h.ref], events=len(h.events), dirs=h.dirs(), note=h.note)
                                  for h in self.hyps if not h.confirmed][:4],
                        regions=[dict(box=[v * 3 for v in r['box']], pixels=r['area']) for r in self.regions],
                        removed_total=self.removed, reason=self.reason,
                        generation=self.token[0] if self.token else None,
                        note='capa propia fija a la pantalla reconocida por giros observados; '
                             'no es máscara de zona ni reconocimiento universal de espejos')
