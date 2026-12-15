"""Bounded native control, shared by MCP and the existing single DS4 executor.

No device I/O here. Deadlines are also checked by the driver, independently of
the GUI/control thread. Request IDs make retries observations, not repetitions.
"""
from collections import OrderedDict
import math

BUTTONS = ('cross','circle','square','triangle','l1','r1','l2','r2',
           'l3','r3','options','share','touchpad')
DPAD = ('none','up','right','down','left')
ACTIONS = ('forward','backward','left','right','turn_left','turn_right',
           'look_up','look_down','jump','jump_forward','ascend','ascend_forward','pad')


def make_command(args, *, hand_takeoff=False, takeoff=None):
    """takeoff names a locally authorized cause ('hand', 'visual' or 'explore'); never from MCP.
    Each cause has its own ceiling (TAKEOFF_CAUSES); 'explore' is 4 s / 10 pulses."""
    from .control import TAKEOFF_CAUSES,MANUAL_FLIGHT_SECONDS,MANUAL_TRAVEL_SECONDS
    action=args['action'];seconds=args.get('seconds',.2)
    strength=args.get('strength',.65)
    cause=takeoff or ('hand' if hand_takeoff else None)
    if cause is not None and (cause not in TAKEOFF_CAUSES or action!='ascend'):
        raise ValueError('Causa de despegue no autorizada')
    limit=TAKEOFF_CAUSES[cause] if cause else MANUAL_FLIGHT_SECONDS
    travel=cause is None and action=='forward' and type(seconds) in (int,float) and seconds>2.
    if travel:limit=MANUAL_TRAVEL_SECONDS
    if action not in ACTIONS or not .05<=seconds<=limit or not .15<=strength<=1:
        raise ValueError('Acción o duración fuera de límites')
    axes=[0.,0.,0.];strafe=0.;buttons=[];dpad='none';jump=False
    if action in ('forward','backward','jump_forward','ascend_forward'):
        axes[0]=strength*(-1 if action=='backward' else 1)
    if action in ('left','right'):strafe=min(.4,strength)*(-1 if action=='left' else 1)
    if action in ('turn_left','turn_right'):axes[1]=strength*(-1 if action=='turn_left' else 1)
    if action in ('look_up','look_down'):axes[2]=min(.4,strength)*(-1 if action=='look_up' else 1)
    if action in ('jump','jump_forward'):jump=True
    if action=='pad':
        axes=[args.get('forward',0.),args.get('yaw',0.),args.get('pitch',0.)]
        strafe=args.get('strafe',0.);buttons=args.get('buttons',[]);dpad=args.get('dpad','none')
        if len(buttons)>4 or any(b not in BUTTONS for b in buttons) or dpad not in DPAD:
            raise ValueError('Botón no admitido')
        if 'cross' in buttons:jump=True;buttons=[b for b in buttons if b!='cross']
    elif any(k in args for k in ('forward','yaw','pitch','strafe','buttons','dpad')):
        raise ValueError('Los ejes y botones explícitos requieren action=pad')
    if not all(type(v) in (int,float) and math.isfinite(v) and abs(v)<=cap
               for v,cap in zip((*axes,strafe),(1.,1.,.4,.4))):
        raise ValueError('Ejes fuera de límites')
    if (buttons or dpad!='none') and seconds>.5:
        raise ValueError('Botones y menús: máximo 0.5 segundos por pulsación')
    flight=action in ('ascend','ascend_forward')
    if flight:axes[0]=min(axes[0],.45)
    return dict(axes=tuple(axes),strafe=strafe,buttons=buttons,dpad=dpad,jump=jump,seconds=seconds,flight=flight,
                hand_takeoff=cause=='hand',takeoff=cause,travel=travel)


class NativeControl:
    def __init__(self):
        self.receipts=OrderedDict();self.active=None;self.intent=None
        self.chat=False;self.keepalive=False;self.last_activity=0.;self.idle_until=0.
        self.idle_direction=1;self.invalidated_at=0.;self.last_note='Sin control manual'

    def cancel(self,now,reason='Pausa'):
        if self.active:
            self.receipts[self.active]['state']='cancelled'
            self.receipts[self.active]['reason']=reason
            self.receipts[self.active]['ended_at']=now
        self.active=None;self.intent=None;self.chat=False;self.keepalive=False
        self.idle_until=0.;self.invalidated_at=now;self.last_note=reason

    def submit(self,args,now, *, hand_takeoff=False, takeoff=None):
        key=args['request_id']
        if key in self.receipts:return dict(self.receipts[key])
        if self.active:raise ValueError('Hay una acción pendiente; consulta briana_view antes de otra')
        cmd=make_command(args,hand_takeoff=hand_takeoff,takeoff=takeoff)
        self.chat=False;self.keepalive=False;self.intent=None;self.idle_until=0.
        row=dict(request_id=key,state='accepted',accepted_at=now,deadline=now+cmd['seconds'],
                 command=cmd,request=dict(args),driver_ack=False,neutral_confirmed=False)
        self.receipts[key]=row;self.active=key;self.invalidated_at=now;self.last_activity=now
        while len(self.receipts)>128:self.receipts.popitem(last=False)
        return dict(row)

    def tick(self,now,guard,driver):
        if not self.active:return None
        row=self.receipts[self.active]
        if driver.get('manual_id')==self.active:row['driver_ack']=True
        if not guard:
            self.cancel(now,'Control interrumpido: foco, captura, recursos o mando');return None
        if now>=row['deadline']:
            row['state']='settling'
            if driver.get('neutral') and driver.get('reported_at',0)>=row['deadline']:
                row.update(state='completed' if row['driver_ack'] else 'not_confirmed',
                           neutral_confirmed=True,ended_at=now)
                self.active=None;self.invalidated_at=now
            elif now-row['deadline']>2:
                row.update(state='not_confirmed',reason='Sin confirmación neutral del mando',ended_at=now)
                self.active=None;self.invalidated_at=now
            return None
        row['state']='running'
        return dict(row['command'],manual_id=self.active,manual_until=row['deadline'],manual_started=row['accepted_at'])

    def idle(self,now,guard,axes):
        if not self.chat or not self.keepalive or not guard:
            self.idle_until=0.;return axes
        if any(axes):self.last_activity=now;return (0.,axes[1],axes[2])
        if now<self.idle_until:return (0.,.65*self.idle_direction,0.)
        if now-self.last_activity>=45:
            self.idle_direction*=-1;self.idle_until=now+.12;self.last_activity=now
            self.last_note='Charla: gesto breve de cámara, sin caminar'
            return (0.,.65*self.idle_direction,0.)
        return (0.,0.,0.)

    def status(self):
        return dict(active=self.active,intent=self.intent,chat=self.chat,keepalive=self.keepalive,
                    last_note=self.last_note,receipts=[dict(r) for r in list(self.receipts.values())[-8:]],
                    keepalive_note='Giros breves cada 45 s de inactividad; no garantiza evitar límites de sesión GFN')
