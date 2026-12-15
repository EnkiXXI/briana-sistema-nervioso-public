"""Observer-only heading receiver CANDIDATE (26760, Glosa). Not installed, not wired.

Reads the separate, versioned 96-bit heading packet of the lab shader
(spatial_unity/Assets/HeadingPacket.shader, decoded first in heading_codec_lab.py)
from a captured image and keeps a conservative, dated orientation state.

It NEVER: commands the pad, integrates commands as odometry, estimates position or
trajectory, invents a heading when the packet does not carry one, or renews a value
without a NEW shader tick from a NEW capture.

Reference: yaw is measured from Unity world +Z, clockwise toward +X (atan2(x, z)).
That is a CONVENTION of the world, NOT geographic north, and it changes meaning with
every world/instance/avatar context (the caller's token).

Packet (12 bytes, little endian; rows 2/4 are complements; CRC8 over bytes 0..10):
  b0 0x21 version | b1 flags: bit0 camera yaw, bit1 body yaw, bit2 roll (shader sets
  0/2/5/7 only) | b2-3 camera yaw u16 (360/65536 deg) | b4-5 body yaw u16 | b6 pitch
  (180/255 deg, -90..90) | b7 roll (360/255 deg) | b8 tick (shader _Time*10 mod 256)
  | b9 0 | b10 0xB6 guard | b11 CRC8.

Pure decode helpers are imported READ-ONLY from review/brujula (the same Pose/HUD cell
reader and bloom-calibrated binary reader the lab used). No devices, network or I/O.
"""
import math
import sys
from collections import deque
from pathlib import Path

from .pose import _cells, crc8, SIGNATURE_COLORS          # integration copy: package-relative
from .hud_colors import signature_matches, binary_reader

SIGNATURE = 0x6B3C91D7A5          # heading header (Pose v1 is 0x5A67D18E23: must NOT decode here)
VERSION = 0x21
GUARD = 0xB6
FLAGS_ALLOWED = (0, 2, 5, 7)      # exactly what the shader can emit
TICK_HZ = 10.
TICK_MOD = 256
HALF_CYCLE_S = TICK_MOD / TICK_HZ / 2      # 12.8 s: beyond this a tick order is not verifiable
MAX_CAPTURE_AGE_S = .4            # same image freshness as the cabin
FROZEN_S = .35                    # valid packets but no new tick for this long -> frozen
TICK_SLACK = 3                    # ticks of tolerance between shader time and capture time
VERTICAL_ENTER = 80.              # |pitch| above -> camera yaw/roll unknown ...
VERTICAL_EXIT = 75.               # ... until |pitch| falls below this (hysteresis)
SMOOTH_WINDOW_S = .25
SMOOTH_MAX_SPREAD = 2.            # deg; wider = turning -> latest sample, no averaging
JUMP_DEG = 120.                   # within JUMP_WINDOW_S -> discontinuity (teleport/respawn or flick)
JUMP_WINDOW_S = .15
REFERENCE = '+Z del mundo de Unity (convención del mundo actual), NO norte geográfico'
QUANTIZATION = dict(yaw_deg=360 / 65536, pitch_deg=180 / 255, roll_deg=360 / 255)


def _bad(reason):
    return dict(valid=False, reason=reason)


def decode(frame, roi=(0, 0, 1, 1)):
    """Strict decode of one heading panel. No adaptive flip, no partial packets."""
    try:
        cells = _cells(frame, roi)
    except Exception:
        return _bad('frame')
    if cells is None:
        return _bad('size')
    if not signature_matches(cells[0, :8], SIGNATURE_COLORS, 55):
        return _bad('colors')
    header = [(SIGNATURE >> i) & 1 for i in range(40)]
    reader = binary_reader(cells[0, 8:], header)
    if [reader(v) for v in cells[0, 8:]] != header:
        return _bad('signature')
    rows = [[reader(v) for v in row] for row in cells[1:]]
    if any(None in r for r in rows):
        return _bad('ambiguous')
    if any(a + b != 1 for x, y in ((0, 1), (2, 3)) for a, b in zip(rows[x], rows[y])):
        return _bad('complement')
    bits = rows[0] + rows[2]
    b = bytes(sum(bits[n * 8 + i] << i for i in range(8)) for n in range(12))
    if b[0] != VERSION or b[9] != 0 or b[10] != GUARD:
        return _bad('version_reserved_guard')
    if crc8(b[:11]) != b[11]:
        return _bad('crc')
    flags = b[1]
    if flags not in FLAGS_ALLOWED:
        return _bad('flags')
    camera = int.from_bytes(b[2:4], 'little'); body = int.from_bytes(b[4:6], 'little')
    if (not flags & 1 and camera) or (not flags & 2 and body) or (not flags & 4 and b[7]):
        return _bad('invalid_reserved_value')
    # Camera yaw exists only off the vertical (shader: |forward.xz| > .01, ~89.4 deg).
    if flags & 1 and b[6] in (0, 255):
        return _bad('pitch_flag_inconsistent')
    if not flags & 1 and b[6] not in (0, 1, 254, 255):
        return _bad('pitch_flag_inconsistent')
    return dict(valid=True, reason='ok', flags=flags,
                camera_yaw=camera * 360 / 65536 if flags & 1 else None,
                body_yaw=body * 360 / 65536 if flags & 2 else None,
                pitch=b[6] * 180 / 255 - 90,
                roll=b[7] * 360 / 255 - 180 if flags & 4 else None,
                tick=b[8], raw=list(b))


