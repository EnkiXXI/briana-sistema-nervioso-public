"""Recover the explicit local-native profile; never route the user's VR client.

Runs outside Qt, with its own STA/UIA context. No credentials or API voice calls.
"""
import ctypes as C,json,os,re,subprocess,sys,time,uuid
from pathlib import Path
from .native_voice import atomic,folder,load,normalized,root_path,same_binding,select_source,formats_aligned

def owned_worker(p,lease,base):
    try:
        instance=lease['instance']
        if not re.fullmatch('[a-f0-9]{32}',instance):return False
        args=p.cmdline();descriptor=base/('binding-'+instance+'.json')
        return p.create_time()==lease['birth'] and 'brujula.native_voice_worker' in args and any(normalized(a)==normalized(descriptor) for a in args) and normalized(p.cwd())==normalized(root_path())
    except Exception:return False
def read_json(path):
    try:return json.loads(Path(path).read_text(encoding='utf8'))
    except (OSError,ValueError):return {}
def stop_worker(base):
    import psutil
    lease=read_json(base/'runtime.json')
    if not lease:return False
    try:p=psutil.Process(lease['pid'])
    except (psutil.NoSuchProcess,KeyError):return False
    if not owned_worker(p,lease,base):return False  # PID recycled: never stop its new owner.
    (base/('stop-'+lease['instance']+'.request')).write_text('explicit audio stop',encoding='utf8')
    try:p.wait(timeout=3)
    except psutil.TimeoutExpired:
        if not owned_worker(p,lease,base):raise RuntimeError('El puente cambió durante su parada')
        p.terminate()
        try:p.wait(timeout=2)
        except psutil.TimeoutExpired:raise RuntimeError('El puente anterior no terminó; no inicié otro')
    return True
def stop_legacy():return False

def source_identity(source,spec):
    import psutil
    p=psutil.Process(source['pid']);args=p.cmdline()
    if '-logFile' not in args:raise ValueError('El cliente plano no expone su log propio; no inferí la cuenta')
    path=Path(args[args.index('-logFile')+1])
    if path.stat().st_mtime<source['birth']:raise ValueError('El log del cliente es anterior a su inicio')
    with path.open('rb') as f:
        f.seek(max(0,path.stat().st_size-2_000_000));text=f.read().decode('utf8',errors='replace')
    auth=re.findall(r'User Authenticated:\s*(.*?)\s*\(',text)
    local=re.findall(r'Initialized PlayerAPI "([^"]+)" is local',text)
    if not auth or not local or auth[-1]!=spec['local_name'] or local[-1]!=spec['local_name']:
        raise ValueError('La cuenta local no coincide con la Briana guardada; no cambié su audio')
