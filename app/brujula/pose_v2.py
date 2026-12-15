"""Pose and heading codec with simulated fixtures and live desktop decoding.

The roaming pilot currently checks the 5x72 layout. The original experimental
protocol description below also documents the other layout used by tests.

Contract (Briana's proposal, with the clarifications marked [G] documented in the report):
  header 40 bits 0x71E4A9235D (Pose v1 0x5A67D18E23, lab heading 0x6B3C91D7A5)
  b0   0x31 valid / 0x30 shader-invalid (-> packet invalid, never a pose/heading)
  b1-3 camera Y  (Pose v1 encoding: value*100 + 8388608, little endian)
  b4-6 root Y    (same)
  b7   pitch  code*180/255-90           b8 scale code/16      b9 tick (10 Hz, mod 256)
  b10  guard 0xC9
  b11-12 camera yaw u16 (360/65536)     b13-14 body yaw u16   b15 roll code*360/255-180
  b16  flags: bit0 camera yaw, bit1 body yaw, bit2 roll, bit3 pitch valid; bits 4-7 = 0
  b17  CRC8 (poly 0x07, init 0 [G]) over b0..b16
  Fields without their flag must be 0 (pitch without bit3 = 0). [G] bit0 requires bit3
  and pitch code not in {0,255}; bit2 requires bit0; scale code 0 is invalid (as v1).
Geometry (ROI .55,.925,.44,.065 of the frame):
  v2_7x48: row0 = 8 colour cells + 40 header bits; rows 1,3,5 data (48 bits each),
           rows 2,4,6 their complements.
  v2_5x72: row0 = 8 colour cells + 40 header bits + 24 fixed alternating bits
           0,1,0,1... (col 48 = 0) [G]; rows 1,3 data (72 bits), rows 2,4 complements.
  Bit k of the 144-bit stream = byte k//8, bit k%8 (LSB first); data rows in order.
  v1 (5x48, Pose header) is decoded by the INSTALLED-equivalent review/brujula/pose.decode.
"""
from functools import lru_cache
import math
import sys
from pathlib import Path
import numpy as np

from .pose import crc8, SIGNATURE_COLORS, SIGNATURE_BITS as POSE_V1_HEADER, ROI   # integration copy
from .pose import decode as decode_v1
from .hud_colors import signature_matches, binary_reader

HEADER_V2 = 0x71E4A9235D
VALID, INVALID = 0x31, 0x30
GUARD = 0xC9
Y_OFFSET = 8388608
PATTERN_72 = [(c % 2) for c in range(24)]          # cols 48..71: 0,1,0,1,...
LAYOUTS = {'v2_7x48': dict(rows=7, cols=48), 'v2_5x72': dict(rows=5, cols=72)}
MIN_CELL_PX = 3


# ------------------------------------------------------------------ payload
def _q3(v):
    return int(max(0, min(16777215, math.floor(v * 100 + .5) + Y_OFFSET)))


def encode(camera_y=1.5, root_y=0., pitch=0., scale=1.25, tick=0, camera_yaw=None, body_yaw=None, roll=None,
           pitch_valid=True, valid=True, flags=None, guard=GUARD, crc=None):
    f = flags if flags is not None else ((1 if camera_yaw is not None else 0) | (2 if body_yaw is not None else 0)
                                         | (4 if roll is not None else 0) | (8 if pitch_valid else 0))
    cy, ry = _q3(camera_y), _q3(root_y)
    b = [VALID if valid else INVALID, cy & 255, cy >> 8 & 255, cy >> 16, ry & 255, ry >> 8 & 255, ry >> 16,
         int(min(255, max(0, math.floor((pitch + 90) * 255 / 180 + .5)))) if f & 8 else 0,
         int(min(255, max(0, math.floor(scale * 16 + .5)))), tick % 256, guard]
    yc = int(round((camera_yaw or 0) * 65536 / 360)) & 65535 if f & 1 else 0
    yb = int(round((body_yaw or 0) * 65536 / 360)) & 65535 if f & 2 else 0
    b += [yc & 255, yc >> 8, yb & 255, yb >> 8,
          int(min(255, max(0, math.floor(((roll or 0) + 180) * 255 / 360 + .5)))) if f & 4 else 0, f]
    b.append(crc8(bytes(b)) if crc is None else crc)
    return bytes(b)


