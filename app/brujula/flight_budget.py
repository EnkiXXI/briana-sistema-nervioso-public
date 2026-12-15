"""Persistent body budget for AUTONOMOUS upward orders. 26736 (Glosa, agreed with Briana).

One instance lives in the Engine for the whole process. It is NOT reset by a
context/selection token, a pause, a suspension, Iniciar, an episode end or a
cancellation: those change what Briana perceives or wants, not where her body is.

Excursion reference
    Pose root Y measured just before the first flight packet (pulses), or the
    first sent forward/upward packet with fresh prepared flight mode. An ordinary
    pilot packet can climb without a new jump lease; it must share this budget.
    Recording an order is not a verified takeoff. It is NOT ground, terrain clearance or an
    altimeter: an excursion reference with uncertainty. Relative Y above it says
    "measured vertical displacement", never "airborne", "free flight", "landed" or
    "reached Companion".

Closing
    With an explicitly bound spatial receiver, the same closing conditions also
    require a five-second current Floor/AheadFloor support certificate in neutral.
    Stable Y alone never closes a bound excursion. Verified elevated support may
    finish a within-ceiling excursion after five neutral seconds; it never refunds
    recent pulses or erases a previously exceeded ceiling. Without that receiver
    the legacy rules below apply.
    Only a measured, stable Y within CLOSE_BAND_U of the reference (or below it)
    for CLOSE_STABLE_S, with no pulse or jump meanwhile, closes the excursion
    (stable Y despite forward-looking-up orders is itself measured support).
    Stable far ABOVE the reference may be flotation, a roof or new terrain: the
    excursion stays open and no new ceiling is granted.

Discontinuity
    A source change, a scale change or a physically implausible Y jump marks the
    reference INVALID (upward orders denied). It is never silently re-based. It is
    restored if Pose comes back on the same scale near the trusted trail within
    RESTORE_S, or renewed (labelled uncertain) only after RENEW_STABLE_S of
    measured, stable, order-free support.

Unmeasured excursion
    A flight packet sent without a recent Pose sample opens an excursion with no
    reference. Without Pose only the per-minute pulse cap and the excursion time
    apply (legacy, Pose-free policies). As soon as Pose appears the excursion is
    INVALID until renewed: an unknown reference is never adopted as a new floor.

Limits (conservative, adjustable; from calibration, not from this world)
    +CEILING_U over the reference, EXCURSION_S per excursion, PULSES_PER_MIN in any
    sliding minute (a new lease is checked for ALL its pulses). Inside an open or
    invalid excursion, forward counts as upward unless MEASURED pitch <= 0; an
    unknown pitch is not permission. Descent always passes. Human-initiated sources
    (hand grip, classic wings, MCP manual) are recorded (they open excursions and
    use the pulse window) but are never gated or cancelled here.

Pure policy: no device, file or network access; time and Pose status are passed in.
"""
import math
from collections import deque

CEILING_U = 35.
EXCURSION_S = 150.
PULSES_PER_MIN = 40
PULSE_WINDOW_S = 60.
CLOSE_BAND_U = 1.0
CLOSE_STABLE_S = 5.0
STABLE_RANGE_U = .06
RENEW_STABLE_S = 20.
RESTORE_S = 2.
RISE_U = 1.0                 # measured gain that counts as "own ascent measured"
SCALE_TOL = .01
MAX_SPEED_U_S = 4.           # calibration: climb <= ~1.3 u/s, dive ~.93, neutral fall .16
POSE_GAP_S = .6              # pulses blur the HUD: a trusted sample this old still bounds Y
CLIMB_PITCH_DEG = 0.         # forward above this MEASURED pitch is an upward order. Even +3 deg can
                             # climb a little (Briana 26736 review): no intentional small-pitch bypass.
REF_SAMPLE_MAX_AGE_S = 1.0   # a reference must come from a recent measured sample


