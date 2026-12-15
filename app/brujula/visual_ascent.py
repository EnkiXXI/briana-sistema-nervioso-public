"""Automatic, bounded takeoff toward the confirmed Companion track. 0.1.9 (26603).

A second, hand-free path to the jump-pulse takeoff. It never replaces the hand
gesture, never starts motion from a pause, never claims Briana is flying and
never measures altitude. Two visual hypotheses:

* rise    — the tracked Companion rose relative to the background (head and feet)
            since the track was seeded: one sequence of up to 40 pulses.
* arrival — Companion was found already far and above the apparent horizon (no
            baseline possible): short trials of 10 pulses, each followed by a
            fresh re-evaluation, at most 40 pulses for the whole episode.

Every tick of a running sequence re-checks identity, ambiguity, geometry,
indicator, authority and freshness. Preconditions are reported as a plain list
of what is missing for the UI. No device I/O: the output is the same
NativeControl packet the isolated driver validates (cause 'visual').

26736 (Glosa, agreed with Briana):
* A takeoff counts only with a completed receipt (driver_ack + neutral_confirmed)
  AND NEW Pose samples showing >= TAKEOFF_GAIN_U over the pre-pulse Y, with the
  scale and continuity captured WHEN THE PULSES WERE REQUESTED kept through the
  pulses and the verification (a change cancels the attempt). The result is dated
  (stamp, request_id) and becomes history once its follow ends or a new attempt
  starts: it is never presented as a current effect. +Y is verified vertical displacement, not proof of free flight
  or of reaching Companion. Otherwise the status says "no verificado" and no aerial
  follow starts.
* Ending a follow never refunds pulses or reopens the episode (old ratchet).
  With the Engine's FlightBudget (ctx['budget']) no new burst is requested while
  its excursion is open with an own ascent measured; the follow resumes on fresh
  evidence without pulses, bounded by the same budget.
* Brief target loss = neutral hold with context retained (HOLD_S), never pulses
  to hold altitude, never blind forward.
"""
from .manual import NativeControl
from .control import TAKEOFF_PULSES, PULSE_PERIOD
from .scenic_roam import ScenicRoam
import math


def target_supported(now, ctx):
    """Priority appearance or one automatically chosen, recently corroborated person.

    Anonymous is NOT an identity. A confident tracker alone cannot authorize
    takeoff: the corroboration timestamp comes from TrackContinuity's detector
    match, is tied to this acquisition, and expires independently of tracking.
    """
    if ctx.get('target_origin') == 'priority':
        return True
    if ctx.get('target_origin') != 'anonymous':
        return False
    e = ctx.get('person_evidence') or {}
    try:
        stamp, confirmed, confidence = e['stamp'], e['confirmed_at'], e['confidence']
        return bool(e.get('token') == ctx.get('token') and e.get('token') is not None
                    and e.get('blocked') is False
                    and all(math.isfinite(x) for x in (now, stamp, confirmed, confidence))
                    and 0 <= now-stamp <= .4 and 0 <= now-confirmed <= .8
                    and confirmed <= stamp and confidence >= .7)
    except (KeyError, TypeError, ValueError):
        return False

COOLDOWN_S = 20.
REARM_LEVEL_S = 2.
EVIDENCE_AGE_S = .4
MIN_CONFIDENCE = .70
FAR_RATIO = .9            # box height below 90 % of the calibrated chat distance
EDGE_MARGIN = .01         # full body: not touching the image border
WATCHDOG_S = .25          # control-loop gap that invalidates a running sequence
AMBIGUITY_HOLD_S = 3.
EPISODE_PULSES = TAKEOFF_PULSES     # ceiling per episode, both hypotheses
TRIAL_PULSES = 10                   # arrival hypothesis: short trial, then re-evaluate
SETTLE_S = 1.0                      # fresh observations required after each trial
TAKEOFF_GAIN_U = 1.0                # measured gain on new Pose samples (5 pulses ~ +1.6 u)
VERIFY_S = 1.5                      # window for that gain after the lease ends
HOLD_S = 3.0                        # brief loss: neutral, context retained
RESUME_GAP_S = 2.                   # after a cancelled follow, before a resume
FOLLOW_SEGMENT_U = 25.              # legacy per-segment limits, only without a budget
FOLLOW_SEGMENT_S = 30.


