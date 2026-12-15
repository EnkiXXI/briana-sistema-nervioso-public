"""Measured target-free touring. Each output is revocable on the next control tick.

Reuses the existing isolated driver and bounded 10-pulse takeoff lease. Long
phases are NOT long blind/manual leases: camera/person/Pose guards are checked
every tick. Relative Y is not terrain clearance. Stable Y is reported as a
possible support, never a definitive landing or a collision-free route.

26736: with the Engine's persistent FlightBudget (ctx['budget']) no tour takes off
while an excursion is open, a takeoff counts only with a completed receipt AND a
measured gain on NEW Pose samples, and a pause/context change no longer forgets
that the body was up. The continuous walk-flight-descent rhythm is kept.
"""
import math
from collections import deque
from .air_explore import AirExplorer
from .control import EXPLORE_PULSES, PULSE_PERIOD
from .flight_budget import CLOSE_BAND_U

MAX_PHASE_S = 30.
MAX_EPISODE_S = 150.
RELATIVE_CEILING = 35.
CLIMB_TARGET = 25.
RETRY_S = 4.
WATCHDOG_S = .3
TAKEOFF_GAIN_U = 1.0     # measured gain after the pulses (calibration: ~1.6 u per 5 pulses)
VERIFY_S = 1.5           # window for NEW Pose samples after the lease to show that gain


class PitchStepper:
    """Pulse-and-measure camera pitch (replaces the old +-0.4 bang-bang).

    Proportional stick is not usable here: below ~.3 the stick is inside the
    measured dead zone (no turn) and above it the rate is ~32 deg/s at .4, so a
    small proportional command either does nothing or saturates. Instead: one
    .4 pulse lasting |error|/32 deg/s (.1-.25 s, i.e. ~3-8 deg), then neutral until a
    Pose sample captured at least LAG_S after the pulse ended, and only then the
    next correction. Pose latency can make it slower, not make it oscillate:
    each correction is computed from a measurement taken after the previous one.
    """
    STICK = .4
    RATE = 32.
    TOL = 2.5
    MIN_ON = .1
    MAX_ON = .25
    LAG_S = .25

    def __init__(self):
        self.until = float('-inf'); self.sign = 0.; self.wait_after = None; self.prev = None

    def stop(self):
        # A new phase/target ends the current pulse; the wait for a fresh sample stays.
        self.until = float('-inf')

    def settled(self, now):
        """No pulse running and no correction awaiting its post-pulse sample: a
        reading inside the tolerance is then the settled measurement, not a transient."""
        return now >= self.until and self.wait_after is None

    def __call__(self, now, current, stamp, target):
        # The stick is held until the next control tick: plan pulses in WHOLE ticks
        # (40 Hz in the Engine), or a short pulse silently becomes a long one.
        dt = now - self.prev if self.prev is not None and 0 < now - self.prev <= .2 else .025
        self.prev = now
        if now < self.until:
            return self.sign * self.STICK
        if self.wait_after is not None:
            if stamp is None or stamp < self.wait_after:
                return 0.
            self.wait_after = None
        error = target - current
        if abs(error) <= self.TOL:
            return 0.
        on = min(self.MAX_ON, max(self.MIN_ON, abs(error) / self.RATE))
        ticks = max(1, int(round(on / dt)))
        self.sign = -1. if error > 0 else 1.          # negative stick looks up
        self.until = now + (ticks - .5) * dt; self.wait_after = now + ticks * dt + self.LAG_S
        return self.sign * self.STICK


