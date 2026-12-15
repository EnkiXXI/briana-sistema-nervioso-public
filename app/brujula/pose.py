"""Pose v1 HUD decoder + delta observer. ISOLATED PROTOTYPE (26704), not wired to the cabin.

Contract (Briana, "definitivo para sincronizarnos"):
  ROI (normalized) x=.55 y=.925 w=.44 h=.065 ; 48 columns x 5 rows.
  Row 0  c0..7  colours CYAN,YELLOW,MAGENTA,GREEN,BLUE,RED,YELLOW,CYAN (same as Grip)
         c8..47 the 40 bits of 0x5A67D18E23, LSB first.
  Rows 1 and 3: 96-bit payload = 12 bytes; row 1 holds bytes 0..5, row 3 bytes 6..11,
         each byte LSB first along the columns; multi-byte fields little endian.
  Row 2 = complement of row 1 ; row 4 = complement of row 3.
  byte0      0x11 valid v1 | 0x10 shader-declared invalid (v1)
  bytes1..3  cameraY  q = round(y*100) + 8388608   (centi-units, 24 bit)
  bytes4..6  rootY    same format (renderer world origin; accepted as root only after audit)
  byte7      pitch    round((pitch_deg + 90) * 255 / 180)     (sign to be confirmed by renders)
  byte8      scale    round(matrix_y_scale * 16)  (scale 1 -> 16)
  byte9      tick     floor(_Time.y * 10) % 256
  byte10     0xA7
  byte11     CRC-8, polynomial 0x07, init 0, over bytes 0..10

Values are Unity WORLD UNITS of the local camera / renderer origin. They are not distance
to terrain, not clearance and not proof of physical flight. Pure: numpy only, no I/O.
"""
import math
import numpy as np
from .hud_colors import signature_matches, binary_reader

ROI = (.55, .925, .44, .065)
COLS, ROWS = 48, 5
SIGNATURE_COLORS = np.array([(0, 255, 255), (255, 255, 0), (255, 0, 255), (0, 255, 0),
                             (0, 0, 255), (255, 0, 0), (255, 255, 0), (0, 255, 255)], float)   # RGB
SIGNATURE_BITS = 0x5A67D18E23
COLOR_TOLERANCE = 55          # same as the existing HUD decoders
VALID, SHADER_INVALID = 0x11, 0x10
GUARD_BYTE = 0xA7
Y_OFFSET = 8388608
MIN_CELL_PX = 3


def crc8(data, poly=0x07, init=0):
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _bit(rgb):
    """Strict black/white cell (same thresholds as Touch/Wing/Grip); None if ambiguous."""
    if np.max(rgb) < 75:
        return 0
    if np.min(rgb) > 185:
        return 1
    return None


def _cells(frame, roi):
    h, w = frame.shape[:2]
    x, y, rw, rh = roi
    if rw * w / COLS < MIN_CELL_PX or rh * h / ROWS < MIN_CELL_PX:
        return None
    out = np.zeros((ROWS, COLS, 3), float)
    for r in range(ROWS):
        y0, y1 = int((y + rh * (r + .25) / ROWS) * h), int((y + rh * (r + .75) / ROWS) * h)
        for c in range(COLS):
            x0, x1 = int((x + rw * (c + .25) / COLS) * w), int((x + rw * (c + .75) / COLS) * w)
            patch = frame[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)]
            if not patch.size:
                return None
            out[r, c] = np.median(patch.reshape(-1, 3), axis=0)[::-1]      # BGR -> RGB
    return out


def _reject(reason, stamp, **extra):
    return dict(valid=False, reason=reason, values=None, stamp=stamp, **extra)


