"""Native voice adapter over the EXISTING guarded executor and learned takeoff.

No arbitrary method dispatch, raw OSC, settings, simulated sensors, audio or new
locomotion algorithm. All writes are explicit locally-armed bodily intentions.
"""
import re
import time
from .native_body_contract import SCHEMAS
from .mcp_contract import validate
from .companion_voice import body_status
from .native_embodied import current, public_value


def receipt(raw):
    keys=('request_id','state','accepted_at','deadline','ended_at','driver_ack','neutral_confirmed','replayed_receipt','reason','measured_gain','effect_verified')
    return public_value({k:raw[k] for k in keys if k in raw})


def ready_for_flight(e, now):
    w=e.wing_flight.sample;g=e.hand_hold.sample
    return bool(e.wing_flight.fresh(now) and w and w.prepared and w.mode==3
                and e.hand_hold.fresh(now) and g and g.prepared)


def guard(w):
    c=w.conversation.service
    if not c.allow_voice_actions:raise ValueError('Falta el permiso corporal local; no lo activo por herramienta.')
    if not w.native_audio.enabled() or not c.external_voice:raise ValueError('Maple no tiene la voz reservada; no cambié voces.')
    if w.companion_voice.pending_api or w.companion_voice.claim_pending:raise ValueError('Cambio de voz pendiente.')
    w.companion_voice.guard_target()
    e=w.engine;now=time.monotonic()
    if not 0<=now-e.frame_stamp<.4:raise ValueError('Mi captura no está fresca; no inicié movimiento.')
    if not e.metrics.get('resource_ok'):raise ValueError('Faltan recursos para el control corporal.')


