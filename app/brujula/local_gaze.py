"""Steam yaw bursts; a new command needs an image captured after the last burst.

Black Cat calibration: .45 stick gave no measurable turn; .65/.10s shifted
central background 48--55px; .90/.10s about 103px in a 960px view. Continuous
strong yaw over a delayed image can sweep the person out of the tracking window.
This limits yaw only, not identity, walking, or the underlying device guards.
"""
import math

class LocalYaw:
    def __init__(self):self.reset()
    def reset(self):
        self.until=float('-inf');self.after=float('-inf');self.seed=float('-inf')
        self.last=None;self.sign=0;self.force=0.;self.active=False
        self.reason='sin corrección';self.pulses=0
    def interrupt(self):
        if self.active:self.after=max(self.after,self.until+.04)
        self.active=False;self.force=0.;self.reason='corrección interrumpida'
    def step(self,error,stamp,now,floor):
        if not all(type(v) in (float,int) and math.isfinite(v) for v in (error,stamp,now,floor)) or not 0<=now-stamp<=.35:
            self.interrupt();return 0.
        if self.last is not None and (now<self.last or now-self.last>.15):self.interrupt()
        self.last=now;sign=1 if error>0 else -1
        if abs(error)<=.025:
            self.interrupt();self.reason='objetivo centrado';return 0.
        if self.active and (sign!=self.sign or now>=self.until):self.interrupt()
        if self.active:
            self.reason='giro breve sobre observación fechada';return self.force
        if stamp<=self.seed or stamp<self.after:
            self.reason='esperando imagen posterior al giro';return 0.
        duration=min(.12,max(.04,(abs(error)-.025)*1.25))
        self.seed=stamp;self.sign=sign;self.force=sign*min(.75,max(.45,floor))
        self.until=now+duration;self.after=self.until+.04;self.active=True;self.pulses+=1
        self.reason='giro breve sobre observación fechada'
        return self.force
    def status(self,now):
        return dict(reason=self.reason,pulses=self.pulses,remaining_s=max(0.,self.until-now) if self.active else 0.,
                    requires_capture_after=self.after if math.isfinite(self.after) else None)
