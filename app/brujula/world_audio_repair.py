"""Explicit button repair: only isolated GFN routes, with per-change rollback.

Never modifies VRChat local, device defaults, gains, OBS, or a full mixer XML.
Reopening the app's input/output streams is owned by ConversationPanel.
"""
import json,time,uuid
from pathlib import Path
from .gfn_audio_windows import WindowsRouteInspector,endpoint_id

# Only the established isolated GFN chain. Never touch gains, B1, Quest,
# hardware output devices, defaults or other VBAN streams.
GFN_MIX = {'vban.Enable':1, 'vban.InStream[0].Name':'GFN_Briana',
    'vban.InStream[0].IP':'127.0.0.1', 'vban.InStream[0].Route':2,
    'Strip[2].B2':1, 'Strip[2].Mute':0, 'Strip[2].A1':0,
    'Strip[2].A2':0, 'Strip[2].A3':0, 'Strip[1].B2':0,
    'Bus[4].Mute':0, 'vban.InStream[0].On':1}

def mixer_transaction(vm, root, wait=time.sleep):
    def read(k):
        vm.d.VBVMR_IsParametersDirty()
        return vm.string(k) if isinstance(GFN_MIX[k],str) else vm.get(k)
    before={k:read(k) for k in GFN_MIX}
    if any(not isinstance(v,(int,float,str)) for v in before.values()):
        raise RuntimeError('No se puede leer Voicemeeter')
    changed=[]
    path=root/('mixer-repair-'+uuid.uuid4().hex+'.json')
    record={'time':time.time(),'before':before,'target':GFN_MIX,'applied':False}
    path.write_text(json.dumps(record),encoding='utf8')
    try:
        for k,target in GFN_MIX.items():
            if read(k)!=before[k]:raise RuntimeError('La mezcla cambió durante la reparación')
            if before[k]!=target:
                changed.append(k);vm.set(k,target);wait(.06)
        if any(read(k)!=v for k,v in GFN_MIX.items()):
            raise RuntimeError('Voicemeeter no confirmó la restauración')
        record['applied']=True
    except Exception:
        for k in reversed(changed):
            if read(k)==GFN_MIX[k]:vm.set(k,before[k])
        raise
    finally:
        record['changed']=changed
        path.write_text(json.dumps(record),encoding='utf8')
    return changed

def route_transaction(policy,pid,flow,target,valid):
    before=[policy.get(pid,flow,r) for r in range(3)];changed=[]
    if not all(isinstance(x,str) for x in before):raise RuntimeError('Ruta no legible')
    try:
        for role,old in enumerate(before):
            if not valid() or policy.get(pid,flow,role)!=old:raise RuntimeError('La ruta cambió durante la reparación')
            if endpoint_id(old)!=target:
                policy.set(pid,flow,role,target);changed.append(role)
        if not valid() or any(endpoint_id(policy.get(pid,flow,r))!=target for r in range(3)):raise RuntimeError('Ruta no confirmada')
    except Exception:
        for role in changed:
            if valid() and endpoint_id(policy.get(pid,flow,role))==target:
                policy.set(pid,flow,role,endpoint_id(before[role]) or '')
        raise
    return len(changed)

def repair(input_key,output_key):
    inspector=WindowsRouteInspector(input_key,16000,monitor_only=True)
    try:
        # Snapshot may repair validated GFN playback -> VAIO3 using its own
        # established backup/rollback routine. No default-output fallback.
        state=inspector.snapshot();notes=[];capture_changes=0
        if state.get('foreign'):
            return {'state':'blocked','detail':'Otra aplicación usa VAIO3. Ciérrala o cambia su salida antes de restaurar GFN.','heard':False}
        if not state.get('target'):raise RuntimeError('No aparece VAIO3')
        if not inspector.vm:raise RuntimeError('Voicemeeter no responde; abre Voicemeeter y vuelve a pulsar')
        if not state.get('gfn_active'):notes.append('Abre una sesión de VRChat en GFN y vuelve a pulsar')
        if 'cable input' in output_key.lower():
            captures=[d.id.lower() for d in inspector.utilities.GetAllDevices(device_state=1)
                      if inspector.utilities.GetEndpointDataFlow(d.id,1)==1 and d.FriendlyName.lower().startswith('cable output (')]
            if len(captures)==1:
                for pid in {r['pid'] for r in state.get('gfn_sessions',[])}:
                    created=inspector.psutil.Process(pid).create_time()
                    before=[inspector.policy.get(pid,1,r) for r in range(3)]
                    record={'time':time.time(),'pid':pid,'created':created,'capture_before':before,'target':captures[0],'applied':False}
                    dest=inspector.root/('capture-repair-'+uuid.uuid4().hex+'.json')
                    dest.write_text(json.dumps(record),encoding='utf8')
                    try:
                        capture_changes+=route_transaction(inspector.policy,pid,1,captures[0],lambda:inspector.valid(pid,created))
                        record['applied']=True
                    finally:dest.write_text(json.dumps(record),encoding='utf8')
            else:raise RuntimeError('CABLE Output ausente o ambiguo')
        changed=mixer_transaction(inspector.vm,inspector.root)
        return {'detail':'; '.join(notes) or 'Rutas GFN y mezcla restauradas',
                'mixer_changed':changed,'capture_roles_changed':capture_changes,
                'heard':False,'state':'partial' if notes else 'checked'}
    finally:inspector.close()

def process(input_key,output_key):
    import subprocess,sys
    root=Path(__file__).resolve().parents[1]
    p=subprocess.run([sys.executable,'-B','-m','brujula.world_audio_repair'],input=json.dumps({'input':input_key,'output':output_key}),
        cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',timeout=55,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if p.returncode:raise RuntimeError('No pude comprobar las rutas GFN')
    return json.loads(p.stdout)

if __name__=='__main__':
    import sys
    try:
        args=json.loads(sys.stdin.read());result=repair(args['input'],args['output'])
        if result['state']!='blocked':
            from .desktop_audio_windows import restore_bridge
            result['bridge']=restore_bridge()
            if result['bridge']['state']!='ready':
                result['state']='partial'
                result['detail']+=' · '+result['bridge']['detail']
    except Exception as e:result={'state':'error','detail':'Restauración incompleta: '+(str(e) if isinstance(e,RuntimeError) else type(e).__name__),'heard':False}
    print(json.dumps(result,ensure_ascii=True))
