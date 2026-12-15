"""Passive capture-bound spatial memory. No networking, inputs or motor authority.
Calibration is opt-in and bound to a verified avatar token. Missing evidence is
unknown; a collider miss never marks a volume free. World changes clear memory.
"""
import hashlib
import json
import math
from dataclasses import replace
from .pose_stream import PoseStream
from .spatial_map import SpatialMap, Calibration, RayExtrinsic, Rejected

def finite(v):
    return type(v) in (int,float) and math.isfinite(v)

def live_epoch(source,tokens):
    if not source or tokens.get('known') is not True or not tokens.get('world_token') or not tokens.get('body_token'):return None
    return hashlib.sha256(repr((source,tokens['world_token'],tokens['body_token'])).encode()).hexdigest()[:32]


def window_identity(hwnd):
    """Read-only identity, checked at consumption as HWNDs/PIDs can be reused."""
    import ctypes, psutil
    from ctypes import wintypes
    try:
        pid=wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd),ctypes.byref(pid))
        return pid.value,psutil.Process(pid.value).create_time()
    except Exception:
        return None


def current_context(engine):
    """Reject tokens until their proven window, process and generation match NOW."""
    cfg=getattr(getattr(engine,'spatial',None),'config',None) or {}
    raw=getattr(engine,'space_token_status',{})
    source=tuple(engine.source) if engine.source else None
    if not source or source!=('vrchat',cfg.get('hwnd')):
        return None,dict(known=False)
    identity=window_identity(source[1])
    expected=(cfg.get('pid'),cfg.get('created'))
    import time
    if identity!=expected or not finite(cfg.get('until_unix')) or time.time()>=cfg['until_unix']:
        return None,dict(known=False)
    bound=(engine.generation,source,*identity)
    if raw.get('bound_for')!=bound:
        return bound,dict(known=False)
    return bound,raw


def support_observation(engine, now):
    """Metadata-only publication of the existing cabin verdict, not a new gate.

    A certificate built with rows from a previous body/world is not reattributed.
    Neither the support buffer nor the flight budget is changed here.
    """
    source,tokens=current_context(engine)
    epoch=live_epoch(source,tokens)
    old=getattr(engine,'cabin_support_observation',{})
    since=old.get('context_since') if epoch and old.get('epoch')==epoch else now
    status=engine.flight_budget.support_status
    ready=status.get('ready') if type(status.get('ready')) is bool else None
    rows=list(getattr(engine.flight_budget.support,'rows',()))
    same_rows=bool(rows and all(min(row[:2])>=since for row in rows))
    return dict(ready=ready,stamp=status.get('stamp'),epoch=epoch,context_since=since,
                context_valid=bool(epoch and engine.flight_budget.source==(engine.source,engine.generation)
                    and (ready is False or (ready is True and same_rows))))


def support_consumer(raw, now, epoch):
    stamp=raw.get('stamp')
    age=now-stamp if finite(now) and finite(stamp) and 0<=now-stamp else None
    return dict(ready=raw.get('ready'),age_s=age,
                context_valid=bool(epoch and raw.get('epoch')==epoch and raw.get('context_valid') is True))


def telemetry_status(raw):
    """Allowlisted scalars only: neither voxel arrays nor named/private places."""
    keys=('schema','shadow_only','calibrated','localized','epoch','stamp','pose_stamp',
          'reason','cells_total','motor_authority','free_space')
    return {k:v for k,v in (raw or {}).items() if k in keys and type(v) in (str,int,float,bool,type(None))}


def ray_context(engine, now):
    """Map-only provenance barrier. Never change the rays used by motor policies."""
    epoch=live_epoch(*current_context(engine))
    old,since=getattr(engine,'_map_ray_context',(None,now))
    if epoch!=old:since=now
    engine._map_ray_context=(epoch,since)
    rows=(engine.spatial_status.get('sensors') or {}).values()
    # On a world/body/source switch, samples obtained before the boundary are
    # not evidence for the new context, even if their ordinary TTL still passes.
    stamps=[r.get('stamp') for r in rows if r.get('state')=='hit']
    return epoch if epoch and stamps and all(finite(s) and s>=since for s in stamps) else None

def consumer_status(raw,now,source,tokens):
    """Consumer validates the CURRENT context, independent of capture publication."""
    out={k:v for k,v in (raw or {}).items() if k!='map'}
    out['live_epoch']=live_epoch(source,tokens)
    if out.get('epoch')!=out['live_epoch'] or out['live_epoch'] is None:
        out['localized']=False
        # No live context must not erase the reason why no map was configured.
        if out.get('reason') not in ('calibration_missing','calibration_invalid',
                'world_or_body_unknown','body_changed_requires_calibration'):
            out['reason']='context_changed'
    ps=out.get('pose_stamp')
    if not finite(ps) or not finite(now) or not 0<=now-ps<=.25:out['localized']=False
    es=out.get('stamp')
    if not finite(es) or not finite(now) or not 0<=now-es<=30:out['cells_total']=0
    return out

