"""Explicit voice flight session, measured feedback between speech turns.

One owner, existing immutable pulse leases, current Pose/wing evidence each tick.
Relative Unity Y is NOT terrain clearance. No navigation or identity oracle.
"""
import math
from collections import deque
from .manual import NativeControl
from .control import TAKEOFF_SECONDS
from .scenic_roam import PitchStepper, ScenicRoam


def preparation(e, now):
    w=e.wing_flight.sample;g=e.hand_hold.sample
    wf=e.wing_flight.fresh(now);gf=e.hand_hold.fresh(now)
    grip=bool(gf and g and getattr(g,'enabled',False))
    # The legacy W_Armed bit is SUPPRESSED by the shader in grip mode.
    return dict(ready=bool(wf and w and w.prepared and w.mode==3 and gf and g and g.prepared),
        wing_fresh=wf,grip_fresh=gf,mode=w.mode if wf and w else None,
        wing_prepared=bool(wf and w and w.prepared),grip_prepared=bool(gf and g and g.prepared),
        tactile_armed=bool(getattr(g,'armed',False)) if grip else bool(getattr(w,'armed',False)) if wf and w else None,
        legacy_armed_suppressed=grip,
        meaning='modo 3 = aleteo; armado táctil NO es requisito de una orden de vuelo por voz')


