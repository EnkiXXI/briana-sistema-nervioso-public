"""briana-space-visual/1: the 7 ray packets on a visual panel (GFN has no OSC). Passive decoder.

Format = space_visual_contract.json (Briana 26803; separate from Pose v2, which is untouched):
  ROI (.55, .84, .44, .075), grid 88 x 5.
  row 0: cols 0..7 signature colours; cols 8..23 = 0xB731 LSB first; cols 24..87 = col % 2.
  rows 1-2: 22 payload bytes, LSB first within each byte (first 88 bits row 1, next 88 row 2);
  rows 3-4: complements of rows 1-2.
  bytes: 0 magic 183 | 1 version 1 | 2 valid-channel bits (7) | 3 mode b0, leaseAlive b1, hide b2..4,
         upper 3 bits 0 | 4..17 seven uint16 LE: phase = high 4 bits, ratio uint12 = low 12 bits
         (4095 = unknown / no hit) | 18..19 shader tick (capture freshness ONLY) | 20..21 CRC16-CCITT-FALSE
         of bytes 0..19 (init 0xFFFF, poly 0x1021).
Freshness is the per-channel animator PHASE (same rule as the OSC SNA packets). A decoded channel is
re-encoded as (phase + .1 + .8 * ratio) / 16 and fed to the existing SpatialPackets, so staleness,
unknown and scale intervals are exactly those of the OSC spatial model. The shader tick can never
renew a frozen ray. Absence never certifies free space.
"""
import json
import math
from pathlib import Path
import numpy as np
from .hud_colors import binary_reader, signature_matches
from .spatial_receiver import SpatialPackets, RANGES, ground_clearance

CONTRACT = json.loads(Path(__file__).with_name('space_visual_contract.json').read_text(encoding='utf8'))
ROI = tuple(CONTRACT['roi'])
COLS, ROWS = CONTRACT['grid']
SIGNATURE = np.array(CONTRACT['header_colors_rgb'], dtype=float)
CHANNELS = tuple(CONTRACT['channels'])
MAGIC, VERSION, HEADER_WORD = 183, 1, 0xB731
HEADER_BITS = [bool((HEADER_WORD >> i) & 1) for i in range(16)] + [bool(c % 2) for c in range(24, COLS)]
UNKNOWN_RATIO = 4095
ESTABLISH_N = 5           # valid decodes in ONE capture context before the panel counts as bound evidence
assert tuple(CHANNELS) == tuple(RANGES) and COLS == 88 and ROWS == 5


