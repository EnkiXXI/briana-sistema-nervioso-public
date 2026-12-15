"""Pure, testable image-space controller. No device I/O."""
from dataclasses import dataclass
import math
import random

@dataclass
class Observation:
    box: tuple
    confidence: float
    stamp: float
    width: int
    height: int
    anchor: tuple = (.5, .22)

class Pilot:
    def __init__(self):
        from .local_gaze import LocalYaw
        self.feedback_yaw=False;self.local_yaw=LocalYaw();self._gaze_stamp=float('-inf')
        self.target_height = .48
        self.mode = 'Seguir'
        self.state = 'Sin objetivo'
        self.arrived = False
        self.finished = False
        self.axes = (0., 0., 0.)
        self.last_time = None
        self.last_seen = None
        self.last_direction = 0.
        self.speed = .55
        self.look_y = .5
        self.auto_run = True
        self.running = False
        self.camera_floor = .65
        self.pitch_floor = .24
        self.occasional_jumps = True
        self.jump = False
        self._run_since = None
        self._next_jump = None
        self._jump_until = 0.
        self._random = random.Random()
        self._camera_sign = [0,0]
        self._reverse_until = [0.,0.]
        self._yaw_until=self._yaw_next=0.
        self.error_xy = (0., 0.)
        self._looking = [False, False]
        self.acquisition_turn = False
        self._aligned_first = self._aligned_stamp = None

    def orient_new_person(self, box, width):
        """One-time alignment for a newly selected peripheral stranger, not pursuit."""
        self.local_yaw.interrupt()
        self.acquisition_turn = bool(width > 0 and abs((box[0]+box[2]*.5)/width-.5)>.20)
        self._aligned_first = self._aligned_stamp = None

    def acquisition_ready(self, obs, ex):
        if not self.acquisition_turn:return True
        if abs(ex)>.15:
            self._aligned_first = self._aligned_stamp = None
            return False
        if self._aligned_stamp is not None and obs.stamp<=self._aligned_stamp:return False
        if self._aligned_stamp is None or obs.stamp-self._aligned_stamp>.35:
            self._aligned_first=obs.stamp
        self._aligned_stamp=obs.stamp
        if obs.stamp-self._aligned_first>=.12:
            self.acquisition_turn=False
            return True
        return False

    def reset(self):
        self.local_yaw.reset()
        self.acquisition_turn = False
        self._aligned_first = self._aligned_stamp = None
        self.arrived = self.finished = False
        self.last_seen = self.last_time = None
        self.axes = (0., 0., 0.)
        self.running = False
        self._looking = [False, False]
        self._camera_sign = [0,0]
        self._reverse_until = [0.,0.]
        self._yaw_until=self._yaw_next=0.
        self._run_since = self._next_jump = None
        self._jump_until = 0.;self.jump=False

    def neutral(self, reason):
        self.local_yaw.interrupt()
        self._aligned_first = self._aligned_stamp = None
        self.state = reason
        self.axes = (0., 0., 0.)
        self.running = False
        self._looking = [False, False]
        self.jump=False;self._run_since=self._next_jump=None;self._jump_until=0.
        self._yaw_until=self._yaw_next=0.
        return self.axes

    def camera_axis(self, error, index, now):
        if self.feedback_yaw and index==0:
            return self.local_yaw.step(error,self._gaze_stamp,now,self.camera_floor)
        # Image-space hysteresis prevents chatter. Nonzero commands cross the
        # adjustable stick dead zone; do not slew through sub-dead-zone values.
        threshold = ((.012,.025) if index==0 else (.025,.045))[not self._looking[index]]
        self._looking[index] = abs(error) > threshold
        if not self._looking[index]:
            if index==0:self._yaw_until=self._yaw_next=now
            return 0.
        sign=1 if error>0 else -1
        # Cloud latency: don't reverse immediately on a one-frame overshoot.
        if self._camera_sign[index] and sign!=self._camera_sign[index]:
            self._reverse_until[index]=now+(.12 if index==0 else .20)
        self._camera_sign[index]=sign
        if now<self._reverse_until[index]:return 0.
        # Small horizontal corrections use a short burst followed by feedback
        # settling; this does not interrupt the independent forward command.
        if index==0:
            if abs(error)<.12:
                if now>=self._yaw_next:self._yaw_until=now+.06;self._yaw_next=now+.22
                if now>=self._yaw_until:return 0.
            else:self._yaw_until=self._yaw_next=now
        floor=self.camera_floor if index==0 else self.pitch_floor
        gain=1.1 if index==0 else .55
        cap=.90 if index==0 else .40
        return math.copysign(min(cap, floor + abs(error)*gain), error)

    def tick(self, obs, now, enabled=True):
        dt = min(.1, max(.001, now - self.last_time)) if self.last_time is not None else .025
        self.last_time = now
        if not enabled: return self.neutral('Observación · sin movimiento')
        valid = obs is not None and 0 <= now - obs.stamp <= .35 and obs.confidence >= .35
        if valid:
            vals = (*obs.box, obs.confidence, obs.stamp, obs.width, obs.height, *obs.anchor)
            valid = all(math.isfinite(v) for v in vals) and obs.width > 0 and obs.height > 0
        if not valid:
            # Confidence loss cancels forward immediately; never extrapolate a walking target.
            # Don't blindly turn on stale identity; the visual tracker can recover
            # its original template without moving or choosing another person.
            return self.neutral('Objetivo perdido · vuelve a señalarlo')
        x, y, w, h = obs.box
        if w < 8 or h < 8 or x+w < 0 or y+h < 0 or x >= obs.width or y >= obs.height:
            return self.neutral('Objetivo fuera de imagen')
        self.last_seen = obs.stamp
        self._gaze_stamp=obs.stamp
        ex = (x+w*obs.anchor[0])/obs.width - .5
        ey = (y+h*obs.anchor[1])/obs.height - self.look_y
        self.last_direction = ex
        self.error_xy = (ex, ey)
        scale = h/obs.height
        if self.arrived and scale < self.target_height*.96: self.arrived = False
        elif scale >= self.target_height*.99: self.arrived = True
        yaw = self.camera_axis(ex, 0, now)
        # Prioritize lateral pursuit; avoid nodding while a large turn is pending.
        pitch = self.camera_axis(ey, 1, now) if abs(ex)<.20 else 0.
        forward = 0.
        ratio = scale / max(.1, self.target_height)
        # A visible target can be pursued on a curve: yaw and forward are
        # independent sticks. Distance/evidence, not image-centre thresholds,
        # govern stopping and sprinting (manual and automatic share this path).
        aligned = self.acquisition_ready(obs, ex)
        can_walk = self.mode != 'Mirar' and not self.arrived and not self.finished and aligned
        if not can_walk or not self.auto_run or obs.confidence<.7 or now-obs.stamp>.2:
            self.running = False
        elif self.running and ratio>=.70: self.running=False
        elif not self.running and ratio<.55: self.running=True
        if can_walk:
            # Full deflection requests maximum analogue locomotion. No L3:
            # VRChat maps the left-stick button to crouch, not sprint.
            near_speed = min(self.speed, max(.30, self.speed*(1-ratio)/.4))
            forward = 1. if self.running else near_speed
            forward *= max(.70, 1-.6*abs(ex))
        if self.arrived:
            self.state = 'Contigo · distancia de charla'
            if self.mode == 'Acercarse':
                self.finished = True
        else: self.state = 'Mirando' if self.mode=='Mirar' else 'Corriendo · lejos' if self.running else 'Caminando · acercamiento'
        if self.finished: self.state='Llegada completada · manteniendo mirada'
        elif not aligned:self.state='Persona nueva lateral · orientando antes de acercarme'
        desired = (forward,yaw,pitch)
        result=[]
        for i,(old,new) in enumerate(zip(self.axes,desired)):
            # Stops are immediate; acceleration is limited. No artificial pulse train.
            if i>0 or new<=old: result.append(new)
            else: result.append(old+min(dt*2.8,new-old))
        self.axes=tuple(result)
        sustained=self.running and self.axes[0]>.65
        if not sustained or not self.occasional_jumps:
            self._run_since=self._next_jump=None;self._jump_until=0.
        elif self._run_since is None:
            self._run_since=now;self._next_jump=now+self._random.uniform(6.,11.)
        jump_ok=(sustained and self.occasional_jumps and obs.confidence>=.85
                 and now-obs.stamp<=.15 and abs(ex)<.12 and abs(ey)<.16 and ratio<.55)
        if jump_ok and self._next_jump is not None and now>=self._next_jump:
            self._jump_until=now+.10;self._next_jump=now+self._random.uniform(6.,11.)
        self.jump=bool(jump_ok and now<self._jump_until)
        return self.axes

