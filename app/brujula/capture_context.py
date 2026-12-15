"""Passive, transport-neutral provenance. A window stream is NOT a body/world token.

No inputs, network, configuration, devices or motor decisions. Only metadata over
existing capture, Pose and cabin support. Unknowns are never promoted to identity.
"""
import hashlib
import math
from . import game_target

SCHEMA='capture_context/1'
FRAME_TTL=.4


def finite(v):
    return type(v) in (int,float) and math.isfinite(v)


def process_identity(hwnd):
    import ctypes,psutil
    from ctypes import wintypes
    try:
        pid=wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd),ctypes.byref(pid))
        p=psutil.Process(pid.value)
        return p.pid,p.create_time(),p.exe()
    except Exception:return None


def flow_epoch(generation,source):
    """Verified executable/process/window only, deliberately never live_epoch()."""
    if not game_target.live_source(source):return None
    identity=process_identity(source[1])
    if not identity or not game_target.allowed_executable(identity[2]):return None
    key=(game_target.MODE,generation,tuple(source),identity[0],identity[1],identity[2].casefold())
    return hashlib.sha256(repr(key).encode()).hexdigest()[:32]


def snapshot(engine,now):
    epoch=flow_epoch(engine.generation,engine.source)
    stamp=getattr(engine,'frame_stamp',None)
    age=now-stamp if finite(stamp) and finite(now) and 0<=now-stamp else None
    # The receipt is stamped at capture, not inferred afterwards from a reused HWND.
    frame_bound=bool(epoch and getattr(engine,'frame_flow_epoch',None)==epoch)
    frame_live=bool(frame_bound and getattr(engine,'frame',None) is not None and age is not None and age<=FRAME_TTL)
    pose=getattr(engine,'pose',None);segment=None;pose_live=False
    if pose is not None:
        with pose.lock:
            pose_bound=bool(engine.source and pose.context==(engine.generation,tuple(engine.source)))
            chain=(pose.epoch,pose.chain)
        st=pose.status(now)
        pose_live=bool(frame_live and pose_bound and st.get('valid') is True)
        if pose_live:segment=hashlib.sha256(repr((epoch,chain)).encode()).hexdigest()[:24]
    return dict(schema=SCHEMA,flow_epoch=epoch,frame_bound=frame_bound,frame_fresh=frame_live,sampled_mono=now,
        frame_age_s=age,pose_fresh=pose_live,pose_segment=segment,
        capture_segment=getattr(engine,'frame_capture_segment',0),
        segment_since=getattr(engine,'frame_segment_since',None),
        transport=engine.source[0] if engine.source and game_target.live_source(engine.source) else None,
        scope='ventana capturada; no acredita mundo, avatar ni persona')


def support_reason(status):
    reason=str(status.get('reason') or '').casefold()
    if 'mando' in reason:return 'mando'
    if 'pose' in reason or 'escala' in reason:return 'pose'
    if any(x in reason for x in ('impacto','muestras','interrupción')):return 'sensor'
    if 'fuente' in reason:return 'contexto'
    return 'observado' if status.get('ready') is True else 'comprobando'


def support_observation(engine,now,flow,body_epoch):
    """Copy the existing verdict; never modify FlightBudget/SurfaceSupport gates."""
    key=(flow.get('flow_epoch'),flow.get('capture_segment'),flow.get('pose_segment'),body_epoch)
    old=getattr(engine,'cabin_support_observation',{})
    since=old.get('segment_since') if old.get('scope_key')==key else now
    if not finite(since) or since>now:since=now
    budget=engine.flight_budget;raw=budget.support_status
    ready=raw.get('ready') if type(raw.get('ready')) is bool else None
    rows=list(budget.support.rows)
    same_rows=bool(rows and all(finite(r[0]) and finite(r[1]) and min(r[:2])>=since for r in rows))
    valid=bool(flow.get('frame_fresh') and flow.get('pose_segment') and
        budget.source==(engine.source,engine.generation) and (ready is False or (ready is True and same_rows)))
    sources={name:((engine.spatial_status.get('sensors') or {}).get(name) or {}).get('source') for name in ('Floor','AheadFloor')}
    return dict(ready=ready,stamp=raw.get('stamp'),context_valid=valid,scope_key=key,segment_since=since,
        epoch=body_epoch,scope='capture_segment',reason_class=support_reason(raw),
        sources={k:v if v in ('osc','visual') else 'unknown' for k,v in sources.items()},
        span_s=raw.get('span_s') if finite(raw.get('span_s')) else None)


def support_snapshot(raw,now,flow,body_epoch):
    stamp=raw.get('stamp');age=now-stamp if finite(stamp) and finite(now) and 0<=now-stamp else None
    key=(flow.get('flow_epoch'),flow.get('capture_segment'),flow.get('pose_segment'),body_epoch)
    valid=bool(flow.get('frame_fresh') and flow.get('pose_segment') and raw.get('scope_key')==key
        and raw.get('context_valid') is True and raw.get('reason_class') not in ('mando','pose','contexto'))
    return dict(ready=raw.get('ready'),age_s=age,context_valid=valid,scope='capture_segment',
        reason_class=raw.get('reason_class'),sources=raw.get('sources',{}),span_s=raw.get('span_s'),
        body_identified=body_epoch is not None)


def contact_key(state):
    flow=state.get('flow_context') or {}
    if flow.get('schema')!=SCHEMA or not flow.get('flow_epoch') or flow.get('frame_fresh') is not True:return None
    # A body token, if present, is an additional boundary, never invented for GFN.
    return (flow['flow_epoch'],state.get('perception_context'),flow.get('capture_segment',0),flow.get('pose_segment'))


def frame_receipt(engine,epoch,stamp,shape):
    """Called under engine lock BEFORE replacing the old frame. Metadata only."""
    old_stamp=getattr(engine,'frame_stamp',None)
    gap=not(finite(old_stamp) and finite(stamp) and 0<=stamp-old_stamp<=FRAME_TTL)
    changed=(epoch!=getattr(engine,'frame_flow_epoch',None) or tuple(shape)!=getattr(engine,'frame_native_shape',None))
    if gap or changed:
        engine.frame_capture_segment=getattr(engine,'frame_capture_segment',0)+1
        engine.frame_segment_since=stamp
    engine.frame_native_shape=tuple(shape)
    engine.frame_flow_epoch=epoch


def route_summary(state,report):
    """Small enumerated current capability block; no paths, process IDs or private labels."""
    flow=state.get('flow_context') or {}
    if flow.get('schema')!=SCHEMA:return None
    return dict(ruta=flow.get('transport') or 'sin vínculo',imagen=report.get('en_directo') is True,
        pose='vigente' if 'pose_medida' in report else 'sin dato',
        tacto='vigente' if report.get('tacto_vigente') else 'sin dato',
        alas='vigente' if report.get('alas') else 'sin dato',agarre='vigente' if report.get('agarre') else 'sin dato',
        rayos='vigentes' if report.get('colisionadores_medidos') else 'sin dato',
        mundo_cuerpo='identificados' if state.get('perception_context') else 'sin identificar',
        historial_corporal='vinculado' if state.get('perception_context') else 'sin token: solo lecturas instantáneas',
        mapa='utilizable' if report.get('percepción_integrada',{}).get('memoria_espacial') else 'no utilizable',
        alcance='memoria narrativa compartida; señales actuales de esta ventana, no de otro cuerpo')
