"""Observed search cycles; no pathfinding or inferred world coordinates."""
import math
from .games import GamePilot
from .ground_search import GroundSearchLeveler
from .ground_explore import GroundExplorer

class SearchDirectionMemory:
    """Short-lived perceptual hint, never a saved motor command or flight grant.

    Kept outside the pilot's neutral/reset lifecycle. Scope changes and explicit
    stops discard it. An interrupted sweep is consumed, not replayed.
    """
    def __init__(self):
        self.clear()

    def clear(self):
        self.token=None;self.stamp=None;self.seen=None;self.consumed=None
        self.close_stamp=None;self.close_side=0;self.center=None

    def observe(self,obs,elevation,token,now):
        if token!=self.token:
            self.clear();self.token=token
        if (obs is None or not all(math.isfinite(v) for v in (*obs.box,obs.stamp,obs.confidence,obs.width,obs.height))
                or not 0<=now-obs.stamp<=.35 or obs.confidence<.70
                or obs.width<=0 or obs.height<=0 or min(obs.box[2:])<8):return
        if self.seen is not None and obs.stamp<=self.seen:return
        x,y,w,h=obs.box
        if x+w<=0 or x>=obs.width or y+h<=0 or y>=obs.height:return
        cx=(x+w*.5)/obs.width
        side=-1 if cx<.25 else 1 if cx>.75 else 0
        # A direction is perception, not identity or permission to walk. Keep
        # it only for an actually close sighting, dated by the source frame.
        if not side and self.center is not None and self.seen is not None:
            dt=obs.stamp-self.seen
            if 0<dt<=.35 and abs(cx-self.center)>=.04:
                side=1 if cx>self.center else -1
        self.close_stamp=obs.stamp if h/obs.height>=.40 else None
        self.close_side=side;self.center=cx;self.seen=obs.stamp
        es=(elevation or {}).get('stamp')
        high=(y+h*.22)/obs.height<.30
        if isinstance(es,(int,float)) and not isinstance(es,bool) and math.isfinite(es) and 0<=now-es<=.35:
            high=high or elevation.get('state')=='elevated' or elevation.get('arrival',{}).get('state')=='high'
        if high:self.stamp=obs.stamp

    def available(self,now):
        return (self.stamp if self.stamp is not None and self.stamp!=self.consumed
                and 0<=now-self.stamp<8. else None)

    def consume(self):
        self.consumed=self.stamp

    def nearby_loss(self,now):
        """Bounded look-only grace after losing a close, corroborated person."""
        if self.close_stamp is None:return None
        age=now-self.close_stamp
        if not .40<=age<6.:return None
        return dict(stamp=self.close_stamp,side=self.close_side,age=age)

