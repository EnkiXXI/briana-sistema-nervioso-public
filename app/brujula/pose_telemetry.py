"""Passive Pose v1 telemetry for the cabin (0.1.15 candidate, EXPERIMENTAL).

Decodes the avatar's local Pose panel from the NATIVE frame that capture_loop
already has (no extra capture, no IPC, no file I/O), at most 10 Hz, outside the
engine lock. Values are Unity world units of the local camera / renderer origin
and their deltas relative to a baseline: NOT height above the ground, not
clearance, not flight. Since .18 ScenicRoam explicitly opts in to fresh Pose
for relative trajectory control; other consumers remain observational.
"""
import threading
import time
from collections import Counter, deque
from .pose import decode, PoseObserver
from .vertical_motion import recent_motion
# integration candidate: dual v1/v2 reader and PASSIVE orientation (never an order)
from .pose_dual import DualPoseDecoder
from .heading_receiver import HeadingReceiver, REFERENCE as HEADING_REFERENCE

SAMPLE_PERIOD_S = .10        # 10 Hz maximum (the shader tick is 10 Hz)
STALE_S = .4                 # same freshness as the cabin's frame guard
UNIT = 'unidades de mundo de Unity · delta relativo a una línea base · NO altura sobre el suelo'


class PoseTelemetry:
    def __init__(self, clock=None):
        self.clock = clock or (lambda: time.monotonic())     # resolved at call time
        self.lock = threading.Lock()
        self.observer = PoseObserver()
        self.last_attempt = float('-inf')
        self.last = None                 # last decoded sample (valid or not)
        self.last_observation = None     # last PoseObserver result
        self.last_valid_stamp = None
        self.context = None
        self.counts = Counter()          # valid, rejected:<reason>, duplicate, discontinuity, discarded
        self.decode_ms = deque(maxlen=50)
        self.history = deque(maxlen=50)  # compact rows of accepted samples
        self.motion_history = deque(maxlen=50)  # distinct, continuous observer samples only
        self.vertical_events = deque(maxlen=8)
        self.epoch = 0                   # bumped by invalidate(); a decode from an older epoch never commits
        self.last_tick = None            # shader tick of the last valid sample
        self.tick_changed_at = None      # capture stamp of the last sample whose tick ADVANCED
        self.decoder = DualPoseDecoder(v1=lambda frame, stamp: decode(frame, stamp))
        self.heading = HeadingReceiver()
        self.space_token = None          # explicit (world_instance, body) token; None = unknown
        self.chain = 0                   # bumped on every Pose discontinuity / context change / invalidate
        self.chain_samples = 0
        self.last_orientation = None
        self.space_epoch = 0             # bumped on every token change; in-flight orientation of an older one is dropped

    def due(self, now):
        # 1 ms tolerance: three ~1/30 s frames sum to 0.0999… (float/clock rounding);
        # the effective ceiling stays ~10 Hz (at most 1/0.099 s).
        return now - self.last_attempt >= SAMPLE_PERIOD_S - 1e-3

    def sample(self, frame, stamp, context, still_current, capture_started=None):
        """Decode one native frame OUTSIDE any lock, then commit under self.lock only if
        (a) no invalidate() happened since the decode started (epoch) and (b)
        still_current() — re-evaluated INSIDE the commit lock — holds. still_current must
        only compare fields (no engine lock), so pose->engine lock ordering cannot deadlock;
        invalidate() takes only this lock and engine.set_source calls it after releasing
        the engine lock."""
        now = self.clock()
        self.last_attempt = now
        with self.lock:
            epoch = self.epoch; space_epoch = self.space_epoch
        start = time.perf_counter()
        result = self.decoder.decode(frame, stamp)
        if capture_started is not None:result['capture_started']=capture_started
        ms = (time.perf_counter() - start) * 1000
        with self.lock:
            self.decode_ms.append(ms)
            if epoch != self.epoch or not still_current():
                self.counts['discarded'] += 1
                return None
            if context != self.context:
                self.chain += 1; self.chain_samples = 0; self.last_orientation = None
                self.motion_history.clear()
                self.vertical_events.clear()
                self.context = context; self.last = None; self.last_valid_stamp = None
                self.last_observation = None; self.last_tick = None; self.tick_changed_at = None
            observation = self.observer.observe(result, self.clock(), context)
            if observation['state'] in ('baseline', 'discontinuity', 'invalid', 'stale'):
                self.motion_history.clear()
            if observation['state'] == 'discontinuity':
                self.vertical_events.clear()
            if observation['state'] in ('discontinuity', 'baseline') and self.chain_samples:
                self.chain += 1; self.chain_samples = 0
            if observation['state'] in ('baseline', 'estimate'):
                self.chain_samples += 1
            if space_epoch != self.space_epoch:
                # decoded before the world/body token changed: its orientation belongs to the old space
                self.counts['orientation_discarded_token'] += 1
            else:
                self._observe_orientation(result, context)
            self.last = result; self.last_observation = observation
            if result['valid']:
                self.counts['valid'] += 1; self.last_valid_stamp = result['stamp']
                tick = result['values']['tick']
                if tick != self.last_tick:
                    # Only an ADVANCING shader tick shows the avatar side is alive;
                    # a recent capture of the same panel is not a live sensor.
                    self.last_tick = tick; self.tick_changed_at = result.get('capture_started',result['stamp'])
            else:
                self.counts['rejected:' + str(result['reason'])] += 1
            if observation['state'] in ('duplicate', 'discontinuity'):
                self.counts[observation['state']] += 1
            if result['valid']:
                v = result['values']; est = observation.get('estimate') or {}
                self.history.append(dict(stamp=round(stamp, 3),capture_started=result.get('capture_started',stamp), tick=v['tick'], state=observation['state'],
                                         camera_y=v['camera_y'], root_y=v['root_y'],
                                         pitch_deg=None if v['pitch_deg'] is None else round(v['pitch_deg'], 1),
                                         delta_root_y=est.get('delta_root_y'), delta_camera_y=est.get('delta_camera_y')))
                if observation['state'] in ('baseline', 'estimate'):
                    self.motion_history.append(dict(stamp=stamp, root_y=v['root_y'], camera_y=v['camera_y']))
                    movement = recent_motion(self.motion_history, stamp)
                    if movement and movement['state'] in ('ascending','descending','stable_y'):
                        if self.vertical_events and self.vertical_events[-1]['state'] == movement['state'] and stamp-self.vertical_events[-1]['end'] < .5:
                            self.vertical_events[-1].update(end=stamp, y=v['root_y'])
                        else:
                            self.vertical_events.append(dict(state=movement['state'],start=stamp-movement['span_s'],
                                end=stamp,base=v['root_y']-movement['delta_root_y'],y=v['root_y']))
        return result

    def invalidate(self, reason):
        with self.lock:
            self.epoch += 1
            self.observer.reset(reason); self.context = None
            self.last = None; self.last_observation = None; self.last_valid_stamp = None
            self.last_tick = None; self.tick_changed_at = None
            self.motion_history.clear()
            self.vertical_events.clear()
            self.counts['invalidated'] += 1
            self.chain += 1; self.chain_samples = 0; self.last_orientation = None
            self.heading.reset('invalidate: ' + str(reason))

    # ------------------------------------------------------------- passive orientation
    def set_space_token(self, world=None, body=None):
        """Explicit coordinate-space identity (world/instance id, avatar id) from a VERIFIED
        source. None = unknown. A change starts a new heading space."""
        with self.lock:
            new = (world, body)
            if new != (self.space_token or (None, None)):
                # New coordinate space (or unknown): the old heading must not be labelled with the new
                # token between now and the next frame. Pose height/observer are not touched.
                self.space_epoch += 1; self.counts['space_token_changes'] += 1
                self.chain += 1; self.chain_samples = 0; self.last_orientation = None
                self.heading.reset('token de espacio cambiado')
            self.space_token = new

    def _heading_token(self, context):
        return (context, self.space_token, self.chain)

    def _observe_orientation(self, result, context):
        """Called under self.lock. Only Pose v2 carries orientation; v1 leaves it absent."""
        proto = result.get('protocol')
        if proto == 'v1':
            # The panel is v1 now (carries no orientation): the old v2 heading stops being current at once.
            if self.last_orientation is not None or self.heading.latest is not None:
                self.last_orientation = None; self.heading.reset('panel v1: sin orientación')
                self.counts['orientation_cleared_v1'] += 1
            return
        if proto != 'v2':
            # No panel decoded: an invalid packet for the receiver (same freshness rule as a bad v2 packet).
            if self.last_orientation is not None:
                self.heading.observe_decoded(self._heading_token(context), result.get('capture_started', result['stamp']),
                                             dict(valid=False, reason='sin panel Pose'), now=self.clock())
            return
        cap = result.get('capture_started', result['stamp'])
        if result.get('valid'):
            o = result['orientation']
            packet = dict(valid=True, reason='ok', tick=result['values']['tick'], camera_yaw=o['camera_yaw'],
                          body_yaw=o['body_yaw'], pitch=o['pitch'] if o['pitch'] is not None else 0., roll=o['roll'],
                          flags=o['flags'])
            self.last_orientation = dict(o, capture_stamp=cap, tick=result['values']['tick'])
        else:
            packet = dict(valid=False, reason=result.get('reason'))
        self.heading.observe_decoded(self._heading_token(context), cap, packet, now=self.clock())

    def orientation_status(self, now=None):
        """Observation only. control_use is always False in this candidate."""
        now = self.clock() if now is None else now
        with self.lock:
            explicit = bool(self.space_token and all(x is not None for x in self.space_token))
            h = self.heading.heading(now); last = self.last_orientation
            chain_ok = self.chain_samples >= 2
        base = dict(control_use=False, referencia=HEADING_REFERENCE,
                    uso='solo observación: cambios de orientación, no mapa, ruta ni orden')
        if last is None:
            return dict(base, estado='no disponible', motivo='sin panel Pose v2 vigente (v1 no transporta orientación)')
        if h.get('estado') != 'vigente':
            return dict(base, estado=h.get('estado'), motivo=h.get('motivo'), hace_s=h.get('hace_s'))
        pitch_known = last.get('pitch') is not None
        out = dict(base, estado='vigente', hace_s=h.get('hace_s'), tick=last['tick'],
                   cerca_de_vertical=h.get('cerca_de_vertical') if pitch_known else None,
                   inclinacion_estado='medida' if pitch_known else 'no válida en el paquete (desconocida, no cero)',
                   alabeo_grados=h.get('alabeo_grados'))
        if explicit:
            return dict(out, continuidad='token explícito de mundo y cuerpo',
                        rumbo_camara_grados=h.get('rumbo_camara_grados'), filtro_camara=h.get('filtro_camara'),
                        rumbo_cuerpo_grados=h.get('rumbo_cuerpo_grados'), filtro_cuerpo=h.get('filtro_cuerpo'),
                        giro_camara_medido_grados_s=h.get('giro_camara_medido_grados_s'))
        # Without a world/body token a world change between samples cannot be excluded:
        # latest sample only, no filtering across samples, no turn rate.
        cam = None if h.get('rumbo_camara_grados') is None else last.get('camera_yaw')
        return dict(out, continuidad=('cadena Pose sin ruptura (mismo mundo probable, no garantizado)' if chain_ok
                                       else 'ninguna: muestra aislada'),
                    rumbo_camara_grados=None if cam is None else round(cam, 3),
                    rumbo_cuerpo_grados=None if last.get('body_yaw') is None else round(last['body_yaw'], 3),
                    filtro_camara='última muestra (sin token de mundo/cuerpo)', giro_camara_medido_grados_s=None,
                    aviso='falta token de mundo/cuerpo: sin continuidad garantizada entre muestras')

    def status(self, now=None):
        """Integration candidate: base status + passive orientation (computed outside self.lock)."""
        now = self.clock() if now is None else now
        st = self._status_core(now)
        st['orientation'] = self.orientation_status(now)
        return st

    def _status_core(self, now=None):
        """Public status: experimental, aged, and empty when stale. Never a control input.
        valid requires a recent valid capture AND a shader tick that advanced recently:
        a fresh local capture of a frozen panel is not a live sensor."""
        now = self.clock() if now is None else now
        with self.lock:
            last = self.last; obs = self.last_observation or {}
            oldest = None if last is None else last.get('capture_started',last['stamp'])
            age = None if last is None else round(now - oldest, 3)
            capture_recent = bool(last and last.get('valid') and age is not None and 0 <= age <= STALE_S)
            tick_age = None if self.tick_changed_at is None else round(now - self.tick_changed_at, 3)
            tick_live = bool(tick_age is not None and 0 <= tick_age <= STALE_S)
            fresh = capture_recent and tick_live
            ms = list(self.decode_ms)
            return dict(experimental=True, control_use=bool(getattr(self,'control_enabled',False)), unit=UNIT,
                        valid=fresh, age_s=age, capture_recent=capture_recent,
                        capture_stamp=oldest,
                        capture_completed=last['stamp'] if last else None,
                        tick_live=tick_live, tick_age_s=tick_age,
                        reason=(last or {}).get('reason') if last else 'sin muestra',
                        values=dict(last['values']) if fresh else None,
                        estimate=dict(obs['estimate']) if fresh and obs.get('estimate') else None,
                        vertical_motion=recent_motion(self.motion_history, now) if fresh else None,
                        recent_vertical=[dict(state=e['state'],age_s=round(now-e['end'],3),
                            span_s=round(e['end']-e['start'],3),delta_root_y=round(e['y']-e['base'],3))
                            for e in self.vertical_events if 0<=now-e['end']<=60],
                        observer_state=obs.get('state'), observer_reason=obs.get('reason'),
                        protocol=(last or {}).get('protocol'), layout=(last or {}).get('layout'),
                        pitch_valid=bool(fresh and last['values'].get('pitch_valid', True)),
                        counts=dict(self.counts),
                        decode_ms=dict(last=round(ms[-1], 2), max=round(max(ms), 2),
                                       mean=round(sum(ms) / len(ms), 2)) if ms else None,
                        note=('delta en unidades Unity, no altura sobre el suelo; control relativo habilitado'
                              if getattr(self,'control_enabled',False) else 'delta en unidades Unity, no altura sobre el suelo; no se usa para control'))

    def log_row(self, now=None):
        st = self.status(now)
        with self.lock:
            hist = list(self.history)[-3:]
        return dict(valid=st['valid'], age_s=st['age_s'], tick_live=st['tick_live'], tick_age_s=st['tick_age_s'],
                    protocol=st.get('protocol'), layout=st.get('layout'), pitch_valid=st.get('pitch_valid'),
                    orientation=st.get('orientation'),
                    reason=st['reason'], observer_state=st['observer_state'],
                    estimate=st['estimate'], counts=st['counts'], decode_ms=st['decode_ms'], recent=hist,
                    experimental=True, control_use=bool(getattr(self,'control_enabled',False)))