def ensure_worker(base,source,app,pair):
    import psutil
    lease=read_json(base/'runtime.json')
    if lease:
        try:p=psutil.Process(lease['pid'])
        except (psutil.NoSuchProcess,KeyError):p=None
        if p and owned_worker(p,lease,base):
            metrics=read_json(base/('metrics-'+lease['instance']+'.json'))
            descriptor=read_json(base/('binding-'+lease['instance']+'.json'))
            same_pair=all(descriptor.get(k)==v for k,v in dict(render_id=pair[0]['id'],capture_id=pair[1]['id'],render_name=pair[0]['name'],capture_name=pair[1]['name']).items())
            if same_pair and same_binding(lease.get('source',{}),source) and lease.get('app')==app and metrics.get('status')=='running' and 0<=time.time()-metrics.get('updated',0)<4:
                return dict(reused=True,pid=p.pid,instance=lease['instance'])
            stop_worker(base)
        # A recycled PID is not the old worker. The worker mutex still prevents
        # duplicating an unindexed sender; never terminate this unrelated owner.
    stop_legacy()
    instance=uuid.uuid4().hex;descriptor=base/('binding-'+instance+'.json')
    cfg=dict(instance=instance,source=source,app=app,profile=load()['profile'],render_name=pair[0]['name'],capture_name=pair[1]['name'],render_id=pair[0]['id'],capture_id=pair[1]['id'])
    atomic(descriptor,cfg)
    with (base/'worker.out.log').open('ab') as out,(base/'worker.err.log').open('ab') as err:
        process=subprocess.Popen([sys.executable,'-u','-m','brujula.native_voice_worker',str(descriptor)],cwd=root_path(),stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
    end=time.monotonic()+7;metrics={}
    while time.monotonic()<end:
        metrics=read_json(base/('metrics-'+instance+'.json'))
        if metrics.get('status')=='running':
            record=dict(instance=instance,pid=metrics['pid'],birth=metrics['birth'],source=source,app=app,launcher_pid=process.pid)
            atomic(base/'runtime.json',record);return dict(reused=False,pid=metrics['pid'],instance=instance)
        if metrics.get('status')=='error':raise RuntimeError(metrics.get('error','El puente no abrió'))
        time.sleep(.1)
    (base/('stop-'+instance+'.request')).write_text('startup unconfirmed',encoding='utf8')
    raise RuntimeError('El nuevo puente no confirmó audio abierto; no se declaró listo')
def pair_from(inspector):
    pair={}
    for flow in (0,1):
        matches=[dict(id=d.id.lower(),name=d.FriendlyName) for d in inspector.utilities.GetAllDevices(device_state=1)
                 if inspector.utilities.GetEndpointDataFlow(d.id,1)==flow and d.FriendlyName.endswith('(Steam Streaming Microphone)')]
        if len(matches)!=1:raise ValueError('No aparece un par virtual Steam único; no elegí tu micrófono del visor')
        pair[flow]=matches[0]
    return pair

def confirm_call_routes(rows,allowed,pair):
    active=[r for r in rows if r['pid'] in allowed]
    captures=[r for r in active if r['flow']==1]
    outputs=[r for r in active if r['flow']==0]
    if (len(captures)!=1 or captures[0]['endpoint']!=pair[1]['id'] or captures[0]['muted']
            or len(outputs)!=1 or not outputs[0]['device'].startswith('CABLE Input (') or outputs[0]['muted']):
        raise RuntimeError('Llamada activa sin rutas/micrófono confirmados o silenciada; no cambié Ajustes ni abrí micrófonos. Corrige o termina la llamada y pulsa recuperar.')
    return active

def default_endpoints(i):
    enumerator=i.utilities.GetDeviceEnumerator()
    return {str(flow)+':'+str(role):enumerator.GetDefaultAudioEndpoint(flow,role).GetId().lower()
        for flow in (0,1) for role in range(3)}

def rebind_active(i,ui,source,pair,render,capture,protected,cancel,formats=None):
    """Explicit recovery of an already-live call: never settings, focus or unmute."""
    import psutil
    from .local_audio_windows import inventory
    from .native_voice_format import Formats
    formats=formats or Formats();defaults_before=default_endpoints(i)
    if not formats_aligned(render['device'],capture['device']) or not formats_aligned(render['mix'],capture['mix']):
        raise RuntimeError('Llamada activa con formatos distintos; no la reinicié. Termínala antes de recuperar formatos.')
    allowed={ui.app['pid']}|{p.pid for p in psutil.Process(ui.app['pid']).children(recursive=True)}
    confirm_call_routes(inventory(i),allowed,pair)
    if cancel.exists() or not ui.task_current() or not ui.active():raise RuntimeError('La llamada cambió; no reconecté a ciegas')
    worker=ensure_worker(folder(),source,ui.app,pair)
    if cancel.exists() or not ui.task_current() or not ui.active():raise RuntimeError('La llamada cambió durante el enlace; no la reabrí')
    confirm_call_routes(inventory(i),allowed,pair)
    from . import native
    native.verify_target(source);source_identity(source,load())
    unchanged=all(psutil.Process(p['pid']).create_time()==p['birth'] and [i.policy.get(p['pid'],f,r) for f in (0,1) for r in range(3)]==p['routes'] for p in protected)
    if not unchanged:raise RuntimeError('La ruta protegida cambió; enlace sin cierre verificado')
    render_after=formats.read(pair[0]['id']);capture_after=formats.read(pair[1]['id'])
    aligned=formats_aligned(render_after['device'],capture_after['device']) and formats_aligned(render_after['mix'],capture_after['mix'])
    defaults_after=default_endpoints(i);defaults_changed=defaults_before!=defaults_after
    call_preserved=ui.task_current() and ui.active()
    if not aligned or defaults_changed or not call_preserved:raise RuntimeError('Estado de audio cambió durante la verificación; no declaro recuperación completa')
    result=dict(state='ready',detail='Llamada nativa conservada · puente vinculado al VRChat actual · timbre no modificado ni verificado en Ajustes.',
        heard=False,recognition_verified=False,source_pid=source['pid'],source_birth=source['birth'],worker=worker,
        call_active=call_preserved,call_preserved=call_preserved,settings_opened=False,voice_selection_verified=False,
        format_aligned=aligned,format_changed=render_after!=render or capture_after!=capture,protected_routes_verified=bool(protected),
        headset_devices_unchanged=unchanged if protected else None,default_devices_changed=defaults_changed,
        default_endpoints_verified=True,audio_saved=False,updated=time.time())
    atomic(folder()/'last-recovery.json',result);return result
def avatar_voice(source):
    import psutil,urllib.request,socket
    from .instance_osc import input_port,packet
    p=psutil.Process(source['pid']);udp=[dict(pid=c.pid,ip=c.laddr.ip,port=c.laddr.port) for c in psutil.net_connections(kind='udp') if c.laddr]
    port=input_port(p.cmdline(),udp,p.pid);host=None
    for c in p.net_connections(kind='tcp'):
        if c.status!='LISTEN' or c.laddr.ip!='127.0.0.1':continue
        try:
            url='http://127.0.0.1:'+str(c.laddr.port)
            info=json.load(urllib.request.urlopen(url+'/?HOST_INFO',timeout=.6))
            if info.get('OSC_PORT')==port:host=url;break
        except Exception:pass
    if not host:raise RuntimeError('No se confirmó OSCQuery del cliente plano')
    def muted():return json.load(urllib.request.urlopen(host+'/avatar/parameters/MuteSelf',timeout=1))['VALUE'][0]
    if muted():
        # One deliberate desktop mic key press, only on the PID-owned port.
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.sendto(packet('Voice',1,True),('127.0.0.1',port));time.sleep(.08);sock.sendto(packet('Voice',0,True),('127.0.0.1',port))
        time.sleep(.15)
    if muted():raise RuntimeError('El avatar sigue silenciado: abre su micrófono y vuelve a recuperar')
    return port
def run(action):
    import psutil
    os.environ['BRIANA_GAME_TARGET']='vrchat-local'
    from .gfn_audio_windows import WindowsRouteInspector,endpoint_id
    from .native_voice_codex import CodexUI
    from .native_voice_format import Formats
    base=folder();base.mkdir(parents=True,exist_ok=True);cancel=base/'cancel.request'
    if action=='stop':
        cancel.write_text(str(time.time()),encoding='utf8');stopped=stop_worker(base)
        i=WindowsRouteInspector('',16000,monitor_only=True)
        try:
            ui=CodexUI(load())
            if ui.task_current() and ui.active():ui.stop()
        finally:i.close()
        return dict(state='stopped',detail='Voz Maple detenida · ningún micrófono API activado.',heard=False,bridge_stopped=stopped)
    if action!='recover':raise ValueError('Acción desconocida')
    if cancel.exists():cancel.unlink()
    # A second click cannot run concurrent UI or format mutations.
    from .native import Mutex
    lock=Mutex('Local\\BrianaNativeVoiceRecovery');i=None;ui=None;configured=None
    try:
        spec=load();from . import native
        source=select_source(native.windows(all_targets=True),spec);native.verify_target(source);source_identity(source,spec)
        os.environ['BRIANA_SELECTED_WINDOW']=json.dumps(source)
        i=WindowsRouteInspector('',16000,monitor_only=True);pair=pair_from(i);defaults_before=default_endpoints(i)
        from .local_audio_windows import inventory,repair
        rows=inventory(i)
        protected=[]
        from .game_target import VRCHAT_PATH
        for p in psutil.process_iter(['exe','create_time']):
            try:
                if normalized(p.info['exe'] or '')==normalized(VRCHAT_PATH) and '--no-vr' not in p.cmdline():
                    protected.append(dict(pid=p.pid,birth=p.create_time(),routes=[i.policy.get(p.pid,f,r) for f in (0,1) for r in range(3)]))
            except psutil.Error:pass
        ui=CodexUI(spec,cancel.exists);ui.ensure_task()
        # A different application using the private microphone is not displaced.
        allowed={p.pid for p in psutil.Process(ui.app['pid']).children(recursive=True)}|{ui.app['pid']}
        if any(r['flow']==1 and r['endpoint']==pair[1]['id'] and r['pid'] not in allowed for r in rows):
            raise RuntimeError('Otra aplicación está usando el micrófono virtual Steam; no cambié su formato')
        formats=Formats();render=formats.read(pair[0]['id']);capture=formats.read(pair[1]['id'])
        mismatch=not formats_aligned(render['device'],capture['device']) or not formats_aligned(render['mix'],capture['mix'])
        if ui.active():return rebind_active(i,ui,source,pair,render,capture,protected,cancel,formats)
        capture_names=[d.FriendlyName for d in i.utilities.GetAllDevices(device_state=1) if i.utilities.GetEndpointDataFlow(d.id,1)==1]
        configured=ui.configure(capture_names,pair[1]['name'],force_reopen=mismatch)
        ui.guard();changed=formats.align(render,capture,base/('format-backup-'+uuid.uuid4().hex+'.json'))
        if cancel.exists():raise RuntimeError('Recuperación cancelada')
        source_result=repair()
        if source_result.get('state')!='checked':raise RuntimeError(source_result.get('detail','El VRChat plano no confirmó su audio'))
        native.verify_target(source);worker=ensure_worker(base,source,ui.app,pair)
        ui.start();time.sleep(.25);rows=inventory(i)
        allowed={p.pid for p in psutil.Process(ui.app['pid']).children(recursive=True)}|{ui.app['pid']}
        services={r['pid'] for r in rows if r['pid'] in allowed and psutil.Process(r['pid']).name().casefold()=='chatgpt.exe'}
        if len(services)!=1:raise RuntimeError('No encontré un único servicio de audio de Codex; no adiviné una ruta')
        audio_pid=next(iter(services));audio_birth=psutil.Process(audio_pid).create_time()
        cable=[d.id.lower() for d in i.utilities.GetAllDevices(device_state=1) if i.utilities.GetEndpointDataFlow(d.id,1)==0 and d.FriendlyName.startswith('CABLE Input (')]
        if len(cable)!=1:raise RuntimeError('CABLE Input ausente o ambiguo')
        before=[i.policy.get(audio_pid,0,r) for r in range(3)]
        atomic(base/('route-backup-'+uuid.uuid4().hex+'.json'),dict(pid=audio_pid,birth=audio_birth,before=before,target=cable[0]))
        from .audio_profiles import apply_routes
        apply_routes(i.policy,[(audio_pid,0,cable[0])],lambda pid:pid==audio_pid and psutil.Process(pid).create_time()==audio_birth,endpoint_id)
        deadline=time.monotonic()+4
        while time.monotonic()<deadline:
            rows=inventory(i);active=[r for r in rows if r['pid']==audio_pid]
            if any(r['flow']==0 and r['endpoint']==cable[0] for r in active) and any(r['flow']==1 and r['endpoint']==pair[1]['id'] for r in active):break
            time.sleep(.15)
        else:raise RuntimeError('Codex conserva un dispositivo anterior; llamada no verificada')
        for r in active:
            if r['muted']:r['session'].SimpleAudioVolume.SetMute(0,None)
        # Only remove session mute on the one protected VR client; never reroute it.
        if len(protected)==1:
            for r in rows:
                if r['pid']==protected[0]['pid'] and r['flow']==0 and r['muted']:r['session'].SimpleAudioVolume.SetMute(0,None)
        for p in protected:
            if psutil.Process(p['pid']).create_time()!=p['birth'] or [i.policy.get(p['pid'],f,r) for f in (0,1) for r in range(3)]!=p['routes']:
                raise RuntimeError('El cliente VR cambió durante la verificación; no se declara reparación completa')
        port=avatar_voice(source);ui.guard()
        defaults_changed=defaults_before!=default_endpoints(i)
        if defaults_changed:raise RuntimeError('Los dispositivos predeterminados cambiaron durante la recuperación; verificación incompleta')
        cursor_parked=ui.park_pointer()
        result=dict(state='ready',detail='Maple conectada · formatos estéreo 48 kHz alineados · cliente '+str(source['pid'])+' · llamada abierta.',heard=False,
                    source_pid=source['pid'],source_birth=source['birth'],format_aligned=True,format_changed=changed,worker=worker,
                    call_active=ui.active(),call_preserved=configured['call_preserved'],avatar_mic_open=True,osc_port=port,cursor_parked=cursor_parked,
                    headset_devices_unchanged=True if protected else None,protected_routes_verified=bool(protected),
                    default_devices_changed=defaults_changed,default_endpoints_verified=True,audio_saved=False,updated=time.time())
        atomic(base/'last-recovery.json',result);return result
    except Exception:
        if cancel.exists():
            stop_worker(base)
            if ui:
                ui.cancel=lambda:False
                if ui.task_current() and ui.active():ui.stop()
        raise
    finally:
        if i:i.close()
        lock.close()
if __name__=='__main__':
    try:result=run(sys.argv[1])
    except Exception as exc:
        # Keep a local stack trace, without audio or frame contents, so a
        # transient COM/UIA failure is diagnosable rather than just "KeyError".
        import traceback
        try:
            base=folder();base.mkdir(parents=True,exist_ok=True)
            (base/'last-error.txt').write_text(traceback.format_exc(),encoding='utf8')
        except OSError:pass
        result=dict(state='blocked',detail=str(exc) if isinstance(exc,(ValueError,RuntimeError)) else 'Recuperación nativa: '+type(exc).__name__,heard=False)
    print(json.dumps(result,ensure_ascii=True),flush=True)
