"""Two application paths, two audio routes, process-only listening.

Original Steam client retains the headset. Only the official companion copy
may be routed to VAIO3. Same-path per-PID endpoint routing is rejected.
"""
import json,os,time,uuid
from pathlib import Path
from .local_audio import validate_desktop,assess

def verify_binding(inspector,row):
    """Cheap fresh identity guard, safe on the PCM path; no process inventory."""
    from . import native
    from .game_target import VRCHAT_COMPANION_PATH
    native.verify_target(row)
    result=validate_desktop(row,inspector.psutil.Process(row['pid']).cmdline())
    if Path(row['exe'])!=VRCHAT_COMPANION_PATH:raise ValueError('No es el cliente plano separado')
    return result

def binding(inspector,row=None):
    from .window_target import selected
    from . import native
    row=row or selected()
    if row is None:raise ValueError('Elige y abre la ventana plana de Briana en Acompañar')
    native.verify_target(row)
    result=validate_desktop(row,inspector.psutil.Process(row['pid']).cmdline())
    from .game_target import VRCHAT_COMPANION_PATH
    if Path(row['exe'])!=VRCHAT_COMPANION_PATH:
        raise ValueError('Abre Briana - VRChat Plano, el cliente de audio separado, y elige su ventana. Windows mezcla las preferencias de dos clientes en la misma ruta')
    owners=[]
    for p in inspector.psutil.process_iter(['exe']):
        try:
            if (p.info['exe'] or '').casefold()==str(VRCHAT_COMPANION_PATH).casefold():owners.append(p.pid)
        except inspector.psutil.Error:pass
    if owners!=[row['pid']]:raise ValueError('Hay más de un cliente en la ruta separada: elige un único cliente de Briana')
    return result

def inventory(inspector):
    rows=[]
    for d in inspector.utilities.GetAllDevices(device_state=1):
        flow=inspector.utilities.GetEndpointDataFlow(d.id,1)
        se=d.AudioSessionManager.GetSessionEnumerator()
        for n in range(se.GetCount()):
            s=inspector.session_type(se.GetSession(n).QueryInterface(inspector.session_iid))
            if not s.ProcessId or s.State!=1:continue
            rows.append(dict(pid=s.ProcessId,flow=flow,endpoint=d.id.lower(),device=d.FriendlyName,
                state=s.State,muted=bool(s.SimpleAudioVolume.GetMute()),session=s))
    return rows

def cable_pair(i):
    result={}
    for flow,prefix in ((0,'cable input ('),(1,'cable output (')):
        matches=[d for d in i.utilities.GetAllDevices(device_state=1)
            if i.utilities.GetEndpointDataFlow(d.id,1)==flow and d.FriendlyName.casefold().startswith(prefix)]
        if len(matches)!=1:raise ValueError('VB-CABLE ausente o ambiguo: no elegí un dispositivo predeterminado')
        result[flow]=(matches[0].id.lower(),matches[0].FriendlyName)
    return result

def private_output(i):
    matches=[d.id.lower() for d in i.utilities.GetAllDevices(device_state=1)
        if i.utilities.GetEndpointDataFlow(d.id,1)==0 and d.FriendlyName.casefold().startswith('voicemeeter vaio3 input (')]
    if len(matches)!=1:raise ValueError('Salida privada VAIO3 ausente o ambigua')
    return matches[0]

def route_selected(i,row,target):
    from .audio_profiles import apply_routes
    from .gfn_audio_windows import endpoint_id
    from .game_target import VRCHAT_PATH
    protected={}
    for p in i.psutil.process_iter(['exe','create_time']):
        try:
            if (p.info['exe'] or '').casefold()==str(VRCHAT_PATH).casefold():
                protected[p.pid]=(p.info['create_time'],[i.policy.get(p.pid,f,r) for f in (0,1) for r in range(3)])
        except i.psutil.Error:pass
    binding(i,row)  # unique executable checked once before the route transaction
    valid=lambda pid:pid==row['pid'] and verify_binding(i,row)==row
    result=apply_routes(i.policy,[(row['pid'],0,target)],valid,endpoint_id)
    # No shared executable, recording defaults, mixer or user's preferences.
    for pid,(birth,previous) in protected.items():
        try:
            if i.psutil.Process(pid).create_time()==birth and [i.policy.get(pid,f,r) for f in (0,1) for r in range(3)]!=previous:
                raise RuntimeError('La ruta protegida cambió durante la reparación; verificación incompleta')
        except i.psutil.NoSuchProcess:pass
    return result

