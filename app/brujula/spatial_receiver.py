"""Opt-in Steam-local OSC input for the audited SDK candidate.

26803 (briana-body/2): the SAME socket also receives the avatar's phase-sampled body packets
(SNA2_*_Packet -> body_link.BodyLink). The only UDP this module ever sends is the body lease /
transport request to VRChat's input port, from this Steam-local receiver, and only while the
engine confirms the authorised destination (process + window + avatar). GFN never builds it.

The session manifest pins a VRChat process and a deadline, not an arbitrary UDP
producer. Only that process's loopback sender port is accepted. Every avatar
change clears samples; an unexpected avatar disables this session. Missing,
duplicate, malformed, stale, or end-of-range packets never certify free space.
"""
import json
import math
import socket
import struct
import threading
import time
from .spatial_packet import decode_packet
from .body_link import BodyLink

RANGES={'Floor':50., 'Front':3., 'AheadFloor':4.,
        'FrontLeft':3., 'FrontRight':3., 'FrontLow':3., 'Ceiling':6.}
FORWARD_SENSORS=('Front','FrontLeft','FrontRight','FrontLow')
FRONT_STOP_DISTANCE=.8


def _string(data, pos):
    end=data.index(b'\0',pos)
    return data[pos:end].decode('utf8'),(end+4)//4*4


def parse(data, depth=0):
    if depth>4:raise ValueError('nested bundle')
    if data.startswith(b'#bundle\0'):
        if len(data)<16:raise ValueError('short bundle')
        pos=16;out=[]
        while pos<len(data):
            size=struct.unpack_from('>i',data,pos)[0];pos+=4
            if size<=0 or pos+size>len(data):raise ValueError('bundle size')
            out.extend(parse(data[pos:pos+size],depth+1));pos+=size
        return out
    address,pos=_string(data,0);tags,pos=_string(data,pos)
    if tags==',f':
        if pos+4!=len(data):raise ValueError('float size')
        return [(address,struct.unpack_from('>f',data,pos)[0])]
    if tags==',s':
        value,end=_string(data,pos)
        if end!=len(data):raise ValueError('string size')
        return [(address,value)]
    return []


class SpatialPackets:
    def __init__(self):self.clear()

    def clear(self):
        self.rows={};self.generation=0

    def ingest(self,name,value,stamp):
        if name not in RANGES or not math.isfinite(stamp):return False
        d=decode_packet(value)
        if d is None:return False
        previous=self.rows.get(name)
        if previous:
            dt=stamp-previous['stamp'];advance=(d['frame']-previous['frame'])%16
            if dt<0 or (dt<=.8 and not 0<advance<8):return False
        self.rows[name]=dict(d,stamp=stamp)
        return True

    def snapshot(self,now,scale):
        valid_scale=(type(scale) in (int,float) and math.isfinite(scale) and scale>0)
        out={}
        for name,r in self.rows.items():
            age=now-r['stamp']
            if not 0<=age<=.25:out[name]=dict(state='stale',age_s=age);continue
            if r['hit'] is not True or not valid_scale:
                out[name]=dict(state='unknown',age_s=age);continue
            # Pose scale is quantized to 1/16. Preserve the interval rather than
            # pretending that a rounded scale yields exact world distances.
            low=max(0.,scale-1/32);high=scale+1/32
            out[name]=dict(state='hit',stamp=r['stamp'],age_s=age,ratio=r['ratio'],
                          distance_min=r['ratio']*RANGES[name]*low,
                          distance_max=r['ratio']*RANGES[name]*high)
        return out


