"""Passive ground-exploration evidence: visual change vs estimated progress, relative sectors (26760, Glosa).

PASSIVE: reads captures, the commanded axes and sensor states; emits assessments and
events; never writes axes, never decides to walk, never advances on a timeout.

Vocabulary (deliberately NOT angles or positions):
  * sector: ordinal RELATIVE view slot inside one episode. One sector step = a measured
    background displacement of SECTOR_STEP_FRAC of the image width in the direction of
    the commanded turn (+ = right turn). Image pixels from ego_shift are NOT calibrated
    degrees; sectors are only "how many measured half-views from where we started".
    A turn that cannot be measured, or whose measured shift contradicts the commanded
    direction, makes every sector memory unreliable: it is discarded (event).
  * visual change != physical progress. With forward commanded, the background (HUD,
    Pose panel and people masked) can:
      - stay static for STALL_S of fresh captures with enough texture -> 'stall';
      - change in a way better explained by a centred EXPANSION than by no motion or
        by the measured rotation -> 'progress_estimated' (medium confidence, an image
        estimate, never a claimed translation or distance);
      - change otherwise (animated scene, moving avatars not passed in, lighting) ->
        'changed_unexplained' = unknown progress.
    Dark/flat views and missing/old captures give 'unknown', never 'stall' or progress.
  * front ray (spatial_state.sensor / spatial_receiver dict): only a 'hit' whose own
    age_s is present, finite and <= RAY_MAX_AGE_S counts. A fresh hit closer than VETO_M
    is a veto and wins over everything. A fresh farther hit only says that THIS ONE
    sampled segment had no collider before d m ('segment_to'): it is not a wide or free
    corridor. With a distance interval (distance_min / distance_low / distance_interval,
    e.g. spatial_receiver's Pose scale +-1/32) the LOWER bound is used for both the veto
    and the segment length. The veto distance is a parameter (spatial_receiver.front_veto
    uses .8 m; pass the same value so both layers agree).
    'miss', 'unknown' (e.g. ratio 1.0), 'stale', 'invalid', 'unverified', a missing or
    old age, or a non-finite distance are UNKNOWN: never free space.
  * next_sector() ranks only sectors with fresh positive evidence; with none it returns
    sector None ('unknown'), plus a look-only hint for an unobserved sector. It never
    proposes advancing because time passed.
"""
import math
import cv2
import numpy as np

FRESH_S = .4             # capture age accepted at observation
PAIR_MAX_GAP_S = .5      # consecutive captures farther apart are not compared
SECTOR_STEP_FRAC = .5    # one relative sector = half an image width of measured shift
STALL_S = 1.2            # forward commanded + static textured background this long -> stall
STATIC_DIFF = .7         # mean abs grey diff (small image) below which the background is static
MIN_CONTRAST = 6.        # grey std below which a view is too flat/dark to judge
MIN_VALID = .25          # fraction of unmasked pixels needed to judge
EXPANSION_SCALES = (1.02, 1.04, 1.07)
EXPANSION_EXPLAINS = .85  # zoomed residual must be < 85 % of the best non-zoom residual
VETO_M = .6
CLEAR_M = 2.0            # minimum point-segment length that counts as positive evidence
RAY_MAX_AGE_S = .25      # same freshness as spatial_state.MAX_AGE_S; do not relax (live gaps up to .484 s)
BLOCK_TTL_S = 30.
EVIDENCE_TTL_S = 10.
FORWARD_ON = .1
YAW_ON = .05
POSE_ROI = (.55, .925, .44, .065)   # brujula.pose.ROI — missing from hud_layout.bands() in 0.1.30


def _mask(shape, people):
    from .elevation import SMALL
    from .hud_layout import bands
    h, w = shape[:2]; sx, sy = SMALL[0] / w, SMALL[1] / h
    m = np.ones((SMALL[1], SMALL[0]), np.float32)
    for bx, by, bw, bh in (*bands(None), POSE_ROI):
        m[int(by * SMALL[1]):int((by + bh) * SMALL[1]) + 1, int(bx * SMALL[0]):int((bx + bw) * SMALL[0]) + 1] = 0
    m[int(.88 * SMALL[1]):, :] = 0
    for b in people:
        x, y, bw, bh = b[:4]
        m[max(0, int((y - .1 * bh) * sy)):int((y + 1.1 * bh) * sy) + 1,
          max(0, int((x - .1 * bw) * sx)):int((x + 1.1 * bw) * sx) + 1] = 0
    return m > 0


