"""Approximate head / eye localization on the tracked body, for gaze only. 0.1.9.

Built from the fictional avatar's public Unity references (eye/head/neck bone
projections, `evaluation/head_labels.json`, reference split only):

* a geometric prior: eye midpoint relative to the body box, per box shape;
* a small linear probe on FROZEN DINOv2 patch tokens (head vs. not head, and
  face-visible vs. back-of-head). DINOv2 weights are not modified; the probe
  (two logistic regressions, seed and metrics stored with it) is the only
  trained part. See evaluation/train_head_probe.py.

Outputs an anchor for where to look and a face state. It never changes the
tracked box, never sets walking distance and never triggers an ascent. An eye
point projected from bones is an anatomical approximation: when the back of the
head faces the camera, eyes are NOT reported visible (state 'back').
"""
import math
from pathlib import Path
import cv2
import numpy as np

GRID = 16                       # DINOv2-small at 224 px: 16 x 16 patch tokens
TALL = 1.35                     # same aspect split the engine uses for head-sized boxes
MIN_BOX_H = 72                  # below this the head is ~10 px: geometric fallback only
FACE_HI, FACE_LO = .70, .30
# Prior bins by box aspect (h/w), fitted on the reference split: torso views
# cluster below 1.35, whole bodies above 2.0, the middle mixes both.
BINS = (('short', 0., 1.35), ('mid', 1.35, 2.0), ('tall', 2.0, 99.))


def aspect_bin(box):
    a = box[3] / max(1., box[2])
    return next(name for name, lo, hi in BINS if lo <= a < hi)


def region(box, shape):
    """Upper part of the body box where the head lies (with a little side margin)."""
    H, W = shape[:2]
    x, y, w, h = map(float, box[:4])
    tall = h / max(1., w) >= TALL
    rh = h * (.42 if tall else .72)
    rx0 = max(0., x - .08 * w); rx1 = min(float(W), x + w * 1.08)
    ry0 = max(0., y - .03 * h); ry1 = min(float(H), y + rh)
    return (rx0, ry0, max(1., rx1 - rx0), max(1., ry1 - ry0)), tall


def prior_point(box, prior, tall=None):
    """Eye midpoint (px) and head radius (px) from the box-relative prior."""
    x, y, w, h = map(float, box[:4])
    p = prior[aspect_bin(box)]
    return (x + p['eye_x'] * w, y + p['eye_y'] * h), max(2., p['head_r'] * h), p


def patch_centers(rbox):
    """(GRID, GRID) arrays of patch-centre x and y in frame pixels (row = y)."""
    rx, ry, rw, rh = rbox
    c = (np.arange(GRID) + .5) / GRID
    xs, ys = np.meshgrid(rx + c * rw, ry + c * rh)
    return xs, ys


def sigmoid(z):
    return 1. / (1. + np.exp(-np.clip(z, -30, 30)))


class HeadModel:
    """Prior + linear probe parameters (npz). Missing file -> prior-free fallback."""
    def __init__(self, path=None, data=None):
        self.ok = False
        if data is None and path is not None and Path(path).is_file():
            data = dict(np.load(path, allow_pickle=False))
        if data:
            self.prior = {k: dict(eye_x=float(data[k + '_eye'][0]), eye_y=float(data[k + '_eye'][1]),
                                  sx=float(data[k + '_std'][0]), sy=float(data[k + '_std'][1]),
                                  head_r=float(data[k + '_head_r'][0])) for k, _, _ in BINS}
            self.w_head = np.asarray(data['w_head'], np.float32); self.b_head = float(data['b_head'][0])
            self.w_face = np.asarray(data['w_face'], np.float32); self.b_face = float(data['b_face'][0])
            self.mu = np.asarray(data['mu'], np.float32); self.sd = np.asarray(data['sd'], np.float32)
            self.ok = True

    def features(self, tokens):
        return (tokens - self.mu) / self.sd


