"""Virtual contact telemetry, not physical sensation or visual body inference.

GFN transport: a local-only avatar HUD, with signature, complementary cells,
and an animated heartbeat. Never opens OSC sockets or touches a gamepad.
"""
from dataclasses import dataclass
from collections import deque
import math
import random
import numpy as np
from .hud_colors import signature_matches, binary_reader

ZONES = ('head', 'shoulder_left', 'shoulder_right', 'back_left',
         'back_right', 'hand_left', 'hand_right', 'tail',
         'cheek_left','cheek_right','chest_left','chest_right','abdomen',
         'thigh_left','thigh_right','shin_left','shin_right','forearm_left','forearm_right','tail_tip')
LABELS = ('Cabeza', 'Hombro izquierdo', 'Hombro derecho', 'Espalda izquierda',
          'Espalda derecha', 'Mano izquierda', 'Mano derecha', 'Cola',
          'Mejilla izquierda','Mejilla derecha','Torso frontal izquierdo','Torso frontal derecho','Abdomen',
          'Muslo izquierdo','Muslo derecho','Pierna izquierda','Pierna derecha','Antebrazo izquierdo','Antebrazo derecho','Punta de la cola')
ZONES += ('neck_back','upper_arm_left','upper_arm_right','elbow_left','elbow_right','wrist_left','wrist_right','knee_left','knee_right','foot_left','foot_right','tail_middle')
LABELS += ('Nuca','Brazo izquierdo','Brazo derecho','Codo izquierdo','Codo derecho','Muñeca izquierda','Muñeca derecha','Rodilla izquierda','Rodilla derecha','Pie izquierdo','Pie derecho','Centro de la cola')
DIRECTIONS = (0, -1, 1, -1, 1, -1, 1, 0) + (0,)*24
ZONES += ('pelvis_front','buttock_left','buttock_right','inner_thigh_left','inner_thigh_right')
LABELS += ('Pelvis frontal','Glúteo izquierdo','Glúteo derecho','Muslo interno izquierdo','Muslo interno derecho')
DIRECTIONS += (0,-1,1,0,0)
PHRASES = {
 'head': ('¿Una caricia en la cabeza? Hola.', 'Mi peinado acaba de recibir una visita.'),
 'shoulder_left': ('¿Quién anda por mi izquierda?', 'Un toque en el hombro izquierdo. Te busco.'),
 'shoulder_right': ('¿Quién anda por mi derecha?', 'Un toque en el hombro derecho. Te busco.'),
 'back_left': ('¡Uy! Un toque por detrás, a la izquierda.', '¿Quién anda detrás de mí? Voy a mirar a la izquierda.'),
 'back_right': ('¡Uy! Un toque por detrás, a la derecha.', '¿Quién anda detrás de mí? Voy a mirar a la derecha.'),
 'hand_left': ('Hola, me has tocado la mano izquierda.', 'Contacto en mi mano izquierda. ¿Me llamabas?'),
 'hand_right': ('Hola, me has tocado la mano derecha.', 'Contacto en mi mano derecha. ¿Me llamabas?'),
 'tail': ('¡Mi cola tiene visita! ¿Quién anda ahí?', 'Un toque en la cola. Ya llamó la curiosidad.'),
}
for _zone,_label in zip(ZONES[8:],LABELS[8:]):
    PHRASES[_zone]=(f'Un toque en { _label.lower() }. Hola.',)
PHRASES['multiple']=('Varios toques a la vez. ¡Hola!',)
from .touch_phrases import PHRASES
from .touch_context import ContactContext,phrase_zone
from .touch_reflex import TouchReflex,CHEST,REAR,INTIMATE,INTIMATE_REAR,BOUNDARY
CLIP_PREFIX='v5'
# RGB reference values. Same layout as BrianaTouchHUD.shader.
SIGNATURE = np.array([(255,0,255),(0,255,255),(255,255,0),(0,0,255),
                      (0,255,0),(255,0,0),(0,255,255),(255,0,255)], dtype=float)
