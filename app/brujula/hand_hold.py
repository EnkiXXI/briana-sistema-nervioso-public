"""Versioned grip HUD -> single-executor commands. No OSC or device I/O.

Unknown data is not release. A released grip only requests a bounded takeoff;
neither this module nor a successful driver receipt proves flight.
"""
from dataclasses import dataclass
import math,time
import numpy as np
from .hud_colors import signature_matches, binary_reader
from .manual import NativeControl
from collections import deque
from dataclasses import asdict
from .interaction import feedback
from .hud_stats import HudStats

from .hud_layout import roi as _layout_roi
ROI = _layout_roi('grip')  # legacy default; compact layout via hud_layout
_DECODE=object()  # sentinel: decode the frame here (0.1.8 behaviour)
COLS = 48
SIGNATURE = np.array([(0,255,255),(255,255,0),(255,0,255),(0,255,0),
                      (0,0,255),(255,0,0),(255,255,0),(0,255,255)], float)
HOLD_SECONDS = 5.
RELEASE_SECONDS = .16
# 26603: Companion tested 15 pulses (it rises, but little) and asked for 40, same
# 0.4 s cadence and 0.12 s pulse: a 16 s sequence, cancellable at any moment.
from .control import TAKEOFF_PULSES, TAKEOFF_SECONDS
# A corrupt video frame may not create a command or count as a release. Only an
# already-issued, immutable takeoff may bridge a short decode gap; all driver,
# focus, permission, heartbeat and frame-age guards remain in force.
TAKEOFF_DECODE_GRACE = .12

@dataclass(frozen=True)
class GripSample:
    stamp: float
    heartbeat: bool
    enabled: bool
    left: bool
    right: bool
    posed_left: bool
    posed_right: bool
    armed: bool
    prepared: bool
    grounded: bool
    values: tuple  # L x+,x-,z+,z-,stretch; R x+,x-,z+,z-,stretch

def decode(frame, stamp, roi=None):
    if frame is None or frame.ndim != 3 or not math.isfinite(stamp): return None
    h,w=frame.shape[:2]; x,y,rw,rh=roi or ROI
    if rw*w < COLS*3 or rh*h < 18: return None
    cells=[]
    for row in range(3):
        line=[]
        for col in range(COLS):
            patch=frame[int((y+rh*(row+.25)/3)*h):int((y+rh*(row+.75)/3)*h),
                        int((x+rw*(col+.25)/COLS)*w):int((x+rw*(col+.75)/COLS)*w)]
            if not patch.size:return None
            line.append(np.median(patch.reshape(-1,3),axis=0)[::-1])
        cells.append(line)
    cells=np.asarray(cells)
    if not signature_matches(cells[0,:8],SIGNATURE):return None
    bit=binary_reader(cells[0,10:],
                     [True,False,False,True,False,True]+[bool(i%2) for i in range(16,COLS)])
    header=[bit(v) for v in cells[0,8:]]
    if None in header or header[0]==header[1]:return None
    # Unique version 1 marker, then fixed alternating padding.
    expected=[True,False,False,True,False,True]+[bool(i%2) for i in range(16,COLS)]
    if header[2:]!=expected:return None
    data=[bit(v) for v in cells[1]]; inv=[bit(v) for v in cells[2]]
    if None in data or None in inv or any(a==b for a,b in zip(data,inv)):return None
    values=tuple(sum(int(data[8+k*4+j])<<j for j in range(4))/15 for k in range(10))
    return GripSample(stamp,header[0],*data[:8],values)

