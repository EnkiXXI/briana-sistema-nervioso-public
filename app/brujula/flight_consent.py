"""Explicit per-capture-session consent for AUTONOMOUS flight. 26736 addendum (Glosa).

Why: the shoulder gesture (WingTouchArmed, decoded as the grip ARMED bit) arms the
MANUAL touch/hand flight. Using it as the only consent for autonomous initiatives
was an accidental dependency: it resets on every avatar/world reload and needs
Companion present, so the solitary exploration Companion authorised could never re-arm.

What this is: a cabin-side consent, default OFF, never persisted, granted by a
local UI action for ONE capture session (source, generation). While active it may
stand in for the grip ARMED bit, and only for VisualAscent and ScenicRoam/AirExplorer.
It never touches HandHold or WingFlight, never writes avatar bits, never replaces
"prepared"/mode 3, flight permission, Pose, people evidence, the FlightBudget or
any stop.

Granting is refused (ValueError with the reason) unless the source is GFN and both
HUDs are fresh right now with wings prepared + mode 3 and grip prepared: it never
stays armed waiting for some other source.

Survives: clear target, Pausa, Iniciar, capture suspension/resume.
Revoked by: UI withdrawal, F8, a spoken stop, a source/generation change, a Pose
discontinuity other than a plain gap (reload, teleport, scale), and a FRESH HUD
sample showing wings unprepared/out of mode 3 or grip unprepared (avatar reset).
A decode gap or a stale HUD is not a reason (no fresh contradicting sample).

Pure policy: no device, file or network access; time and samples are passed in.
"""
from .game_target import live_source, SOURCE_KIND, GAME_LABEL

from collections import deque


class AutoFlightConsent:
    def __init__(self):
        self.authorized = False
        self.token = None            # (source, generation) the consent belongs to
        self.since = None
        self.reason = 'desactivado (por defecto, no se guarda entre sesiones)'
        self.changed_at = None
        self.history = deque(maxlen=16)

    def _set(self, now, authorized, reason, token=None):
        self.authorized = authorized; self.reason = reason; self.changed_at = now
        self.token = token if authorized else None
        self.since = now if authorized else None
        self.history.append((round(now, 3), 'granted' if authorized else 'revoked', reason))

    @staticmethod
    def grant_blockers(source, wing, grip):
        """Why a grant must be refused now (empty = may grant)."""
        r = []
        if not live_source(source):
            r.append('sin fuente GFN activa')
        w = wing or {}; g = grip or {}
        if not w.get('fresh'):
            r.append('HUD de alas sin señal fresca')
        elif not (w.get('prepared') and w.get('mode') == 3):
            r.append('alas sin preparar o fuera de modo 3 (Vuelo GoGo + alas)')
        if not g.get('fresh'):
            r.append('HUD de agarre sin señal fresca')
        elif not g.get('prepared'):
            r.append('agarre sin preparar en el avatar')
        return r

    def grant(self, now, token, wing, grip):
        source = token[0] if token else None
        r = self.grant_blockers(source, wing, grip)
        if r:
            # Refused, not pending: nothing stays armed for a later/other source.
            if self.authorized:
                self._set(now, False, 'concesión rechazada: ' + r[0])
            raise ValueError('Consentimiento automático rechazado: ' + '; '.join(r))
        self._set(now, True, 'concedido en la cabina para esta sesión de captura', token)
        return self.status_dict(now)

    def revoke(self, now, reason):
        """Returns True when an active consent was revoked."""
        if not self.authorized:
            return False
        self._set(now, False, 'revocado: ' + reason)
        return True

    def observe(self, now, token, pose, wing, grip):
        """Once per control tick. Returns the revocation reason, or None."""
        if not self.authorized:
            return None
        reason = None
        p = pose or {}; w = wing or {}; g = grip or {}
        if token != self.token:
            reason = 'cambio de fuente o generación de captura'
        elif p.get('observer_state') == 'discontinuity' and p.get('observer_reason') != 'gap':
            reason = 'Pose: discontinuidad (%s), posible recarga' % p.get('observer_reason')
        elif w.get('fresh') and not (w.get('prepared') and w.get('mode') == 3):
            reason = 'alas sin preparar o fuera de modo 3 en muestra fresca (posible recarga)'
        elif g.get('fresh') and not g.get('prepared'):
            reason = 'agarre sin preparar en muestra fresca (posible recarga)'
        if reason:
            self.revoke(now, reason)
        return reason

    def active(self, token):
        return bool(self.authorized and token == self.token)

    def status_dict(self, now=None):
        source = self.token[0] if self.token else None
        return dict(authorized=self.authorized, reason=self.reason,
                    source=list(source) if isinstance(source, tuple) else source,
                    generation=self.token[1] if self.token else None,
                    since=self.since, changed_at=self.changed_at,
                    age_s=None if now is None or self.since is None else round(now - self.since, 1),
                    scope='ascenso visual, exploración y avance ascendente automático en modo vuelo; sustituye el armado de hombro, '
                          'no preparado/modo 3, permisos, Pose, personas, presupuesto ni paradas',
                    history=[dict(stamp=t, event=e, detail=d) for t, e, d in list(self.history)[-6:]])