def parse(b):
    """Semantic checks on 18 bytes -> dict(valid, reason, ...)."""
    if len(b) != 18:
        return dict(valid=False, reason='length')
    if crc8(b[:17]) != b[17]:
        return dict(valid=False, reason='crc')
    if b[10] != GUARD:
        return dict(valid=False, reason='guard')
    if b[0] == INVALID:
        return dict(valid=False, reason='shader_invalid', tick=b[9])
    if b[0] != VALID:
        return dict(valid=False, reason='version')
    f = b[16]
    if f & 0xF0:
        return dict(valid=False, reason='flags_reserved')
    yc = b[11] | b[12] << 8; yb = b[13] | b[14] << 8
    if (not f & 1 and yc) or (not f & 2 and yb) or (not f & 4 and b[15]) or (not f & 8 and b[7]):
        return dict(valid=False, reason='field_without_flag')
    if (f & 1 and (not f & 8 or b[7] in (0, 255))) or (f & 4 and not f & 1):
        return dict(valid=False, reason='flag_inconsistent')
    if b[8] == 0:
        return dict(valid=False, reason='scale_zero')
    cy = b[1] | b[2] << 8 | b[3] << 16; ry = b[4] | b[5] << 8 | b[6] << 16
    return dict(valid=True, reason='ok', flags=f, tick=b[9],
                camera_y=(cy - Y_OFFSET) / 100., root_y=(ry - Y_OFFSET) / 100., scale=b[8] / 16.,
                pitch=b[7] * 180 / 255 - 90 if f & 8 else None,
                camera_yaw=yc * 360 / 65536 if f & 1 else None, body_yaw=yb * 360 / 65536 if f & 2 else None,
                roll=b[15] * 360 / 255 - 180 if f & 4 else None, raw=list(b))


# ------------------------------------------------------------------ panel fixture
_BGR = [tuple(int(v) for v in c[::-1]) for c in SIGNATURE_COLORS]


