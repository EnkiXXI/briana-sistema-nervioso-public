"""Dual Pose reader (v1 + experimental v2) for the SAME ROI. Integration candidate, passive.

Each geometry (v1 5x48, v2 7x48, v2 5x72) has its own colour-cell positions and its own
40-bit header, so a wrong geometry fails closed. Per frame:
  1. cheap colour pre-check of the 8 signature cells for each geometry (preferred first);
  2. full decode only where the colours match;
  3. a valid packet, or a shader-invalid one, is final;
     a HEADER mismatch moves on to the next geometry;
     any later failure (ambiguous payload, complement, CRC, guard, version...) is FINAL:
     a damaged panel is never re-read with another protocol.
  4. if no geometry matches, the exact v1 result is returned (v1 behaviour/counters kept).
A v1 panel therefore always yields exactly brujula.pose.decode's result.

to_sample() turns a v2 packet into the telemetry/observer sample shape. A pitch WITHOUT
its validity bit is None (never -90 and never 0). Orientation travels apart, for the
passive heading receiver; it never feeds the Pose observer or any order.
"""
import math
import numpy as np
from .pose import decode as decode_v1, ROI, SIGNATURE_COLORS, COLOR_TOLERANCE
from .hud_colors import signature_matches
from . import pose_v2

GEOMETRY = {'v1': (5, 48), 'v2_7x48': (7, 48), 'v2_5x72': (5, 72)}
HEADER_REASONS_V1 = ('signature_bits',)
HEADER_REASONS_V2 = ('header',)


def colours_match(frame, roi, rows, cols):
    """Median of the 8 signature cells only (same sampling as the decoders)."""
    try:
        h, w = frame.shape[:2]
    except Exception:
        return False
    x, y, rw, rh = roi
    if rw * w / cols < 3 or rh * h / rows < 3:
        return False
    y0, y1 = int((y + rh * .25 / rows) * h), int((y + rh * .75 / rows) * h)
    cells = []
    for c in range(8):
        x0, x1 = int((x + rw * (c + .25) / cols) * w), int((x + rw * (c + .75) / cols) * w)
        patch = frame[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)]
        if not patch.size:
            return False
        cells.append(np.median(patch.reshape(-1, 3), axis=0)[::-1])
    return signature_matches(np.array(cells, float), SIGNATURE_COLORS, COLOR_TOLERANCE)


def to_sample(p, stamp):
    """v2 packet -> telemetry sample (shape of brujula.pose.decode results)."""
    base = dict(stamp=stamp, protocol='v2', layout=p.get('layout'))
    if not p.get('valid'):
        return dict(base, valid=False, reason=p.get('reason'), values=None, orientation=None)
    pitch_ok = p['pitch'] is not None
    values = dict(camera_y=p['camera_y'], root_y=p['root_y'],
                  pitch_deg=p['pitch'] if pitch_ok else None,
                  pitch_code=(int(math.floor((p['pitch'] + 90) * 255 / 180 + .5)) if pitch_ok else None),
                  pitch_valid=pitch_ok, scale=p['scale'], scale_code=int(round(p['scale'] * 16)), tick=p['tick'],
                  unit='unidades de mundo de Unity (no distancia al terreno)')
    orientation = dict(flags=p['flags'], camera_yaw=p['camera_yaw'], body_yaw=p['body_yaw'], roll=p['roll'],
                       pitch=p['pitch'], reference='+Z del mundo (convención), no norte geográfico')
    return dict(base, valid=True, reason='ok', values=values, orientation=orientation)


class DualPoseDecoder:
    def __init__(self, layouts=('v1', 'v2_7x48', 'v2_5x72'), v1=None):
        self.layouts = tuple(layouts); self.preferred = 'v1'
        self.counts = {}
        # v1 hook (frame, stamp) -> sample: PoseTelemetry passes a late-bound pose_telemetry.decode,
        # so the original 0.1.15 spies/monkeypatches on that name keep observing every v1 decode.
        self.v1 = v1

    def _v1(self, frame, stamp, roi):
        return self.v1(frame, stamp) if (self.v1 is not None and roi is ROI) else decode_v1(frame, stamp, roi)

    def _count(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1

    def decode(self, frame, stamp, roi=ROI):
        order = [self.preferred] + [l for l in self.layouts if l != self.preferred]
        for layout in order:
            rows, cols = GEOMETRY[layout]
            if not colours_match(frame, roi, rows, cols):
                continue
            self._count('full:' + layout)
            if layout == 'v1':
                r = self._v1(frame, stamp, roi)
                if r.get('reason') in HEADER_REASONS_V1:
                    continue
                if r.get('valid'): self.preferred = 'v1'
                return dict(r, protocol='v1', layout='v1')
            p = pose_v2.decode_v2(frame, layout, roi)
            if p.get('reason') in HEADER_REASONS_V2 or p.get('reason') == 'colors':
                continue
            if p.get('valid'): self.preferred = layout
            return to_sample(p, stamp)
        self._count('fallback_v1')
        return dict(self._v1(frame, stamp, roi), protocol='none', layout=None)