class HandHold:
    def __init__(self):
        self.sample=None;self.valid=False;self.stamp=0.;self.flip_stamp=0.;self.flips=0;self.heartbeat=None
        self.control=NativeControl();self.counter=0;self.owns_motion=False;self.claimed=False
        self.need_clear=True;self.clear_since=None;self.side=None;self.hold_since=None
        self.arm_since=None;self.release_since=None;self.release_candidate=False
        self.burst=False;self.takeoff_used=False;self.status='Esperando indicador de agarre'
        self.protocol_seen=False;self.last_enabled=False
        self.events=deque(maxlen=6);self.notice=None;self.now=0.
        self.reason='startup';self.phase='waiting';self.movement_requested=False
        # 0.1.9: a lost indicator during an actual grip/takeoff stays fail-closed
        # (stale_hold); while merely available it never captures locomotion.
        self.stale_hold=False;self.stats=HudStats('grip');self.signal_losses={'idle':0,'active':0}

    def cancel(self,now,reason='Agarre detenido'):
        self.control.cancel(now,reason);self.need_clear=True;self.clear_since=None
        self.side=None;self.hold_since=None;self.arm_since=None;self.release_since=None
        self.release_candidate=False;self.burst=False;self.owns_motion=False;self.claimed=False
        self.takeoff_used=True;self.status=reason
        self.events.clear();self.notice=None;self.phase='blocked';self.reason=reason
        self.movement_requested=False;self.stale_hold=False

    def in_progress(self):
        """A hand is held, a release is being judged, or a takeoff/pull is running."""
        return bool(self.side is not None or self.burst or self.control.active
                    or self.release_since is not None or self.stale_hold)

    def say(self,key,now):
        if self.notice==key:return
        self.notice=key;self.events.clear();self.events.append(feedback(key,now))

    def hold_output(self,reason):
        self.owns_motion=self.claimed=True;self.status=reason
        return None

    def observe(self,sample,now):
        if sample is None or sample.stamp<=self.stamp:
            self.valid=False;return
        if self.stamp and sample.stamp-self.stamp>.3:
            # A long gap during an actual grip keeps the fail-closed latch.
            latched=self.in_progress() or bool(self.sample and self.sample.enabled and (self.sample.left or self.sample.right))
            self.flips=0;self.heartbeat=None;self.cancel(now,'Señal de agarre interrumpida')
            self.stale_hold=latched
            if latched:self.owns_motion=self.claimed=True
        self.sample=sample;self.stamp=sample.stamp;self.valid=True;self.protocol_seen=True
        if self.heartbeat is None:self.heartbeat=sample.heartbeat;self.flip_stamp=now
        elif sample.heartbeat!=self.heartbeat:
            self.heartbeat=sample.heartbeat;self.flip_stamp=now;self.flips+=1

    def feed(self,frame,stamp,sample=_DECODE):
        if sample is _DECODE:sample=decode(frame,stamp)
        self.stats.record(sample is not None,stamp)
        self.observe(sample,stamp)
    def fresh(self,now,allow_decode_gap=False):
        decoded=self.valid or (allow_decode_gap and 0<=now-self.stamp<=TAKEOFF_DECODE_GRACE)
        return bool(decoded and self.sample and self.flips>=2 and
                    0<=now-self.stamp<=.25 and 0<=now-self.flip_stamp<=.8)

    def tick(self,now,guard,driver,mode='Automático',busy=False,flight_allowed=True):
        s=self.sample;self.now=now;self.movement_requested=False
        signal_fresh=self.fresh(now,allow_decode_gap=self.burst)
        allowed=bool(guard and signal_fresh and mode in ('Automático','Seguir','Acercarse','Perseguir · juego') and not busy)
        if not guard or busy or mode not in ('Automático','Seguir','Acercarse','Perseguir · juego'):
            self.cancel(now,'Sesión pausada' if not guard else 'Control manual prioritario' if busy else 'Modo sin locomoción por agarre');return None
        if not signal_fresh:
            # The last decoded sample showing a held hand also counts as active.
            if self.in_progress() or bool(s and s.enabled and (s.left or s.right)):
                # A missing packet is NOT a release or an opt-out: cancel the
                # pull/takeoff and keep locomotion neutral until a fresh signal.
                if not self.stale_hold:self.signal_losses['active']+=1
                self.cancel(now,'Indicador de agarre perdido durante el agarre · no cuenta como soltar')
                self.stale_hold=True;self.phase='signal_lost_active'
                self.owns_motion=self.claimed=bool(s and s.enabled)
                return None
            # Merely available: an undecodable HUD frame must not hijack walking.
            if self.phase!='signal_lost_idle':self.signal_losses['idle']+=1
            self.control.cancel(now,'Sin señal de agarre')
            self.owns_motion=self.claimed=False;self.phase='signal_lost_idle'
            self.reason='Indicador de agarre sin señal actual'
            self.status='Indicador de agarre sin señal · paseo libre, agarre no disponible'
            return None
        self.stale_hold=False
        if not s.enabled:
            self.cancel(now,'Agarre deshabilitado en el avatar');return None
        if len(s.values)!=10 or not all(math.isfinite(v) and 0<=v<=1 for v in s.values):
            self.cancel(now,'Valores de agarre inválidos');return self.hold_output(self.status)
        self.claimed=self.owns_motion=True
        if s.posed_left or s.posed_right or (s.left and s.right):
            self.cancel(now,'Libera ambas manos para reiniciar');self.claimed=self.owns_motion=True;return None
        if self.need_clear:
            if s.left or s.right:
                self.clear_since=None;return self.hold_output('Suelta ambas manos para preparar el agarre')
            if self.clear_since is None:self.clear_since=now
            if now-self.clear_since>=.3 and driver.get('neutral'):
                self.need_clear=False;self.takeoff_used=False;self.notice=None
                self.owns_motion=self.claimed=False
                self.phase='available'
                self.status='Agarre disponible · locomoción libre'
            return None
        if self.burst:
            if s.left or s.right or not flight_allowed or not s.armed or not s.prepared:
                self.cancel(now,'Despegue interrumpido');self.claimed=self.owns_motion=True;return None
            out=self.control.tick(now,allowed,driver)
            self.phase='takeoff_request';self.movement_requested=out is not None
            if not self.control.active:
                self.burst=False;self.need_clear=True;self.clear_since=None
                self.status='Secuencia terminada · comprobar altura en imagen'
            return out
        side='left' if s.left else 'right' if s.right else None
        if side:
            if self.side and self.side!=side:
                self.cancel(now,'Cambio de mano · libera ambas');self.claimed=self.owns_motion=True;return None
            if self.release_since is not None:
                # An interrupted release is a new hold, not accumulated time.
                self.hold_since=now;self.arm_since=None
            self.release_since=None;self.release_candidate=False
            if self.side is None:
                self.side=side;self.hold_since=now;self.arm_since=None;self.takeoff_used=False;self.say('grab',now)
            if flight_allowed and s.armed and s.prepared:
                if self.arm_since is None:self.arm_since=now
            else:self.arm_since=None
            ready=self.arm_since is not None and now-self.arm_since>=HOLD_SECONDS
            self.phase='ready' if ready else 'holding';self.reason=''
            if ready:self.say('ready',now)
            self.status='Lista para pedir despegue al soltar' if ready else 'Mano '+side+' agarrada'
            if s.armed and (not s.prepared or not flight_allowed):
                self.reason='Postura de vuelo pendiente' if not s.prepared else 'Permiso de despegue apagado'
                self.status+=' · '+self.reason
            offset=0 if side=='left' else 5
            xp,xn,zp,zn,stretch=s.values[offset:offset+5]
            dx=xp-xn;dz=zp-zn
            # Six-tenths-second packets never extend a takeoff. Walking is a
            # separate short native command, renewed only on fresh observations.
            if stretch<.13 or max(abs(dx),abs(dz))<.13:
                self.control.cancel(now,'Sin tensión');self.reason='Tirón por debajo del umbral'
                if not ready:self.status+=' · sin tirón suficiente'
                return None
            if self.control.active:
                out=self.control.tick(now,allowed,driver);self.movement_requested=out is not None
                return out
            gain=min(.4,max(.16,stretch*.65))
            norm=max(1e-6,math.hypot(dx,dz))
            self.counter+=1
            self.control.submit(dict(action='pad',forward=dz/norm*gain,strafe=dx/norm*gain,
                                     seconds=.10,request_id=f'grip-walk-{self.counter}-{now:.6f}'),now)
            out=self.control.tick(now,allowed,driver);self.movement_requested=out is not None
            self.reason='Orden enviada; desplazamiento no verificado'
            return out
        if self.side is None:
            # Arming or animating wings is not an ongoing movement command.
            # Return horizontal locomotion even airborne; never infer ascent or
            # extend the jump train. Engine handoff requires a new observation.
            self.owns_motion=self.claimed=False
            self.phase='available';self.reason=''
            self.status='Vuelo preparado · locomoción libre' if s.armed and s.prepared else 'Agarre disponible · locomoción libre'
            return None
        self.control.cancel(now,'Mano liberada')
        if self.release_since is None:
            self.release_since=now
            self.release_candidate=bool(not self.takeoff_used and self.arm_since is not None and
                                        now-self.arm_since>=HOLD_SECONDS and flight_allowed and s.armed and s.prepared)
        if not flight_allowed or not s.armed or not s.prepared:self.release_candidate=False
        if now-self.release_since<RELEASE_SECONDS:return None
        launch=self.release_candidate;self.side=None;self.hold_since=None;self.arm_since=None
        self.release_since=None;self.release_candidate=False;self.takeoff_used=True
        if launch:
            self.counter+=1;self.burst=True
            self.control.submit(dict(action='ascend',seconds=TAKEOFF_SECONDS,
                                     request_id=f'grip-liftoff-{self.counter}-{now:.6f}'),now,hand_takeoff=True)
            self.status='Secuencia de salto solicitada · altura no verificada'
            self.phase='takeoff_request';self.say('sent',now);self.movement_requested=True
            return self.control.tick(now,allowed,driver)
        self.need_clear=True;self.clear_since=None;self.status='Mano suelta · neutral'
        return None

    def status_dict(self):
        return dict(status=self.status,fresh=self.fresh(time.monotonic()),owns_motion=self.owns_motion,
                    side=self.side,needs_release=self.need_clear,burst=self.burst,
                    phase=self.phase,blocked_reason=self.reason,movement_requested=self.movement_requested,
                    hold_seconds=max(0.,self.now-self.hold_since) if self.hold_since is not None else 0.,
                    flight_hold_seconds=max(0.,self.now-self.arm_since) if self.arm_since is not None else 0.,
                    sample=asdict(self.sample) if self.sample else None,
                    effect_verified=False,control=self.control.status(),protocol=1,build=26603,
                    in_progress=self.in_progress(),stale_hold=self.stale_hold,
                    signal_losses=dict(self.signal_losses),hud=self.stats.as_dict(self.now))