def bitgrid(data, layout):
    """rows x cols of bits/colour indices for a v1 or v2 panel (fixture)."""
    if layout == 'v1':
        rows, cols, header, pattern = 5, 48, POSE_V1_HEADER, []
    else:
        rows, cols = LAYOUTS[layout]['rows'], LAYOUTS[layout]['cols']; header = HEADER_V2
        pattern = PATTERN_72 if cols == 72 else []
    bits = [(data[k // 8] >> (k % 8)) & 1 for k in range(len(data) * 8)]
    grid = [[None] * cols for _ in range(rows)]
    for c in range(cols):
        grid[0][c] = ('C', c) if c < 8 else (header >> (c - 8)) & 1 if c < 48 else pattern[c - 48]
    for d in range((rows - 1) // 2):
        for c in range(cols):
            v = bits[d * cols + c]
            grid[1 + 2 * d][c] = v; grid[2 + 2 * d][c] = 1 - v
    return grid


def draw(frame, data, layout, roi=ROI):
    """Paint the panel into the ROI of a BGR frame (in place) with exact cell edges."""
    h, w = frame.shape[:2]; x, y, rw, rh = roi
    grid = bitgrid(data, layout); rows, cols = len(grid), len(grid[0])
    for r in range(rows):
        y0, y1 = int(round((y + rh * r / rows) * h)), int(round((y + rh * (r + 1) / rows) * h))
        for c in range(cols):
            x0, x1 = int(round((x + rw * c / cols) * w)), int(round((x + rw * (c + 1) / cols) * w))
            v = grid[r][c]
            frame[y0:y1, x0:x1] = _BGR[v[1]] if isinstance(v, tuple) else (255, 255, 255) if v else (0, 0, 0)
    return frame


# ------------------------------------------------------------------ decoder
@lru_cache(maxsize=8)
def _grid(h, w, roi, rows, cols):
    """Group identical sampling footprints so median reductions are batched."""
    x, y, rw, rh = roi
    groups = {}
    for r in range(rows):
        y0, y1 = (int((y + rh * (r + f) / rows) * h) for f in (.25, .75))
        for c in range(cols):
            x0, x1 = (int((x + rw * (c + f) / cols) * w) for f in (.25, .75))
            groups.setdefault((max(1, y1-y0), max(1, x1-x0)), []).append((r, c, y0, x0))
    result = []
    for (height, width), locations in groups.items():
        r, c, yy, xx = np.array(locations).T
        result.append((r, c, yy[:, None, None] + np.arange(height)[None, :, None],
                       xx[:, None, None] + np.arange(width)[None, None, :]))
    return result


def _cells(frame, roi, rows, cols):
    h, w = frame.shape[:2]
    x, y, rw, rh = roi
    if rw*w/cols < MIN_CELL_PX or rh*h/rows < MIN_CELL_PX:
        return None
    if min(x,y) < 0 or x+rw > 1 or y+rh > 1:
        return None
    out = np.empty((rows, cols, 3), float)
    for r, c, yy, xx in _grid(h, w, tuple(roi), rows, cols):
        patches = frame[yy, xx].reshape(len(r), -1, 3)
        out[r,c] = np.median(patches, axis=1)[:, ::-1]
    return out


def decode_v2(frame, layout, roi=ROI):
    rows, cols = LAYOUTS[layout]['rows'], LAYOUTS[layout]['cols']
    cells = _cells(frame, roi, rows, cols)
    if cells is None:
        return dict(valid=False, reason='size', layout=layout)
    if not signature_matches(cells[0, :8], SIGNATURE_COLORS, 55):
        return dict(valid=False, reason='colors', layout=layout)
    known = [(HEADER_V2 >> i) & 1 for i in range(40)] + (PATTERN_72 if cols == 72 else [])
    reader = binary_reader(cells[0, 8:], known)
    if [reader(v) for v in cells[0, 8:]] != known:
        return dict(valid=False, reason='header', layout=layout)
    rowsb = [[reader(v) for v in row] for row in cells[1:]]
    if any(None in r for r in rowsb):
        return dict(valid=False, reason='ambiguous', layout=layout)
    data_rows = rowsb[0::2]; comp_rows = rowsb[1::2]
    if any(a + b != 1 for d, cpl in zip(data_rows, comp_rows) for a, b in zip(d, cpl)):
        return dict(valid=False, reason='complement', layout=layout)
    bits = [v for row in data_rows for v in row]
    data = bytes(sum(bits[n * 8 + i] << i for i in range(8)) for n in range(18))
    return dict(parse(data), layout=layout)


def decode_dual(frame, stamp, roi=ROI, layouts=('v1', 'v2_7x48', 'v2_5x72')):
    """Try each geometry; each has its own header, so a wrong geometry fails closed."""
    tried = {}
    for layout in layouts:
        if layout == 'v1':
            r = decode_v1(frame, stamp, roi)
            r = dict(r, layout='v1')
        else:
            r = decode_v2(frame, layout, roi)
        if r.get('valid') or r.get('reason') == 'shader_invalid':
            return dict(r, tried=tried)
        tried[layout] = r.get('reason')
    return dict(valid=False, reason='no_layout', tried=tried)


def heading_view(p):
    """Adapter to heading_candidate.HeadingReceiver.observe_decoded (identity/age stay the caller's)."""
    if not p.get('valid'):
        return dict(valid=False, reason=p.get('reason'))
    return dict(valid=True, reason='ok', tick=p['tick'], camera_yaw=p['camera_yaw'], body_yaw=p['body_yaw'],
                pitch=p['pitch'] if p['pitch'] is not None else 0., roll=p['roll'], flags=p['flags'])
