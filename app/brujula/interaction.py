"""Session-scoped head gesture and movement handoff. No hardware or permissions."""
from collections import deque
from .touch import Reaction

LINES = {
    'grab': 'Mano agarrada. El tirón está disponible.',
    'ready': 'Gesto completado. Suelta para pedir despegue.',
    'sent': 'Comando de despegue enviado. Altura no comprobada.',
    'paused': 'Me quedo aquí.',
    'resume': 'Retomo el paseo con una observación nueva.',
    'blocked': 'Vuelo sin preparar o sin permiso de despegue.',
}

def feedback(key, now):
    return Reaction('interaction_'+key, 'Interacción', LINES[key],
                    'interaction_'+key+'.wav', 0, now,
                    'avatar-hud', (), key, 'interaction')

class Interaction:
    HOLD = 4.
    RELEASE = .20

    def __init__(self):
        self.events = deque(maxlen=6)
        self.reset()

    def reset(self):
        self.soft_paused = False
        self.need_clear = True
        self.clear_since = self.since = self.release_since = None
        self.last_stamp = None
        self.reacquire_after = 0.
        self.observation_floor = 0.
        self.progress = 0.
        self.status = 'Gestos disponibles al iniciar la sesión'
        self.events.clear()

    def tick(self, now, enabled, fresh, head, busy=False):
        """A fresh *release* commits once. Loss of input never counts as release."""
        if not enabled or not fresh or busy:
            self.need_clear = True
            self.clear_since = self.since = self.release_since = None
            self.last_stamp = None
            self.progress = 0.
            return False
        if self.last_stamp is not None and now-self.last_stamp > .3:
            self.need_clear = True
            self.clear_since = self.since = self.release_since = None
        self.last_stamp = now
        if self.need_clear:
            if head:
                self.clear_since = None
            else:
                if self.clear_since is None: self.clear_since = now
                if now-self.clear_since >= self.RELEASE: self.need_clear = False
            self.progress = 0.
            return False
        if head:
            if self.release_since is not None: self.since = now
            self.release_since = None
            if self.since is None: self.since = now
            self.progress = min(1., (now-self.since)/self.HOLD)
            self.status = 'Cabeza: suelta para cambiar pausa' if self.progress >= 1 else 'Cabeza: mantén cuatro segundos'
            return False
        if self.since is None: return False
        if self.release_since is None: self.release_since = now
        # Count only the held interval; time after release is not hold time.
        complete = self.release_since-self.since >= self.HOLD
        if now-self.release_since < self.RELEASE: return False
        self.since = self.release_since = self.clear_since = None
        self.need_clear = True
        self.progress = 0.
        if not complete: return False
        self.soft_paused = not self.soft_paused
        self.events.clear()
        self.events.append(feedback('paused' if self.soft_paused else 'resume', now))
        self.handoff(now)
        self.status = 'Pausa suave · cabeza cuatro segundos y soltar para continuar' if self.soft_paused else 'Retomando con imagen nueva'
        return True

    def handoff(self, now):
        self.reacquire_after = now
        self.observation_floor = now

    def current_observation(self, obs):
        """A handoff consumes old tracking evidence, never revives its box.

        Keep the floor after waiting ends: the vision worker can retain the
        old object for subsequent ticks. A newer capture alone permits search,
        not pursuit of an observation from before the handoff.
        """
        if obs is not None and obs.stamp <= self.observation_floor:
            return None
        return obs

    @property
    def engaged(self):
        return self.since is not None

    def waiting(self, frame_stamp, obs):
        if not self.reacquire_after: return False
        if frame_stamp <= self.reacquire_after: return True
        if obs is not None and obs.stamp <= self.reacquire_after: return True
        self.reacquire_after = 0.
        return False

    def status_dict(self):
        return dict(soft_paused=self.soft_paused, progress=self.progress,
                    status=self.status, reacquire_after=self.reacquire_after)