def decode(frame, stamp, roi=ROI):
    """BGR frame -> dict(valid, reason, values, stamp). values only when everything checks."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3:
        return _reject('frame_invalid', stamp)
    if not (isinstance(stamp, (int, float)) and math.isfinite(stamp)):
        return _reject('stamp_invalid', stamp)
    cells = _cells(frame, roi)
    if cells is None:
        return _reject('roi_too_small', stamp)
    if not signature_matches(cells[0, :8], SIGNATURE_COLORS, COLOR_TOLERANCE):
        return _reject('signature_colors', stamp)
    read_bit = binary_reader(cells[0, 8:], [(SIGNATURE_BITS >> i) & 1 for i in range(40)])
    header = [read_bit(v) for v in cells[0, 8:]]
    if None in header:
        return _reject('ambiguous_cell', stamp, row=0)
    if any(b != (SIGNATURE_BITS >> i) & 1 for i, b in enumerate(header)):
        return _reject('signature_bits', stamp)
    rows = []
    for r in range(1, ROWS):
        bits = [read_bit(v) for v in cells[r]]
        if None in bits:
            return _reject('ambiguous_cell', stamp, row=r)
        rows.append(bits)
    if any(a == b for a, b in zip(rows[0], rows[1])) or any(a == b for a, b in zip(rows[2], rows[3])):
        return _reject('complement', stamp)
    payload = []
    for bits in (rows[0], rows[2]):
        for k in range(6):
            payload.append(sum(bits[8 * k + j] << j for j in range(8)))
    if payload[10] != GUARD_BYTE:
        return _reject('guard_byte', stamp)
    if crc8(payload[:11]) != payload[11]:
        return _reject('crc', stamp)
    if payload[0] == SHADER_INVALID:
        return _reject('shader_invalid', stamp, tick=payload[9])
    if payload[0] != VALID:
        return _reject('version', stamp, version=payload[0])
    cam = payload[1] | payload[2] << 8 | payload[3] << 16
    root = payload[4] | payload[5] << 8 | payload[6] << 16
    if payload[8] == 0:
        return _reject('scale_zero', stamp)
    values = dict(camera_y=(cam - Y_OFFSET) / 100., root_y=(root - Y_OFFSET) / 100.,
                  pitch_deg=payload[7] * 180. / 255. - 90., pitch_code=payload[7],
                  scale=payload[8] / 16., scale_code=payload[8], tick=payload[9],
                  unit='unidades de mundo de Unity (no distancia al terreno)')
    return dict(valid=True, reason='ok', values=values, stamp=stamp, raw=payload)


class PoseObserver:
    """Relative vertical deltas from consecutive VALID Pose samples, with explicit discontinuities.

    Produces an estimate only from a continuous chain of valid samples of one context
    (source/world token) and one scale, whose shader tick advances consistently with the
    capture clock and whose speed stays plausible. Anything else resets the baseline and
    returns no estimate. A small teleport (inside the speed and tick limits) is NOT
    detectable: it would appear as a real delta. That limit is declared, not hidden.
    """
    TICK_HZ = 10.
    STALE_S = .4            # capture age at observation time (same as the cabin's frame guard)
    GAP_S = .5              # longer without a valid sample breaks the chain
    TICK_SLACK = 2          # ticks of tolerance between shader time and capture time
    MAX_SPEED = 20.         # world units/s on root or camera Y; faster = teleport/reset

    def __init__(self):
        self.reset('init')

    def reset(self, reason):
        self.baseline = None; self.last = None; self.reason = reason; self.context = None; self.samples = 0

    def mark_baseline(self):
        """Use the latest valid sample as the reference (e.g. just before a burst)."""
        if self.last is None:
            return False
        self.baseline = dict(self.last); self.samples = 1
        return True

    def _out(self, state, **extra):
        return dict(state=state, reason=self.reason, estimate=None, **extra)

    def observe(self, sample, now, context=None):
        if context != self.context:
            had = self.context is not None
            self.reset('context_change' if had else 'init'); self.context = context
        if not sample or not sample.get('valid'):
            self.reason = 'invalid:' + str((sample or {}).get('reason'))
            if self.last is not None and now - self.last['stamp'] > self.GAP_S:
                self.reset('gap'); self.context = context
            return self._out('invalid')
        stamp = sample['stamp']
        capture_started=sample.get('capture_started',stamp)
        if (type(capture_started) not in (int,float) or not math.isfinite(capture_started)
                or not capture_started<=stamp or not 0<=now-capture_started<=self.STALE_S):
            self.reason = 'stale'
            return self._out('stale')
        v = sample['values']
        cur = dict(stamp=stamp, capture_started=capture_started, tick=v['tick'], camera_y=v['camera_y'], root_y=v['root_y'],
                   scale_code=v['scale_code'], pitch_deg=v['pitch_deg'])
        if self.last is not None:
            dt = stamp - self.last['stamp']
            if dt <= 0:
                self.reason = 'replayed_stamp'
                return self._out('duplicate')
            if cur['tick'] == self.last['tick']:
                # Same shader tick: no new information (10 Hz shader time, ~30 Hz capture).
                # A frozen video repeats it; the chain then breaks by 'gap' when a new
                # tick finally arrives more than GAP_S after the last distinct one.
                self.reason = 'repeated_tick'
                return self._out('duplicate')
            discontinuity = None
            if dt > self.GAP_S:
                discontinuity = 'gap'
            elif cur['scale_code'] != self.last['scale_code']:
                discontinuity = 'scale_change'
            else:
                advance = (cur['tick'] - self.last['tick']) % 256
                # PrintWindow can spend ~300 ms copying a frame. Its image time
                # lies within the measured call interval, not necessarily at
                # return time. Do not increase a global clock tolerance: bound
                # it by BOTH measured acquisition intervals. Replay samples
                # without intervals preserve the original point-time rule.
                minimum=max(0.,capture_started-self.last['stamp'])*self.TICK_HZ
                maximum=(stamp-self.last.get('capture_started',self.last['stamp']))*self.TICK_HZ
                if not minimum-self.TICK_SLACK <= advance <= maximum+self.TICK_SLACK:
                    discontinuity = 'tick_inconsistent'          # frozen video, world reload, skip
                elif max(abs(cur['root_y'] - self.last['root_y']), abs(cur['camera_y'] - self.last['camera_y'])) / dt > self.MAX_SPEED:
                    discontinuity = 'speed'                      # teleport / respawn / origin shift
            if discontinuity:
                self.reset(discontinuity); self.context = context; self.last = cur
                return self._out('discontinuity')
        self.last = cur
        if self.baseline is None:
            self.baseline = dict(cur); self.samples = 1; self.reason = 'baseline'
            return self._out('baseline')
        self.samples += 1; self.reason = 'ok'
        est = dict(delta_root_y=round(cur['root_y'] - self.baseline['root_y'], 2),
                   delta_camera_y=round(cur['camera_y'] - self.baseline['camera_y'], 2),
                   # integration copy: a Pose v2 pitch without its validity bit stays absent (None)
                   pitch_deg=None if cur['pitch_deg'] is None else round(cur['pitch_deg'], 1),
                   span_s=round(stamp - self.baseline['stamp'], 3),
                   samples=self.samples, unit='unidades de mundo · relativo a la línea base · no altura sobre el terreno')
        return dict(state='estimate', reason='ok', estimate=est)