def pose_broken(pose):
    """Observer discontinuity other than a plain gap (pulse blur): reload/frozen
    tick, teleport speed or scale change."""
    p = pose or {}
    return p.get('observer_state') == 'discontinuity' and p.get('observer_reason') != 'gap'


def full_body(box, width, height):
    """Single geometry rule for start AND every running tick (nota 10).

    Same aspect/border heuristic as target_belief.body_geometry (1.35) plus a
    side margin. It is NOT anatomical proof of feet or a whole body: a tall
    torso can pass (nota 11); identity and elevation evidence are separate.
    """
    from .target_belief import body_geometry
    x, y, w, h = box[:4]
    m = EDGE_MARGIN
    return (body_geometry(box, (height, width)) == 'full_body'
            and x > width * m and x + w < width * (1 - m))


class VisualAscent:
    def __init__(self):
        self.enabled = True
        self.control = NativeControl()
        self.counter = 0
        self.episode = None          # token of the current/last episode
        self.episode_pulses = 0      # pulses requested in that episode (ceiling 40)
        self.episode_closed = False  # no more sequences until the target is seen level again
        self.episode_closures = None # budget closures seen when the episode began
        self.episode_verified = False # this episode had a verified takeoff (closure may rearm it)
        self.rearm_since = None
        self.cooldown_until = 0.
        self.settle_until = 0.
        self.resume_after = 0.
        self.last_tick = None
        self.running_token = None
        self.running_origin = None
        self.running_kind = None
        self.missing = ['sin evaluar']
        self.status = 'Ascenso visual en espera'
        self.history = []
        self.pitch_since = None
        self.pitch_token = None
        self.pitch_stamp = None
        self.pitch_count = 0
        self.pitch_ready = False
        self.follow = None
        self.verify = None           # pending takeoff verification after the lease
        self.takeoff_y = None        # Pose Y when the pulses were requested
        self.takeoff_scale = None    # ... and its scale: kept through pulses and verification
        self.takeoff_key = None      # request_id of the attempt being verified
        self.follow_excursion = None # budget excursion this module verified/followed in
        self.last_verification = None
        self.budget = None

    @property
    def owns_motion(self):
        return bool(self.control.active or self.follow or self.verify)

    def log(self, now, event, detail=''):
        self.history.append((now, event, detail)); self.history = self.history[-50:]

    def close_episode(self, now):
        self.episode_closed = True
        self.cooldown_until = max(self.cooldown_until, now + COOLDOWN_S)

    def cancel(self, now, reason='Ascenso visual cancelado'):
        if self.follow:
            # 26736: never refund pulses or reopen the episode here (that was the
            # ratchet). A later follow resumes without pulses inside the same budget.
            self.log(now, 'follow_cancelled', reason)
            self.close_episode(now)
            self.resume_after = now + RESUME_GAP_S
            self.pitch_since = None; self.pitch_count = 0; self.pitch_ready = False
        self.follow = None
        if self.verify:
            self.log(now, 'verify_cancelled', reason)
            self._record(now, False, 'verificación cancelada: ' + reason, self.verify.get('receipt'))
            self.close_episode(now)
        self.verify = None
        if self.control.active:
            self.log(now, 'cancelled', reason)
            if self.takeoff_key == self.control.active:
                self._record(now, False, 'intento cancelado: ' + reason, None)
            # A cancelled sequence closes its episode: no automatic retry.
            self.close_episode(now)
        self.control.cancel(now, reason)
        self.running_token = None; self.running_kind = None
        self.status = reason

    # ---- evidence -------------------------------------------------------------
    def hypothesis(self, now, ctx):
        """'rise', 'arrival' or None, from fresh elevation evidence for this token."""
        if self.pitch_ready:
            return 'bearing', 'objetivo alto sostenido con inclinación Pose medida (no distancia al suelo)'
        e = ctx.get('elevation') or {}
        if e.get('stamp') is None or not 0 <= now - e['stamp'] <= EVIDENCE_AGE_S or e.get('token') != ctx.get('token'):
            return None, 'altura relativa sin dato fresco'
        if e.get('state') == 'elevated':
            return 'rise', e.get('reason', '')
        arrival = e.get('arrival') or {}
        if arrival.get('state') == 'high':
            return 'arrival', arrival.get('reason', '')
        return None, 'altura no demostrada (' + str(e.get('reason', 'sin dato')) + '; ' + str(arrival.get('reason', '')) + ')'

    def ambiguous(self, now, ctx):
        stamp = ctx.get('ambiguous_stamp')
        return stamp is not None and 0 <= now - stamp < AMBIGUITY_HOLD_S

    def _authority_missing(self, ctx):
        missing = []
        if not self.enabled: missing.append('ascenso visual desactivado')
        if not ctx.get('flight_allowed'): missing.append('permiso de despegue apagado')
        if not ctx.get('session_enabled'): missing.append('sesión en pausa: pulsa Iniciar')
        if not ctx.get('guard'): missing.append('foco, captura, latido, recursos o mando no válidos')
        if ctx.get('mode') != 'Automático': missing.append('modo distinto de Automático')
        if ctx.get('busy'): missing.append('control manual o chat activo')
        if ctx.get('contact'): missing.append('contacto actual prioritario')
        if ctx.get('interaction_block'): missing.append('pausa suave o gesto de cabeza en curso')
        if ctx.get('grip_in_progress'): missing.append('mano agarrada o despegue por mano en curso')
        if ctx.get('wing_owned'): missing.append('mando de alas clásico activo')
        grip = ctx.get('grip') or {}
        if not grip.get('fresh'): missing.append('indicador de vuelo sin señal actual')
        elif not grip.get('prepared'): missing.append('vuelo sin preparar en el avatar')
        elif not (grip.get('armed') or ctx.get('auto_consent')):
            missing.append('vuelo sin armar: hombro o consentimiento automático de la cabina')
        return missing

    def _target_missing(self, now, ctx):
        missing = []
        if not target_supported(now, ctx): missing.append('objetivo sin prioridad o corroboración reciente de persona')
        if self.ambiguous(now, ctx): missing.append('apariencia ambigua reciente (posible duplicado)')
        obs = ctx.get('obs')
        if obs is None or not 0 <= now - obs.stamp <= EVIDENCE_AGE_S or obs.confidence < MIN_CONFIDENCE:
            missing.append('seguimiento sin evidencia fresca y fuerte')
        elif not full_body(obs.box, obs.width, obs.height) or ctx.get('geometry', 'full_body') != 'full_body':
            missing.append('cuerpo recortado o solo rostro/torso')
        return missing

    def requirements(self, now, ctx):
        """Ordered list of what is missing for an automatic takeoff (empty = ready)."""
        missing = self._authority_missing(ctx) + self._target_missing(now, ctx)
        obs = ctx.get('obs')
        if not missing or missing[-1] not in ('seguimiento sin evidencia fresca y fuerte', 'cuerpo recortado o solo rostro/torso'):
            if obs is not None and obs.box[3] / obs.height >= ctx.get('target_height', .48) * FAR_RATIO:
                missing.append('el objetivo no está lejos')
        kind, why = self.hypothesis(now, ctx)
        if kind is None: missing.append(why)
        if self.episode == ctx.get('token') and self.episode_closed:
            missing.append('episodio cerrado: esperar a verlo nivelado o una nueva adquisición')
        if self.episode == ctx.get('token') and self.episode_pulses >= EPISODE_PULSES:
            missing.append('techo de %d saltos de este episodio alcanzado' % EPISODE_PULSES)
        if now < self.settle_until: missing.append('reevaluando tras el ensayo')
        if now < self.cooldown_until: missing.append('enfriamiento %.0f s' % (self.cooldown_until - now))
        if self.budget is not None:
            missing += self.budget.takeoff_blockers(now)
        return missing

    def _rearm(self, now, ctx):
        token = ctx.get('token')
        if self.episode is None:
            return
        b = self.budget
        if (b is not None and not b.is_open() and self.episode_closures is not None
                and b.closures > self.episode_closures and self.episode_verified):
            # A VERIFIED excursion ended with the body measured back near its
            # reference: a new takeoff may be considered (cooldown and pulse cap
            # still apply). An unverified attempt keeps the legacy rearm (level view
            # or new acquisition): repeating pulses that showed no effect is no rhythm.
            self.episode = None; self.episode_pulses = 0; self.episode_closed = False; self.rearm_since = None
            self.episode_verified = False
            self.log(now, 'rearmed', 'excursión cerrada por medida')
            return
        if token != self.episode:
            # A different track/acquisition is a new episode (cooldown still applies).
            self.episode = None; self.episode_pulses = 0; self.episode_closed = False; self.rearm_since = None
            return
        e = ctx.get('elevation') or {}
        level = (e.get('token') == token and e.get('state') == 'level'
                 and (e.get('arrival') or {}).get('state') in ('not_high', None))
        if level:
            self.rearm_since = now if self.rearm_since is None else self.rearm_since
            if now - self.rearm_since >= REARM_LEVEL_S:
                self.episode = None; self.episode_pulses = 0; self.episode_closed = False
                self.rearm_since = None; self.log(now, 'rearmed', 'objetivo nivelado')
        else:
            self.rearm_since = None

    def _authority_reason(self, now, ctx):
        if not ctx.get('session_enabled') or not ctx.get('guard'): return 'pausa, foco, captura o mando'
        if not self.enabled or not ctx.get('flight_allowed'): return 'permiso retirado'
        if ctx.get('busy'): return 'control manual prioritario'
        if ctx.get('contact'): return 'contacto actual prioritario'
        if ctx.get('grip_in_progress') or ctx.get('wing_owned'): return 'agarre o alas toman el control'
        if ctx.get('interaction_block'): return 'pausa suave o espera de observación'
        if ctx.get('mode') != 'Automático': return 'modo cambiado'
        grip = ctx.get('grip') or {}
        if not grip.get('fresh') or not grip.get('prepared'): return 'indicador de vuelo inválido'
        # 26736 addendum: the cabin consent may stand in for the shoulder ARMED bit only.
        if not (grip.get('armed') or ctx.get('auto_consent')): return 'armado retirado (hombro y consentimiento automático)'
        return None

    def _target_reason(self, now, ctx):
        """(reason, soft). Soft = brief loss that a follow may hold through in neutral."""
        if (ctx.get('target_origin') not in ('priority', 'anonymous') or ctx.get('token') != self.running_token
                or ctx.get('target_origin') != self.running_origin): return 'objetivo cambiado', False
        if not target_supported(now, ctx): return 'corroboración de persona vencida', True
        if self.ambiguous(now, ctx): return 'apariencia ambigua (posible duplicado)', True
        obs = ctx.get('obs')
        if obs is None or not 0 <= now - obs.stamp <= EVIDENCE_AGE_S or obs.confidence < .35: return 'objetivo perdido', True
        if ctx.get('geometry', 'full_body') != 'full_body' or not full_body(obs.box, obs.width, obs.height):
            return 'geometría incompleta (rostro/torso, recortada o en el borde)', True
        return None, False

    def running_valid(self, now, ctx):
        """Every tick of a running sequence re-checks perception and authority."""
        return self._authority_reason(now, ctx) or self._target_reason(now, ctx)[0]

    # ---- control --------------------------------------------------------------
    def tick(self, now, ctx):
        """Return a driver command while a sequence runs, else None."""
        previous = self.last_tick; self.last_tick = now
        self.budget = ctx.get('budget')
        self._measure_bearing(now, ctx)
        gap = previous is None or not 0 <= now - previous <= WATCHDOG_S
        if self.verify:
            return self._verify_tick(now, ctx, gap)
        if self.follow:
            return self._follow_tick(now, ctx, gap)
        if self.control.active:
            if previous is not None and now - previous > WATCHDOG_S:
                self.cancel(now, 'Ascenso visual cancelado: watchdog'); return None
            reason = self.running_valid(now, ctx)
            if reason:
                self.cancel(now, 'Ascenso visual cancelado: ' + reason); return None
            p = ScenicRoam._pose(ctx)
            if self.takeoff_scale is not None and (pose_broken(ctx.get('pose'))
                    or (p is not None and abs(p[2] - self.takeoff_scale) > .01)):
                # Measured during the pulses, not only at the end: a new scale or a
                # reload makes any later +Y meaningless for THIS attempt.
                self.cancel(now, 'Ascenso visual cancelado: escala o continuidad de Pose cambiada durante los pulsos')
                return None
            key = self.control.active
            out = self.control.tick(now, True, ctx.get('driver') or {})
            if not self.control.active:
                self._lease_finished(now, ctx, key)
            return out
        self._rearm(now, ctx)
        resume = self._resume_missing(now, ctx)
        if resume == []:
            return self._start_follow(now, ctx, resumed=True)
        self.missing = self.requirements(now, ctx)
        if resume:
            self.missing = ['seguimiento aéreo sin ráfaga en espera: ' + resume[0]] + self.missing
        if self.missing:
            self.status = 'Ascenso visual: falta ' + '; '.join(self.missing[:3])
            return None
        kind, why = self.hypothesis(now, ctx)
        token = ctx.get('token')
        if self.episode != token:
            self.episode = token; self.episode_pulses = 0; self.episode_closed = False; self.episode_verified = False
            self.episode_closures = self.budget.closures if self.budget is not None else None
        budget = EPISODE_PULSES - self.episode_pulses
        pulses = min(budget, TAKEOFF_PULSES if kind == 'rise' else TRIAL_PULSES)
        p = ScenicRoam._pose(ctx)
        if p is not None:
            pulses = min(pulses, TRIAL_PULSES)
        if self.budget is not None:
            pulses = min(pulses, self.budget.pulse_room(now))
        self.takeoff_y = None if p is None else p[0]
        self.takeoff_scale = None if p is None else p[2]
        self.counter += 1
        self.takeoff_key = f'visual-ascent-{kind}-{self.counter}-{now:.6f}'
        self.control.submit(dict(action='ascend', seconds=round(pulses * PULSE_PERIOD, 6),
                                 request_id=self.takeoff_key), now, takeoff='visual')
        self.episode_pulses += pulses; self.running_token = token; self.running_kind = kind
        self.running_origin = ctx.get('target_origin')
        if kind == 'rise': self.episode_closed = True
        self.status = ('Objetivo elevado (%s): %d saltos solicitados (%d/%d en el episodio) · altura no verificada'
                       % ('subida observada' if kind == 'rise' else 'ya arriba, hipótesis', pulses,
                          self.episode_pulses, EPISODE_PULSES))
        self.log(now, 'started', '%s:%d' % (kind, pulses))
        return self.control.tick(now, True, ctx.get('driver') or {})

    def _lease_finished(self, now, ctx, key):
        r = self.control.receipts.get(key) or {}
        self.log(now, 'finished', self.running_kind or '')
        receipt = dict(state=r.get('state'), driver_ack=r.get('driver_ack'), neutral_confirmed=r.get('neutral_confirmed'))
        if r.get('state') != 'completed' or not r.get('driver_ack') or not r.get('neutral_confirmed'):
            # Without the driver's ACK of THIS lease and a neutral report after its
            # deadline nothing is claimed: no verification, no aerial follow.
            self._record(now, False, 'recibo incompleto', receipt)
            self.log(now, 'takeoff_unconfirmed', str(receipt))
            self.close_episode(now)
            self.status = ('Despegue no verificado: recibo %s, ack del mando %s · sin seguimiento aéreo'
                           % (r.get('state'), bool(r.get('driver_ack'))))
            self.running_token = None; self.running_kind = None
            return
        p = ScenicRoam._pose(ctx)
        if p is not None and self.takeoff_y is not None:
            self.verify = dict(end=now, y0=self.takeoff_y, scale=self.takeoff_scale, deadline=now + VERIFY_S, receipt=receipt)
            self.status = 'Pulsos terminados · esperando muestras Pose nuevas con ganancia medida'
            return
        if self.running_kind == 'arrival' and self.episode_pulses < EPISODE_PULSES:
            # Re-evaluate with observations made after the trial.
            self.settle_until = now + SETTLE_S
            self.status = 'Ensayo de ascenso terminado · reevaluando con imagen nueva; altura no verificada'
        else:
            self.close_episode(now)
            self.status = 'Secuencia visual terminada · altura no verificada; vuelvo al paseo'
        self.running_token = None; self.running_kind = None

    def _verify_tick(self, now, ctx, gap):
        v = self.verify
        reason = 'watchdog' if gap else self._authority_reason(now, ctx)
        if reason:
            self.cancel(now, 'Verificación de despegue cancelada: ' + reason); return None
        p = ScenicRoam._pose(ctx); pose = ctx.get('pose') or {}
        broken = pose_broken(pose) or (p is not None and abs(p[2] - v['scale']) > .01)
        stamp = None if p is None else now - pose.get('age_s', 0.)
        if not broken and stamp is not None and stamp > v['end'] and p[0] - v['y0'] >= TAKEOFF_GAIN_U:
            gain = round(p[0] - v['y0'], 3)
            self.verify = None
            self._record(now, True, 'ganancia medida en muestras Pose nuevas', v['receipt'], gain=gain, measured_at=stamp)
            self.episode_verified = True
            self.log(now, 'takeoff_verified', '+%.2f u en muestras nuevas (desplazamiento vertical, no vuelo libre)' % gain)
            if self._target_reason(now, ctx)[0]:
                # Rise measured but Companion is not currently observed: nothing to follow.
                self.close_episode(now); self.running_token = None; self.running_kind = None
                self.status = 'Despegue verificado (+%.2f u) · objetivo no observado ahora: neutro, sin avance' % gain
                if self.budget is not None: self.follow_excursion = self.budget.opened_at
                return None
            return self._start_follow(now, ctx, resumed=False, gain=gain)
        if broken or now >= v['deadline']:
            self.verify = None
            self._record(now, False, 'escala o continuidad de Pose cambiada' if broken else 'sin ganancia medida',
                         v['receipt'], measured_at=stamp,
                         measured_gain=None if p is None or broken else round(p[0] - v['y0'], 3))
            self.log(now, 'takeoff_unverified', self.last_verification['reason'])
            self.close_episode(now); self.running_token = None; self.running_kind = None
            self.status = ('Despegue no verificado: sin +%.1f u en muestras Pose nuevas · no inicio seguimiento aéreo'
                           % TAKEOFF_GAIN_U)
            return None
        self.status = 'Verificando despegue · neutro, esperando muestras Pose nuevas'
        return None

    def _start_follow(self, now, ctx, resumed, gain=None):
        p = ScenicRoam._pose(ctx)
        self.follow = dict(start=now, y=p[0], scale=p[2], resumed=resumed,
                           request_id=None if resumed else self.takeoff_key)
        self.running_token = ctx.get('token'); self.running_kind = self.running_kind or 'follow'
        self.running_origin = ctx.get('target_origin')
        if self.budget is not None:
            self.follow_excursion = self.budget.opened_at
        if resumed:
            self.log(now, 'follow_resumed', 'evidencia fresca; sin nueva ráfaga (subida propia ya medida)')
            self.status = 'Seguimiento aéreo reanudado sin pulsos · dentro del mismo presupuesto'
        else:
            self.log(now, 'follow_started', 'despegue verificado +%.2f u; Pose y objetivo frescos' % gain)
            self.status = 'Seguimiento aéreo · avance tras despegue verificado'
        return None

    def _record(self, now, verified, reason, receipt, gain=None, measured_at=None, measured_gain=None):
        """Dated result of ONE attempt (monotonic stamp of the decision)."""
        self.last_verification = dict(verified=verified, gain_u=gain if verified else None,
            measured_gain_u=gain if verified else measured_gain, reason=reason,
            receipt=dict(receipt) if receipt else None, request_id=self.takeoff_key,
            stamp=now, measured_at=measured_at)

    def verification_status(self):
        v = self.last_verification
        if not v:
            return None
        current = bool(v['verified'] and self.follow and not self.follow.get('resumed')
                       and self.follow.get('request_id') == v['request_id'])
        return dict(v, current=current, scope='intento en curso' if current else 'histórico',
                    note='desplazamiento vertical medido de un intento; no prueba vuelo libre ni llegada a Companion')

    def _follow_tick(self, now, ctx, gap):
        f = self.follow
        reason = 'watchdog' if gap else self._authority_reason(now, ctx)
        p = ScenicRoam._pose(ctx)
        soft = False
        if not reason:
            if p is None or pose_broken(ctx.get('pose')) or (ctx.get('pose') or {}).get('observer_state') in ('invalid', 'stale'):
                reason = 'Pose sin continuidad'
            elif abs(p[2] - f['scale']) > .01:
                reason = 'escala cambiada'
            elif self.budget is not None:
                held = self.budget.up_blockers(now)
                if held: reason = 'presupuesto de vuelo agotado (%s)' % held[0]
            elif p[0] - f['y'] >= FOLLOW_SEGMENT_U or now - f['start'] >= FOLLOW_SEGMENT_S:
                reason = 'límite de tramo alcanzado; reevaluar objetivo'
        if not reason:
            reason, soft = self._target_reason(now, ctx)
        if reason and soft:
            if f.get('hold_since') is None:
                f['hold_since'] = now
                self.log(now, 'follow_hold', reason)
            if now - f['hold_since'] < HOLD_S:
                self.status = 'Seguimiento aéreo en espera breve · neutro, contexto conservado (%s)' % reason
                return None
            reason = '%s más de %.0f s' % (reason, HOLD_S)
        if reason:
            self.cancel(now, 'Seguimiento aéreo: ' + reason)
            return None
        if f.get('hold_since') is not None:
            f['hold_since'] = None
            self.log(now, 'follow_resumed', 'evidencia fresca tras pérdida breve; sin pulsos')
        self.status = 'Seguimiento aéreo · avance hacia objetivo observado'
        return None

    def _resume_missing(self, now, ctx):
        """None = no resume possible here; [] = resume now; else what is missing."""
        b = self.budget
        if not (b is not None and b.state == 'open' and b.measured_rise
                and self.follow_excursion is not None and self.follow_excursion == b.opened_at):
            return None
        missing = self._authority_missing(ctx) + self._target_missing(now, ctx)
        if ScenicRoam._pose(ctx) is None: missing.append('Pose sin muestra fresca')
        missing += b.up_blockers(now)
        if now < self.resume_after: missing.append('pausa breve tras cancelar el seguimiento')
        return missing

    def _measure_bearing(self, now, ctx):
        """Head tracking centres an elevated target: image y alone loses the rise.
        Measured camera pitch restores that information, confirmed on DISTINCT
        frames. Still a directional hypothesis, not a terrain/altitude sensor.
        """
        p = ScenicRoam._pose(ctx); o = ctx.get('obs'); token = ctx.get('token')
        high = bool(p and o and target_supported(now, ctx)
            and 0 <= now-o.stamp <= EVIDENCE_AGE_S and o.confidence >= MIN_CONFIDENCE
            and full_body(o.box,o.width,o.height) and ctx.get('geometry','full_body') == 'full_body'
            and o.box[3]/o.height < ctx.get('target_height',.48)*FAR_RATIO
            and p[1] >= 12 and (o.box[1]+o.box[3])/o.height < .78)
        if token != self.pitch_token or not high or (self.pitch_stamp is not None and now-self.pitch_stamp > .4):
            self.pitch_since = None; self.pitch_count = 0; self.pitch_ready = False
        self.pitch_token = token
        if high:
            if self.pitch_since is None: self.pitch_since = o.stamp
            if self.pitch_stamp != o.stamp: self.pitch_count += 1
            self.pitch_stamp = o.stamp
            self.pitch_ready = self.pitch_count >= 5 and o.stamp-self.pitch_since >= 1.
        else:
            self.pitch_stamp = None

    def follow_axes(self, axes):
        """Keep the pilot's actual fresh-target steering/distance and smoothing.
        No invented forward on an arrived, lost or partially visible target; a brief
        loss holds full neutral (no pulses, no forward, no search turn)."""
        if self.follow and self.follow.get('hold_since') is not None:
            return (0., 0., 0.)
        return (min(.75, max(0., axes[0])), axes[1], axes[2])

    def status_dict(self):
        return dict(enabled=self.enabled, owns_motion=self.owns_motion, status=self.status,
                    missing=list(self.missing), cooldown_until=self.cooldown_until,
                    episode_pulses=self.episode_pulses, episode_closed=self.episode_closed,
                    running='follow' if self.follow else 'verify' if self.verify else self.running_kind,
                    effect_verified=bool((self.verification_status() or {}).get('current')),
                    verification=self.verification_status(),
                    follow_hold=bool(self.follow and self.follow.get('hold_since') is not None),
                    measured_bearing_ready=self.pitch_ready,
                    history=[dict(stamp=round(t, 3), event=e, detail=d) for t, e, d in self.history[-6:]],
                    control=self.control.status())