class SpatialReceiver:
    def __init__(self, manifest, shutdown):
        self.lock=threading.RLock();self.packets=SpatialPackets();self.state='disabled'
        self.shutdown=shutdown;self.config=None;self.thread=None;self.ports=set();self.last_ports=0.;self.body=None
        self.avatar_confirmed=False
        try:
            cfg=json.loads(manifest.read_text(encoding='utf8'))
            import psutil
            proc=psutil.Process(cfg['pid'])
            if abs(proc.create_time()-cfg['created'])>.01:raise ValueError('process replaced')
            if proc.exe().replace('\\','/').lower()!=cfg['exe'].lower():raise ValueError('wrong process')
            if not time.time()<cfg['until_unix']<=time.time()+7200:raise ValueError('session expired')
            self.config=cfg;self.proc=proc;self.state='starting'
            from .game_target import SOURCE_KIND
            self.body=BodyLink(mode_ok=lambda:SOURCE_KIND=='vrchat')
            self.osc_target=('127.0.0.1',int(cfg.get('osc_in_port',9000)))
            self.thread=threading.Thread(target=self._run,daemon=True);self.thread.start()
        except FileNotFoundError:pass
        except Exception as exc:self.state='disabled: '+type(exc).__name__

    def _run(self):
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        out=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)        # lease/request only (ephemeral port)
        try:
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            sock.bind(('127.0.0.1',9001));sock.settimeout(.1)
            self.state='waiting'
            while not self.shutdown.is_set() and time.time()<self.config['until_unix']:
                now=time.monotonic()
                if now-self.last_ports>1.:
                    self.last_ports=now
                    self.ports={c.laddr.port for c in self.proc.net_connections(kind='udp') if c.laddr}
                try:data,peer=sock.recvfrom(16384)
                except socket.timeout:
                    self._body_tick(out,time.monotonic());continue
                now=time.monotonic()
                if peer[0]!='127.0.0.1' or peer[1] not in self.ports:continue
                try:messages=parse(data)
                except (ValueError,UnicodeError,struct.error):continue
                with self.lock:
                    for address,value in messages:
                        if address=='/avatar/change':
                            self.packets.clear();self.body.clear('cambio de avatar');self.avatar_confirmed=False
                            if value!=self.config['avatar_id']:
                                self.state='avatar changed';return
                            self.avatar_confirmed=True          # 26803: current avatar proven in THIS session
                            continue
                        if address.startswith('/avatar/parameters/SNA2_') and address.endswith('_Packet'):
                            self.body.ingest(address[len('/avatar/parameters/'):],value,now);continue
                        prefix='/avatar/parameters/SNA_Space_'
                        if not address.startswith(prefix) or not address.endswith('_Packet'):continue
                        name=address[len(prefix):-len('_Packet')]
                        if self.packets.ingest(name,value,now):self.state='receiving'
                self._body_tick(out,now)
            self.state='expired'
        except Exception as exc:self.state='unavailable: '+type(exc).__name__
        finally:
            sock.close();out.close()
            with self.lock:self.packets.clear()
            if self.body is not None:self.body.clear('receptor detenido')

    def _body_tick(self,out,now):
        """Spatial freshness for the full-mask rule, then any due lease/request (BodyLink decides)."""
        with self.lock:
            rows=self.packets.rows
            self.body.spatial_fresh=bool(len(rows)==len(RANGES) and all(0<=now-r['stamp']<=.25 for r in rows.values()))
        # 26803: the destination port must belong to the bound PID AT SEND TIME (not only per config).
        if now-self.last_ports>.2:
            self.last_ports=now
            self.ports={c.laddr.port for c in self.proc.net_connections(kind='udp') if c.laddr}
        if self.osc_target[1] not in self.ports:
            self.body.counts['port_not_owned']=self.body.counts.get('port_not_owned',0)+1;return
        self.body.send_due(out,self.osc_target,now)

    def status(self,now,scale):
        with self.lock:
            out=dict(state=self.state,sensors=self.packets.snapshot(now,scale),
                     note='local collider rays; no free-space inference')
            out['root_clearance']=ground_clearance(out,now,scale)
            return out


def front_veto(status,now,threshold=FRONT_STOP_DISTANCE):
    return any(near_sensor(status,name,now,threshold) for name in FORWARD_SENSORS)


def near_sensor(status,name,now,threshold):
    """Positive recent collider evidence only; absence never grants clearance."""
    r=sensor_at(status,name,now);distance=r.get('distance_min')
    return bool(r.get('state')=='hit' and type(distance) in (int,float)
                and math.isfinite(distance) and 0<=distance<threshold)


def ground_clearance(status,now,scale):
    """Root-to-surface interval, not walkability, sea level or a landing permit.

    The audited downward ray starts .30 scaled units above the root. A roof,
    table or branch can be the hit. The pose scale is quantized to 1/16.
    """
    r=sensor_at(status,'Floor',now);ratio=r.get('ratio')
    if (r.get('state')!='hit' or type(scale) not in (int,float)
            or not math.isfinite(scale) or scale<=0
            or type(ratio) not in (int,float) or not math.isfinite(ratio)
            or not 0<=ratio<1.-1e-5):
        return dict(state='unknown')
    lo=r.get('ratio_min',ratio);hi=r.get('ratio_max',ratio)          # 26803: visual rows carry +-0.5/4095
    low=lo*RANGES['Floor']-.30;high=hi*RANGES['Floor']-.30
    if low<0:return dict(state='unknown',reason='surface above root')
    return dict(state='measured',minimum=low*max(0.,scale-1/32),
                maximum=high*(scale+1/32),age_s=r['age_s'],
                note='collider below root; not proof of walkable ground')


def sensor_at(status,name,now):
    """Re-age a cached control-thread snapshot at the consumer's actual time."""
    r=dict((status or {}).get('sensors',{}).get(name,{}) or {})
    stamp=r.get('stamp')
    if type(stamp) not in (int,float) or not math.isfinite(stamp):
        return dict(state='unknown',reason='sin sello de recepción')
    age=now-stamp;r['age_s']=age
    if not 0<=age<=.25:r['state']='stale'
    return r
