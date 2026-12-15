"""Observed contact cadence, not inferred intention/identity/pressure."""
from collections import deque
from .touch_reflex import INTIMATE

REACTION_STYLE='Describe solo contactos verificados. Un contacto no identifica a nadie ni concede permisos.'

PRIVATE=frozenset(('chest_left','chest_right','thigh_left','thigh_right'))|INTIMATE
FAMILIES={
 'head':'affection','cheek_left':'affection','cheek_right':'affection',
 'abdomen':'tickle','neck_back':'startle','back_left':'startle','back_right':'startle',
 'tail':'tail','tail_middle':'tail','tail_tip':'tail',
 'multiple':'space',**{z:'complaint' for z in PRIVATE}}

class ContactContext:
    def __init__(self):self.history={};self.recent={}
    def clear(self):self.history.clear();self.recent.clear()
    def choose(self,zone,stamp,count,rng):
        times=self.history.setdefault(zone,deque(maxlen=8))
        while times and (stamp-times[0]>12 or stamp<times[0]):times.popleft()
        times.append(stamp)
        repeated=len(times)>=3
        # Last three variants ask for a pause; initial contact isn't an accusation.
        pool=list(range(max(0,count-3),count)) if repeated and count>3 else list(range(max(1,count-3))) if count>3 else list(range(count))
        recent=self.recent.setdefault(zone,deque(maxlen=3))
        available=[n for n in pool if n not in recent]
        if not available:available=[n for n in pool if not recent or n!=recent[-1]] or pool
        choice=rng.choice(available);recent.append(choice)
        return choice,('repeated' if repeated else 'first'),FAMILIES.get(zone,'attention')

def phrase_zone(zones):
    """Private limits retain priority if a harmless zone is touched too."""
    return next((z for z in zones if z in ('chest_left','chest_right')),
                next((z for z in zones if z in INTIMATE),
                     next((z for z in zones if z in PRIVATE),zones[0] if len(zones)==1 else 'multiple')))
