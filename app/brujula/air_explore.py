"""Target-free aerial initiative ("otear") for Automático. 26704 (Claude/Glosa design).

Purpose: get ANOTHER VIEW after the ground search found nobody. "Flight" is the
purpose of the order, never an observed result: this module does not measure
altitude, does not claim that Briana is airborne, landed or rose, and never
learns pulses-to-height.

One episode = one trial of at most 10 jump pulses (driver cause 'explore',
ceiling 4 s / 10 pulses), then >= 2 s neutral observation, then a bounded
camera yaw sweep with the person detector running. A second trial (episode
ceiling 20 pulses) is allowed ONLY when an injected vertical-evidence provider
returns a VALIDATED result; the default provider has no validated classifier,
so it reports "unavailable" and the episode ends after the sweep as
"no confirmado". Every episode, finished or cancelled, consumes the budget and
starts a cooldown. Nothing is ever resumed or replayed.

Pure policy: no device, file or network access; time and context are passed
in. Every precondition is re-checked on every tick; a stale or missing datum
inhibits (never "nobody here") and is re-evaluated later, never a permanent lock.
"""
from collections import deque
from .manual import NativeControl
from .control import EXPLORE_PULSES, EXPLORE_SECONDS, PULSE_PERIOD

EPISODE_PULSES = 20          # policy ceiling per episode (driver: 10 per lease)
OBSERVE_S = 2.0              # neutral, owned observation after each trial
SCAN_S = 6.0                 # bounded yaw sweep
SCAN_PERIOD, SCAN_ON = .45, .10
NO_TARGET_S = 20.            # no valid target observation for this long
EMPTY_S = 8.                 # fresh detector results with nobody, continuously
EMPTY_RESULTS = 10           # ... and at least this many distinct results
SEARCH_CYCLES = 2            # completed ground search turns
CONTACT_QUIET_S = 5.         # no fresh avatar contact for this long
COOLDOWN_S = 90.             # after any episode
COOLDOWN_MAX_S = 600.        # unconfirmed outcomes double the cooldown up to this
EPISODES_PER_HOUR = 4
POST_WALK_HOLD_S = 20.       # no blind ground walking after an episode for this long
STREAM_RESULT_GAP_S = .6     # a gap between fresh detector results breaks "nobody"
PEOPLE_GAP_S = 1.0           # running episode: no fresh detector result for this long cancels
HUD_GAP_S = .5               # running episode: wings+grip HUD not fresh for this long cancels
WATCHDOG_S = .25             # control-tick gap that invalidates a running phase (as visual_ascent)
EPISODE_MAX_S = 30.          # hard ceiling for one episode (2 trials + settle + observe + sweep < 30 s)


class NoVerticalEvidence:
    """Explicit null provider: there is no validated vertical classifier yet."""
    def __call__(self, episode, now):
        return dict(status='unavailable', second_trial_ok=False,
                    detail='sin clasificador visual validado: el cambio de vista no se confirma')


