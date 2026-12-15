"""Observed avatar wing-command protocol. No OSC, device I/O or height inference."""
from dataclasses import dataclass
from collections import deque
import math

import numpy as np
from .hud_colors import signature_matches, binary_reader
from .touch import _decode_layout, ZONES, Reaction
from .manual import NativeControl

# Separate signed, complementary HUD; legacy contact marker is unchanged.
from .hud_layout import roi as _layout_roi
ROI=_layout_roi('wing')  # legacy default; compact layout via hud_layout
_DECODE=object()  # sentinel: decode the frame here (0.1.8 behaviour)
HOLD_SECONDS=5.0
SIGNATURE=np.array([(0,255,0),(255,0,0),(0,0,255),(255,255,0),
                    (255,0,255),(0,255,255),(0,255,0),(255,0,0)],float)

@dataclass(frozen=True)
class WingSample:
    stamp: float
    heartbeat: bool
    armed: bool
    prepared: bool
    mode: int
    grounded: bool

def decode(frame,stamp,roi=None):
    if frame is None or frame.ndim!=3 or not math.isfinite(stamp):return None
    h,w=frame.shape[:2];x,y,rw,rh=roi or ROI
    if w*rw<96 or h*rh<18:return None
    cells=[]
    for row in range(3):
        line=[]
        for col in range(16):
            patch=frame[int((y+rh*(row+.25)/3)*h):int((y+rh*(row+.75)/3)*h),
                        int((x+rw*(col+.25)/16)*w):int((x+rw*(col+.75)/16)*w)]
            if not patch.size:return None
            line.append(np.median(patch.reshape(-1,3),axis=0)[::-1])
        cells.append(line)
    cells=np.asarray(cells)
    if not signature_matches(cells[0,:8],SIGNATURE):return None
    bit=binary_reader(cells[0,10:],[True,False,True,True,False,True])
    header=[bit(c) for c in cells[0,8:]]
    if None in header or header[0]==header[1] or header[2:]!=[True,False,True,True,False,True]:return None
    data=[bit(c) for c in cells[1]];inverse=[bit(c) for c in cells[2]]
    if None in data or None in inverse or any(a==b for a,b in zip(data,inverse)):return None
    if data[5:]!=[bool(i%2) for i in range(5,16)]:return None
    return WingSample(stamp,header[0],data[0],data[1],int(data[2])+2*int(data[3]),data[4])

LINES={
 'ready':('Alas listas, Companion. Tú dame la señal.',
          'Pétalos al viento… y que el cielo haga sitio. Alas listas.',
          'Hasta aquí llegaba el suelo. Ahora empieza lo nuestro. Dame la señal, Companion.'),
 'deploy':('Hasta aquí llegaba el suelo. Ahora empieza lo nuestro.',
           'Pétalos al viento… y que el cielo haga sitio.'),
 'fold':('Por ahora, guardo el cielo entre los pliegues.',
         'Dragona en tierra. Lo de portarme bien no venía incluido.'),
 'stop':('Entendido. Detengo los pulsos.',),
}

def voice_stop(text):
    # 0.1.9: one shared normalizer for every spoken stop (voice_commands).
    from .voice_commands import is_flight_stop
    return is_flight_stop(text)

