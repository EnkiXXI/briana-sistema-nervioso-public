"""Measured near-root collider support, never walkability or clear space."""
import math
from collections import deque
from .spatial_receiver import sensor_at,RANGES

def _ratio_interval(r):
    # (low, high) ratio of a row: visual rows carry their +-0.5/4095 quantisation; OSC rows min = max.
    ratio=r.get('ratio');lo=r.get('ratio_min',ratio);hi=r.get('ratio_max',ratio)
    if not all(type(v) in (int,float) and math.isfinite(v) for v in (ratio,lo,hi)):return None
    return lo,hi

def near_root(status,now,scale):
    r=sensor_at(status,'Floor',now);ratio=r.get('ratio');iv=_ratio_interval(r)
    if (r.get('state')!='hit' or type(scale) not in (int,float) or not math.isfinite(scale) or scale<=0
            or type(ratio) not in (int,float) or not math.isfinite(ratio) or not 0<=ratio<1 or iv is None):return None
    # 26803: BOTH ends of the quantised interval must lie in the band (a rounded distance is not support).
    if not (-.02<=iv[0]*RANGES['Floor']-.30 and iv[1]*RANGES['Floor']-.30<=.08):return None
    signed=ratio*RANGES['Floor']-.30
    # Small signed tolerance for the audited origin and quantized packet. Do
    # not change the public ground-clearance rule or interpret a miss as support.
    if not -.02<=signed<=.08:return None
    return dict(stamp=r['stamp'],signed_local=signed,scale=scale)

def footprint_near(status,now,scale):
    if near_root(status,now,scale) is None:return False
    ahead=sensor_at(status,'AheadFloor',now);distance=ahead.get('distance_max')
    return bool(ahead.get('state')=='hit' and type(distance) in (int,float)
                and math.isfinite(distance) and 0<=distance<=2.5*scale)

def separated_below(status,now):
    """Positive fresh distance, never unknown/miss/future or penetration."""
    r=sensor_at(status,'Floor',now);ratio=r.get('ratio');iv=_ratio_interval(r)
    return bool(r.get('state')=='hit' and type(ratio) in (int,float)
                and math.isfinite(ratio) and 0<=ratio<1 and iv is not None
                and iv[0]*RANGES['Floor']-.30>.08)          # 26803: the LOW end must already be separated

class SurfaceSupport:
    def __init__(self):
        self.rows=deque(maxlen=128);self.source=None;self.scale=None;self.last_good=None
        self.status={'ready':False,'reason':'sin observación de apoyo'}
    def reset(self,reason):
        self.rows.clear();self.last_good=None;self.status={'ready':False,'reason':reason}
    def observe(self,now,sample,spatial,driver,axes,source):
        if source!=self.source:
            self.source=source;self.scale=None;self.reset('fuente cambiada')
        if sample is None or not 0<=now-sample[0]<=.4:
            self.reset('Pose ausente o vencida');return self.status
        stamp,y,pitch,scale=sample[:4]
        if self.scale is not None and abs(scale-self.scale)>.01:self.reset('escala cambiada')
        self.scale=scale
        report=(driver or {}).get('reported_at')
        neutral=bool(driver and driver.get('state')=='ready' and driver.get('neutral') is True
            # Driver reports every >.25 s on a .02 s loop (~.26 s).
            # Allow one cadence plus bounded scheduling/IPC delay, not an
            # indefinitely remembered neutral command.
            and type(report) in (int,float) and math.isfinite(report) and 0<=now-report<=.4
            and axes is not None and len(axes)==3 and all(type(v) in (int,float) and math.isfinite(v) and abs(v)<.001 for v in axes))
        if not neutral:self.reset('mando no confirmado en neutro');return self.status
        near=near_root(spatial,now,scale)
        if not footprint_near(spatial,now,scale):near=None
        if near is None:
            if self.last_good is None or now-self.last_good>.3:self.reset('sin impacto inferior próximo reciente')
            return dict(self.status,ready=False,reason='esperando impacto inferior actual')
        if self.last_good is not None and now-self.last_good>.3:self.reset('interrupción de observaciones')
        if not self.rows or (stamp>self.rows[-1][0] and near['stamp']>self.rows[-1][1]):
            self.rows.append((stamp,near['stamp'],y));self.last_good=now
        if self.last_good is None or now-self.last_good>.3:
            self.reset('muestras repetidas');return self.status
        while self.rows and now-min(self.rows[0][:2])>5.35:self.rows.popleft()
        span=min(self.rows[-1][0]-self.rows[0][0],self.rows[-1][1]-self.rows[0][1]) if self.rows else 0.
        stable=bool(self.rows and max(r[2] for r in self.rows)-min(r[2] for r in self.rows)<=.06)
        ready=len(self.rows)>=30 and span>=5. and stable
        self.status=dict(ready=ready,stamp=now,reason='apoyo próximo estable observado; superficie no clasificada' if ready else 'comprobando apoyo en neutro',
                         samples=len(self.rows),span_s=round(span,3),stable_y=stable)
        return self.status