def _zoom(img, s):
    h, w = img.shape
    M = np.float32([[s, 0, (1 - s) * w / 2], [0, s, (1 - s) * h / 2]])
    return cv2.warpAffine(img, M, (w, h), borderMode=cv2.BORDER_REPLICATE)


def _shift(img, dx, dy):
    h, w = img.shape
    return cv2.warpAffine(img, np.float32([[1, 0, dx], [0, 1, dy]]), (w, h), borderMode=cv2.BORDER_REPLICATE)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def ray_state(sensor, veto_m=VETO_M):
    """('blocked', d) | ('segment_to', d) | ('unknown', reason) from a fresh sensor dict.

    'segment_to' = one sampled ray found no collider before d m. Not a corridor."""
    if not isinstance(sensor, dict):
        return ('unknown', 'sin sensor')
    if sensor.get('state') != 'hit':
        return ('unknown', str(sensor.get('state')))
    age = sensor.get('age_s')
    if not _num(age) or not 0 <= age <= RAY_MAX_AGE_S:
        return ('unknown', 'impacto sin edad vigente')
    d = sensor.get('distance')
    low = sensor.get('distance_min', sensor.get('distance_low'))
    if low is None and isinstance(sensor.get('distance_interval'), (tuple, list)) and len(sensor['distance_interval']) == 2:
        low = sensor['distance_interval'][0]
    if low is not None:
        if not _num(low) or low < 0 or (_num(d) and low > d):
            return ('unknown', 'intervalo de distancia inválido')
        d = low                          # conservative: closer bound for veto AND segment length
    if not _num(d) or d < 0:
        return ('unknown', 'distancia inválida')
    return ('blocked', d) if d < veto_m else ('segment_to', d)


