"""Process-bound local OSC transport. Never sends to a guessed/shared port."""
import math, socket, struct, time, threading
from collections import deque

FLOATS=('Vertical','Horizontal','LookHorizontal','LookVertical')
INTS=('Jump','Run')

def packet(address,value,integer=False):
    def string(s):
        b=s.encode()+b'\0';return b+b'\0'*((-len(b))%4)
    return string('/input/'+address)+string(',i' if integer else ',f')+struct.pack('>i' if integer else '>f',int(value) if integer else float(value))

def input_port(arguments,connections,pid):
    ports=[a.split('=',1)[1].split(':')[0] for a in arguments if a.startswith('--osc=')]
    if len(ports)>1:raise ValueError('Hay varias configuraciones OSC')
    try:port=int(ports[0]) if ports else 9000
    except ValueError:raise ValueError('Puerto OSC no válido')
    if not 1024<=port<=65535:raise ValueError('Puerto OSC fuera de rango')
    owners={r['pid'] for r in connections if r['port']==port and r['ip'] in ('127.0.0.1','0.0.0.0','::','::1')}
    if owners!={pid}:raise ValueError('Activa OSC en esta instancia; no se confirmó un puerto exclusivo de su PID')
    return port

def resolve(hwnd):
    from . import native as n
    import psutil
    if not n.valid(hwnd):raise ValueError('La instancia seleccionada cambió o está minimizada')
    identity=n.window_identity(hwnd)
    if not identity:raise ValueError('Proceso no verificable')
    pid,birth,exe=identity
    args=psutil.Process(pid).cmdline()
    rows=[{'pid':c.pid,'ip':c.laddr.ip,'port':c.laddr.port} for c in psutil.net_connections(kind='udp') if c.laddr]
    port=input_port(args,rows,pid)
    return {'pid':pid,'birth':birth,'exe':str(exe),'port':port,'hwnd':hwnd}

def release_verified(binding):
    """Neutral is safe only while the SAME process still owns the SAME port.

    Unlike capture, this must also work after minimization or HWND destruction.
    """
    import psutil
    p=psutil.Process(binding['pid'])
    if p.create_time()!=binding['birth'] or p.exe().casefold()!=binding['exe'].casefold():return False
    rows=[{'pid':c.pid,'ip':c.laddr.ip,'port':c.laddr.port} for c in psutil.net_connections(kind='udp') if c.laddr]
    return input_port(p.cmdline(),rows,p.pid)==binding['port']

def values(msg,allowed,jump):
    if allowed and (msg.get('buttons') or msg.get('dpad','none')!='none'):
        raise ValueError('Esta ruta OSC admite caminar, mirar y saltar; no simula botones de menús del mando')
    axes=msg['axes'] if allowed else (0.,0.,0.)
    return dict(Vertical=axes[0],Horizontal=msg.get('strafe',0.) if allowed else 0.,
                LookHorizontal=axes[1],LookVertical=-axes[2],Jump=int(jump),Run=int(allowed and abs(axes[0])>.75))

