"""Camera-compensated «objetivo elevado» hypothesis for one tracked target. 0.1.9.

Image position alone cannot show altitude: the pilot pitches the camera to keep
the target's head centred, and a far walker's feet also climb toward the
horizon. This estimator integrates the target's vertical motion RELATIVE to
the background (phase correlation outside the target and the HUD bands), so
camera pitch cancels out. It measures a relative angular rise in body heights
since the track was seeded, nothing more: no metres, no "flying" state.

Abstains ('unknown') when it cannot separate camera from target motion:
textureless or occluded background, gaps between observations, track change.
No device, network or model access.
"""
import math
import cv2
import numpy as np

SMALL = (320, 180)
# Avatar HUD panels do not move with the camera and would bias the background
# shift toward zero. Rectangles come from hud_layout: only the active layout is
# excluded when it is known, both layouts otherwise.
from .hud_layout import bands as hud_bands
HUD_BANDS = hud_bands(None)
RISE_BODIES = .8          # both head and feet must rise this many body heights
SUSTAIN_S = 1.0           # ... continuously for this long
MIN_STEPS = 5             # ... over at least this many reliable observations
MIN_RESPONSE = .08        # phase-correlation confidence for a usable step
MAX_GAP_S = .5            # integration cannot bridge longer observation gaps
SCALE_RANGE = (.6, 1.6)   # approaching/receding changes size; rising does not much
# «Ya arriba al encontrarlo» (26603, punto 7): no baseline exists when Companion is
# first seen already high. Hypothesis from the apparent position corrected by the
# camera pitch odometry accumulated since acquisition. It assumes the camera was
# near level at acquisition (documented limitation): it is a hypothesis for a
# short, re-evaluated trial, never a claim of flight.
ARRIVAL_FEET_MAX = .42    # corrected feet above this fraction of image height
ARRIVAL_BODY_MAX = .25    # small (far) body: height below this fraction
ARRIVAL_SUSTAIN_S = 1.5
ARRIVAL_CAMERA_MAX = .12  # |background vertical motion| summed over the last 1 s, in image heights