def crc16_ccitt_false(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _bits(payload):
    return [bool((payload[i // 8] >> (i % 8)) & 1) for i in range(len(payload) * 8)]


def pack(channels, mode=0, lease_alive=False, hide=0, tick=0, valid=None):
    """Fixture/encoder: channels = 7 (phase, ratio12) or None (invalid). Returns the 22 bytes."""
    valid = [c is not None for c in channels] if valid is None else valid
    b = bytearray([MAGIC, VERSION, sum(1 << i for i, v in enumerate(valid) if v),
                   (mode & 1) | (int(bool(lease_alive)) << 1) | ((hide & 7) << 2)])
    for c in channels:
        phase, r12 = c if c is not None else (0, UNKNOWN_RATIO)
        b += int(((phase & 15) << 12) | (r12 & 0xFFF)).to_bytes(2, 'little')
    b += int(tick & 0xFFFF).to_bytes(2, 'little')
    b += crc16_ccitt_false(bytes(b)).to_bytes(2, 'little')
    return bytes(b)


def render(payload, width=1920, height=1080, roi=ROI, base=None):
    """Fixture: draw the panel as the shader would (no compression model)."""
    frame = np.zeros((height, width, 3), np.uint8) if base is None else base.copy()
    bits = _bits(payload); x, y, w, h = roi
    rows = [None, bits[:88], bits[88:], [not v for v in bits[:88]], [not v for v in bits[88:]]]
    for r in range(ROWS):
        for c in range(COLS):
            if r == 0:
                rgb = SIGNATURE[c] if c < 8 else np.full(3, 255. * HEADER_BITS[c - 8])
            else:
                rgb = np.full(3, 255. * rows[r][c])
            frame[round((y + h * r / ROWS) * height):round((y + h * (r + 1) / ROWS) * height),
                  round((x + w * c / COLS) * width):round((x + w * (c + 1) / COLS) * width)] = rgb[::-1]
    return frame


def decode(frame, roi=ROI):
    """dict(valid, reason, ...). Every failure is final (no other geometry or protocol is tried)."""
    if frame is None or getattr(frame, 'ndim', 0) != 3 or frame.shape[2] != 3:
        return dict(valid=False, reason='sin imagen')
    height, width = frame.shape[:2]; x, y, w, h = roi
    if width * w < COLS * 2 or height * h < ROWS * 2:
        return dict(valid=False, reason='panel demasiado pequeño')
    cells = np.zeros((ROWS, COLS, 3))
    for r in range(ROWS):
        ya = int((y + h * (r + .25) / ROWS) * height); yb = max(ya + 1, int((y + h * (r + .75) / ROWS) * height))
        for c in range(COLS):
            xa = int((x + w * (c + .25) / COLS) * width); xb = max(xa + 1, int((x + w * (c + .75) / COLS) * width))
            patch = frame[ya:yb, xa:xb]
            if not patch.size:
                return dict(valid=False, reason='panel fuera de imagen')
            cells[r, c] = np.median(patch.reshape(-1, 3), axis=0)[::-1]
    if not signature_matches(cells[0, :8], SIGNATURE):
        return dict(valid=False, reason='sin firma')
    bit = binary_reader(cells[0, 8:], HEADER_BITS)
    if [bit(v) for v in cells[0, 8:]] != HEADER_BITS:
        return dict(valid=False, reason='cabecera')
    data = [bit(v) for v in cells[1]] + [bit(v) for v in cells[2]]
    inv = [bit(v) for v in cells[3]] + [bit(v) for v in cells[4]]
    if None in data or None in inv:
        return dict(valid=False, reason='celda ambigua')
    if any(a == b for a, b in zip(data, inv)):
        return dict(valid=False, reason='complemento')
    payload = bytes(sum(int(data[k * 8 + i]) << i for i in range(8)) for k in range(22))
    if crc16_ccitt_false(payload[:20]) != int.from_bytes(payload[20:22], 'little'):
        return dict(valid=False, reason='crc')
    if payload[0] != MAGIC or payload[1] != VERSION:
        return dict(valid=False, reason='versión')
    if payload[2] & 0x80 or payload[3] & 0xE0:
        return dict(valid=False, reason='bits reservados')
    channels = {}
    for i, name in enumerate(CHANNELS):
        word = int.from_bytes(payload[4 + 2 * i:6 + 2 * i], 'little')
        ok = bool(payload[2] >> i & 1)
        channels[name] = dict(valid=ok, phase=word >> 12, ratio12=word & 0xFFF) if ok else dict(valid=False)
    return dict(valid=True, reason='ok', channels=channels, mode=payload[3] & 1, lease_alive=bool(payload[3] >> 1 & 1),
                hide=payload[3] >> 2 & 7, tick=int.from_bytes(payload[18:20], 'little'))


class SpaceVisual:
    """Passive receiver of the visual spatial panel. Same row semantics as SpatialPackets (OSC)."""

    def __init__(self):
        self.packets = SpatialPackets(); self.last = None; self.counts = {}; self.context = None
        self.seen = {}                     # channel -> last OBSERVED phase (visual panel is seen continuously)
        self.r12 = {}                      # channel -> uint12 ratio of the CURRENT row (quantisation interval)
        self.valid_in_context = 0

    def _count(self, k):
        self.counts[k] = self.counts.get(k, 0) + 1

    def observe(self, frame, stamp, context=None):
        if context != self.context:
            self.packets.clear(); self.seen.clear(); self.r12.clear(); self.context = context; self.valid_in_context = 0
        r = decode(frame)
        self.last = dict(r, stamp=stamp); self._count(r['reason'])
        if not r['valid']:
            return r
        self.valid_in_context += 1
        for name, c in r['channels'].items():
            if not c['valid']:
                continue
            # Unlike OSC (sent only on change), a frozen panel is OBSERVED continuously: only a phase that
            # differs from the last observation may renew a row; SpatialPackets' >0.8 s re-acceptance would
            # otherwise renew a frozen ray every 0.8 s.
            if self.seen.get(name) == c['phase']:
                continue
            self.seen[name] = c['phase']
            ratio = 1. if c['ratio12'] >= UNKNOWN_RATIO else c['ratio12'] / UNKNOWN_RATIO
            if self.packets.ingest(name, (c['phase'] + .1 + .8 * ratio) / 16, stamp):    # same rule as OSC rows
                self.r12[name] = c['ratio12']
        return r

    def established(self, context):
        return bool(context is not None and context == self.context and self.valid_in_context >= ESTABLISH_N)

    def sensors(self, now, scale):
        """SpatialPackets rows, with the panel's ratio quantisation (+-0.5/4095) propagated into the
        distance interval together with the scale quantisation (+-1/32). 4095 stays unknown."""
        out = self.packets.snapshot(now, scale)
        for name, r in out.items():
            if r.get('state') != 'hit' or name not in self.r12:
                continue
            q = self.r12[name]; lo = max(0., (q - .5) / UNKNOWN_RATIO); hi = min(1., (q + .5) / UNKNOWN_RATIO)
            r.update(ratio_min=lo, ratio_max=hi, distance_min=lo * RANGES[name] * max(0., scale - 1 / 32),
                     distance_max=hi * RANGES[name] * (scale + 1 / 32), quantisation='ratio ±0.5/4095 y escala ±1/32')
        return out

    def status(self, now, scale, context=None):
        out = dict(state='receiving' if self.last and self.last.get('valid') else 'no panel',
                   sensors=self.sensors(now, scale), source='visual briana-space-visual/1',
                   established=self.established(context if context is not None else self.context),
                   counts=dict(self.counts), note='local collider rays via shader panel; no free-space inference')
        out['root_clearance'] = ground_clearance(out, now, scale)
        if self.last and self.last.get('valid'):
            out['echo'] = dict(mode=self.last['mode'], lease_alive=self.last['lease_alive'], hide=self.last['hide'])
        return out


def merge(osc, vis, now, scale, prefer='osc'):
    """Per channel: the PREFERRED source's row if live (hit/unknown), else the other source's live row
    (brief bridge), else whatever is stale (never upgraded). prefer='visual' when the avatar's echoed
    desire is Mode 0 and the panel is established (also in Steam); 'osc' for Mode 1 or unknown mode.
    Each row says its real source. The receiver state (terminal-loss policy) stays the OSC one."""
    if not osc and not vis:
        return {}
    sensors = {}
    live = lambda r: bool(r) and r.get('state') in ('hit', 'unknown')
    for name in CHANNELS:
        o = (osc or {}).get('sensors', {}).get(name); v = (vis or {}).get('sensors', {}).get(name)
        first, second = ((v, 'visual'), (o, 'osc')) if prefer == 'visual' else ((o, 'osc'), (v, 'visual'))
        pick = first if live(first[0]) else second if live(second[0]) else first if first[0] else second if second[0] else (None, None)
        if pick[0] is not None:
            sensors[name] = dict(pick[0], source=pick[1])
    out = dict(state=(osc or {}).get('state', 'visual'), sensors=sensors, preference=prefer,
               sources=sorted({r['source'] for r in sensors.values()}),
               note='por canal: fuente preferida si está viva, si no la otra (puente); ausencia nunca es espacio libre')
    out['root_clearance'] = ground_clearance(out, now, scale)
    return out