class AirExplorer:
    def __init__(self, evidence=None):
        self.enabled = False          # explicit permission, default OFF (generic installs)
        self.evidence = evidence or NoVerticalEvidence()
        self.control = NativeControl()
        self.state = 'idle'           # idle | trial | observe | scan
        self.status = 'Iniciativa aérea desactivada'
        self.missing = []
        self.counter = 0
        self.episode = None           # current episode record (dict)
        self.last_episode = None
        self.history = deque(maxlen=32)   # finished/cancelled episodes (monotonic start)
        self.cooldown_until = 0.
        self.cooldown_s = COOLDOWN_S
        self.walk_hold_until = 0.
        self.no_target_since = None
        self.empty_since = None; self.empty_seq = None; self.empty_count = 0; self.empty_last = None
        self.last_contact = float('-inf')
        self.last_people_fresh = float('-inf'); self.last_hud_fresh = float('-inf')
        self.last_tick = None; self.context_token = None; self.last_receipt = None
        self.phase_until = 0.; self.scan_started = 0.; self.scan_direction = 1

    # ------------------------------------------------------------ state
    @property
    def owns_motion(self):
        return self.state in ('trial', 'observe', 'scan')

    def walk_hold(self, now):
        """Blind ground walking stays off after an episode; a grounded bit does not end it."""
        return now < self.walk_hold_until

    def set_enabled(self, value, now):
        if self.owns_motion and not value:
            self.cancel(now, 'Iniciativa aérea desactivada')
        if value and not self.enabled:
            # Re-granting permission ends the backoff (not the hourly ceiling).
            self.cooldown_s = COOLDOWN_S
        self.enabled = bool(value)

    def cancel(self, now, reason):
        """Explicit stop or lost precondition: neutral now, budget consumed, cooldown."""
        if not self.owns_motion:
            return False
        self.control.cancel(now, reason)
        self._close(now, 'cancelado', reason)
        return True

    def _close(self, now, outcome, detail):
        ep = self.episode or {}
        ep.update(outcome=outcome, detail=detail, ended=now)
        self.last_episode = dict(ep); self.episode = None
        # Every episode cools down. Unconfirmed/cancelled ones double the NEXT wait
        # (90 -> 180 -> 360 -> 600 s max); a clear outcome resets it. Never permanent.
        unconfirmed = outcome in ('cancelado', 'no_confirmado')
        wait = self.cooldown_s if unconfirmed else COOLDOWN_S
        self.cooldown_s = min(COOLDOWN_MAX_S, self.cooldown_s * 2) if unconfirmed else COOLDOWN_S
        self.cooldown_until = now + wait
        if ep.get('pulses'):
            self.walk_hold_until = max(self.walk_hold_until, now + POST_WALK_HOLD_S)
        self.state = 'idle'
        self.status = 'Iniciativa aérea: %s · %s · enfriamiento %.0f s' % (outcome, detail, wait)

    # ------------------------------------------------------------ evidence bookkeeping
    def _reset_empty(self):
        self.empty_since = None; self.empty_count = 0; self.empty_seq = None; self.empty_last = None

    def _observe_world(self, now, c):
        token = c.get('context_token')
        if token != self.context_token:
            # Source/selection/model/profile/epoch change: a running episode belongs to the
            # OLD context and is cancelled first (consumed, cooldown), whoever caused the
            # change; evidence gathered before it is worth nothing. The hourly history and
            # cooldown are budget, not knowledge: they persist.
            if self.owns_motion:
                self.cancel(now, 'cambio de contexto (fuente, selección, modelo, perfil o época)')
            self.context_token = token; self._reset_empty(); self.no_target_since = None
            self.last_people_fresh = float('-inf'); self.last_hud_fresh = float('-inf')
        target = bool(c.get('target_present'))
        if target or not c.get('session_enabled') or c.get('mode') != 'Automático':
            self.no_target_since = None
        elif self.no_target_since is None:
            self.no_target_since = now
        if c.get('contact'):
            self.last_contact = now
        ev = c.get('people')
        if ev is not None:
            self.last_people_fresh = now
        w, g = c.get('wing') or {}, c.get('grip') or {}
        if w.get('fresh') and g.get('fresh') and self._prepared(w, g, bool(c.get('auto_consent'))):
            self.last_hud_fresh = now
        # "Nobody" is accumulated ONLY from distinct fresh detector results with zero
        # people; any person, an unhealthy stream or a result gap restarts it.
        if c.get('stream_state') != 'ok' or target or (ev is not None and ev.get('people', 1) > 0):
            self._reset_empty(); return
        if ev is not None and ev['seq'] != self.empty_seq:
            if self.empty_last is not None and now - self.empty_last > STREAM_RESULT_GAP_S:
                self._reset_empty()
            if self.empty_since is None:
                self.empty_since = now
            self.empty_seq = ev['seq']; self.empty_count += 1; self.empty_last = now
        elif self.empty_last is not None and now - self.empty_last > STREAM_RESULT_GAP_S:
            self._reset_empty()

    # Avatar protocol (avatar_protocol/Wing.shader, data row c==0):
    #     armed_bit = _Armed * (1 - step(.5, _Grip))
    # and ElementsHandHoldBuild26516.cs line 52 drives _Grip on BRI_WingCommand/HUD from
    # the grip-enabled flag ("Legacy suppression"). So in grip mode the WING armed bit is
    # ALWAYS 0 by design; the real armed state (Briana/WingTouchArmed) is the GRIP armed
    # bit. Wings still report prepared, mode (B0/B1) and grounded unchanged.
    # Exploration therefore requires grip mode: grip fresh/enabled/armed/prepared, no
    # hands; wings fresh/prepared/mode 3. The wing armed bit is IGNORED (suppressed
    # legacy channel), neither required nor treated as a contradiction.
    @staticmethod
    def _wing_ready(w):
        return bool(w.get('prepared') and w.get('mode') == 3)

    # 26736 addendum: an active per-capture-session cabin consent (ctx['auto_consent'])
    # may stand in for the shoulder ARMED bit, nothing else: enabled, prepared, no
    # hands and the wing state are still required from the live HUD.
    @staticmethod
    def _grip_ready(g, consent=False):
        return bool(g.get('enabled') and (g.get('armed') or consent) and g.get('prepared') and not g.get('hands'))

    @classmethod
    def _prepared(cls, w, g, consent=False):
        return cls._wing_ready(w) and cls._grip_ready(g, consent)

    def _blockers(self, now, c, starting):
        """Reasons NOT to fly now (empty list = allowed). Re-evaluated every tick."""
        r = []
        if not self.enabled: r.append('permiso de iniciativa aérea apagado')
        if not c.get('flight_allowed'): r.append('permiso de despegue apagado')
        if not c.get('session_enabled'): r.append('sesión no iniciada')
        if c.get('mode') != 'Automático': r.append('solo en Automático')
        if c.get('suspended'): r.append('sesión suspendida')
        if not c.get('guard'): r.append('foco, captura, latido, recursos o mando no válidos')
        if c.get('busy'): r.append('manual, charla o intención pendiente')
        if c.get('interaction_block'): r.append('gesto o espera de observación')
        if c.get('grip_in_progress') or c.get('wing_owned') or c.get('ascent_owned'):
            r.append('agarre, alas o ascenso visual en curso')
        w = c.get('wing') or {}
        g = c.get('grip') or {}
        # Starting needs both HUDs fresh AND describing the same prepared state now;
        # a running episode tolerates a short decode gap (pulses blur the compressed
        # HUD), never a lasting one, and never a fresh CONTRADICTORY sample.
        hud_ok = (w.get('fresh') and g.get('fresh')) if starting else now - self.last_hud_fresh <= HUD_GAP_S
        if not hud_ok: r.append('alas o agarre sin señal fresca')
        if (starting or w.get('fresh')) and not self._wing_ready(w):
            r.append('alas no preparadas (prepared y modo 3)')
        if (starting or g.get('fresh')) and not (g.get('enabled') and g.get('prepared')):
            r.append('agarre apagado o no preparado (enabled/prepared)')
        elif (starting or g.get('fresh')) and not (g.get('armed') or c.get('auto_consent')):
            r.append('agarre sin armar: hombro o consentimiento automático de la cabina')
        if g.get('hands'): r.append('mano sujeta o pose de mano')
        if now - self.last_contact < CONTACT_QUIET_S: r.append('contacto reciente')
        if c.get('target_present'): r.append('hay objetivo o referencia')
        if c.get('candidate_active'): r.append('figura en examen')
        if c.get('stream_state') != 'ok': r.append('detector de personas no sano (%s)' % c.get('stream_state'))
        ev = c.get('people')
        if (ev is None if starting else now - self.last_people_fresh > PEOPLE_GAP_S):
            r.append('sin resultado fresco del detector')
        elif ev is not None and ev.get('people', 0) > 0: r.append('persona detectada (confirmada o no)')
        if starting:
            if self.no_target_since is None or now - self.no_target_since < NO_TARGET_S:
                r.append('aún no hay %.0f s sin objetivo' % NO_TARGET_S)
            if self.empty_since is None or now - self.empty_since < EMPTY_S or self.empty_count < EMPTY_RESULTS:
                r.append('aún no hay %.0f s de detector sin personas' % EMPTY_S)
            if c.get('search_cycles', 0) < SEARCH_CYCLES:
                r.append('búsqueda terrestre incompleta')
            if now < self.cooldown_until: r.append('enfriamiento %.0f s' % (self.cooldown_until - now))
            recent = [t for t in self.history if 0 <= now - t < 3600]
            if len(recent) >= EPISODES_PER_HOUR: r.append('máximo %d episodios por hora' % EPISODES_PER_HOUR)
        return r

    # ------------------------------------------------------------ tick
    def tick(self, now, c):
        """Returns (flight_packet_or_None, axes_or_None). axes is set only while owning."""
        gap = None if self.last_tick is None else now - self.last_tick
        self.last_tick = now
        self._observe_world(now, c)
        if self.owns_motion:
            if gap is None or not 0 <= gap <= WATCHDOG_S:
                # A stalled control loop never continues an old phase.
                self.cancel(now, 'hueco del bucle de control (%s s)' % (None if gap is None else round(gap, 3)))
                return None, None
            if now - (self.episode or {}).get('started', now) > EPISODE_MAX_S:
                self.cancel(now, 'techo de duración del episodio'); return None, None
            if (c.get('people') or {}).get('people', 0) > 0 or c.get('target_present'):
                # The purpose (another view) produced a figure: stop and hand over to
                # the normal identity confirmation. Never fly toward it.
                self.control.cancel(now, 'persona a la vista')
                self._close(now, 'persona_vista', 'una figura apareció; sigue la confirmación normal, sin acercarme volando')
                return None, None
            blockers = self._blockers(now, c, starting=False)
            if blockers:
                self.cancel(now, blockers[0]); self.missing = blockers
                return None, None
            return self._run(now, c)
        self.missing = self._blockers(now, c, starting=True)
        if self.missing:
            if not self.enabled:
                self.status = 'Iniciativa aérea desactivada'
            elif now >= self.cooldown_until or not self.last_episode:
                self.status = 'Iniciativa aérea en espera · ' + self.missing[0]
            return None, None
        self.history.append(now)
        self.episode = dict(started=now, pulses=0, trials=0, evidence=None)
        self.scan_direction = c.get('scan_direction', 1) or 1
        return self._trial(now, c)

    def _trial(self, now, c):
        ep = self.episode
        pulses = min(EXPLORE_PULSES, EPISODE_PULSES - ep['pulses'])
        if pulses <= 0:
            return self._scan_start(now)
        self.counter += 1; ep['trials'] += 1; ep['pulses'] += pulses
        self.control.submit(dict(action='ascend', seconds=pulses * PULSE_PERIOD,
                                 request_id='explore-%d-%.6f' % (self.counter, now)), now, takeoff='explore')
        self.state = 'trial'
        self.status = 'Iniciativa aérea · ensayo %d: %d pulsos pedidos (propósito: otra vista; altura no medida)' % (ep['trials'], pulses)
        return self.control.tick(now, True, c.get('driver') or {}), (0., 0., 0.)

    def _scan_start(self, now):
        self.state = 'scan'; self.scan_started = now; self.phase_until = now + SCAN_S
        self.status = 'Iniciativa aérea · barrido de cámara acotado con el detector activo'
        return None, (0., 0., 0.)

    def _run(self, now, c):
        if self.state == 'trial':
            key = self.control.active
            packet = self.control.tick(now, True, c.get('driver') or {})
            if self.control.active:
                return packet, (0., 0., 0.)
            receipt = dict(self.control.receipts.get(key) or {})
            self.last_receipt = dict(state=receipt.get('state'), driver_ack=receipt.get('driver_ack'),
                                     neutral_confirmed=receipt.get('neutral_confirmed'))
            if receipt.get('state') != 'completed' or not receipt.get('driver_ack') or not receipt.get('neutral_confirmed'):
                # Without the driver's ACK of THIS lease and a neutral report after its
                # deadline, nothing is claimed and the episode does not go on.
                self._close(now, 'cancelado', 'sin ACK o neutro confirmado del mando (recibo %s)' % receipt.get('state'))
                return None, None
            # Lease acknowledged and neutral confirmed by the receipt: owned neutral observation.
            self.state = 'observe'; self.phase_until = now + OBSERVE_S
            self.status = 'Iniciativa aérea · observando %.0f s en neutro' % OBSERVE_S
            return None, (0., 0., 0.)
        if self.state == 'observe':
            if now < self.phase_until:
                return None, (0., 0., 0.)
            ev = self.evidence(dict(self.episode), now) or {}
            self.episode['evidence'] = dict(ev)
            if (ev.get('status') == 'validated' and ev.get('second_trial_ok')
                    and self.episode['pulses'] < EPISODE_PULSES):
                return self._trial(now, c)
            return self._scan_start(now)
        if self.state == 'scan':
            if now >= self.phase_until:
                ev = (self.episode or {}).get('evidence') or {}
                outcome = 'confirmado' if ev.get('status') == 'validated' else 'no_confirmado'
                self._close(now, outcome, 'barrido sin personas; cambio de vista ' +
                            ('validado' if outcome == 'confirmado' else 'no confirmado'))
                return None, None
            pulse = (now - self.scan_started) % SCAN_PERIOD < SCAN_ON
            yaw = c.get('camera_floor', .3) * self.scan_direction if pulse else 0.
            return None, (0., yaw, 0.)
        return None, None

    # ------------------------------------------------------------ reporting
    def status_dict(self, now):
        ep = self.episode or self.last_episode or {}
        recent = [t for t in self.history if 0 <= now - t < 3600]
        return dict(enabled=self.enabled, state=self.state, status=self.status, missing=list(self.missing[:4]),
                    episode=dict(pulses=ep.get('pulses', 0), trials=ep.get('trials', 0), outcome=ep.get('outcome'),
                                 detail=ep.get('detail'), evidence=(ep.get('evidence') or {}).get('status')),
                    episodes_last_hour=len(recent), episodes_per_hour=EPISODES_PER_HOUR,
                    episode_pulse_ceiling=EPISODE_PULSES, lease_pulse_ceiling=EXPLORE_PULSES,
                    cooldown_s=round(max(0., self.cooldown_until - now), 1),
                    walk_hold_s=round(max(0., self.walk_hold_until - now), 1),
                    # Neutral is "confirmed" only by the last trial's receipt; otherwise unknown.
                    neutral_confirmed=(self.last_receipt or {}).get('neutral_confirmed'),
                    last_receipt=dict(self.last_receipt) if self.last_receipt else None,
                    altitude_measured=False, control=self.control.status())
