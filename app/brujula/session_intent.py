"""Persistent session intent vs. ephemeral orders: suspend / resume. Field 26695.

Losing fresh capture (stale frame, frozen image) SUSPENDS movement: the pad goes
neutral at once and every ephemeral order (bursts, takeoffs, manoeuvres,
reflexes, pending perception jobs) is cancelled exactly as by a pause. The
INTENT ('accompany Companion in Automático', or 'Quieta · tacto activo') survives,
and is resumed only with NEW stable evidence. Nothing old is replayed.

Terminal (never revived automatically): every explicit pause (Pausa, F8, voice,
UI/MCP stop), source or selection change, focus loss, GPU reserve,
driver error or lost isolation, capture/control/vision exceptions, repeated
instability and an over-long suspension. Each ends with an explicit state and
reason that the UI shows; 'inestable' requires Iniciar.

Pure policy: no device, network, file or clock access (times are passed in).
It never claims that the body moved or stopped; it decides only whether the
session may command again.
"""
import math
from collections import deque

# Capture and UI-heartbeat gaps both observed in the live field log. The same
# continuously fresh UI/capture checks must pass before any automatic resumption.
RECOVERABLE = {'captura sin imagen fresca': 'stale_capture', 'imagen congelada': 'frozen', 'interfaz sin latido':'ui_heartbeat'}
STABLE_S = 1.0           # all guards green continuously for this long
MIN_NEW_FRAMES = 10      # distinct capture stamps seen after the guards turned green
UNSTABLE_COUNT = 5       # this many suspensions ...
UNSTABLE_WINDOW_S = 300. # ... within this window -> 'inestable · requiere Iniciar'
MAX_SUSPEND_S = 600.     # one suspension longer than this -> explicit expiry (adjustable)

MESSAGES = {
    'stale_capture': 'Captura interrumpida · sesión suspendida, mando neutro; reanudaré con imagen estable',
    'frozen': 'Imagen congelada · sesión suspendida, mando neutro; reanudaré con imagen estable',
    'ui_heartbeat':'Interfaz sin latido · sesión suspendida, mando neutro; reanudaré cuando responda de forma estable',
}


class SessionIntent:
    def __init__(self):
        self.state = 'idle'          # idle | suspended | ended
        self.intent = None           # dict(mode, enabled, reflex, generation, selection)
        self.reason = None           # recoverable reason key while suspended / terminal reason when ended
        self.since = None            # monotonic start of the suspension
        self.stable_since = None
        self.last_frame = None
        self.new_frames = 0
        self.suspensions = deque(maxlen=64)   # monotonic times, for instability
        self.resumes = 0
        self.ended_reason = None
        self.message = ''

    # ------------------------------------------------------------ transitions
    @property
    def suspended(self):
        return self.state == 'suspended'

    def suspend(self, now, reason_key, intent):
        """Returns ('suspended', message) or ('ended', message) if too unstable."""
        self.suspensions.append(now)
        recent = [t for t in self.suspensions if 0 <= now - t <= UNSTABLE_WINDOW_S]
        if len(recent) > UNSTABLE_COUNT:
            self.end('inestable', 'Captura inestable: %d suspensiones en %d s · requiere Iniciar'
                     % (len(recent), UNSTABLE_WINDOW_S))
            return 'ended', self.message
        self.state = 'suspended'; self.intent = dict(intent); self.reason = reason_key
        self.since = now; self.stable_since = None; self.last_frame = None; self.new_frames = 0
        self.ended_reason = None; self.message = MESSAGES.get(reason_key, 'Sesión suspendida · mando neutro')
        return 'suspended', self.message

    def end(self, reason, message):
        """Terminal: the intent is discarded; only a new Iniciar starts again."""
        was = self.state
        self.state = 'ended' if was == 'suspended' or reason == 'inestable' else 'idle'
        self.intent = None; self.since = None; self.stable_since = None; self.new_frames = 0
        self.ended_reason = reason; self.reason = reason; self.message = message
        return was

    def clear(self):
        """A new explicit start opens a new retry budget; automatic resume does not.
        Returns what was discarded, for a visible 'session_budget_reset' event."""
        dropped = dict(previous_state=self.state, previous_reason=self.reason, suspensions=len(self.suspensions))
        self.suspensions.clear()
        self.state = 'idle'; self.intent = None; self.reason = None; self.since = None
        self.stable_since = None; self.new_frames = 0; self.ended_reason = None; self.message = ''
        return dropped

    def resumed(self):
        intent = self.intent
        self.state = 'idle'; self.intent = None; self.since = None; self.stable_since = None
        self.new_frames = 0; self.resumes += 1; self.message = ''
        return intent

    # ------------------------------------------------------------ evidence
    def observe(self, now, guards_green, frame_stamp):
        """Feed one control tick while suspended. Returns True when stable enough."""
        if not self.suspended:
            return False
        valid = type(frame_stamp) in (int, float) and math.isfinite(frame_stamp) and frame_stamp <= now
        if not guards_green or not valid:
            # Missing/invalid capture stamps never count and restart the stable window.
            self.stable_since = None; self.new_frames = 0
            if valid: self.last_frame = max(frame_stamp, self.last_frame if self.last_frame is not None else frame_stamp)
            return False
        if self.stable_since is None:
            self.stable_since = now; self.new_frames = 0
            self.last_frame = max(frame_stamp, self.last_frame if self.last_frame is not None else frame_stamp)
            return False
        # STRICTLY increasing capture stamps: an alternating or repeated stamp never counts twice.
        if frame_stamp > self.last_frame and self.stable_since <= frame_stamp:
            self.new_frames += 1; self.last_frame = frame_stamp
        return now - self.stable_since >= STABLE_S and self.new_frames >= MIN_NEW_FRAMES

    def expired(self, now):
        return self.suspended and self.since is not None and now - self.since > MAX_SUSPEND_S

    def status_dict(self, now=None):
        out = dict(state=self.state, reason=self.reason, message=self.message, resumes=self.resumes,
                   mode=(self.intent or {}).get('mode'), reflex_session=(self.intent or {}).get('reflex'))
        if now is not None and self.suspended and self.since is not None:
            out.update(suspended_s=round(now - self.since, 3), stable_s=round(now - self.stable_since, 3)
                       if self.stable_since is not None else 0., new_frames=self.new_frames)
        return out