class NativeFlight:
    def __init__(self):
        self.control=NativeControl();self.active=False;self.receipts={};self.counter=0
        self.row=None;self.mode='hold';self.phase='idle';self.note='Sin vuelo solicitado'
        self.stepper=PitchStepper();self.last_tick=None;self.last_valid=None
        self.last_y=None;self.measured_gain=None;self.last_correction=-1e9
        self.route_since=0.;self.direction=1;self.route_turn_until=0.;self.target=None
        self.pose_chain=None;self.last_scale=None;self.peak_gain=0.;self.last_sample_at=None
        from .control import Pilot
        self.pilot=Pilot()
        self.search_since=None;self.search_direction=1.;self.target_visible=False;self.last_end=None
        self.progress_base_y=None;self.correction_pulses_since_progress=0

    def cancel(self,now,reason='Vuelo detenido',code='explicit_stop'):
        if self.active and self.row:
            self.row.update(state='cancelled',reason=reason,reason_code=code,ended_at=now)
            self.last_end=dict(reason=reason,code=code,at=now,measured_root_y=self.last_y,
                measured_gain=self.measured_gain,last_sample_at=self.last_sample_at)
        self.active=False;self.phase='idle';self.note=reason;self.control.cancel(now,reason)
        self.stepper.stop()

    def start(self,args,now,pose,token):
        key=args['request_id'];request=dict(args)
        if key in self.receipts:
            old=self.receipts[key]
            if old['request']!=request:raise ValueError('ID usado para otro vuelo')
            return dict(old,replayed_receipt=True)
        values=ScenicRoam._pose({'pose':pose})
        action=args['action'];seconds=args.get('seconds',120.)
        if values is None and action!='takeoff':raise ValueError('Necesito Pose y orientación vigentes para mantener mi altura')
        if action=='takeoff' and seconds<30:raise ValueError('El vuelo completo necesita al menos 30 segundos de sesión')
        if self.active and token!=self.row['token']:raise ValueError('Cambió la fuente de mi vuelo')
        if action=='takeoff' and self.active:raise ValueError('Ya tengo un vuelo activo: usa climb, hold, follow o forward')
        if not self.active and action!='takeoff':raise ValueError('Primero usa flight(fly); no interpreto un salto como vuelo sostenido')
        if action!='takeoff' and (self.phase=='preparing' or self.base_y is None):
            raise ValueError('Todavía estoy preparando una lectura Pose actual; consulta estado antes de cambiar el vuelo')
        y=values[0] if values is not None else None
        early_stop=bool(action in ('hold','descend') and self.phase=='takeoff' and max(self.peak_gain,y-self.base_y)<.5)
        if action=='takeoff':
            self.active=True;self.base_y=y;self.pending_gain=args.get('gain',25.)
            self.target_y=y+self.pending_gain if y is not None else None
            self.mode='hold';self.phase='takeoff' if values is not None else 'preparing';self.last_valid=now
            self.prepare_until=now+2.
            self.pose_chain=None;self.last_scale=None;self.last_y=None;self.peak_gain=0.
            self.measured_gain=None;self.last_correction=-1e9
            self.progress_base_y=None;self.correction_pulses_since_progress=0
            self.last_sample_at=None;self.pilot.reset()
            self.search_since=None;self.target_visible=False;self.search_direction=1.
            self.session_until=now+seconds;self.pulses_budget=160;self.pulses_requested=70 if values is not None else 0
            self.pulse_history=deque([(now,70)] if values is not None else [])
            self.control=NativeControl();self.counter+=1
            if values is not None:
                self.control.submit(dict(action='ascend',seconds=TAKEOFF_SECONDS,
                    request_id=f'native-flight-{self.counter}'),now,takeoff='voice')
        else:
            if self.row:self.row.update(state='superseded',ended_at=now)
            self.session_until=now+seconds
            if action in ('climb','descend','hold'):
                self.progress_base_y=None;self.correction_pulses_since_progress=0
            if action=='climb':self.target_y=min(self.base_y+80.,max(y,self.target_y)+args.get('gain',25.))
            elif action=='descend':self.target_y=max(self.base_y-80.,y-args.get('gain',10.))
            elif action=='hold':self.target_y=y;self.mode='hold'
            else:self.mode=action
            if action in ('hold','descend'):
                self.control.cancel(now,'Nueva intención de altura; tren anterior cancelado')
                self.phase='holding'
        self.row=dict(request_id=key,request=request,token=token,state='active',accepted_at=now,
            deadline=self.session_until,effect_verified=False)
        self.receipts[key]=self.row
        while len(self.receipts)>128:self.receipts.pop(next(iter(self.receipts)))
        self.route_since=now;self.last_tick=now;self.stepper.stop()
        if early_stop:self.cancel(now,'Despegue interrumpido sin ascenso medido; no afirmo vuelo ni aterrizaje','early_stop_no_rise')
        return self.status(now)

    def status(self,now):
        return dict(active=self.active,phase=self.phase,mode=self.mode,note=self.note,
            request_id=self.row['request_id'] if self.row else None,
            remaining_s=round(max(0,self.session_until-now),1) if self.active and self.session_until is not None else None if self.active else 0,
            holds_until_stop=bool(self.active and self.session_until is None),
            target_relative_y=round(self.target_y-self.base_y,2) if self.active and self.base_y is not None else None,
            measured_gain=self.measured_gain,measured_root_y=self.last_y,
            pulse_budget_remaining=max(0,self.pulses_budget-sum(n for t,n in self.pulse_history if now-t<60.)) if self.active else None,
            receipt=dict(self.row) if self.row else None,
            last_end=dict(self.last_end) if self.last_end else None,
            meaning='control continuo por Pose; Y relativa, no altura al terreno ni prueba de aterrizaje')

    def tick(self,e,now,guard,permission,token,guard_reason='guard.unavailable'):
        if not self.active:return None
        if not permission or not guard or token!=self.row['token']:
            code='permission' if not permission else 'token' if token!=self.row['token'] else guard_reason
            self.cancel(now,'Vuelo cancelado: '+code,code);return None
        if self.last_tick is not None and now-self.last_tick>.35:
            self.cancel(now,'Interrupción del controlador de vuelo','tick_gap');return None
        self.last_tick=now
        pose=e.pose.status(now);values=ScenicRoam._pose({'pose':pose})
        chain=getattr(e.pose,'chain',None)
        if self.pose_chain is not None and chain!=self.pose_chain:
            self.cancel(now,'Cambió la continuidad espacial de Pose','pose_chain');return None
        prepared=preparation(e,now)['ready']
        if self.phase=='preparing':
            if values is None or not prepared:
                if now>=self.prepare_until:self.cancel(now,'No recuperé Pose actual; no inicié el despegue','preparation_timeout')
                else:self.note='Recuperando mi lectura actual antes de despegar'
                return self._output(now,(0.,0.,0.)) if self.active else None
            self.base_y=values[0];self.target_y=self.base_y+self.pending_gain
            self.counter+=1;self.pulses_requested=70;self.pulse_history.append((now,70))
            self.control.submit(dict(action='ascend',seconds=TAKEOFF_SECONDS,
                request_id=f'native-flight-{self.counter}'),now,takeoff='voice')
            self.phase='takeoff';self.last_valid=now
        # The pre-existing, human-requested 70-pulse takeoff is bounded by its
        # driver lease and current wing/grip/capture guards. A visitor can cover
        # Pose's signature briefly: allow at most .45s (< Pose chain gap .5s),
        # then stop the train. Never rebaseline or fabricate height/corrections.
        if (prepared and self.phase=='takeoff' and self.control.active
                and values is None and pose.get('observer_state')!='discontinuity'
                and self.last_valid is not None and now-self.last_valid<=.45):
            self.note='Despegue aprendido · Pose temporalmente sin lectura'
            return self.control.tick(now,True,e.driver_status)
        if not prepared or values is None or pose.get('observer_state') in ('discontinuity','stale','invalid'):
            # Stop output immediately, do not relabel a missing sample as unarmed.
            self.control.cancel(now,'Esperando señal actual de vuelo')
            self.phase='sensing';self.note='Esperando señales actuales, sin repetir el despegue'
            if self.last_valid is None or now-self.last_valid>.8:self.cancel(now,'Señales de vuelo interrumpidas','pose_or_preparation_missing')
            return self._output(now,(0.,0.,0.)) if self.active else None
        self.pose_chain=chain
        self.last_valid=now;y,pitch,scale=values
        delta_s=now-self.last_sample_at if self.last_sample_at is not None else 0.
        if ((self.last_scale is not None and abs(scale/self.last_scale-1)>.05)
                or (self.last_y is not None and abs(y-self.last_y)>max(1.,8.*delta_s))):
            self.cancel(now,'Cambio discontinuo de posición o escala','pose_discontinuity');return None
        self.last_sample_at=now;self.last_scale=scale;self.last_y=y;self.measured_gain=round(y-self.base_y,3)
        self.peak_gain=max(self.peak_gain,self.measured_gain)
        if self.session_until is not None and now>=self.session_until:
            # End a route by holding the CURRENT measured height, not by
            # silently dropping out of the air. Explicit stop/F8/permission or
            # invalid sensing still cancels; each correction remains a .6s lease.
            self.mode='hold';self.target_y=y;self.session_until=None
            self.progress_base_y=None;self.correction_pulses_since_progress=0
            self.row.update(deadline=None,holding_after_route=True)
        self.row['measured_gain']=self.measured_gain
        if self.progress_base_y is not None and y-self.progress_base_y>=.3:
            self.progress_base_y=None;self.correction_pulses_since_progress=0
        if abs(y-self.base_y)>85.:
            self.cancel(now,'Límite relativo de altura alcanzado','altitude_limit');return None
        remote=self.control;cmd=remote.tick(now,True,e.driver_status)
        if self.phase in ('takeoff','sensing') and not remote.active:
            if self.peak_gain<.5:
                self.cancel(now,'Despegue sin ascenso medido; no repito pulsos a ciegas','takeoff_no_rise');return None
            self.phase='holding'
        # Never infer height from commanded pulses. Correct only from current Y.
        error=self.target_y-y
        if error<=.65:self.progress_base_y=None;self.correction_pulses_since_progress=0
        if not remote.active and error>.65 and now-self.last_correction>=.4:
            if self.correction_pulses_since_progress>=20:
                self.cancel(now,'Correcciones sin ascenso medido; no repito pulsos sin efecto','correction_no_effect');return None
            while self.pulse_history and now-self.pulse_history[0][0]>=60.:self.pulse_history.popleft()
            if sum(n for t,n in self.pulse_history)+2>self.pulses_budget:
                self.note='Límite de pulsos por minuto; observando antes de corregir'
                return self._output(now,(0.,0.,0.))
            self.counter+=1;self.last_correction=now;self.pulses_requested+=2
            self.pulse_history.append((now,2))
            if self.progress_base_y is None:self.progress_base_y=y
            self.correction_pulses_since_progress+=2
            remote.submit(dict(action='ascend',seconds=.6,request_id=f'native-flight-{self.counter}'),now)
            cmd=remote.tick(now,True,e.driver_status)
        forward=yaw=0.;desired_pitch=0.
        obs=e.obs;fresh=bool(obs and obs.confidence>=.35 and 0<=now-obs.stamp<=.35)
        if self.phase!='takeoff':
            if self.mode in ('follow','look'):
                if fresh:
                    self.search_since=None;self.target_visible=True
                    self.search_direction=1. if (obs.box[0]+obs.box[2]*obs.anchor[0])/obs.width>=.5 else -1.
                    # Existing head anchor / distance policy, but never reacquire another person.
                    from .control import Pilot
                    self.pilot.mode='Mirar' if self.mode=='look' else 'Seguir'
                    self.pilot.speed=e.pilot.speed;self.pilot.target_height=e.pilot.target_height
                    axes=Pilot.tick(self.pilot,obs,now,True)
                    forward,yaw=axes[:2]
                    desired_pitch=max(-35.,min(35.,pitch+(obs.height*.5-(obs.box[1]+obs.box[3]*obs.anchor[1]))/obs.height*35.))
                else:
                    self.target_visible=False
                    if self.search_since is None:self.search_since=now
                    elapsed=now-self.search_since
                    # Bounded yaw/pitch search with current frames and the SAME
                    # tracker template. No walking, new person or height reset.
                    if elapsed<10.:
                        yaw=.65*self.search_direction*(1 if elapsed<4. else -1) if elapsed%.6<.10 else 0.
                        desired_pitch=12. if 3.<elapsed<6. else -8. if 6.<=elapsed<8. else 0.
                    self.note='Referencia perdida: mantengo altura y busco solo con la mirada'
            elif self.mode in ('forward','tour'):
                forward=.45
                if self.mode=='tour':
                    if now-self.route_since>=7.:
                        self.route_since=now;self.direction*=-1;self.route_turn_until=now+.35
                    if now<self.route_turn_until:yaw=.65*self.direction;forward=.25
            # GoGo translates forward along camera pitch. Feedback makes altitude
            # corrections independent of speech, including straight/touring routes.
            if error<-1. and forward:desired_pitch=-min(20.,abs(error)*2.)
            elif error>1. and forward:desired_pitch=min(20.,error*2.)
        from .spatial_receiver import front_veto
        if front_veto(getattr(e,'spatial_status',{}),now):forward=0.;self.note='Obstáculo medido: detengo avance'
        stamp=pose.get('capture_stamp')
        pitch_axis=self.stepper(now,pitch,stamp,desired_pitch)
        if cmd:
            cmd['axes']=(forward,yaw,pitch_axis);self.phase='takeoff' if self.phase=='takeoff' else 'correcting'
            self.note='Despegue aprendido completo' if self.phase=='takeoff' else 'Corrigiendo altura medida'
            return cmd
        if self.phase!='takeoff':
            self.phase='holding'
            if self.mode not in ('follow','look') or fresh:self.note='Manteniendo altura · '+self.mode
        return self._output(now,(forward,yaw,pitch_axis))

    def _output(self,now,axes):
        # Motion remains revocable next tick; short driver deadline even though
        # the requested session lasts across speech turns.
        return dict(axes=axes,strafe=0.,buttons=[],dpad='none',jump=False,flight=False,
            takeoff=None,travel=False,manual_id='native-flight-hold',manual_started=now,
            manual_until=now+.2)