def small_gray(frame):
    gray = cv2.cvtColor(cv2.resize(frame, SMALL, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(gray, (5, 5), 0).astype(np.float32)


def background_mask(box, shape, pad=.15, hud_layout=None):
    """1 where the background is usable, 0 over the target and HUD bands."""
    h, w = shape[:2]
    mask = np.ones((SMALL[1], SMALL[0]), np.float32)
    sx, sy = SMALL[0] / w, SMALL[1] / h
    x, y, bw, bh = box[:4]
    x0 = int(max(0, (x - bw * pad) * sx)); x1 = int(min(SMALL[0], (x + bw * (1 + pad)) * sx) + 1)
    y0 = int(max(0, (y - bh * pad) * sy)); y1 = int(min(SMALL[1], (y + bh * (1 + pad)) * sy) + 1)
    mask[y0:y1, x0:x1] = 0
    for bx, by, bw_, bh_ in (hud_bands(hud_layout) if hud_layout else HUD_BANDS):
        mask[int(by * SMALL[1]):int((by + bh_) * SMALL[1]) + 1, int(bx * SMALL[0]):int((bx + bw_) * SMALL[0]) + 1] = 0
    return mask


def background_shift(prev, cur, mask):
    """Vertical/horizontal content displacement (small-image px) and confidence."""
    if mask.mean() < .25:
        return None
    fill_p = float(prev[mask > 0].mean()); fill_c = float(cur[mask > 0].mean())
    a = np.where(mask > 0, prev, fill_p).astype(np.float32)
    b = np.where(mask > 0, cur, fill_c).astype(np.float32)
    if float(a[mask > 0].std()) < 2. or float(b[mask > 0].std()) < 2.:
        return None  # textureless: cannot tell camera from target motion
    window = cv2.createHanningWindow(SMALL, cv2.CV_32F)
    (dx, dy), response = cv2.phaseCorrelate(a, b, window)
    return dx, dy, response


class ElevationEstimator:
    def __init__(self):
        self.reset()

    def reset(self, reason='Sin referencia de altura relativa'):
        self.token = None; self.prev = None; self.prev_box = None; self.prev_stamp = None
        self.h0 = None; self.rise_top = 0.; self.rise_bottom = 0.
        self.steps = 0; self.unreliable = 0; self.since = None
        self.camera_dy = 0.; self.motion = []; self.arrival_since = None
        self.last = dict(state='unknown', reason=reason, rise_top=0., rise_bottom=0., scale=None,
                         steps=0, stamp=None, token=None, since=None,
                         arrival=dict(state='unknown', reason=reason, since=None))
        return self.last

    def _rebase(self, gray, box, stamp, token, reason):
        self.reset(reason)
        self.token = token; self.prev = gray; self.prev_box = tuple(map(float, box[:4]))
        self.prev_stamp = stamp; self.h0 = max(1., float(box[3]))
        self.last.update(state='unknown', stamp=stamp, token=token)
        return self.last

    def update(self, frame, box, stamp, token, tracking_ok=True, gray=None, hud_layout=None):
        if not math.isfinite(stamp) or box is None or not all(math.isfinite(v) for v in box[:4]) or min(box[2:4]) < 8:
            return self.reset('Rastreo inválido: altura no evaluada')
        if not tracking_ok:
            return self.reset('Seguimiento no confirmado: altura no evaluada')
        gray = small_gray(frame) if gray is None else gray
        if token != self.token or self.prev is None:
            return self._rebase(gray, box, stamp, token, 'Nueva referencia: sin línea base de altura')
        gap = stamp - self.prev_stamp
        if gap <= 0:
            return self.last
        if gap > MAX_GAP_S:
            return self._rebase(gray, box, stamp, token, 'Hueco de observación: la altura previa no se conserva')
        shift = background_shift(self.prev, gray, background_mask(box, frame.shape, hud_layout=hud_layout)
                                 * background_mask(self.prev_box, frame.shape, hud_layout=hud_layout))
        x, y, w, h = map(float, box[:4]); px, py, pw, ph = self.prev_box
        self.prev = gray; self.prev_box = (x, y, w, h); self.prev_stamp = stamp
        if shift is None or shift[2] < MIN_RESPONSE or abs(shift[1]) > SMALL[1] * .3:
            self.unreliable += 1
            if self.unreliable >= 3:
                return self._rebase(gray, box, stamp, token, 'Fondo sin textura o movimiento ambiguo: abstención')
            self.arrival_since = None
            self.last.update(state='unknown', reason='Paso sin fondo fiable', stamp=stamp,
                             arrival=dict(state='unknown', reason='Paso sin fondo fiable', since=None))
            return self.last
        self.unreliable = 0
        dy_bg = shift[1] * frame.shape[0] / SMALL[1]
        self.camera_dy += dy_bg
        self.motion = [(t, d) for t, d in self.motion if stamp - t <= 1.] + [(stamp, abs(dy_bg))]
        # Image y grows downward: a rise is negative motion relative to the background.
        self.rise_top += -((y - py) - dy_bg)
        self.rise_bottom += -((y + h - py - ph) - dy_bg)
        self.steps += 1
        scale = h / self.h0
        top, bottom = self.rise_top / h, self.rise_bottom / h
        rising = (top >= RISE_BODIES and bottom >= RISE_BODIES and SCALE_RANGE[0] <= scale <= SCALE_RANGE[1])
        if rising:
            self.since = stamp if self.since is None else self.since
        else:
            self.since = None
        if rising and self.steps >= MIN_STEPS and stamp - self.since >= SUSTAIN_S:
            state, reason = 'elevated', 'Objetivo elevado respecto al fondo (cabeza y pies), sostenido'
        elif rising:
            state, reason = 'rising', 'Subida relativa observada · confirmando'
        else:
            state = 'level'
            reason = ('Cambio de tamaño: acercamiento/alejamiento, no altura' if not SCALE_RANGE[0] <= scale <= SCALE_RANGE[1]
                      else 'Sin subida relativa suficiente')
        self.last = dict(state=state, reason=reason, rise_top=round(top, 3), rise_bottom=round(bottom, 3),
                         scale=round(scale, 3), steps=self.steps, stamp=stamp, token=token, since=self.since,
                         background_response=round(float(shift[2]), 3),
                         arrival=self._arrival(y, h, frame.shape[0], stamp))
        return self.last

    def _arrival(self, y, h, H, stamp):
        """Already-high hypothesis: corrected feet in the upper image, small body, calm camera."""
        feet = (y + h - self.camera_dy) / H
        body = h / H
        camera = sum(d for _, d in self.motion) / H
        if camera > ARRIVAL_CAMERA_MAX:
            self.arrival_since = None
            return dict(state='unknown', reason='Cámara en movimiento: posición aparente no fiable',
                        feet=round(feet, 3), body=round(body, 3), camera=round(camera, 3), since=None)
        high = feet <= ARRIVAL_FEET_MAX and body <= ARRIVAL_BODY_MAX
        if high:
            self.arrival_since = stamp if self.arrival_since is None else self.arrival_since
        else:
            self.arrival_since = None
        sustained = high and self.steps >= MIN_STEPS and stamp - self.arrival_since >= ARRIVAL_SUSTAIN_S
        reason = ('Hipótesis: lejos y por encima del horizonte aparente (sin línea base, no prueba vuelo)' if sustained
                  else 'Confirmando posición alta aparente' if high
                  else 'Cuerpo grande o pies bajo la mitad: no está claramente arriba')
        return dict(state='high' if sustained else 'pending' if high else 'not_high', reason=reason,
                    feet=round(feet, 3), body=round(body, 3), camera=round(camera, 3), since=self.arrival_since)