class AirSearch:
    """No ground exploration after takeoff until a fresh grounded signal settles.

    An avatar HUD flag is evidence, not measured altitude. Missing packets never
    clear the latch. Does not itself authorize flight, jump, or forward motion.
    """
    def __init__(self):self.latched=False;self.ground_since=None;self.last_stamp=None

    def update(self,now,flight_requested,grounded=None,stamp=None):
        fresh=isinstance(stamp,(int,float)) and math.isfinite(stamp) and 0<=now-stamp<=.25
        if flight_requested or (fresh and grounded is False):
            self.latched=True;self.ground_since=None;self.last_stamp=stamp
        elif fresh and grounded is True and (self.last_stamp is None or stamp>self.last_stamp):
            if self.last_stamp is not None and stamp-self.last_stamp>.3:self.ground_since=None
            if self.ground_since is None:self.ground_since=stamp
            self.last_stamp=stamp
            if stamp-self.ground_since>=.5:self.latched=False
        elif not fresh or grounded is not True:
            self.ground_since=None
        return self.latched


class CaptureStats:
    """Capture cadence and lock contention, reset per telemetry window."""
    GAP_S = .4   # same threshold as the control guard (frame_fresh)

    def __init__(self):
        self.last_stamp = None; self.gaps = 0; self.reset_window()

    def reset_window(self):
        self.max_interval = 0.; self.max_capture_ms = 0.; self.max_lock_wait_ms = 0.
        self.max_log_write_ms = 0.; self.frames = 0

    def frame(self, stamp, capture_ms, lock_wait_ms):
        """Returns the interval to the previous frame if it was a gap (>= GAP_S), else None."""
        gap = None
        if self.last_stamp is not None:
            interval = stamp - self.last_stamp
            self.max_interval = max(self.max_interval, interval)
            if interval >= self.GAP_S:
                self.gaps += 1; gap = interval
        self.last_stamp = stamp; self.frames += 1
        self.max_capture_ms = max(self.max_capture_ms, capture_ms)
        self.max_lock_wait_ms = max(self.max_lock_wait_ms, lock_wait_ms)
        return gap

    def log_write(self, ms):
        self.max_log_write_ms = max(self.max_log_write_ms, ms)

    def window(self):
        out = dict(frames=self.frames, max_interval_s=round(self.max_interval, 3),
                   max_capture_ms=round(self.max_capture_ms, 2), max_lock_wait_ms=round(self.max_lock_wait_ms, 2),
                   max_log_write_ms=round(self.max_log_write_ms, 2), gaps_total=self.gaps)
        self.reset_window()
        return out