def write_desktop_mic(name,root):
    import winreg
    value='VRC_INPUT_MIC_DEVICE_NAME_Desktop_h2596021377'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\VRChat\VRChat',0,winreg.KEY_READ|winreg.KEY_SET_VALUE) as key:
        try:old,kind=winreg.QueryValueEx(key,value)
        except FileNotFoundError:old,kind=None,winreg.REG_BINARY
        target=(name+'\0').encode('utf8') if kind==winreg.REG_BINARY else name
        if old!=target:
            dest=root/('desktop-mic-'+uuid.uuid4().hex+'.json')
            dest.write_text(json.dumps(dict(value=value,before=old.hex() if isinstance(old,bytes) else old,
                kind=kind,after=name,time=time.time())),encoding='utf8')
            winreg.SetValueEx(key,value,0,kind,target)
        if winreg.QueryValueEx(key,value)[0]!=target:raise RuntimeError('No se guardó el micrófono del modo plano')

def check(i,row=None,repair_route=False):
    row=row or binding(i);pair=cable_pair(i);rows=inventory(i)
    if binding(i,row)!=row:raise RuntimeError('Cambió la instancia de audio seleccionada')
    target=private_output(i)
    if repair_route and any(r['pid']==row['pid'] and r['flow']==0 and r['endpoint']!=target for r in rows):
        route_selected(i,row,target);rows=inventory(i)
    result=assess(rows,row['pid'],pair[1][0],target)
    result.update(pid=row['pid'],birth=row['birth'],capture='process-loopback',mix_changed=False,
        original_app_routes_changed=False,source='solo la instancia seleccionada',microphone=pair[1][1])
    return result

def repair(headset='auto'):
    from .gfn_audio_windows import WindowsRouteInspector
    i=WindowsRouteInspector('',16000,monitor_only=True)
    try:
        row=binding(i);pair=cable_pair(i);root=i.root
        before=inventory(i)
        record=dict(time=time.time(),binding=row,before=[{k:v for k,v in r.items() if k!='session'} for r in before],
            defaults_changed=False,mixer_changed=False,original_app_routes_changed=False)
        dest=root/('local-audio-'+uuid.uuid4().hex+'.json')
        dest.write_text(json.dumps(record,indent=2),encoding='utf8')
        try:
            write_desktop_mic(pair[1][1],root)
            record['route']=route_selected(i,row,private_output(i))
            # Session mute would also silence process-loopback. Only unmute our
            # verified companion on the private bus, never the headset/client.
            for r in inventory(i):
                if r['pid']==row['pid'] and r['flow']==0 and r['endpoint']==private_output(i) and r['muted']:
                    r['session'].SimpleAudioVolume.SetMute(0,None)
            result=check(i,row)
            if not result['microphone_verified']:
                from .local_mic_ui import repair as repair_mic
                try:record['microphone_ui']=repair_mic(row,lambda:check(i,row)['microphone_verified'])
                except (RuntimeError,ValueError,OSError) as e:record['microphone_ui_error']=str(e)
            result=check(i,row)
            if not result['microphone_verified']:
                result['detail']+=' · '+record.get('microphone_ui_error','Reabre Audio → Cambiar dispositivo → CABLE Output')
            result['profile']='steam_pcvr';record['result']=result
            return result
        finally:dest.write_text(json.dumps(record,indent=2),encoding='utf8')
    finally:i.close()