# Jump-pulse flight protocol shared by producers and the isolated driver.
PULSE_PERIOD = .40
PULSE_ON = .12
MANUAL_FLIGHT_SECONDS = 2.
# 26717: Companion requested continuous forward travel, seven times the 2 s trial.
# This is NOT a longer jump train or a relaxation for turns/menu buttons.
MANUAL_TRAVEL_SECONDS = 14.

def travel_packet(packet, now):
    if packet.get('travel') is not True:return False
    start=packet.get('manual_started');until=packet.get('manual_until')
    axes=packet.get('axes')
    return (isinstance(packet.get('manual_id'),str) and bool(packet['manual_id'])
            and all(type(v) in (int,float) and math.isfinite(v) for v in (start,until))
            and start<=now<until and 2.<until-start<=MANUAL_TRAVEL_SECONDS
            and isinstance(axes,(list,tuple)) and len(axes)==3
            and type(axes[0]) in (int,float) and math.isfinite(axes[0]) and .15<=axes[0]<=1.
            and axes[1]==0 and axes[2]==0 and packet.get('strafe',0)==0
            and not packet.get('flight') and not packet.get('jump')
            and not packet.get('buttons') and packet.get('dpad','none')=='none'
            and packet.get('takeoff') is None and not packet.get('hand_takeoff'))