def dispatch(w,kind,args):
    if kind not in SCHEMAS:raise ValueError('Intención corporal desconocida')
    validate(args,SCHEMAS[kind])
    if kind=='flight' and args['action']=='takeoff':args=dict(args,action='fly')
    if 'request_id' in args and not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',args['request_id']):
        raise ValueError('Usa un request_id único sin espacios ni instrucciones')
    e=w.engine;cabina=w.mcp_panel.cabina
    if kind=='companion' and args['mode']=='pause':
        w.companion_voice.pause_body();w.native_body_engaged=False
        return dict(body_status(w),accepted=True)
    if kind=='flight' and args['action']=='stop':
        w.companion_voice.pause_body();w.native_body_engaged=False
        return dict(body_status(w),accepted=True)
    if kind=='flight' and args['action']=='status':
        from .native_flight import preparation
        return dict(body=body_status(w),preparation=preparation(e,time.monotonic()),
            sustained=e.native_flight.status(time.monotonic()),
            receipts=[receipt(r) for r in list(e.native_control.receipts.values())[-8:]],embodied=current(w))
    if kind=='pose' and args['action'] in ('catalog','status'):
        from .native_posture import CATALOG
        return dict(catalog=CATALOG if args['action']=='catalog' else None,postures=e.native_posture.status(),
            meaning='Recetas de mi avatar local. Envío no confirma animación; observar después.')
    # Reading my selected game view is passive and never needs motor permission.
    if kind=='view':
        w.companion_voice.guard_target()
        key=args.get('action_id');session=getattr(e,'native_flight',None);poses=getattr(e,'native_posture',None)
        special=(session.receipts.get(key) if session else None) or (poses.rows.get(key) if poses else None)
        raw=cabina.dispatch('briana_view',{} if special else args)
        if special:raw['receipt']=special
        return {**{k:raw[k] for k in ('_image','width','height','frame_id','age_s','pending') if k in raw},
                'receipt':receipt(raw.get('receipt') or {}),'embodied':current(w)}
    from .flight_compatibility import require_ground
    if kind in ('move','prepare','pose') or (kind=='companion' and args['mode'] in ('approach','automatic')):
        require_ground(e,kind)
    guard(w)
    if 'request_id' in args:
        key=args['request_id']
        families={'flight':getattr(getattr(e,'native_flight',None),'receipts',{}),'move':getattr(getattr(e,'native_control',None),'receipts',{}),'pose':getattr(getattr(e,'native_posture',None),'rows',{})}
        if any(key in rows for family,rows in families.items() if family!=kind):
            raise ValueError('request_id ya usado por otra familia corporal; consulta su recibo')
    e.native_body_permission=True
    if kind=='pose':
        if not {'request_id','frame_id','pose'}<=set(args):raise ValueError('Postura requiere request_id, frame_id y pose')
        key=args['request_id'];old=e.native_posture.rows.get(key)
        if old:
            if old['request']!=args:raise ValueError('ID usado para otra postura')
            return dict(old,replayed_receipt=True)
        cabina.native_guard(args,locomotion=False)
        if e.native_flight.active:raise ValueError('Mi vuelo sigue activo; detén o desciende antes de cambiar de postura')
        with e.lock:
            e.pause();out=e.native_posture.submit(args,time.monotonic(),(e.source,e.generation))
        w.native_body_engaged=True
        return out
    if kind=='prepare':
        cabina.dispatch('briana_control',{'action':'prepare'})
        return dict(body_status(w),driver_preparing=True,already_ready=e.driver_status.get('state')=='ready',movement_observed=False)
    if kind=='move':
        raw=cabina.dispatch('briana_act',args)
        w.native_body_engaged=True
        return dict(receipt(raw),effect_verified=False)
    if kind=='companion':
        if getattr(getattr(e,'native_flight',None),'active',False) and args['mode'] in ('follow','look','chat'):
            flight_args=dict(action='look' if args['mode']=='chat' else args['mode'],
                request_id='companion-'+str(time.monotonic_ns()),frame_id=args.get('frame_id'))
            if 'box' in args:flight_args['box']=args['box']
            if 'anchor' in args:flight_args['anchor']=args['anchor']
            if not flight_args['frame_id']:raise ValueError('Vuelo conservado: consulta view y usa su frame_id actual para cambiar la mirada')
            return dispatch(w,'flight',flight_args)
        if args['mode']=='automatic':
            result=w.companion_voice.command({'action':'start'})
        else:
            if args['mode'] in ('follow','approach','look') and ('box' not in args or 'frame_id' not in args):
                raise ValueError('Necesito marcar la referencia de mi vista reciente antes de seguirla o acercarme.')
            cabina.dispatch('briana_companion',args)
            e.native_stationary_lock=args['mode'] in ('look','chat')
            if e.native_stationary_lock:
                e.native_control.chat=True;e.native_control.keepalive=False
            result=dict(body_status(w),accepted=True,waiting_for_tracker=bool(e.native_control.intent),movement_observed=False)
        w.native_body_engaged=True
        return result
    if kind=='flight':
        if not {'request_id','frame_id'}<=set(args):raise ValueError('Vuelo requiere request_id y frame_id actuales')
        old=e.native_flight.receipts.get(args['request_id'])
        if old:
            if old['request']!=dict(args,action='takeoff' if args['action']=='fly' else args['action']):raise ValueError('ID usado para otro vuelo')
            return dict(old,replayed_receipt=True)
        cabina.native_guard(args,locomotion=True)
        now=time.monotonic()
        if not ready_for_flight(e,now):
            raise ValueError('Vuelo no preparado: solicita pose prepare_flight y consulta estado. El armado táctil no bloquea la voz.')
        # VRChat draws an in-game cursor over the Pose header while unfocused;
        # WGC's cursor_capture=False cannot remove that game-rendered cursor.
        # Only an authorized flight command may recover this verified window.
        from . import native
        if not native.foreground(e.source[1]):native.activate_gfn(e.source[1])
        now=time.monotonic()  # activation may wait on Windows input queues
        if args['action'] in ('follow','look'):
            if 'box' in args:
                frame=cabina.selected_frame(args);box=cabina.box(args,frame)
                options={}
                if 'anchor' in args:
                    ax,ay=args['anchor'];x,y,bw,bh=box
                    if not x<=ax<=x+bw or not y<=ay<=y+bh:raise ValueError('Anchor fuera del objetivo')
                    options['anchor']=((ax-x)/bw,(ay-y)/bh)
                e.select(box,frame=frame,preserve_flight=True,**options)
            elif args['action']=='follow' and not (e.obs and e.obs.confidence>=.35 and 0<=now-e.obs.stamp<.35):
                raise ValueError('Necesito una referencia visual actual para seguirte; no elegiré otra persona')
        command=dict(args,action='takeoff' if args['action']=='fly' else args['action'])
        with e.lock:
            if args['action']=='fly':e.pause()
            out=e.native_flight.start(command,now,e.pose.status(now),(e.source,e.generation))
        w.native_body_engaged=True
        return dict(out,accepted=True,effect_verified=False)


def permission_changed(w,on):
    w.engine.native_body_permission=bool(on)
    if not on and getattr(w,'native_body_engaged',False):
        w.companion_voice.pause_body();w.native_body_engaged=False