def angular_difference(a, b):
    """Signed a - b on the circle, in (-180, 180]."""
    d = (a - b + 180) % 360 - 180
    return 180. if d == -180 else d


def circular_mean(values):
    s = sum(math.sin(math.radians(v)) for v in values); c = sum(math.cos(math.radians(v)) for v in values)
    if math.hypot(s, c) < 1e-9 * len(values):
        return None
    return math.degrees(math.atan2(s, c)) % 360


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class HeadingReceiver:
    """Dated observer state from consecutive captures. Accepts no commands."""

    def __init__(self):
        self.token = None
        self.reset('init')

    def reset(self, reason='reset'):
        self.last_capture = float('-inf'); self.last_new = None; self.last_tick = None
        self.last_valid_capture = None
        self.window = deque(); self.latest = None; self.previous = None
        self.vertical = False; self.frozen = False
        self.counters = dict(captures=0, new=0, duplicate=0, invalid={}, stale=0, out_of_order=0,
                             backwards=0, restarts=0, frozen=0, jumps=0)
        self.events = []; self.reason = reason

    def discontinuity(self, reason):
        """Caller-declared break (Pose Y jump, respawn...): keep counters, drop the filter."""
        self.window.clear(); self.previous = None; self.last_tick = None
        self.events.append(dict(event='discontinuity', reason=str(reason)[:80]))

    def observe(self, token, capture_stamp, frame, *, roi=(0, 0, 1, 1), now=None):
        return self.observe_decoded(token, capture_stamp, decode(frame, roi), now=now)

    def observe_decoded(self, token, capture_stamp, packet, now=None):
        self.events = []
        if token != self.token:
            changed = self.token is not None
            self.reset('contexto cambiado'); self.token = token     # reset() clears events: announce after
            if changed:
                self.events.append(dict(event='scope_changed'))
        now = capture_stamp if now is None else now
        if not _num(capture_stamp) or not _num(now):
            self.counters['out_of_order'] += 1
            return self._event('ignored', 'sello inválido')
        if capture_stamp <= self.last_capture:
            self.counters['out_of_order'] += 1
            return self._event('ignored', 'captura repetida o desordenada')
        if not 0 <= now - capture_stamp <= MAX_CAPTURE_AGE_S:
            self.counters['stale'] += 1
            return self._event('ignored', 'captura caducada o futura')
        self.last_capture = capture_stamp; self.counters['captures'] += 1
        if not isinstance(packet, dict) or not packet.get('valid'):
            why = packet.get('reason', 'desconocido') if isinstance(packet, dict) else 'no es paquete'
            self.counters['invalid'][why] = self.counters['invalid'].get(why, 0) + 1
            return self._event('invalid', why)
        self.last_valid_capture = capture_stamp
        tick = packet['tick']
        if self.last_tick is not None:
            adv = (tick - self.last_tick) % TICK_MOD
            dt = capture_stamp - self.last_new
            if adv == 0:
                self.counters['duplicate'] += 1
                if dt > FROZEN_S and not self.frozen:
                    self.frozen = True; self.counters['frozen'] += 1
                    return self._event('frozen', 'paquetes válidos sin tick nuevo durante %.2f s' % dt)
                return self._event('duplicate', 'mismo tick: no renueva')
            if dt > HALF_CYCLE_S:
                self.counters['restarts'] += 1; self.window.clear(); self.previous = None
                self.events.append(dict(event='restart', reason='hueco mayor que medio ciclo de tick'))
            elif adv >= TICK_MOD // 2:
                self.counters['backwards'] += 1
                return self._event('rejected', 'tick anterior al último')
            else:
                expected = dt * TICK_HZ
                if abs(adv - expected) > max(TICK_SLACK, .5 * expected):
                    self.counters['restarts'] += 1; self.window.clear(); self.previous = None
                    self.events.append(dict(event='restart', reason='tick incoherente con el reloj de captura',
                                            advance=adv, expected=round(expected, 1)))
        self._accept(capture_stamp, packet)
        return self._event('new', 'muestra nueva')

    def _accept(self, stamp, p):
        self.frozen = False; self.last_tick = p['tick']; self.last_new = stamp; self.counters['new'] += 1
        pitch = p['pitch']
        if self.vertical:
            if abs(pitch) < VERTICAL_EXIT and p['camera_yaw'] is not None:
                self.vertical = False
        elif abs(pitch) > VERTICAL_ENTER or p['camera_yaw'] is None:
            self.vertical = True
        cam = None if self.vertical else p['camera_yaw']
        roll = None if self.vertical else p['roll']
        # v1 has no validity bit for pitch: without camera yaw from the SHADER (flags bit0
        # off) the pitch code is either a true vertical or a degenerate matrix. Ambiguous.
        sample = dict(stamp=stamp, camera_yaw=cam, body_yaw=p['body_yaw'], pitch=pitch, roll=roll, tick=p['tick'],
                      pitch_ambiguous=p['camera_yaw'] is None)
        prev = self.latest
        if prev is not None and stamp - prev['stamp'] <= JUMP_WINDOW_S:
            for key in ('camera_yaw', 'body_yaw'):
                if sample[key] is not None and prev[key] is not None and \
                        abs(angular_difference(sample[key], prev[key])) > JUMP_DEG:
                    self.counters['jumps'] += 1; self.window.clear()
                    self.events.append(dict(event='jump', field=key, reason='salto de rumbo: sin promediar a través'))
                    break
        self.previous = prev; self.latest = sample
        self.window.append(sample)
        while self.window and stamp - self.window[0]['stamp'] > SMOOTH_WINDOW_S:
            self.window.popleft()

    def _event(self, kind, reason):
        e = dict(event=kind, reason=reason)
        self.events.append(e)
        return e

    def _filtered(self, key):
        vals = [s[key] for s in self.window if s[key] is not None]
        latest = self.latest[key]
        if latest is None:
            return None, 'desconocido'
        if len(vals) < 2:
            return latest, 'última muestra'
        mean = circular_mean(vals)
        if mean is None or max(abs(angular_difference(v, mean)) for v in vals) > SMOOTH_MAX_SPREAD:
            return latest, 'última muestra (girando: sin promediar)'
        return mean, 'media circular %d muestras' % len(vals)

    def heading(self, now):
        """Dated state for logging/dialogue. Never a command, never a position."""
        base = dict(referencia=REFERENCE, cuantización=QUANTIZATION, contadores=dict(self.counters),
                    uso='solo observación: no gobierna el mando ni integra órdenes')
        if self.latest is None or self.last_new is None:
            return dict(base, estado='desconocido', motivo='sin muestra válida nueva')
        age = now - self.last_new
        if not _num(now) or age < 0:
            return dict(base, estado='desconocido', motivo='reloj de consulta inválido')
        if self.frozen:
            return dict(base, estado='congelado', motivo='tick sin avanzar', hace_s=round(age, 3))
        if age > MAX_CAPTURE_AGE_S:
            return dict(base, estado='caducado', motivo='sin muestra nueva', hace_s=round(age, 3))
        cam, cam_how = self._filtered('camera_yaw')
        body, body_how = self._filtered('body_yaw')
        rate = None
        prev = self.previous
        if prev is not None and cam is not None and prev['camera_yaw'] is not None \
                and 0 < self.latest['stamp'] - prev['stamp'] <= .3:
            rate = angular_difference(self.latest['camera_yaw'], prev['camera_yaw']) / (self.latest['stamp'] - prev['stamp'])
        return dict(base, estado='vigente', hace_s=round(age, 3), tick=self.latest['tick'],
                    rumbo_camara_grados=None if cam is None else round(cam, 3), filtro_camara=cam_how,
                    rumbo_cuerpo_grados=None if body is None else round(body, 3), filtro_cuerpo=body_how,
                    inclinacion_grados=None if self.latest['pitch_ambiguous'] else round(self.latest['pitch'], 2),
                    inclinacion_estado=('ambigua: vertical o matriz inválida (v1 sin bit de validez)'
                                        if self.latest['pitch_ambiguous'] else 'medida'),
                    alabeo_grados=None if self.latest['roll'] is None else round(self.latest['roll'], 2),
                    cerca_de_vertical=self.vertical,
                    giro_camara_medido_grados_s=None if rate is None else round(rate, 1),
                    nota='giro medido entre dos muestras; no es trayectoria ni posición')
