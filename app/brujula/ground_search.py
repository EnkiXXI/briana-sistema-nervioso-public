"""Bounded measured gaze recovery for terrestrial search; never translation.

Grounded is corroboration, not terrain clearance. Vertical stability and absence
of every air owner are required too. An interruption never replays a pulse.
"""
import math
from collections import deque
from .scenic_roam import PitchStepper


class GroundSearchLeveler:
    def __init__(self):
        self.reset()

    def reset(self):
        self.samples = deque(maxlen=100)
        self.token = None
        self.started = None
        self.last_call = None
        self.next_try = 0.
        self.stepper = PitchStepper()
        self.reason = 'sin evidencia terrestre'
        self.response_check=None;self.failed_pulses=0;self.blocked_pitch=None

    def interrupt(self):
        """Discard a lease, but preserve retry/unresponsive memory across targets."""
        self.cancel(self.last_call if self.last_call is not None else 0.)
        self.samples.clear();self.last_call=None

    def cancel(self, now):
        if self.started is not None:
            self.next_try = max(self.next_try, now + 4.)
        self.started = None
        self.stepper = PitchStepper()
        self.response_check=None

    def tick(self, now, context):
        """Return (owns_gaze, pitch). Context is rechecked on EVERY output tick."""
        c = context or {}
        token = c.get('token')
        if token != self.token:
            self.reset(); self.token = token
        if self.last_call is not None and not 0 <= now-self.last_call <= .15:
            self.cancel(now); self.samples.clear()
        self.last_call = now
        p = c.get('pose') or {}; v = p.get('values') or {}
        stamp = p.get('capture_stamp')
        y, pitch, scale = (v.get(k) for k in ('root_y', 'pitch_deg', 'scale'))
        gs = c.get('ground_stamp')
        numbers = (now, stamp, y, pitch, scale, gs)
        valid = (all(isinstance(x, (int, float)) and not isinstance(x, bool)
                     and math.isfinite(x) for x in numbers)
                 and c.get('allowed') is True and c.get('grounded') is True
                 and p.get('valid') and p.get('tick_live') and p.get('capture_recent'))
        valid = bool(valid and 0 <= now-stamp <= .3 and 0 <= now-gs <= .3
                     and scale > 0 and -90 <= pitch <= 90)
        if not valid:
            self.cancel(now); self.samples.clear()
            self.reason = 'sin evidencia terrestre fresca'
            return False, 0.
        if self.samples and (stamp < self.samples[-1][0] or
                             abs(scale-self.samples[-1][2]) > .01):
            self.cancel(now); self.samples.clear()
        if not self.samples or stamp > self.samples[-1][0]:
            self.samples.append((stamp, y, scale))
        rows = [r for r in self.samples if stamp-r[0] <= 1.2]
        stable = (len(rows) >= 6 and rows[-1][0]-rows[0][0] >= .8
                  and max(r[1] for r in rows)-min(r[1] for r in rows) <= .06)
        if not stable:
            self.cancel(now); self.reason = 'esperando estabilidad vertical'
            return False, 0.
        if self.blocked_pitch is not None:
            if abs(pitch-self.blocked_pitch)<2.:
                self.reason='pitch sin respuesta · esperando cambio observado'
                return False,0.
            self.blocked_pitch=None;self.failed_pulses=0;self.next_try=0.
        if self.response_check is not None and stamp>=self.response_check[1]:
            previous,_=self.response_check;self.response_check=None
            self.failed_pulses=self.failed_pulses+1 if abs(pitch-previous)<.7 else 0
            if self.failed_pulses>=2:
                self.blocked_pitch=pitch;self.cancel(now)
                self.reason='pitch sin respuesta tras dos pulsos medidos'
                return False,0.
        if self.started is None:
            if now < self.next_try or abs(pitch) <= 5.:
                return False, 0.
            self.started = now; self.stepper = PitchStepper()
        if now-self.started >= 3.:
            self.cancel(now); self.next_try = now+10.
            self.reason = 'nivelación agotada; no repetir sin pausa'
            return False, 0.
        old_until=self.stepper.until
        output = self.stepper(now, pitch, stamp, 0.)
        if output and self.stepper.until!=old_until:
            self.response_check=(pitch,self.stepper.wait_after)
        if abs(pitch) <= self.stepper.TOL and self.stepper.settled(now):
            self.cancel(now); self.next_try = now+10.
            self.reason = 'mirada nivelada por medición'
            return False, 0.
        self.reason = 'nivelando mirada terrestre · pulso y medición'
        return True, output