class AutomaticPilot(GamePilot):
    def __init__(self):
        super().__init__()
        self.view_stamp=0.;self.view_live=False
        self.identity_hold_until=0.;self.search_walk_allowed=True
        self.attention=None;self.attention_reason='';self.attention_started=None
        self.attention_cooldown=0.
        self.scene=None;self.scene_required=False
        self.high_target_stamp=None;self.vertical_started=None;self.air_search_only=False
        self.nearby_loss=None
        self.spatial_blocked=False
        self.continuous_ground=False;self.progress=None;self.ground_explorer=GroundExplorer()
        self.ground_context=None;self.ground_leveler=GroundSearchLeveler()
        self.clear_search()

    def clear_search(self):
        self.ground_leveler.interrupt()
        self.ground_explorer.reset()
        self.search_active=False;self.search_phase='';self.search_until=0.
        self.walk_remaining=0.;self.search_direction=1;self.search_cycle=0
        self.candidate_until=0.;self.candidate_next=0.
        self.scan_remaining=0
        self.search_walk_after=0.;self.scan_started=0.
        self.ambiguity_since=None;self.ambiguity_probe=None;self.ambiguity_next=0.

    def examine_candidate(self,now):
        if now>=self.candidate_next:
            self.candidate_until=now+1.9;self.candidate_next=now+4.

    def reset(self):
        super().reset();self.clear_search()
        self.attention=None;self.attention_started=None;self.attention_cooldown=0.
        self.high_target_stamp=None;self.vertical_started=None

    def neutral(self,reason):
        # Contact overrides and focus loss invalidate outstanding search leases.
        self.clear_search()
        self.attention=None;self.attention_started=None
        self.high_target_stamp=None;self.vertical_started=None
        return super().neutral(reason)

    def tick(self,obs,now,enabled=True):
        if self.mode=='Decisión de Briana':
            return self.neutral('Mando neutro · reacciones de contacto disponibles')
        if self.mode!='Automático':
            self.high_target_stamp=None;self.vertical_started=None
            self.attention=None;self.attention_started=None
            self.clear_search();return super().tick(obs,now,enabled)
        if not enabled:return self.neutral('Automático en pausa')
        if not self.view_live or not 0<=now-self.view_stamp<.4:
            return self.neutral('Automático · esperando imagen viva')
        if now<self.identity_hold_until:
            self.axes=(0.,0.,0.);self.jump=False;self.running=False;self.last_time=now
            self.state='Automático · cruce u oclusión, conservando mi objetivo'
            return self.axes
        valid=(obs is not None and 0<=now-obs.stamp<=.35 and obs.confidence>=.35
               and all(math.isfinite(v) for v in (*obs.box,obs.confidence,obs.stamp,obs.width,obs.height))
               and obs.width>0 and obs.height>0 and min(obs.box[2:])>=8
               and obs.box[0]+obs.box[2]>0 and obs.box[1]+obs.box[3]>0
               and obs.box[0]<obs.width and obs.box[1]<obs.height)
        if valid:
            # A remembered image direction, NOT measured world altitude.
            # Only a strong recent target can seed the bounded upward scan.
            x,y,w,h=obs.box
            self.high_target_stamp=(obs.stamp if obs.confidence>=.70 and (y+h*.22)/obs.height<.30 else None)
            self.vertical_started=None
            self.attention=None;self.attention_started=None
            self.clear_search();return super().tick(obs,now,enabled)
        lost=self.nearby_loss
        if lost is not None and .4<=now-lost['stamp']<6.:
            # Three short turns toward the last observed side, then look and
            # listen. Never translate, jump, or renew from a predicted box.
            elapsed=now-lost['stamp']-.4
            pulse=elapsed<1.2 and round(elapsed%.4,6)<.08
            self.axes=(0.,self.camera_floor*lost['side'] if pulse else 0.,0.)
            self.jump=False;self.running=False;self.last_time=now
            self.clear_search()
            self.state='Automático · recuperando compañía cercana · sin avanzar'
            return self.axes
        self.jump=False;self.running=False;self.arrived=False;self.finished=False
        self._looking=[False,False];self._yaw_until=self._yaw_next=0.
        self.search_active=True
        hint=self.attention
        # A pending figure can refresh candidate_until indefinitely (live facial
        # mirror). Inspect both sides after sustained ambiguity, never translate
        # or jump. Fresh confirmed targets and all guards above preempt the probe.
        pending=bool(now<self.candidate_until or (hint is not None and 0<=now-hint.stamp<.35))
        if not pending:
            self.ambiguity_since=None
            if self.ambiguity_probe is not None:
                self.search_phase='observar';self.search_until=now+.3
            self.ambiguity_probe=None
        else:
            if self.ambiguity_since is None:self.ambiguity_since=now
            if self.ambiguity_probe is None and now-self.ambiguity_since>=6. and now>=self.ambiguity_next:
                self.ambiguity_probe=now;self.ambiguity_next=now+12.
            if self.ambiguity_probe is not None:
                elapsed=round(now-self.ambiguity_probe,6)
                if elapsed<2.:
                    # Balanced commanded yaw: .20 left, .40 right, .20 left,
                    # separated by settled captures. Not a world-angle claim.
                    yaw=(-self.camera_floor if elapsed<.20 or 1.4<=elapsed<1.6
                         else self.camera_floor if .6<=elapsed<1.0 else 0.)
                    self.axes=(0.,yaw,0.);self.last_time=now
                    self.search_phase='comprobar figura';self.search_until=now+.3
                    self.state='Automático · comprobando figura con giros breves · sin avanzar'
                    return self.axes
                self.ambiguity_probe=None
                self.search_phase='observar';self.search_until=now+.3
        # Attention is deliberately separate from obs: it cannot grant walking,
        # select an owner, or override a manual/profile target in the engine.
        if (hint is not None and 0<=now-hint.stamp<.35 and now>=self.attention_cooldown
            and hint.width>0 and hint.height>0
            and all(math.isfinite(v) for v in (*hint.box,*hint.anchor,hint.width,hint.height))):
            if self.attention_started is None:self.attention_started=now
            if now-self.attention_started<2.:
                x,y,w,h=hint.box
                ex=(x+w*hint.anchor[0])/hint.width-.5
                ey=(y+h*hint.anchor[1])/hint.height-self.look_y
                pulse=(now-self.attention_started)%.40<.08
                yaw=math.copysign(self.camera_floor,ex) if pulse and abs(ex)>.06 else 0.
                pitch=math.copysign(self.pitch_floor,ey) if pulse and abs(ex)<.20 and abs(ey)>.08 else 0.
                self.axes=(0.,yaw,pitch);self.last_time=now
                self.state='Automático · mirando '+self.attention_reason+' · sin acercarme'
                self.search_phase='observar';self.search_until=now+.3
                return self.axes
            self.attention_cooldown=now+1.;self.attention_started=None
        elif hint is None or not 0<=now-hint.stamp<.35:
            self.attention_started=None
        if now<self.candidate_until:
            self.search_phase='observar';self.search_until=self.candidate_until
            self.axes=(0.,0.,0.);self.last_time=now
            self.state='Automático · comprobando mi referencia antes de acercarme'
            return self.axes
        if self.vertical_started is None and self.high_target_stamp is not None:
            if 0<=now-self.high_target_stamp<8.:
                self.vertical_started=now
            self.high_target_stamp=None  # one bounded sweep per sighting, never a loop
        if self.vertical_started is not None:
            elapsed=now-self.vertical_started
            if 0<=elapsed<2.8:
                # Three short upward pulses, settle, then inverse pulses. This
                # bounds commanded pitch; it does not certify a level camera.
                rising=elapsed<1.2;returning=elapsed>=1.6
                phase=elapsed if rising else elapsed-1.6
                pulse=(rising or returning) and round(phase% .4,6)<.08
                self.axes=(0.,0.,(-1 if rising else 1)*self.pitch_floor if pulse else 0.)
                self.search_phase='buscar arriba';self.search_until=now+.3
                self.state='Automático · buscando en la última dirección alta · sin avanzar'
                self.last_time=now
                return self.axes
            self.vertical_started=None;self.search_phase='';self.search_until=0.
        owns_gaze,pitch=self.ground_leveler.tick(now,self.ground_context)
        if owns_gaze:
            self.axes=(0.,0.,pitch);self.last_time=now
            self.search_phase='nivelar mirada';self.search_until=now+.3
            self.state='Automático · '+self.ground_leveler.reason
            return self.axes
        if self.search_phase=='nivelar mirada':
            self.search_phase='observar';self.search_until=now+.3
        if self.continuous_ground and self.search_walk_allowed and not self.air_search_only:
            self.axes,self.search_phase,reason=self.ground_explorer.tick(now,self.scene,self.progress,
                blocked=self.spatial_blocked,speed=self.speed,camera=self.camera_floor)
            self.search_cycle=self.ground_explorer.cycles
            self.state='Automático · '+reason;self.last_time=now
            return self.axes
        if not self.search_phase:
            self.search_walk_after=now+.65
            self.search_phase='observar';self.search_until=now+.65
        elif now>=self.search_until:
            if self.search_phase=='observar':
                self.search_direction=(1 if self.last_direction>=0 else -1) if not self.search_cycle else self._random.choice((-1,1))
                self.search_cycle+=1;self.scan_remaining=1
                self.scan_started=now
                self.search_phase='girar';self.search_until=now+self._random.uniform(1.1,1.5)
            elif self.search_phase=='girar':
                self.scan_remaining-=1
                if self.scan_remaining>0:
                    self.search_phase='escuchar';self.search_until=now+self._random.uniform(1.,1.4)
                else:
                    self.search_phase='comprobar';self.search_until=now+.3
                    self.walk_remaining=self._random.uniform(5.,8.) if self.search_walk_allowed and not self.air_search_only else 0.
            elif self.search_phase=='escuchar':
                self.search_direction*=-1
                self.scan_started=now
                self.search_phase='girar';self.search_until=now+self._random.uniform(1.1,1.5)
            elif self.search_phase in ('comprobar','revisar'):
                if self.walk_remaining>.001:
                    duration=min(1.5,self.walk_remaining);self.walk_remaining-=duration
                    self.search_phase='caminar';self.search_until=now+duration
                else:
                    self.search_phase='observar';self.search_until=now+self._random.uniform(.8,1.4)
                    self.search_walk_after=self.search_until
            elif self.search_phase=='caminar':
                self.search_phase='revisar';self.search_until=now+.35
        if self.search_phase=='girar':
            # Brief stick pulses cross the real deadzone, separated by stable
            # frames for detection. Lower duty cycle slows the visual sweep
            # without sending ineffective sub-deadzone commands.
            pulse=(now-self.scan_started)%.45<.10
            self.axes=(0.,self.camera_floor*self.search_direction if pulse else 0.,0.)
            self.state='Automático · mirando alrededor para recuperar mi compañía'
        elif self.search_phase=='caminar':
            self.axes=(min(.60,self.speed) if not self.air_search_only else 0.,0.,0.)
            self.state='Automático · explorando, detección activa'
            if self.scene_required:
                from .exploration import steer
                self.axes=steer(self.axes,self.scene,now,self.camera_floor,self.scan_started)
                if not self.axes[0]:self.state='Automático · revisando corredor y cambiando dirección'
            if self.spatial_blocked:
                pulse=(now-self.scan_started)%.45<.10
                self.axes=(0.,self.camera_floor*self.search_direction if pulse else 0.,0.)
                self.state='Automático · obstáculo frontal medido, buscando otro corredor'
        else:
            self.axes=(0.,0.,0.);self.state='Automático · quieta, mirando y atenta al contacto'
        self.last_time=now
        return self.axes