class SpatialMemory:
    def __init__(self, path=None, config=None):
        self.config=None; self.context=None; self.stream=None; self.mapping=SpatialMap()
        self.stamp=None; self.result={};self.reason='calibration_missing';self.last_now=None
        try:
            d=config
            if d is None and path is not None and path.exists():
                if path.stat().st_size>32768:raise ValueError('config_size')
                d=json.loads(path.read_text(encoding='utf8'))
            if d is not None:
                if d.get('schema')!='briana.spatial.calibration/1' or d.get('verified') is not True:raise ValueError('unverified')
                if not isinstance(d.get('body_token'),str) or not d['body_token']:raise ValueError('body_binding')
                raw=d['calibration'];rays={n:RayExtrinsic(tuple(v['origin_local']),tuple(v['direction_local'])) for n,v in raw['rays'].items()}
                c=Calibration(**{k:v for k,v in raw.items() if k not in ('rays','epoch')},epoch='pending',rays=rays)
                self.calibration=replace(c,position_sigma_m=c.position_sigma_m+.15)
                self.config=d; self.reason='awaiting_context'
        except Exception:
            self.config=None;self.reason='calibration_invalid'
        self.invalidate(self.reason)

    def invalidate(self, reason):
        self.context=None;self.stream=None;self.mapping=SpatialMap();self.stamp=None;self.reason=reason
        self.result=dict(schema='spatial_memory/1',provenance='captura XYZ + rayos corporales',shadow_only=True,
            calibrated=False,epoch=None,live_epoch=None,stamp=None,places=[],reason=reason,
            localized=False,pose_stamp=None,cells_total=0,motor_authority='none',free_space='unknown')

    def observe(self, frame, capture_stamp, now, source, tokens, sensors):
        if not finite(now) or (self.last_now is not None and now<self.last_now):
            self.invalidate('clock_invalid');self.last_now=now if finite(now) else None;return self.status()
        self.last_now=now
        if self.config is None:return self.status()
        if tokens.get('known') is not True or not tokens.get('world_token') or not tokens.get('body_token'):
            self.invalidate('world_or_body_unknown');return self.status()
        if tokens['body_token']!=self.config['body_token']:
            self.invalidate('body_changed_requires_calibration');return self.status()
        ctx=(source,tokens['world_token'],tokens['body_token'])
        epoch=live_epoch(source,tokens)
        if ctx!=self.context:
            self.invalidate('context_changed');self.context=ctx;self.stream=PoseStream(epoch)
            self.mapping.accept_calibration(replace(self.calibration,epoch=epoch))
        pose=self.stream.ingest(frame,capture_stamp,now)
        if not pose.get('valid'):
            if pose.get('reason')!='tick_repeated':
                try:self.mapping.ingest_pose(dict(valid=False),now)
                except Rejected:pass
            self.publish(now,epoch,pose.get('reason','pose_invalid'))
            return self.status()
        try:self.mapping.ingest_pose(pose,now)
        except Rejected as exc:
            self.publish(now,epoch,exc.reason);return self.status()
        self.result=dict(self.result,pose_stamp=capture_stamp)
        for name,ext in self.mapping.calibration.rays.items():
            r=(sensors.get('sensors') or {}).get(name,{})
            lo,hi=r.get('distance_min'),r.get('distance_max')
            if r.get('state')!='hit' or not finite(lo) or not finite(hi) or not 0<=lo<=hi:continue
            # Broad quantization must not be turned into precise geometry.
            if hi-lo>.30:continue
            try:
                hit=self.mapping.ingest_ray(dict(name=name,valid=True,hit=True,stamp=r.get('stamp'),epoch=epoch,
                    distance_m=(lo+hi)/2,origin_local=ext.origin_local,direction_local=ext.direction_local,
                    calibration_id=self.mapping.calibration.calibration_id),now)
                if hit is not None:self.stamp=max(self.stamp or r['stamp'],r['stamp'])
            except Rejected:continue
        self.publish(now,epoch)
        return self.status()

    def publish(self,now,epoch,reason=None):
        snap=self.mapping.snapshot(now)
        self.result=dict(schema='spatial_memory/1',provenance='captura XYZ + rayos; intervalo ≤0,30 m',shadow_only=True,
            calibrated=True,localized=snap['state']=='active',epoch=epoch,stamp=self.stamp,
            pose_stamp=self.result.get('pose_stamp'),places=[],
            reason=reason or snap['reason'],cells_total=snap['cells_total'],map=snap,motor_authority='none',free_space='unknown')

    def status(self):
        return dict(self.result)