def pose_sample(now, status):
    """(stamp, root_y, pitch, scale, observer_state, observer_reason) from a live Pose status, else None.
    Same freshness rule as ScenicRoam._pose: live tick, recent capture, age 0..0.4 s."""
    p = status or {}
    if not (p.get('valid') and p.get('tick_live') and p.get('capture_recent')):
        return None
    age = p.get('age_s')
    if not isinstance(age, (int, float)) or not 0 <= age <= .4:
        return None
    v = p.get('values') or {}
    try:
        y, scale = float(v['root_y']), float(v['scale'])
        # heading candidate: Pose v2 may carry Y/scale WITHOUT a valid pitch (None).
        # Height stays available; the pitch stays unknown (never 0, never -90).
        pitch = None if v.get('pitch_deg') is None else float(v['pitch_deg'])
    except (KeyError, ValueError, TypeError):
        return None
    if not all(math.isfinite(x) for x in (y, scale)) or scale <= 0 or (pitch is not None and not math.isfinite(pitch)):
        return None
    return (now - age, y, pitch, scale, p.get('observer_state'), p.get('observer_reason'))


def lease_pulses(packet):
    """Pulses a flight lease can contain (whole lease, counted up front)."""
    from .control import max_pulses
    start, until = packet.get('manual_started'), packet.get('manual_until')
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (start, until)) or until <= start:
        return 1
    return max(1, max_pulses(until - start))