def worker(pipe,hwnd,parent_pid):
    from . import native as n
    from .control import packet_allowed,JumpLease,FlightLease,TravelLease
    import psutil
    sock=None;lock=None;binding=None;stop=threading.Event();guard={'ok':False,'stamp':0.}
    try:
        lock=n.Mutex('Local\\BrianaGFNVirtualPad')
        binding=resolve(hwnd);sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        def watch():
            while not stop.is_set():
                try:guard.update(ok=resolve(hwnd)==binding,stamp=time.monotonic())
                except Exception:guard.update(ok=False,stamp=time.monotonic())
                stop.wait(.4)
        threading.Thread(target=watch,daemon=True).start()
        pipe.send({'state':'ready','neutral':True,'isolated':True,'transport':'osc','target_pid':binding['pid'],'port':binding['port']})
        msg=None;seq=-1;last=0.;manual=None;jg=JumpLease();fg=FlightLease();tg=TravelLease()
        posture_pending=None;posture_receipt={};posture_seen=deque(maxlen=256)
        while psutil.pid_exists(parent_pid):
            if n.U.GetAsyncKeyState(0x77)&0x8000:raise RuntimeError('F8 · control liberado')
            for _ in range(64):
                if not pipe.poll():break
                m=pipe.recv()
                if m.get('kind')=='stop':return
                if m.get('kind')=='neutral':msg=None
                elif m.get('kind')=='posture':posture_pending=m
                elif m.get('kind')=='drive':
                    q=m.get('seq',-1)
                    if type(q)==int and q>seq:msg=m;seq=q
                    else:msg=None
            now=time.monotonic();verified=guard['ok'] and 0<=now-guard['stamp']<1.2 and n.valid(hwnd)
            if not verified and guard['stamp']:raise RuntimeError('Cambió la instancia o el puerto OSC; control detenido')
            if posture_pending is not None:
                m=posture_pending;posture_pending=None;key=m.get('request_id')
                if key not in posture_seen:
                    posture_seen.append(key)
                    posture_receipt=dict(request_id=key,state='rejected',effect_verified=False)
                    try:
                        if not (verified and 0<=now-m['stamp']<=.22 and now<m['until']
                                and 0<=now-m['evidence']<=.4 and 0<=now-m['ui']<=.7):
                            raise ValueError('Permiso de entrega caducado')
                        from .native_posture import manifest,validate_recipe,packet as pose_packet
                        rows=validate_recipe(m['pose'],m.get('variant'),manifest(binding))
                        if resolve(hwnd)!=binding:raise ValueError('Cambió el destino de postura')
                        delivered=time.monotonic()
                        if delivered>=m['until'] or delivered-m['stamp']>.22:
                            raise ValueError('La validación tardó demasiado; postura no enviada')
                        for name,value,kind in rows:sock.sendto(pose_packet(name,value,kind),('127.0.0.1',binding['port']))
                        posture_receipt.update(state='sent_unverified',pose=m['pose'],sent_at=time.monotonic())
                    except Exception as exc:posture_receipt['reason']=str(exc)[:200]
                    last=0.
            allowed=packet_allowed(msg,now,verified,verified,now-msg.get('evidence',0) if msg else 99,now-msg.get('ui',0) if msg else 99)
            allowed=tg.tick(msg,allowed,now);flight=fg.tick(msg,allowed,now)
            jump=jg.tick(bool(msg and msg.get('jump')),allowed,now) or flight
            v=values(msg,allowed,jump);active=any(v.values())
            # No packet, including neutral, may go to a recycled/unverified port.
            if verified:
                for key,value in v.items():sock.sendto(packet(key,value,key in INTS),('127.0.0.1',binding['port']))
            current=msg.get('manual_id') if allowed else None;changed=bool(current and current!=manual)
            if current:manual=current
            if now-last>.25 or changed:
                pipe.send(dict(state='ready',neutral=not active,axes=list(msg['axes']) if allowed else [0.,0.,0.],
                    strafe=v['Horizontal'],jump=bool(jump),buttons=[],dpad='none',focused=verified,isolated=verified,
                    manual_id=manual,reported_at=now,transport='osc',target_pid=binding['pid'],port=binding['port'],
                    flight_trace=dict(request_id=fg.key,pulses_emitted=fg.pulses,pulse_cap=fg.cap,started=fg.start,
                                      until=fg.until,closed=bool(fg.burned or now>=fg.until),effect_verified=False),
                    posture_receipt=dict(posture_receipt)))
                last=now
            time.sleep(.02)
    except Exception as exc:
        try:pipe.send({'state':'error','message':str(exc),'neutral':True,'transport':'osc'})
        except Exception:pass
    finally:
        stop.set()
        if sock and binding:
            try:
                if release_verified(binding):
                    for key in FLOATS+INTS:sock.sendto(packet(key,0,key in INTS),('127.0.0.1',binding['port']))
            except Exception:pass
            sock.close()
        if lock:lock.close()
        pipe.close()