class ExploreProgress:
    def __init__(self, veto_m=VETO_M):
        self.veto_m = veto_m; self.token = None; self.reset('init')

    def reset(self, reason='reset'):
        self.prev = None; self.prev_stamp = None; self.last_stamp = float('-inf')
        self.acc_px = 0.; self.width_px = None; self.sector = 0
        self.still_s = 0.; self.progress_s = 0.
        self.evidence = {}; self.blocked = {}; self.attempts = {}; self.observed = set()
        self.was_forward = False; self.attempt_sector = None; self.last_failed = None; self.turn_dir = 1
        self.events = []; self.last = dict(motion='unknown', reason=reason); self.reason = reason

    def _discard_sectors(self, why, events):
        if self.evidence or self.blocked or self.attempts:
            events.append(dict(event='sectors_discarded', reason=why))
        self.evidence = {}; self.blocked = {}; self.attempts = {}; self.observed = set()
        self.acc_px = 0.; self.sector = 0; self.attempt_sector = None; self.last_failed = None

    def observe(self, token, stamp, frame, *, now=None, commanded=(0., 0.), people=(), scene=None, front=None):
        """One fresh capture.

        commanded = (forward, yaw): the largest-magnitude command applied SINCE the previous
        capture (pulsed yaw counts as turning even if the stick is neutral right now).
        people = person boxes of this capture (masked: moving avatars are not progress).
        scene = SceneExplorer result; front = spatial_state.sensor('front', now).
        """
        from .elevation import small_gray
        from .tracking_continuity import ego_shift
        events = []
        if token != self.token:
            if self.token is not None: events.append(dict(event='scope_changed'))
            self.reset('contexto cambiado'); self.token = token
        now = stamp if now is None else now
        if not (isinstance(stamp, (int, float)) and math.isfinite(stamp)) or stamp <= self.last_stamp \
                or not 0 <= now - stamp <= FRESH_S:
            self.events = [dict(event='ignored', reason='captura repetida, desordenada u obsoleta')]
            return dict(self.last, ignored=True)
        self.last_stamp = stamp
        fwd = float(commanded[0] or 0.); yaw = float(commanded[1] or 0.)
        forward = fwd > FORWARD_ON and abs(yaw) < YAW_ON
        turning = abs(yaw) >= YAW_ON
        small = small_gray(frame); self.width_px = frame.shape[1]
        valid = _mask(frame.shape, people)
        out = dict(stamp=stamp, motion='unknown', confidence='low', reason='sin par de capturas', sector=self.sector)
        dt = None if self.prev_stamp is None else stamp - self.prev_stamp
        if self.prev is not None and 0 < dt <= PAIR_MAX_GAP_S and valid.mean() >= MIN_VALID:
            contrast = float(small[valid].std())
            e = ego_shift(self.prev, small, list(people), frame.shape)
            static = float(np.abs(small - self.prev)[valid].mean())
            out.update(visual_change=round(static, 3), contrast=round(contrast, 2),
                       ego=None if e is None else dict(dx_px=round(e[0], 1), dy_px=round(e[1], 1), strong=e[2]))
            if not turning and e is not None and e[2] and abs(e[0]) >= .25 * SECTOR_STEP_FRAC * frame.shape[1]:
                # The view rotated without a commanded turn (pulse between samples,
                # avatar head motion): it is measured, so it still moves the sector.
                self.acc_px += -e[0]; self.sector = int(round(self.acc_px / (SECTOR_STEP_FRAC * frame.shape[1])))
                events.append(dict(event='uncommanded_rotation', measured_px=round(-e[0], 1)))
            if turning:
                self.still_s = 0.
                if e is not None and e[2] and (abs(e[0]) < 2 or math.copysign(1, -e[0]) == math.copysign(1, yaw)):
                    self.acc_px += -e[0]
                    step = SECTOR_STEP_FRAC * frame.shape[1]
                    new = int(round(self.acc_px / step))
                    if new != self.sector: events.append(dict(event='sector', sector=new, measured_px=round(self.acc_px, 1)))
                    self.sector = new; self.turn_dir = 1 if yaw > 0 else -1
                    out.update(motion='rotation', confidence='high', reason='giro medido por el fondo')
                else:
                    why = ('giro contrario a la orden' if e is not None and e[2] else 'giro sin medida fiable')
                    self._discard_sectors(why, events)
                    out.update(motion='rotation', confidence='low', reason=why + ': sectores descartados')
            elif forward:
                if contrast < MIN_CONTRAST:
                    self.still_s = 0.
                    out.update(motion='unknown', reason='vista oscura o sin textura')
                elif static < STATIC_DIFF:
                    self.still_s += dt
                    if self.still_s >= STALL_S:
                        out.update(motion='stall', confidence='high', reason='avance ordenado y fondo inmóvil')
                    else:
                        out.update(motion='unknown', reason='fondo inmóvil, aún sin %.1f s' % STALL_S)
                else:
                    self.still_s = 0.
                    base = self.prev if e is None or not e[2] else _shift(self.prev, e[0] * small.shape[1] / frame.shape[1],
                                                                       e[1] * small.shape[0] / frame.shape[0])
                    plain = float(np.abs(small - base)[valid].mean())
                    zoomed = min(float(np.abs(small - _zoom(base, s))[valid].mean()) for s in EXPANSION_SCALES)
                    out['expansion_ratio'] = round(zoomed / max(plain, 1e-6), 3)
                    if zoomed < EXPANSION_EXPLAINS * plain:
                        self.progress_s += dt
                        out.update(motion='progress_estimated', confidence='medium',
                                   reason='cambio explicado por expansión centrada (estimación de imagen, no distancia)')
                    else:
                        out.update(motion='changed_unexplained', confidence='low',
                                   reason='cambio visual sin expansión: escena animada, figuras o luz; progreso desconocido')
            else:
                self.still_s = 0.
                out.update(motion='still', confidence='low', reason='sin orden de avance ni giro')
        elif self.prev is not None:
            self.still_s = 0.
            out['reason'] = 'hueco entre capturas o vista enmascarada' if dt is not None else out['reason']
        self.prev = small; self.prev_stamp = stamp
        # attempts: a forward segment starting in a sector
        if forward and not self.was_forward:
            self.attempts[self.sector] = self.attempts.get(self.sector, 0) + 1; self.attempt_sector = self.sector
        self.was_forward = forward
        # sensors
        fr = ray_state(front, self.veto_m)
        floor = ('confirmed' if isinstance(scene, dict) and isinstance(scene.get('stamp'), (int, float))
                 and abs(stamp - scene['stamp']) <= FRESH_S and scene.get('choice') is not None
                 and not scene.get('stalled') else 'unknown')
        out.update(front=fr[0], front_detail=fr[1], floor=floor, veto=fr[0] == 'blocked', sector=self.sector)
        if out['veto']:
            out['reason'] = 'veto frontal vigente (< %.1f m): gana a todo' % self.veto_m
        failed = out['veto'] or out['motion'] == 'stall'
        if failed:
            self.blocked[self.sector] = stamp + BLOCK_TTL_S; self.last_failed = self.sector
            events.append(dict(event='sector_blocked', sector=self.sector,
                               reason='veto frontal' if out['veto'] else 'atasco medido', until=stamp + BLOCK_TTL_S))
        if not turning:
            self.observed.add(self.sector)
            self.evidence[self.sector] = dict(stamp=stamp, front=fr, floor=floor, people=len(people))
        if self.progress_s >= 2.:
            # Evidence was about another place: forget sectors after estimated progress.
            self._discard_sectors('progreso estimado: la evidencia de sectores era de otro sitio', events)
            self.progress_s = 0.
        self.events = events; self.last = out
        return out

    def next_sector(self, stamp):
        """Best sector by FRESH positive evidence, or sector None with a look-only hint."""
        self.blocked = {s: u for s, u in self.blocked.items() if stamp < u}
        ranked = []
        for s, ev in self.evidence.items():
            if s in self.blocked or not 0 <= stamp - ev['stamp'] <= EVIDENCE_TTL_S:
                continue
            kind, d = ev['front']
            segment = kind == 'segment_to' and d >= CLEAR_M
            if kind == 'blocked':
                continue
            rank = 1 if segment and ev['floor'] == 'confirmed' else 2 if ev['floor'] == 'confirmed' else 3 if segment else None
            if rank is None:
                continue
            far = abs(s - self.last_failed) if self.last_failed is not None else 0
            ranked.append(((rank, self.attempts.get(s, 0), -far, abs(s - self.sector), -s * self.turn_dir), s, rank, ev))
        if ranked:
            key, s, rank, ev = min(ranked, key=lambda r: r[0])
            reasons = {1: 'segmento frontal sin impacto antes de %.1f m (puntual, no corredor) y suelo confirmado' % CLEAR_M,
                       2: 'suelo confirmado; rayo frontal desconocido o corto',
                       3: 'segmento frontal sin impacto antes de %.1f m (puntual, no corredor); suelo desconocido' % CLEAR_M}
            return dict(sector=s, turn=0 if s == self.sector else (1 if s > self.sector else -1), rank=rank,
                        reason=reasons[rank], evidence_age_s=round(stamp - ev['stamp'], 3))
        look = None
        for k in range(1, 9):
            c = self.sector + k * self.turn_dir
            if c not in self.observed and c not in self.blocked:
                look = c; break
        return dict(sector=None, rank=None, reason='unknown: sin evidencia fiable vigente; no avanzar por tiempo',
                    look_next=look, look_turn=None if look is None else (1 if look > self.sector else -1))

    def status(self, stamp):
        return dict(token=self.token, sector=self.sector, measured_px=round(self.acc_px, 1),
                    blocked={s: round(u - stamp, 1) for s, u in self.blocked.items() if stamp < u},
                    attempts=dict(self.attempts), last=self.last, events=list(self.events),
                    note='sectores relativos medidos en medias imágenes; no grados ni posición')