class FlightBudget:
    def __init__(self):
        self.state = 'none'          # none | open | invalid
        self.ref_y = None
        self.ref_scale = None
        self.opened_at = None
        self.peak_y = None
        self.measured_rise = False   # own displacement >= RISE_U above the reference
        self.source = None
        self.last = None             # last trusted sample (stamp, y, pitch, scale)
        self.current = None          # this tick's trusted sample, or None
        self.samples = deque(maxlen=1500)  # (stamp, y) distinct trusted samples
        self.pulses = deque()        # (stamp, n) pulses granted to leases/jumps
        self.leases = deque(maxlen=16)
        self.last_up_at = float('-inf')     # any upward order (renewal needs none for RENEW_STABLE_S)
        self.last_pulse_at = float('-inf')  # pulses/jumps (closing needs none for CLOSE_STABLE_S)
        self.jump_prev = False
        self.invalid_reason = ''
        self.invalid_at = None
        self.restorable = False      # only a lone implausible Y sample may be restored
        self.uncertain = False       # renewed after a discontinuity or an unmeasured excursion
        self.closures = 0
        self.denials = 0
        self.last_denial = ''
        self.history = deque(maxlen=24)
        from .surface_support import SurfaceSupport
        self.support=SurfaceSupport();self.support_status={};self.spatial_bound=False

    # ------------------------------------------------------------ bookkeeping
    def log(self, now, event, detail=''):
        self.history.append((round(now, 3), event, detail))

    def _invalidate(self, now, reason, restorable=False):
        if self.state == 'open':
            self.state = 'invalid'; self.invalid_reason = reason; self.invalid_at = now
            self.restorable = restorable
            self.samples.clear()
            self.log(now, 'invalid', reason)
        elif self.state == 'invalid':
            self.restorable = False          # a second fault is not a one-sample glitch

    def _close(self, now, why, uncertain=False):
        self.log(now, 'closed', why)
        self.state = 'none'; self.ref_y = self.ref_scale = self.opened_at = self.peak_y = None
        self.measured_rise = False; self.invalid_reason = ''; self.invalid_at = None
        self.uncertain = uncertain; self.closures += 1

    def _stable_for(self, now, span):
        rows = [(t, y) for t, y in self.samples if now - t <= span + .3]
        if len(rows) < 8 or rows[-1][0] - rows[0][0] < span:
            return None
        ys = [y for _, y in rows]
        return (max(ys) - min(ys) <= STABLE_RANGE_U, ys[-1])

    def trusted(self, now):
        """Last trusted sample if recent enough to bound Y (tolerates pulse blur)."""
        return self.last if self.last is not None and 0 <= now - self.last[0] <= POSE_GAP_S else None

    def observe(self, now, pose_status, source=None, spatial_bound=False):
        """Once per control tick, before any autonomous source decides."""
        self.spatial_bound=bool(spatial_bound)
        if source != self.source:
            if self.source is not None:
                self._invalidate(now, 'cambio de fuente de captura')
                self.last = None; self.samples.clear()
            self.source = source
        s = pose_sample(now, pose_status)
        self.current = None
        if s is None:
            if (not self.spatial_bound and self.state == 'open' and self.ref_y is None and now - self.opened_at >= EXCURSION_S
                    and now - self.last_up_at >= CLOSE_STABLE_S):
                self._close(now, 'excursión sin Pose: plazo agotado y sin órdenes de subida; nada medido', True)
            return
        stamp, y, pitch, scale, observer, observer_reason = s
        if self.last is not None and stamp <= self.last[0]:
            self.current = self.last if self.trusted(now) else None
            return                                   # same sensor sample: nothing new
        if observer == 'discontinuity' and observer_reason != 'gap':
            # tick_inconsistent (reload/frozen), speed (teleport/respawn), scale_change.
            # A plain gap (pulse blur) is judged below against the last trusted sample.
            self._invalidate(now, 'Pose informa discontinuidad (%s)' % observer_reason)
            self.last = None; self.samples.clear()
            return
        last = self.last
        if last is not None:
            dt = stamp - last[0]
            if abs(scale - last[3]) > SCALE_TOL:
                self._invalidate(now, 'cambio de escala de Pose')
                self.samples.clear()
            elif abs(y - last[1]) > max(1., MAX_SPEED_U_S * dt):
                self._invalidate(now, 'salto discontinuo de Y (%.2f u en %.2f s)' % (y - last[1], dt), restorable=True)
                self.last = None; self.samples.clear()
                return
        if self.state == 'open' and self.ref_y is None:
            self._invalidate(now, 'excursión abierta sin referencia medida')
        if (self.state == 'invalid' and self.restorable and self.ref_y is not None and abs(scale - self.ref_scale) <= SCALE_TOL
                and self.invalid_at is not None and now - self.invalid_at <= RESTORE_S
                and self.ref_y - CLOSE_BAND_U <= y <= self.peak_y + CLOSE_BAND_U and last is None):
            # A short glitch: same scale, back on the trusted trail -> restore, never re-base.
            self.state = 'open'; self.invalid_reason = ''; self.invalid_at = None; self.restorable = False
            self.log(now, 'restored', 'Pose vuelve en la misma escala y sobre la traza conocida')
        self.current = (stamp, y, pitch, scale)
        if not self.samples or stamp > self.samples[-1][0] + .03:
            self.samples.append((stamp, y))
        self.last = self.current
        if self.state == 'open':
            self.peak_y = max(self.peak_y, y)
            if y - self.ref_y >= RISE_U and not self.measured_rise:
                self.measured_rise = True
                self.log(now, 'rise_measured', '+%.2f u sobre la referencia (desplazamiento medido, no vuelo libre)' % (y - self.ref_y))
            st = self._stable_for(now, CLOSE_STABLE_S)
            # Stable near the reference DESPITE forward-looking-up orders is measured
            # support; only pulses/jumps in the window keep it open.
            if (not self.spatial_bound and st and st[0] and st[1] - self.ref_y <= CLOSE_BAND_U
                    and now-self.opened_at >= CLOSE_STABLE_S
                    and now - self.last_pulse_at >= CLOSE_STABLE_S):
                self._close(now, 'Y estable cerca de la referencia o por debajo (no prueba suelo)')
        elif self.state == 'invalid':
            st = self._stable_for(now, RENEW_STABLE_S)
            if not self.spatial_bound and st and st[0] and now - self.last_up_at >= RENEW_STABLE_S:
                self._close(now, 'renovada tras invalidez (%s): apoyo estable medido %.0f s sin órdenes de subida; '
                            'referencia nueva INCIERTA, no es suelo' % (self.invalid_reason, RENEW_STABLE_S), True)

    def observe_support(self,now,spatial,driver,axes):
        self.support_status=self.support.observe(now,self.trusted(now),spatial,driver,axes,self.source)
        # With a bound receiver, stable world Y alone is not support. Require
        # the full fresh five-second neutral certificate. Elevated support can
        # finish a legitimate excursion, not erase an exceeded altitude budget.
        if not self.spatial_bound or not self.support_status.get('ready'):return
        if self.state=='open' and self.ref_y is not None:
            st=self._stable_for(now,CLOSE_STABLE_S)
            if (st and st[0] and st[1]-self.ref_y<=CLOSE_BAND_U
                    and now-self.opened_at>=CLOSE_STABLE_S and now-self.last_pulse_at>=CLOSE_STABLE_S):
                self._close(now,'apoyo próximo actual confirmado en neutro y Y estable cerca de la referencia o por debajo')
            elif (st and st[0] and self.peak_y is not None
                    and 0<st[1]-self.ref_y<CEILING_U and self.peak_y-self.ref_y<CEILING_U
                    and now-self.opened_at>=CLOSE_STABLE_S
                    and now-self.last_pulse_at>=CLOSE_STABLE_S
                    and now-self.last_up_at>=CLOSE_STABLE_S):
                self._close(now,'apoyo elevado confirmado cinco segundos en neutro; excursión dentro del límite, pulsos recientes conservados')
        elif self.state=='invalid':
            st=self._stable_for(now,RENEW_STABLE_S)
            if st and st[0] and now-self.last_up_at>=RENEW_STABLE_S:
                self._close(now,'renovada tras invalidez: apoyo próximo confirmado y estabilidad sin órdenes de subida',True)

    # ------------------------------------------------------------ queries
    def pulses_in_window(self, now):
        while self.pulses and now - self.pulses[0][0] >= PULSE_WINDOW_S:
            self.pulses.popleft()
        return sum(n for _, n in self.pulses)

    def pulse_room(self, now):
        return max(0, PULSES_PER_MIN - self.pulses_in_window(now))

    def relative_y(self, now):
        s = self.trusted(now)
        if self.state != 'open' or self.ref_y is None or s is None:
            return None
        return s[1] - self.ref_y

    def headroom(self, now):
        rel = self.relative_y(now)
        return None if rel is None else CEILING_U - rel

    def is_open(self):
        return self.state != 'none'

    def up_blockers(self, now):
        """Why an autonomous order that may raise the body is denied now (empty = allowed)."""
        r = []
        if self.state == 'invalid':
            r.append('referencia de excursión inválida: ' + self.invalid_reason)
        elif self.state == 'open':
            if self.ref_y is not None:
                rel = self.relative_y(now)
                if rel is None:
                    r.append('excursión abierta sin Pose fresca: subida no medible')
                elif rel >= CEILING_U:
                    r.append('techo de +%.0f u sobre la referencia de la excursión' % CEILING_U)
            if now - self.opened_at >= EXCURSION_S:
                r.append('plazo de %.0f s de la excursión agotado' % EXCURSION_S)
        return r

    def takeoff_blockers(self, now):
        """Why a measured source may NOT request new pulses now (empty = allowed)."""
        r = self.up_blockers(now)
        if self.current is None:
            r.append('sin Pose fresca: el despegue no se puede medir ni acotar')
        if self.state == 'open' and self.measured_rise:
            r.append('excursión abierta con subida propia medida: sin nueva ráfaga')
        if self.pulse_room(now) <= 0:
            r.append('máximo %d pulsos por minuto' % PULSES_PER_MIN)
        return r

    def upward(self, packet, now, flight_ready=False):
        """Is this final packet an order that may raise the body?"""
        if not packet:
            return False
        if packet.get('flight') or packet.get('jump'):
            return True
        axes = packet.get('axes') or (0., 0., 0.)
        if (not self.is_open() and not flight_ready) or axes[0] <= 0:
            return False
        # Forward while looking up climbs in flight (live: 5 pulses + 10 s at .75,
        # pitch 27 -> root 12.55; rotating alone kept Y). Inside an excursion an UNKNOWN
        # pitch is not permission: only a measured pitch <= 0 (level/descent) passes.
        s = self.trusted(now)
        return s is None or s[2] is None or s[2] > CLIMB_PITCH_DEG      # unknown pitch: counts as upward

    # ------------------------------------------------------------ final packet
    def new_lease(self, packet):
        return bool(packet and packet.get('flight') and packet.get('manual_id') not in [k for k, _ in self.leases])

    def gate(self, now, packet, autonomous, flight_ready=False, authorized=True):
        """Reasons to strip the upward parts of an AUTONOMOUS final packet (empty = pass)."""
        if not autonomous or not self.upward(packet, now, flight_ready):
            return []
        r = self.up_blockers(now)
        if flight_ready and not authorized:
            r = r + ['avance ascendente en modo vuelo sin permiso o consentimiento automático']
        if flight_ready and (packet.get('axes') or (0.,))[0] > 0 and self.trusted(now) is None:
            r = r + ['avance en modo vuelo sin Pose fresca: subida no medible']
        if packet.get('jump') and not packet.get('flight') and self.is_open() and not r:
            r = ['salto suelto dentro de una excursión abierta (sería un pulso sin verificar)']
        if self.new_lease(packet):
            need = lease_pulses(packet)
            if need > self.pulse_room(now):
                r = r + ['máximo %d pulsos por minuto (pide %d, quedan %d)' % (PULSES_PER_MIN, need, self.pulse_room(now))]
        if r:
            self.denials += 1; self.last_denial = r[0]
        return r

    def note_packet(self, now, packet, pulses=0, source=None, flight_ready=False):
        """Record what was actually SENT. A new flight lease opens the excursion
        (reference = last trusted Pose sample) and counts its pulses up front."""
        if not packet:
            self.jump_prev = False
            return
        sample = self.trusted(now)
        # Observed GFN: prepared flight + forward while looking up can climb
        # without ANY jump lease. Account from the first SENT forward packet,
        # not from a later measured rise, and do not claim a verified takeoff.
        if (self.state == 'none' and not packet.get('flight') and flight_ready
                and sample is not None and (packet.get('axes') or (0.,))[0] > 0
                and (sample[2] is None or sample[2] > CLIMB_PITCH_DEG)):   # unknown pitch: account the excursion
            self.state = 'open'; self.opened_at = now
            self.ref_y = self.peak_y = sample[1]; self.ref_scale = sample[3]
            self.measured_rise = False; self.uncertain = False
            self.log(now, 'opened', '%s · avance en modo vuelo · referencia Y=%.2f (no es el suelo)' % (source, self.ref_y))
        if self.new_lease(packet):
            self.leases.append((packet['manual_id'], now))
            self.pulses.append((now, max(1, int(pulses))))
            if self.state == 'none':
                self.state = 'open'; self.opened_at = now; self.measured_rise = False; self.uncertain = False
                last = self.last if self.last is not None and 0 <= now - self.last[0] <= REF_SAMPLE_MAX_AGE_S else None
                if last is not None:
                    self.ref_y = self.peak_y = last[1]; self.ref_scale = last[3]
                    self.log(now, 'opened', '%s · referencia Y=%.2f (no es el suelo)' % (source, self.ref_y))
                else:
                    self.log(now, 'opened', '%s · sin Pose reciente: excursión sin referencia medida' % source)
        jump = bool(packet.get('jump') and not packet.get('flight'))
        if jump and not self.jump_prev:
            self.pulses.append((now, 1))
        self.jump_prev = jump
        if packet.get('flight') or jump:
            self.last_pulse_at = now
        if self.upward(packet, now, flight_ready):
            self.last_up_at = now

    def status_dict(self, now):
        rel = self.relative_y(now)
        return dict(state=self.state, relative_y=None if rel is None else round(rel, 2),
                    surface_support=dict(self.support_status),spatial_support_required=self.spatial_bound,
                    reference_y=None if self.ref_y is None else round(self.ref_y, 3),
                    measured_rise=self.measured_rise, uncertain=self.uncertain,
                    excursion_s=None if self.opened_at is None else round(now - self.opened_at, 1),
                    pulses_last_min=self.pulses_in_window(now), up_blockers=self.up_blockers(now)[:3],
                    invalid_reason=self.invalid_reason or None, closures=self.closures,
                    denials=self.denials, last_denial=self.last_denial or None,
                    limits=dict(ceiling_u=CEILING_U, excursion_s=EXCURSION_S, pulses_per_min=PULSES_PER_MIN),
                    history=[dict(stamp=t, event=e, detail=d) for t, e, d in list(self.history)[-6:]],
                    note='Y relativa a la referencia de la excursión: desplazamiento medido, no altura sobre el suelo ni vuelo libre')