from .hud_layout import roi as _layout_roi
DEFAULT_ROI = _layout_roi('touch')  # legacy default; compact layout via hud_layout
_DECODE=object()  # sentinel: decode the frame here (0.1.8 behaviour)

@dataclass(frozen=True)
class Sample:
    stamp: float
    heartbeat: bool
    values: tuple

@dataclass(frozen=True)
class Reaction:
    zone: str
    label: str
    phrase: str
    clip: str
    direction: int
    stamp: float
    source: str = 'avatar-hud'
    zones: tuple = ()
    cadence: str = 'first'
    gesture: str = 'attention'
    capture_context: tuple | None = None
    signal_transport: str = 'unknown'

class VoiceReactionQueue:
    """Bounded FIFO. Never replaces the current/oldest reaction with a new one."""
    def __init__(self,max_age=4.):
        self.items=deque();self.last_played=-1e9;self.status='Sin reacción pendiente';self.max_age=max_age
    @property
    def pending(self):return self.items[0] if self.items else None
    def offer(self,event):
        if event.source!='avatar-hud':return
        if any((e.zones or (e.zone,))==(event.zones or (event.zone,)) for e in self.items):return
        if len(self.items)>=3:
            self.status='Cola completa · contacto registrado sin añadir otra frase';return
        self.items.append(event)
    def tick(self,now,permitted,play):
        if not permitted:
            self.items.clear();self.status='Voz de contacto pausada';return False
        while self.items and not 0<=now-self.items[0].stamp<=self.max_age:
            self.items.popleft();self.status='Contacto caducado sin voz'
        event=self.pending
        if not event:return False
        if now-self.last_played<.4:
            self.status='Separación entre frases';return False
        if not play(event):
            self.status=f'Esperando a terminar la voz · {len(self.items)} pendiente(s)';return False
        self.items.popleft();self.last_played=now;self.status='Reacción de voz enviada';return True

def arbitrate(pilot,sensor,obs,now,enabled,live,was_turning):
    """Short contact override, then resume any mode through its evidence checks."""
    axes=sensor.axes(now,enabled and live)
    if axes is not None:
        pilot.neutral('Contacto · giro exploratorio breve')
        return axes,True
    if was_turning:
        return pilot.neutral('Contacto terminado · retomando modo activo'),False
    return pilot.tick(obs,now,enabled),False

def decode(frame, stamp, roi=DEFAULT_ROI):
    """Explicit versioned layouts; preserve all legacy zone indexes."""
    for count in (8,20,32,37):
        sample=_decode_layout(frame,stamp,roi,count)
        if sample is not None:return sample
    return None

def _decode_layout(frame, stamp, roi, count):
    cols=count+4
    if frame is None or frame.ndim != 3 or frame.shape[2] != 3:
        return None
    if not math.isfinite(stamp) or len(roi) != 4 or not all(math.isfinite(v) for v in roi):
        return None
    x,y,w,h=roi
    if min(x,y)<0 or min(w,h)<=0 or x+w>1 or y+h>1:return None
    height,width=frame.shape[:2]
    if width*w<cols*6 or height*h<18:return None
    cells=[]
    for row in range(3):
        line=[]
        for col in range(cols):
            # Sample the middle half of each cell, avoiding compression edges.
            xa=int((x+w*(col+.25)/cols)*width);xb=int((x+w*(col+.75)/cols)*width)
            ya=int((y+h*(row+.25)/3)*height);yb=int((y+h*(row+.75)/3)*height)
            patch=frame[ya:yb,xa:xb]
            if not patch.size:return None
            line.append(np.median(patch.reshape(-1,3),axis=0)[::-1])
        cells.append(line)
    cells=np.asarray(cells)
    if not signature_matches(cells[0,:8],SIGNATURE,65):return None
    bit=binary_reader(cells[0,10:],
                     [count in (20,32),count in (8,20)]+[bool(i%2) for i in range(12,cols)],
                     dark_limit=80,light_limit=180)
    heartbeat=bit(cells[0,8]);inverse=bit(cells[0,9])
    if heartbeat is None or inverse is None or heartbeat==inverse:return None
    if bit(cells[0,10]) is not (count in (20,32)) or bit(cells[0,11]) is not (count in (8,20)):return None
    if count==20 and [bit(c) for c in cells[0,12:]] != [bool(i%2) for i in range(12,24)]:return None
    if count==32 and [bit(c) for c in cells[0,12:]] != [bool(i%2) for i in range(12,36)]:return None
    if count==37 and [bit(c) for c in cells[0,12:]] != [bool(i%2) for i in range(12,41)]:return None
    # Format/version end markers, checked on both data rows.
    if [bit(c) for c in cells[1,count:]] != [True,False,True,False]:return None
    if [bit(c) for c in cells[2,count:]] != [False,True,False,True]:return None
    values=[]
    for i in range(count):
        a,b=bit(cells[1,i]),bit(cells[2,i])
        if a is None or b is None or a==b:return None
        values.append(a)
    return Sample(stamp,heartbeat,tuple(values))

