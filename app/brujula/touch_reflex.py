"""Short, opt-in virtual reflexes. No navigation, identity, pressure or pose inference."""
from dataclasses import dataclass

CHEST=frozenset(('chest_left','chest_right'))
INTIMATE_FRONT=frozenset(('pelvis_front','inner_thigh_left','inner_thigh_right'))
INTIMATE_REAR=frozenset(('buttock_left','buttock_right'))
INTIMATE=INTIMATE_FRONT|INTIMATE_REAR
BOUNDARY=CHEST|INTIMATE
REAR=frozenset(('back_left','back_right','neck_back','tail','tail_middle','tail_tip'))

@dataclass(frozen=True)
class Reflex:
    forward: float
    strafe: float
    jump: bool
    until: float

class TouchReflex:
    def __init__(self):self.last=-1e9;self.last_chest=-1e9;self.last_private=-1e9;self.clear()
    def clear(self):self.start=None;self.zone=None
    def arm(self,event,allowed):
        zones=event.zones or (event.zone,)
        chest=next((z for z in zones if z in CHEST),None)
        intimate=next((z for z in zones if z in INTIMATE),None)
        if not allowed or event.source!='avatar-hud' or (len(zones)!=1 and not (chest or intimate)):
            self.clear();return False
        zone=chest or intimate or event.zone
        if zone not in REAR|BOUNDARY|{'abdomen','thigh_left','thigh_right'}:return False
        # A head/back startle cannot suppress a chest boundary response. Chest
        # always wins over a current rear reflex, but cannot chain retreats.
        if chest:
            if event.stamp-self.last_chest<5:return False
            self.last_chest=event.stamp
        elif intimate:
            # Preserve a chest retreat; changing intimate zones cannot chain
            # movement. Unknown front+rear origin means a stationary protest.
            if self.zone in CHEST and self.start is not None and event.stamp-self.start<4:return False
            if event.stamp-max(self.last_private,self.last_chest)<6:return False
            self.last_private=event.stamp
            if any(z in INTIMATE_FRONT for z in zones) and any(z in INTIMATE_REAR for z in zones):zone='private_multiple'
        elif event.stamp-self.last<12:return False
        self.start=event.stamp;self.last=event.stamp;self.zone=zone;return True
    def output(self,now,permitted,jumps=True):
        duration=4.0 if self.zone in BOUNDARY|{'private_multiple'} else .18
        if not permitted or self.start is None or not 0<=now-self.start<duration:
            self.clear();return None
        z=self.zone
        if z in CHEST:
            # A strong, bounded retreat, not a fabricated count of world steps.
            # Continue requiring live capture on every tick; pause/focus/HUD
            # loss clears the action. Then hold neutral before resuming follow.
            return Reflex(-.90 if now-self.start<1.2 else 0.,0.,False,self.start+1.2)
        if z in INTIMATE_FRONT:
            return Reflex(-.90 if now-self.start<1.2 else 0.,0.,False,self.start+1.2)
        if z in INTIMATE_REAR:
            # Move forward away from a rear contact, then turn in place.
            # Never reverse into the contact while rotating, nor count turns.
            return Reflex(.80 if now-self.start<.45 else 0.,0.,False,self.start+.45)
        if z=='private_multiple':return Reflex(0.,0.,False,self.start+4.)
        # Back sensors encode a quadrant. Abdomen/neck don't identify a side.
        forward=.20 if z.startswith('back_') else -.20 if z.startswith('chest_') else 0.
        strafe=(.22 if z.endswith('_left') else -.22) if z.startswith(('back_','thigh_')) else 0.
        jump=bool(jumps and z in REAR|{'abdomen'} and now-self.start<.10)
        return Reflex(forward,strafe,jump,self.start+.18)