class TravelLease:
    """Driver-side immutable forward lease. Any guard loss burns the ID."""
    def __init__(self):
        self.key=None;self.signature=None;self.burned=False
    def tick(self,packet,allowed,now):
        if not allowed or not packet or not packet.get('travel'):
            if self.key:self.burned=True
            return bool(allowed and packet and not packet.get('travel'))
        if not travel_packet(packet,now):
            self.burned=True;return False
        key=packet['manual_id']
        signature=(packet['manual_started'],packet['manual_until'],tuple(packet['axes']))
        if key!=self.key:
            self.key=key;self.signature=signature;self.burned=False
        if signature!=self.signature:self.burned=True
        return not self.burned
# 26661: 70 pulses requested after Companion verified the 40-pulse takeoff in game.
TAKEOFF_PULSES = 70
TAKEOFF_SECONDS = TAKEOFF_PULSES * PULSE_PERIOD
# 26704: target-free aerial initiative ("otear"). Its own DRIVER-side ceiling:
# one lease <= 4 s = 10 pulses, so a policy bug can never reach the 70-pulse train.
EXPLORE_PULSES = 10
EXPLORE_SECONDS = EXPLORE_PULSES * PULSE_PERIOD
# Only these locally generated causes may exceed the generic 2 s limit.
# Raw MCP/manual requests never carry a cause (their schema rejects extra keys).
# The native voice semantic adapter may generate 'voice' ONLY after its own
# permission, account, frame and prepared-wing/grip gates (27585).
TAKEOFF_CAUSES = {'hand': TAKEOFF_SECONDS, 'visual': TAKEOFF_SECONDS, 'explore': EXPLORE_SECONDS, 'voice': TAKEOFF_SECONDS}

def max_pulses(seconds):
    """Rising edges a lease of this length can contain (0, .4, .8 ... < seconds)."""
    return max(0, math.ceil(round(seconds / PULSE_PERIOD, 9)))

def flight_cause(packet):
    """Validated takeoff cause (None for manual) or False for an inconsistent packet."""
    cause = packet.get('takeoff')
    legacy = packet.get('hand_takeoff', cause == 'hand')
    if cause is not None and cause not in TAKEOFF_CAUSES:return False
    if type(legacy) is not bool or legacy != (cause == 'hand'):return False
    if cause is not None and not packet.get('flight'):return False
    return cause

def flight_limit(packet):
    cause = flight_cause(packet)
    return None if cause is False else TAKEOFF_CAUSES.get(cause, MANUAL_FLIGHT_SECONDS)