class WingFlight:
    """One .6 s lease per released/held hand; fail closed and require off/on rearm.

    A prepared avatar is NOT proof of actual flight. Never produces a climbed/
    landed event. Every output uses the existing immutable FlightLease driver.
    """
    def __init__(self):
        self.enabled=True;self.sample=None;self.stamp=0.;self.flip_stamp=0.;self.flips=0
        self.heartbeat=None;self.valid=False;self.need_off=True;self.latched=False
        self.hand_since=None;self.released=False;self.release_since=None;self.used=False
        self.stop_since=None
        self.control=NativeControl();self.counter=0;self.events=deque(maxlen=4)
        self.last_mode=None;self.last_voice=-100.;self.voice_index={};self.status='Esperando indicador alar'

    def cancel(self,now,reason='Mando táctil detenido'):
        self.control.cancel(now,reason);self.latched=False;self.need_off=True
        self.hand_since=None;self.release_since=None;self.released=False;self.used=True
        self.stop_since=None
        self.status=reason

    def fresh(self,now):
        return bool(self.valid and self.sample and self.flips>=2 and
                    0<=now-self.stamp<=.25 and 0<=now-self.flip_stamp<=.8)

    def feed(self,frame,stamp,sample=_DECODE):
        if sample is _DECODE:sample=decode(frame,stamp)
        if not hasattr(self,'stats'):
            from .hud_stats import HudStats
            self.stats=HudStats('wings')
        self.stats.record(sample is not None,stamp)
        self.observe(sample,stamp)

    def observe(self,sample,now):
        if sample is None or sample.stamp<=self.stamp:
            self.valid=False;return
        if self.stamp and sample.stamp-self.stamp>.3:
            self.flips=0;self.heartbeat=None;self.cancel(now,'Indicador alar interrumpido')
        self.sample=sample;self.stamp=sample.stamp;self.valid=True
        if self.heartbeat is None:self.heartbeat=sample.heartbeat;self.flip_stamp=now
        elif sample.heartbeat!=self.heartbeat:
            self.heartbeat=sample.heartbeat;self.flip_stamp=now;self.flips+=1

    def say(self,key,now):
        if key!='stop' and now-self.last_voice<8:return
        if key=='stop':self.events.clear()
        i=self.voice_index.get(key,0)%len(LINES[key]);self.voice_index[key]=i+1
        self.events.append(Reaction('wing_'+key,'Alas',LINES[key][i],f'wing_{key}_{i}.wav',0,now,
                                    'avatar-hud',(),key,'wing-command'))
        self.last_voice=now

    def tick(self,now,guard,contacts,contacts_fresh,driver,mode='Automático',busy=False):
        allowed=bool(self.enabled and guard and contacts_fresh and self.fresh(now)
                     and mode in ('Automático','Seguir') and not busy)
        if not allowed:
            self.cancel(now,'Mando táctil: sin permiso o señal actual');return None
        s=self.sample;left=bool(contacts[ZONES.index('hand_left')]);right=bool(contacts[ZONES.index('hand_right')])
        if left:
            # A brief collision inhibits the current burst, but does not disarm.
            # Deliberate stop uses the same five-second hold as the avatar.
            self.control.cancel(now,'Contacto izquierdo · ascenso interrumpido')
            self.hand_since=None;self.release_since=None;self.released=False;self.used=True
            if self.stop_since is None:self.stop_since=now
            if now-self.stop_since>=HOLD_SECONDS:
                was=self.latched;self.cancel(now,'Parada por mano izquierda · 5 segundos')
                if was:self.say('stop',now)
            return None
        self.stop_since=None
        if not s.armed:
            was=self.latched;self.cancel(now,'Mando táctil deshabilitado');self.need_off=False
            if was:self.say('stop',now)
            # Appearance events are grounded and transport-confirmed, not altitude claims.
            if self.last_mode is not None and self.last_mode!=s.mode and s.grounded and not s.prepared:
                if s.mode==2:self.say('deploy',now)
                elif s.mode==1:self.say('fold',now)
            self.last_mode=s.mode
            return None
        if self.need_off:return None
        if not s.prepared or s.mode!=3:
            if self.latched:
                self.cancel(now,'Postura de vuelo terminada · rearmar mando');self.say('stop',now)
                return None
            self.control.cancel(now,'Esperando postura y alas');self.hand_since=None
            self.status='Esperando GoGo y aleteo confirmados';return None
        if not self.latched:
            self.latched=True;self.used=True;self.released=False;self.release_since=None
            self.status='Mando listo · suelta y mantén mano derecha 5 segundos';self.say('ready',now)
        if not right:
            self.control.cancel(now,'Mano derecha liberada');self.hand_since=None
            if self.release_since is None:self.release_since=now
            if now-self.release_since>=.12:self.released=True;self.used=False
            return None
        self.release_since=None
        if self.hand_since is None:self.hand_since=now
        if self.released and not self.used and now-self.hand_since>=HOLD_SECONDS:
            self.counter+=1;self.used=True
            self.control.submit(dict(action='ascend',seconds=.6,request_id=f'wing-{self.counter}-{now:.6f}'),now)
            self.status='Ráfaga de ascenso solicitada · no mide altura'
        return self.control.tick(now,allowed,driver)

    @property
    def owns_motion(self):return self.latched

    def status_dict(self):
        return dict(status=self.status,enabled=self.enabled,latched=self.latched,
                    needs_rearm=self.need_off,burst=self.control.status(),observed_mode=self.sample.mode if self.sample else None,
                    hud=self.stats.as_dict(self.stamp) if hasattr(self,'stats') else None)