def render_panel(values, heartbeat=False, width=960, height=540, roi=DEFAULT_ROI):
    """Offline fixture/preview generator; never treated as a live source."""
    frame=np.zeros((height,width,3),dtype=np.uint8)
    count=len(values);assert count in (8,20,32,37);cols=count+4
    cells=np.zeros((3,cols,3),dtype=np.uint8);cells[0,:8]=SIGNATURE
    for col,b in enumerate((heartbeat,not heartbeat,count in (20,32),count in (8,20)),8):cells[0,col]=255 if b else 0
    for col in range(12,cols):cells[0,col]=255 if col%2 else 0
    for i,v in enumerate(values):cells[1,i]=255 if v else 0;cells[2,i]=0 if v else 255
    for i,b in enumerate((True,False,True,False),count):cells[1,i]=255 if b else 0;cells[2,i]=0 if b else 255
    x,y,w,h=roi
    for row in range(3):
        for col in range(cols):
            xa=round((x+w*col/cols)*width);xb=round((x+w*(col+1)/cols)*width)
            ya=round((y+h*row/3)*height);yb=round((y+h*(row+1)/3)*height)
            frame[ya:yb,xa:xb]=cells[row,col,::-1]
    return frame

class TouchSense:
    def __init__(self, rng=None):
        self.rng=rng or random.Random();self.enabled=False
        self.allow_turn=False;self.allow_voice=False;self.allow_reflex=False;self.reflex=TouchReflex();self.events=deque(maxlen=32);self.back_turn_seconds=1.6
        self.roi=DEFAULT_ROI;self.last_choice={};self.last_reaction=-1e9;self.last_turn=-1e9
        self.zone_time={};self.context=ContactContext();self.reset()

    def reset(self):
        self.stamp=0.;self.flip_stamp=0.;self.heartbeat=None;self.flips=0;self.valid_sample=False
        self.status='Sin señal del avatar';self.values=(False,)*len(ZONES)
        self.armed=[False]*len(ZONES);self.since=[None]*len(ZONES);self.release=[None]*len(ZONES)
        self.fired=[False]*len(ZONES);self.events.clear();self.turn_until=0.;self.turn_direction=0
        self.format_count=None
        self.context.clear()
        self.reflex.clear()

    def transport_alive(self, now):
        return (self.enabled and self.flips>=2 and 0<=now-self.stamp<.25
                and 0<=now-self.flip_stamp<.85)

    def fresh(self, now):
        return self.valid_sample and self.transport_alive(now)

    def feed(self, frame, stamp, live_source=False, control_enabled=False, sample=_DECODE):
        if not self.enabled:return
        if sample is _DECODE:sample=decode(frame,stamp,self.roi)
        if not hasattr(self,'stats'):
            from .hud_stats import HudStats
            self.stats=HudStats('touch')
        self.stats.record(sample is not None,stamp)
        if sample is None or stamp<=self.stamp:
            # A damaged video frame stops action, but must not erase release/
            # held-edge history and require two new heartbeats on every glitch.
            self.valid_sample=False;self.turn_until=0.;self.since=[None]*len(ZONES);self.release=[None]*len(ZONES)
            if stamp-self.stamp>.3:self.reset()
            self.status='Marcador ausente o incompleto';return
        if self.stamp and stamp-self.stamp>.3:
            self.reset()
        if self.format_count is not None and self.format_count!=len(sample.values):self.reset()
        self.format_count=len(sample.values)
        self.stamp=stamp;self.values=sample.values;self.valid_sample=True
        if self.heartbeat is None:self.heartbeat=sample.heartbeat;self.flip_stamp=stamp
        elif self.heartbeat!=sample.heartbeat:
            self.heartbeat=sample.heartbeat;self.flip_stamp=stamp;self.flips+=1
        if not self.fresh(stamp):
            self.armed=[False]*len(ZONES);self.since=[None]*len(ZONES);self.fired=[False]*len(ZONES)
            self.turn_until=0.;self.status='Esperando latido del avatar';return
        self.status='Contacto virtual: señal viva' if live_source else 'Reproducción: solo observación'
        candidates=[]
        for i,value in enumerate(sample.values):
            if not value:
                self.since[i]=None
                if self.release[i] is None:self.release[i]=stamp
                if stamp-self.release[i]>=.12:self.armed[i]=True;self.fired[i]=False
            else:
                self.release[i]=None
                if self.since[i] is None:self.since[i]=stamp
                if self.armed[i] and not self.fired[i] and stamp-self.since[i]>=.04:
                    self.fired[i]=True
                    if stamp-self.zone_time.get(i,-1e9)>=.25:candidates.append(i)
        if not candidates:return
        # Report all zones; conflicting contacts do not invent a directional winner.
        i=candidates[0];zone=ZONES[i];group=tuple(ZONES[n] for n in candidates)
        phrase_key=phrase_zone(group)
        if phrase_key!='multiple':zone=phrase_key
        # Rear-center/neck/tail contacts have no known side: choose an
        # exploratory right look, not an assertion about the toucher position.
        direction=(DIRECTIONS[ZONES.index(zone)] or (1 if zone in REAR else 0)) if len(group)==1 else 0
        choice,cadence,gesture=self.context.choose(phrase_key,stamp,len(PHRASES[phrase_key]),self.rng)
        self.last_choice[phrase_key]=choice
        reaction=Reaction(zone,' / '.join(LABELS[n] for n in candidates),PHRASES[phrase_key][choice],f'{CLIP_PREFIX}_{phrase_key}_{choice}.wav',
                          direction,stamp,'avatar-hud' if live_source else 'replay',group,cadence,gesture)
        self.events.append(reaction);self.last_reaction=stamp
        self.reflex.arm(reaction,live_source and control_enabled and self.allow_reflex)
        for n in candidates:self.zone_time[n]=stamp
        if len(group)>1 or any(z in BOUNDARY for z in group):self.turn_until=0.
        if live_source and control_enabled and self.allow_turn and reaction.direction and stamp-self.last_turn>=4. and self.reflex.zone not in CHEST:
            # One short exploratory look, never walking or a claimed calibrated 180° turn.
            self.turn_direction=reaction.direction
            self.last_turn=stamp
            self.turn_until=stamp+(1.4 if zone in INTIMATE_REAR else max(.7,min(2.,self.back_turn_seconds)) if zone in REAR else .22)

    def axes(self, now, permitted):
        if permitted and self.allow_turn and self.fresh(now) and now<self.turn_until:
            if self.reflex.zone in INTIMATE_REAR and self.reflex.start is not None and now-self.reflex.start<.45:
                return (0.,0.,0.)
            return (0.,.65*self.turn_direction,0.)
        self.turn_until=0.
        return None

    def demo(self, zone):
        """An explicitly simulated UI preview with no event or actuator side effect."""
        i=ZONES.index(zone)
        return Reaction(zone,LABELS[i],PHRASES[zone][0],f'{CLIP_PREFIX}_{zone}_0.wav',DIRECTIONS[i],0.,'simulation')