class HeadLocator:
    def __init__(self, model, encoder=None):
        self.model = model; self.encoder = encoder

    def fallback(self, box, shape, reason):
        rbox, tall = region(box, shape)
        if self.model.ok and aspect_bin(box) != 'tall':
            # Torso-like boxes: the learned prior (reference split eye y ~.29-.33)
            # beats the 0.1.8 centre (.5). Whole bodies keep the 0.1.8 anchor
            # (.16), which matches the reference-split body mean (.152); the
            # 'tall' bin also contains some torso views and drifts lower.
            point, radius, _ = prior_point(box, self.model.prior, tall)
        else:  # 0.1.8 heuristic anchor
            x, y, w, h = box[:4]; ay = .16 if tall else .5
            point, radius = (x + .5 * w, y + ay * h), h * (.08 if tall else .16)
        method = 'prior' if self.model.ok and aspect_bin(box) != 'tall' else 'heuristic_0_1_8'
        return dict(eye=point, head=point, head_radius=radius, face='unknown', confidence=0.,
                    method=method, reason=reason, eyes_visible=False)

    def locate(self, frame, box, tokens=None):
        """tokens: optional precomputed (257, 384) DINOv2 output for region(box)."""
        if box is None or not all(math.isfinite(v) for v in box[:4]):
            return None
        if not self.model.ok:
            return self.fallback(box, frame.shape, 'Sin modelo de cabeza: proporción fija 0.1.8')
        if box[3] < MIN_BOX_H:
            return self.fallback(box, frame.shape, 'Figura pequeña: cabeza por proporción, sin ojos visibles')
        rbox, tall = region(box, frame.shape)
        if tokens is None:
            if self.encoder is None:
                return self.fallback(box, frame.shape, 'Sin codificador: proporción')
            rx, ry, rw, rh = map(int, rbox)
            crop = frame[ry:ry + rh, rx:rx + rw]
            if crop.size == 0:
                return self.fallback(box, frame.shape, 'Recorte vacío')
            tokens = self.encoder.tokens([crop])[0]
        return self.decode(tokens, box, frame.shape, rbox, tall)

    def decode(self, tokens, box, shape, rbox, tall):
        m = self.model
        patches = m.features(np.asarray(tokens)[1:])
        p_head = sigmoid(patches @ m.w_head + m.b_head).reshape(GRID, GRID)
        p_face = sigmoid(patches @ m.w_face + m.b_face).reshape(GRID, GRID)
        xs, ys = patch_centers(rbox)
        (px, py), radius, pr = prior_point(box, m.prior, tall)
        sx = max(4., 3 * pr['sx'] * box[2]); sy = max(4., 3 * pr['sy'] * box[3])
        gauss = np.exp(-.5 * (((xs - px) / sx) ** 2 + ((ys - py) / sy) ** 2))
        score = p_head * gauss
        best = float(score.max())
        if best < .15 or float(p_head.max()) < .5:
            out = self.fallback(box, shape, 'Cabeza no localizada con confianza: proporción')
            out['confidence'] = round(best, 3); return out
        w = np.where(score >= best * .5, score, 0.)
        hx = float((w * xs).sum() / w.sum()); hy = float((w * ys).sum() / w.sum())
        mask = p_head >= .5
        face = float((p_face * p_head)[mask].sum() / max(1e-6, p_head[mask].sum()))
        state = 'frontal' if face >= FACE_HI else 'back' if face <= FACE_LO else 'lateral'
        return dict(eye=(hx, hy), head=(hx, hy), head_radius=radius, face=state, face_prob=round(face, 3),
                    confidence=round(min(1., best / .6), 3), method='dino_probe', eyes_visible=state == 'frontal',
                    reason=('Ojos aproximados (rostro visible)' if state == 'frontal' else
                            'Nuca/espalda: miro a la cabeza, sin afirmar ojos' if state == 'back' else
                            'Cabeza de perfil o incierta: miro a la cabeza'))


class GazeSmoother:
    """Box-relative anchor with confidence gating, dead band and rate limit."""
    def __init__(self, alpha=.35, deadband=.012, max_rate=.6, min_conf=.45, hold=.6):
        self.alpha = alpha; self.deadband = deadband; self.max_rate = max_rate
        self.min_conf = min_conf; self.hold = hold
        self.reset()

    def reset(self):
        self.anchor = None; self.stamp = None; self.last_good = None; self.state = 'sin mirada'

    def update(self, result, box, stamp, fallback_anchor):
        x, y, w, h = map(float, box[:4])
        good = result is not None and result.get('confidence', 0) >= self.min_conf
        if good:
            ex, ey = result['eye']
            target = (min(1., max(0., (ex - x) / max(1., w))), min(1., max(0., (ey - y) / max(1., h))))
            self.last_good = stamp; self.state = result['reason']
        elif self.last_good is not None and stamp - self.last_good <= self.hold and self.anchor is not None:
            target = self.anchor; self.state = 'Mirada retenida brevemente'
        else:
            target = fallback_anchor; self.state = result['reason'] if result else 'Proporción del cuerpo'
        if self.anchor is None or self.stamp is None:
            # Start from the body-proportion anchor and move toward the eyes
            # under the same rate limit: no jump when the locator kicks in.
            self.anchor = fallback_anchor; self.stamp = stamp
            if target == fallback_anchor: return self.anchor
            self.stamp = stamp - .1
        if stamp <= self.stamp:
            return self.anchor
        dt = min(.5, stamp - self.stamp); self.stamp = stamp
        dx, dy = target[0] - self.anchor[0], target[1] - self.anchor[1]
        if math.hypot(dx, dy) < self.deadband:
            return self.anchor
        step = self.max_rate * dt
        nx, ny = self.alpha * dx, self.alpha * dy
        n = math.hypot(nx, ny)
        if n > step:
            nx, ny = nx * step / n, ny * step / n
        self.anchor = (self.anchor[0] + nx, self.anchor[1] + ny)
        return self.anchor