class ScenicRoam(AirExplorer):
    def __init__(self):
        super().__init__()
        self.samples = deque(maxlen=100)
        self.phase_start = 0.
        self.base_y = None
        self.base_scale = None
        self.last_pose = None
        self.last_sample_at = None
        self.direction = 1
        self.phase_generation = 0
        self.peak_y = None
        self.recovery_descent = False
        self.stepper = PitchStepper()
        self._now = 0.
        self._stamp = None
        self.verify_end = None
        self.takeoff_key = None
        self.budget = None
        self.surface_supported=False;self.surface_token=None;self.surface_seen=None;self.footprint_seen=None
        self.surface_until=float('-inf');self.descent_conflict_y=None
        self.status = 'Exploración libre desactivada'
        self.support_look_started = None

    @property
    def owns_motion(self):
        return self.state != 'idle'

    def walk_hold(self, now):
        return self.owns_motion or now < self.walk_hold_until

    def _close(self, now, outcome, detail):
        self.support_look_started = None
        # A figure cancels motion immediately, but must not turn an interrupted
        # airborne tour into another takeoff. Decide a NEW descent after fresh
        # empty evidence; never replay the interrupted lease or phase.
        # 26736: knowledge that the body went up belongs to the body, not to the
        # perception context: only a stable outcome (or a closed budget excursion,
        # see tick) clears it. An unverified takeoff measured no rise to recover from;
        # the budget still keeps its excursion open if Y did not come back.
        if outcome == 'estable':
            self.recovery_descent = False
        elif outcome != 'no_verificado' and self.state in ('takeoff','verify','climb','cruise','orient_down','descend','settle','surface_check','level'):
            self.recovery_descent = True
        ep = self.episode or {}
        ep.update(outcome=outcome, detail=detail, ended=now,
                  root_y=self.last_pose[0] if self.last_pose else None,
                  peak_root_y=self.peak_y)
        self.last_episode = dict(ep)
        self.episode = None
        self.state = 'idle'
        self.cooldown_s = RETRY_S
        self.cooldown_until = now + RETRY_S
        self.walk_hold_until = now + .5
        self.base_y = self.base_scale = None
        self.last_pose = None
        self.samples.clear()
        self._reset_empty()
        self.no_target_since = None
        self.status = 'Exploración libre · %s: %s' % (outcome, detail)

    def _phase(self, name, now, note):
        self.support_look_started = None
        self.state = name
        self.phase_start = now
        self.phase_generation += 1
        self.samples.clear()
        self.stepper.stop()
        self.status = 'Exploración libre · ' + note

    @staticmethod
    def _pose(c):
        p = c.get('pose') or {}
        if not (p.get('valid') and p.get('tick_live') and p.get('capture_recent')):
            return None
        age=p.get('age_s')
        if not isinstance(age,(int,float)) or not 0 <= age <= .4:
            return None
        v = p.get('values') or {}
        try:
            result = tuple(float(v[k]) for k in ('root_y', 'pitch_deg', 'scale'))
        except (KeyError, ValueError, TypeError):
            return None
        if not all(math.isfinite(x) for x in result) or result[2] <= 0:
            return None
        return result

    def _stable(self, now, span=2.5):
        rows = [(t, y) for t, y in self.samples if now-t <= span+.2]
        return bool(len(rows) >= 8 and rows[-1][0]-rows[0][0] >= span
                    and max(y for _, y in rows)-min(y for _, y in rows) <= .06)

    def _pitch(self, current, target):
        return self.stepper(self._now, current, self._stamp, target)

    def _curve(self, now, c):
        # Short yaw pulses above the measured dead zone, spread along continuous
        # forward travel; direction alternates per tour, not per frame.
        floor = min(.55, max(.47, float(c.get('camera_floor', .47))))
        return self.direction*floor if (now-self.phase_start) % 1.2 < .12 else 0.

    def tick(self, now, c):
        # Share acquisition's existing figure geometry. Raw micro-boxes remain
        # in telemetry but cannot independently claim a person and reset tours.
        ev=c.get('people')
        if ev is not None and 'eligible_people' in ev:
            c=dict(c,people=dict(ev,raw_people=ev['people'],people=ev['eligible_people']))
        old_tick = self.last_tick
        self.last_tick = now
        # 26736: a context change (incl. the perception epoch of every pause) cancels
        # the running tour in _observe_world, but no longer erases recovery_descent.
        self._observe_world(now, c)
        b = self.budget = c.get('budget')
        p = self._pose(c)
        from .surface_support import near_root,footprint_near,separated_below
        surface_token=c.get('context_token')
        if surface_token!=self.surface_token:
            self.surface_supported=False;self.surface_seen=None;self.footprint_seen=None;self.surface_token=surface_token
            self.descent_conflict_y=None;self.surface_until=float('-inf')
        broken=(c.get('pose') or {}).get('observer_state')=='discontinuity' and (c.get('pose') or {}).get('observer_reason')!='gap'
        if broken or now>self.surface_until:self.surface_supported=False
        if broken:self.descent_conflict_y=None
        near_surface=near_root(c.get('spatial'),now,p[2]) if p is not None else None
        footprint=bool(p is not None and footprint_near(c.get('spatial'),now,p[2]))
        separated=separated_below(c.get('spatial'),now)
        if separated:self.surface_supported=False
        if p is not None and self.descent_conflict_y is not None and p[0]<self.descent_conflict_y-.2*p[2]:self.descent_conflict_y=None
        if near_surface is not None:self.surface_seen=now
        elif self.surface_seen is None or now-self.surface_seen>.3:self.surface_supported=False
        if footprint:self.footprint_seen=now
        elif self.footprint_seen is None or now-self.footprint_seen>.3:self.surface_supported=False
        self._now = now
        self._stamp = None if p is None else now-(c.get('pose') or {}).get('age_s', 0.)
        blockers = self._blockers(now, c, starting=False)
        # A positive near collider is a route obstruction, not merely a final
        # throttle veto. Give ownership back so ground search can reorient;
        # never keep choosing the same walking corridor behind a stopped stick.
        from .spatial_receiver import front_veto
        if front_veto(c.get('spatial'),now):
            blockers.insert(0,'obstáculo frontal medido; buscar otro rumbo')
        # The old policy's short decode-gap tolerance is not a substitute for
        # live Pose during the new measured trajectory.
        if p is None:
            blockers.append('Pose ausente, vencida o congelada')
        if c.get('people') is None and now-self.last_people_fresh > .5:
            blockers.append('detector sin evidencia reciente')
        if self.owns_motion:
            if old_tick is None or not 0 <= now-old_tick <= WATCHDOG_S:
                blockers.insert(0, 'hueco del bucle; no repetir trayectoria')
            if now-self.episode['started'] > MAX_EPISODE_S:
                blockers.insert(0, 'plazo del recorrido agotado; resultado de apoyo no confirmado')
            pose = c.get('pose') or {}
            if pose.get('observer_state') == 'discontinuity' and pose.get('observer_reason') != 'gap':
                blockers.insert(0, 'Pose informa discontinuidad (%s)' % pose.get('observer_reason'))
            if p is not None:
                if abs(p[2]-self.base_scale) > .01:
                    blockers.insert(0, 'cambio de escala')
                if self.last_pose is not None and self.last_sample_at is not None:
                    dt = now-self.last_sample_at
                    if 0 < dt <= .4 and abs(p[0]-self.last_pose[0]) > max(1., 8.*dt):
                        blockers.insert(0, 'salto discontinuo de posición')
            if blockers:
                self.cancel(now, blockers[0])
                self.missing = blockers
                return None, None
        else:
            if not ((c.get('wing') or {}).get('fresh') and (c.get('grip') or {}).get('fresh')):
                blockers.append('esperando ambos HUD actuales')
            if self.no_target_since is None or now-self.no_target_since < 3.:
                blockers.append('observando antes de explorar')
            if self.empty_since is None or now-self.empty_since < 2. or self.empty_count < 3:
                blockers.append('esperando detector vivo sin personas')
            if now < self.cooldown_until:
                blockers.append('preparando un recorrido nuevo')
            if blockers:
                self.missing = blockers
                self.status = 'Exploración libre en espera · ' + blockers[0]
                return None, None
            self.history.append(now)
            self.episode = dict(started=now, pulses=0, trials=0, evidence={'status':'pose_valid'},
                                base_root_y=p[0], scale=p[2])
            self.base_y, self.base_scale = p[0], p[2]
            self.peak_y = p[0]
            self.direction *= -1
            rel = b.relative_y(now) if b is not None else None
            near = rel is not None and rel <= CLOSE_BAND_U and not separated
            beside_surface=near_surface is not None
            supported=self.surface_supported and footprint
            if beside_surface and b is not None and b.is_open() and not near and not supported:
                self._phase('surface_check',now,'impacto junto a la raíz en otra altura; comprobar sin rearmar vuelo')
                return None,(0.,0.,0.)
            if b is not None and (not b.is_open() or near or supported):
                # The budget measured the body back near its excursion reference
                # (closed, or about to close): nothing to descend from.
                self.recovery_descent = False
            if self.recovery_descent:
                self._phase('orient_down', now, 'nueva bajada tras interrupción; sin repetir despegue')
            elif b is not None and b.is_open() and not near and not supported:
                self.recovery_descent = True
                self._phase('orient_down', now, 'excursión abierta (Y no volvió a su referencia): solo bajada, sin despegue')
            else:
                self._phase('walk', now, 'paseo por corredor observado')
        self.missing = []
        self.last_pose = p
        self.last_sample_at = now
        self.peak_y = max(self.peak_y, p[0])
        # Add only distinct sensor samples; controller ticks cannot manufacture
        # a stable observation from a single frozen reading.
        stamp = now-(c.get('pose') or {}).get('age_s', 0.)
        if not self.samples or stamp > self.samples[-1][0]+.03:
            self.samples.append((stamp, p[0]))
        y, pitch, _ = p
        elapsed = now-self.phase_start
        if self.state in ('climb','cruise') and y-self.base_y >= RELATIVE_CEILING:
            self._phase('orient_down', now, 'techo relativo alcanzado; preparando descenso')
            elapsed = 0.
        if self.state in ('climb','cruise') and b is not None and b.up_blockers(now):
            self._phase('orient_down', now, 'presupuesto de vuelo: %s; preparando descenso' % b.up_blockers(now)[0])
            elapsed = 0.

        if self.state == 'walk':
            if b is not None and b.is_open() and separated:
                self.recovery_descent=True
                self._phase('orient_down',now,'suelo medido separado; bajar aunque Y esté por debajo del inicio')
                return None,(0.,0.,0.)
            # A brief unknown withholds ALL motion but does not itself prove
            # departure from the surface. Existing .3 s loss and 30 s expiry
            # still invalidate the certificate; never drive on stale rays.
            if self.surface_supported and not footprint:return None,(0.,0.,0.)
            rel=b.relative_y(now) if b is not None else None
            if (b is not None and b.is_open() and rel is not None and rel>CLOSE_BAND_U
                    and math.isfinite(self.surface_until) and not (self.surface_supported and footprint)):
                self._phase('surface_check',now,'apoyo renovado pendiente; observar antes de seguir caminando')
                return None,(0.,0.,0.)
            if (b is not None and b.is_open() and c.get('spatial_bound',bool(c.get('spatial')))
                    and not footprint):
                # Unknown support blocks translation, not every fresh look.
                # Leave >=6.9 s neutral between .1 s yaw pulses: support
                # certification needs 5 s/30 distinct samples at rest.
                # All original blockers and the 150 s episode bound still run.
                if self.support_look_started is None:self.support_look_started=now
                support=getattr(b,'support_status',{}) or {}
                support_stamp=support.get('stamp')
                accumulating=(type(support_stamp) in (int,float) and 0<=now-support_stamp<=.4
                              and support.get('samples',0)>0)
                if accumulating:
                    self.support_look_started=now
                    self.status='Apoyo desconocido · dejando completar la comprobación en neutro'
                    return None,(0.,0.,0.)
                elapsed=max(0.,now-self.support_look_started)
                cycle=int(elapsed//7.)
                pulse=1<=cycle<=20 and round(elapsed%7.,6)<.10
                yaw=(self.direction*(1 if cycle%2 else -1)*.47) if pulse else 0.
                self.status='Apoyo desconocido · observando alrededor sin avanzar (orden de mirada, efecto no confirmado)'
                return None,(0.,yaw,0.)
            self.support_look_started=None
            scene = c.get('scene') or {}
            scene_live = 0 <= now-scene.get('stamp', float('-inf')) < .4
            choice = scene.get('choice') if scene_live else None
            if elapsed >= 15. or (elapsed >= 3. and choice is None):
                held = b.takeoff_blockers(now) if b is not None else []
                rel = b.relative_y(now) if b is not None else None
                supported=self.surface_supported and footprint
                if held and b.is_open() and not (rel is not None and rel <= CLOSE_BAND_U) and not supported:
                    self.recovery_descent = True
                    self._phase('orient_down', now, 'excursión abierta: solo bajada (%s)' % held[0])
                    return None, (0., 0., self._pitch(pitch, -20.))
                if held:
                    # Keep the continuous ground walk; the takeoff waits for the budget.
                    self._phase('walk', now, 'paseo; despegue en espera: ' + held[0])
                    if supported:
                        return None,(.55 if choice==1 and not scene.get('stalled') else 0.,0.,self._pitch(pitch,-3.))
                    return None, (0., self._curve(now,c), self._pitch(pitch, 0.))
                self.base_y = y
                self.episode['base_root_y'] = y
                self._phase('orient_up', now, 'mirada arriba antes de elevarse')
                return None, (0., 0., self._pitch(pitch, 25.8))
            if scene_live and choice == 1 and not scene.get('stalled'):
                if self.surface_supported and not footprint:return None,(0.,0.,0.)
                return None, (.55, 0., self._pitch(pitch,-3. if self.surface_supported and footprint else 0.))
            return None, (0., self._curve(now,c), self._pitch(pitch, 0.))

        if self.state == 'orient_up':
            if elapsed > 6.:
                self.cancel(now,'no se alcanzó la inclinación de ascenso')
                return None,None
            cmd = self._pitch(pitch,25.8)
            if abs(pitch-25.8) > 2.5 or not self.stepper.settled(now):
                return None,(0.,0.,cmd)
            pulses = EXPLORE_PULSES
            if b is not None:
                held = b.takeoff_blockers(now)
                pulses = 0 if held else min(EXPLORE_PULSES, b.pulse_room(now))
                if not pulses:
                    self._phase('walk',now,'despegue denegado por el presupuesto: '+(held or ['sin pulsos'])[0])
                    return None,(0.,0.,0.)
            self.counter += 1
            self.takeoff_key = 'scenic-%d-%.6f'%(self.counter,now)
            self.episode.update(trials=1,pulses=pulses,takeoff_y=y,verified=False,request_id=self.takeoff_key)
            self.control.submit(dict(action='ascend',seconds=round(pulses*PULSE_PERIOD,6),
                request_id=self.takeoff_key),now,takeoff='explore')
            self._phase('takeoff',now,'%d pulsos de despegue; midiendo la raíz'%pulses)

        if self.state == 'takeoff':
            key = self.control.active
            packet = self.control.tick(now,True,c.get('driver') or {})
            if self.control.active:
                return packet,(0.,0.,0.)
            r = self.control.receipts.get(key) or {}
            self.last_receipt = {k:r.get(k) for k in ('state','driver_ack','neutral_confirmed')}
            if r.get('state') != 'completed' or not r.get('driver_ack') or not r.get('neutral_confirmed'):
                self.episode['verification'] = dict(verified=False,gain_u=None,reason='recibo incompleto',
                    receipt=dict(self.last_receipt),request_id=self.takeoff_key,stamp=now)
                self._close(now,'cancelado','sin confirmación de fin de despegue (recibo %s, ack %s): despegue no verificado'
                            %(r.get('state'),r.get('driver_ack')))
                return None,None
            self.verify_end = now
            self._phase('verify',now,'pulsos terminados; esperando muestras Pose nuevas con ganancia medida')
            elapsed=0.

        if self.state == 'verify':
            # +Y on NEW samples is verified vertical displacement, NOT proof of free
            # flight. Without it nothing aerial is claimed and the tour does not climb.
            if self._stamp is not None and self._stamp > self.verify_end and y-self.episode['takeoff_y'] >= TAKEOFF_GAIN_U:
                self.episode['verified'] = True
                self.episode['takeoff_gain'] = round(y-self.episode['takeoff_y'],3)
                self.episode['verification'] = dict(verified=True,gain_u=self.episode['takeoff_gain'],
                    reason='ganancia medida en muestras Pose nuevas',receipt=dict(self.last_receipt),
                    request_id=self.takeoff_key,stamp=now,measured_at=self._stamp)
                self._phase('climb',now,'despegue verificado (+%.2f u medidos); ascenso con avance curvo; máximo 30 s por tramo'
                            %(y-self.episode['takeoff_y']))
                elapsed=0.
            elif elapsed >= VERIFY_S:
                self.episode['verification'] = dict(verified=False,gain_u=None,reason='sin ganancia medida',
                    measured_gain_u=round(y-self.episode['takeoff_y'],3),receipt=dict(self.last_receipt),
                    request_id=self.takeoff_key,stamp=now)
                self._close(now,'no_verificado','despegue no verificado: sin +%.1f u en muestras Pose nuevas'%TAKEOFF_GAIN_U)
                return None,None
            else:
                return None,(0.,0.,0.)

        if self.state == 'climb':
            if elapsed >= MAX_PHASE_S or y-self.base_y >= CLIMB_TARGET:
                self._phase('cruise',now,'recorrido aéreo curvo con detector activo')
            else:
                return None,(.85,self._curve(now,c),self._pitch(pitch,25.8))

        if self.state == 'cruise':
            if now-self.phase_start >= 12.:
                self._phase('orient_down',now,'preparando mirada de descenso')
            else:
                return None,(.65,self._curve(now,c),self._pitch(pitch,3.))

        if self.state in ('orient_down','descend') and near_surface is not None:
            self._phase('surface_check',now,'impacto junto a la raíz; comprobando apoyo en neutro')
            return None,(0.,0.,0.)

        if self.state in ('orient_down','descend') and self.descent_conflict_y is not None:
            self._phase('surface_check',now,'descenso contradictorio; esperando apoyo o bajada observada')
            return None,(0.,0.,0.)

        if self.state == 'surface_check':
            if (b is not None and b.support_status.get('ready') and
                    0<=now-b.support_status.get('stamp',float('-inf'))<=.1):
                self.surface_supported=True;self.surface_until=now+30.;self.descent_conflict_y=None
                self._phase('level',now,'apoyo próximo estable observado; nivelando mirada')
            elif separated_below(c.get('spatial'),now) and elapsed>.4 and self.descent_conflict_y is None:
                self._phase('orient_down',now,'apoyo próximo no confirmado; revisar descenso')
            elif elapsed>8.:
                self.cancel(now,'apoyo próximo sin estabilidad confirmada; no insistir avanzando')
                return None,None
            return None,(0.,0.,0.)

        if self.state == 'orient_down':
            if now-self.phase_start > 6.:
                self.cancel(now,'no se alcanzó la inclinación de descenso')
                return None,None
            cmd = self._pitch(pitch,-20.)
            if abs(pitch+20.) > 2.5 or not self.stepper.settled(now):
                return None,(0.,0.,cmd)
            self._phase('descend',now,'descenso dirigido; apoyo aún no confirmado')

        if self.state == 'descend':
            recent=[r for r in self.samples if now-r[0]<=1.2]
            if (len(recent)>=6 and recent[-1][0]-recent[0][0]>=.7
                    and recent[-1][1]-recent[0][1]>.25*p[2]):
                self.descent_conflict_y=y
                self._phase('settle',now,'Y aumenta durante la orden de descenso; detener y observar')
                return None,(0.,0.,0.)
            if now-self.phase_start >= MAX_PHASE_S or self._stable(now):
                self._phase('settle',now,'observando estabilidad vertical en neutro')
                return None,(0.,0.,0.)
            return None,(.65,self._curve(now,c),self._pitch(pitch,-20.))

        if self.state == 'settle':
            if self._stable(now):
                self._phase('level',now,'altura estable; nivelando mirada para nueva exploración')
            elif now-self.phase_start >= 4.:
                self._phase('descend',now,'todavía desciende; nuevo tramo de bajada')
            return None,(0.,0.,0.)

        if self.state == 'level':
            cmd = self._pitch(pitch,0.)
            if abs(pitch) <= 2.5 and self.stepper.settled(now):
                self._close(now,'estable','estabilidad vertical observada; no es altímetro de terreno')
                return None,None
            if now-self.phase_start >= 6.:
                self.cancel(now,'mirada sin nivelar; nuevo episodio requiere observación')
                return None,None
            return None,(0.,0.,cmd)
        return None,(0.,0.,0.)

    def status_dict(self, now):
        ep=self.episode or self.last_episode or {}
        return dict(enabled=self.enabled,state=self.state,status=self.status,missing=self.missing[:4],
            episode=dict(ep),cooldown_s=round(max(0.,self.cooldown_until-now),1),
            altitude_measured=bool(self.owns_motion and self.last_pose is not None),
            relative_y=round(self.last_pose[0]-self.base_y,2) if self.last_pose and self.base_y is not None else None,
            phase_max_s=MAX_PHASE_S,relative_ceiling=RELATIVE_CEILING,
            landing_confirmed=False,neutral_confirmed=(self.last_receipt or {}).get('neutral_confirmed'),
            recovery_descent=self.recovery_descent,takeoff_verified=ep.get('verified'),
            budget=self.budget.status_dict(now) if self.budget is not None else None,
            control=self.control.status(),note='Y relativa al episodio, no altura sobre terreno; cede a personas y pausa')