def packet_allowed(packet, now, focused, isolated, evidence_age, ui_age):
    if not focused or not isolated or not 0<=evidence_age<=.4 or not 0<=ui_age<=.7: return False
    if not isinstance(packet,dict): return False
    from .manual import BUTTONS,DPAD
    buttons=packet.get('buttons',[]);dpad=packet.get('dpad','none')
    if not isinstance(buttons,(list,tuple)) or len(buttons)>4 or any(b not in BUTTONS for b in buttons) or dpad not in DPAD:return False
    if type(packet.get('flight',False)) is not bool:return False
    if type(packet.get('travel',False)) is not bool:return False
    flight_limit_s=flight_limit(packet)
    if flight_limit_s is None:return False
    if packet.get('travel'):
        if not travel_packet(packet,now):return False
        flight_limit_s=MANUAL_TRAVEL_SECONDS
    if packet.get('manual_id') or buttons or dpad!='none' or packet.get('flight'):
        until=packet.get('manual_until')
        if not isinstance(packet.get('manual_id'),str) or not packet['manual_id']:return False
        if type(until) not in (int,float) or not math.isfinite(until) or not 0<until-now<=flight_limit_s:return False
        if (buttons or dpad!='none') and until-now>.5:return False
        if packet.get('flight'):
            start=packet.get('manual_started')
            if type(start) not in (int,float) or not math.isfinite(start) or not start<=now<until or not 0<until-start<=flight_limit_s:return False
            if buttons or dpad!='none' or packet.get('jump'):return False
    stamp=packet.get('stamp')
    axes=packet.get('axes')
    return (type(stamp) in (float,int) and math.isfinite(stamp) and 0<=now-stamp<=.22
            and type(packet.get('jump',False)) is bool
            and type(packet.get('strafe',0.)) in (int,float) and math.isfinite(packet.get('strafe',0.)) and abs(packet.get('strafe',0.))<=.4
            and (not packet.get('strafe') or (type(packet.get('lease_until')) in (int,float) and math.isfinite(packet['lease_until']) and 0<packet['lease_until']-now<=.8))
            and isinstance(axes,(list,tuple)) and len(axes)==3
            and all(type(v) in (int,float) and math.isfinite(v) and abs(v)<=limit for v,limit in zip(axes,(1.,1.,.65))))

class JumpLease:
    """Driver-side cap: a held/buggy request cannot become continuous hopping."""
    def __init__(self):self.previous=False;self.until=0.;self.last=-100.
    def tick(self,requested,allowed,now):
        if not allowed:
            self.previous=False;self.until=0.;return False
        if requested and not self.previous and now-self.last>=5.:
            self.until=now+.15;self.last=now
        self.previous=requested
        return bool(requested and now<self.until)

class FlightLease:
    """Immutable pulse train: manual <=2 s (5 pulses); locally authorized
    takeoff (hand gesture or confirmed visual ascent) <=28 s, at most 70 pulses.

    Ordinary tracking still uses JumpLease. Losing a guard burns this request ID;
    replay or refreshed packets cannot extend or restart the same burst, and a
    hard pulse counter never emits more pulses than the lease allows.
    """
    def __init__(self):
        self.key=None;self.until=0.;self.start=0.;self.burned=False
        self.pulses=0;self.index=-1;self.cap=0
    def tick(self,packet,allowed,now):
        if not allowed or not packet or not packet.get('flight'):
            if self.key:self.burned=True
            return False
        key=packet.get('manual_id');start=packet.get('manual_started');until=packet.get('manual_until')
        limit=flight_limit(packet)
        if limit is None:
            if self.key:self.burned=True
            return False
        if not isinstance(key,str) or not key or any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,until)) or not 0<until-start<=limit or not start<=now<until:return False
        if key!=self.key:
            self.key=key;self.start=start;self.until=until;self.burned=False
            self.pulses=0;self.index=-1;self.cap=min(TAKEOFF_PULSES,max_pulses(until-start))
        if start!=self.start or until!=self.until:self.burned=True
        if self.burned:return False
        elapsed=now-self.start
        index=int(elapsed//PULSE_PERIOD)
        if elapsed%PULSE_PERIOD>=PULSE_ON or index<self.index:return False
        if index!=self.index:
            if self.pulses>=self.cap:return False
            self.pulses+=1;self.index=index
        return True
