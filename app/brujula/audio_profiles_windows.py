"""Per-process audio repair for the explicitly selected owner of local VRChat."""
import json,time,uuid
from .audio_profiles import validate,plan,apply_routes,quiet_obs_monitor
from .gfn_audio_windows import WindowsRouteInspector,endpoint_id,can_render
from .game_target import GAME_PATH,VRCHAT_PATH,MODE

def repair(profile,headset):
    spec=validate(profile,headset)
    if spec['mode']!=MODE:raise RuntimeError('Reinicia la cabina con el destino seleccionado')
    if MODE=='vrchat-local':
        from .local_audio_windows import repair as local_repair
        return local_repair(headset)
    i=WindowsRouteInspector('',16000,monitor_only=True)
    try:
        endpoints=[{'id':d.id.lower(),'name':d.FriendlyName,'flow':i.utilities.GetEndpointDataFlow(d.id,1)} for d in i.utilities.GetAllDevices(device_state=1)]
        processes={}
        for p in i.psutil.process_iter(['exe','create_time']):
            try:
                exe=(p.info['exe'] or '').casefold()
                if exe in (str(GAME_PATH).casefold(),str(VRCHAT_PATH).casefold()):processes[p.pid]=(exe,p.info['create_time'])
            except i.psutil.Error:pass
        _,sessions=i.inventory()
        own=[pid for pid,(exe,_) in processes.items() if exe==str(GAME_PATH).casefold() and (MODE=='vrchat-local' or any(s['pid']==pid for s in sessions))]
        steam=[pid for pid,(exe,_) in processes.items() if exe==str(VRCHAT_PATH).casefold()]
        if len(steam)>1:raise RuntimeError('Hay varias instancias de VRChat local; no elegí una cuenta por suposición')
        route=plan(profile,headset,endpoints,own,steam if MODE=='gfn' else ())
        moving={a[0] for a in route['actions']}
        # OBS's loopback/monitor session can occupy the dedicated render endpoint.
        # Muting that one output leaves its input devices and recording graph intact.
        monitors=[];births={}
        for d in i.utilities.GetAllDevices(device_state=1):
            if d.id.lower()!=route['target']:continue
            se=d.AudioSessionManager.GetSessionEnumerator()
            for n in range(se.GetCount()):
                session=i.session_type(se.GetSession(n).QueryInterface(i.session_iid))
                if session.State!=1 or not session.ProcessId:continue
                pid=session.ProcessId
                try:
                    p=i.psutil.Process(pid)
                    if p.exe().replace('\\','/').casefold()!='c:/program files/obs-studio/bin/64bit/obs64.exe':continue
                    births[pid]=p.create_time()
                    monitors.append(dict(pid=pid,endpoint=d.id.lower(),muted=bool(session.SimpleAudioVolume.GetMute()),volume=session.SimpleAudioVolume))
                except i.psutil.Error:continue
        def monitor_valid(pid):
            try:return i.psutil.Process(pid).create_time()==births.get(pid)
            except i.psutil.Error:return False
        if monitors:
            (i.root/('monitor-'+uuid.uuid4().hex+'.json')).write_text(json.dumps({'time':time.time(),'before':[{k:v for k,v in row.items() if k!='volume'} for row in monitors]}),encoding='utf8')
        quiet_obs_monitor(monitors,route['target'],lambda pid:i.psutil.Process(pid).exe(),monitor_valid)
        _,sessions=i.inventory()
        foreign=[s for s in sessions if can_render(s) and s['endpoint']==route['target'] and s['pid'] not in moving and s['pid']!=0 and not i.helper(s['pid'])]
        if foreign:raise RuntimeError('Otra aplicación sigue en la salida de Briana. Cierra la sesión anterior antes de cambiar de perfil')
        def valid(pid):
            try:
                p=i.psutil.Process(pid)
                return processes.get(pid)==(p.exe().casefold(),p.create_time())
            except i.psutil.Error:return False
        dest=i.root/('profile-'+uuid.uuid4().hex+'.json')
        before=[{'pid':pid,'flow':flow,'roles':[i.policy.get(pid,flow,r) for r in range(3)]} for pid,flow,_ in route['actions']]
        record={'time':time.time(),'profile':profile,'headset':route['headset'],'before':before,'applied':False}
        dest.write_text(json.dumps(record,indent=2),encoding='utf8')
        try:
            result=apply_routes(i.policy,route['actions'],valid,endpoint_id)
            record.update(result,applied=True)
        finally:dest.write_text(json.dumps(record,indent=2),encoding='utf8')
        # OS preferences and active sessions are distinct; do not call a stale
        # device stream repaired just because its next-open preference changed.
        live=False
        for _ in range(10):
            _,current=i.inventory()
            own_live=[s for s in current if s['pid'] in own]
            foreign=[s for s in current if can_render(s) and s['endpoint']==route['target'] and s['pid'] not in own and s['pid']!=0 and not i.helper(s['pid'])]
            live=bool(own_live) and all(s['endpoint']==route['target'] for s in own_live) and not foreign
            if live:break
            time.sleep(.35)
        wrong_mic=[]
        for d in i.utilities.GetAllDevices(device_state=1):
            if i.utilities.GetEndpointDataFlow(d.id,1)!=1:continue
            se=d.AudioSessionManager.GetSessionEnumerator()
            for n in range(se.GetCount()):
                s=i.session_type(se.GetSession(n).QueryInterface(i.session_iid))
                if s.State==1 and s.ProcessId in own and d.id.lower()!=route['microphone']:wrong_mic.append(d.FriendlyName)
        detail='Rutas de '+('Steam' if MODE=='vrchat-local' else 'GFN')+' configuradas; voz por CABLE y escucha aislada'
        if route['headset']:detail+='; tu Steam usa '+('Virtual Desktop' if route['headset']=='virtual_desktop' else 'Meta Link')
        if foreign:detail+=' · Otra aplicación comparte la salida aislada; no se mezcla su audio'
        elif not live:detail+=' · El juego aún usa la salida anterior: reabre su audio o reinicia VRChat'
        if wrong_mic:detail+=' · En VRChat selecciona micrófono Predeterminado o CABLE Output'
        return {'state':'checked' if live and not wrong_mic else 'partial','detail':detail,'heard':False,'live_playback':live,'microphone_conflict':bool(wrong_mic),'changed':record['changed'],'profile':profile,'headset':route['headset']}
    finally:i.close()

if __name__=='__main__':
    import sys
    try:
        args=json.loads(sys.stdin.read());result=repair(args['profile'],args.get('headset','auto'))
    except (ValueError,RuntimeError) as e:result={'state':'blocked','detail':str(e),'heard':False}
    except Exception as e:result={'state':'error','detail':'No pude comprobar el perfil: '+type(e).__name__,'heard':False}
    print(json.dumps(result,ensure_ascii=True))
