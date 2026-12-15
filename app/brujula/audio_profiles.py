"""Explicit ownership profiles; no device defaults or inferred account identity."""
import json, os, time
from pathlib import Path

MODES={'steam_quest':'vrchat-local','gfn_pcvr':'gfn','steam_pcvr':'vrchat-local'}
HEADSETS=('auto','virtual_desktop','meta_link')
LABELS={'steam_pcvr':'Dos VRChat locales · Briana plana + Companion PCVR','steam_quest':'Briana en Steam · Companion en Quest','gfn_pcvr':'Briana en GFN · Companion en PCVR'}

def profile_path(root=None):
    return (Path(root) if root else Path(__file__).resolve().parents[1])/'data/audio-profile.json'

def validate(profile,headset='auto'):
    if profile not in MODES or headset not in HEADSETS:raise ValueError('Perfil de audio desconocido')
    return {'profile':profile,'headset':headset,'mode':MODES[profile]}

def load(root=None):
    try:
        data=json.loads(profile_path(root).read_text(encoding='utf8'))
        return validate(data['profile'],data.get('headset','auto'))
    except (OSError,ValueError,KeyError,TypeError):return None

def save(profile,headset='auto',root=None):
    data=validate(profile,headset);data['updated']=time.time()
    path=profile_path(root);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(data,indent=2),encoding='utf8');os.replace(temp,path)
    return data

def headset_pair(endpoints,choice):
    if choice not in HEADSETS:raise ValueError('Visor desconocido')
    def belongs(row,kind):
        name=row['name'].casefold()
        return 'virtual desktop audio' in name if kind=='virtual_desktop' else ('oculus virtual audio' in name or 'meta quest link' in name)
    pairs=[]
    for kind in ('virtual_desktop','meta_link'):
        if choice not in ('auto',kind):continue
        out=[r for r in endpoints if r['flow']==0 and belongs(r,kind)]
        mic=[r for r in endpoints if r['flow']==1 and belongs(r,kind)]
        if len(out)==len(mic)==1:pairs.append((kind,out[0]['id'],mic[0]['id']))
    if len(pairs)!=1:
        raise ValueError('Conecta Virtual Desktop o Meta Link y elige el visor si aparecen ambos. No cambié tus rutas.')
    return pairs[0]

def plan(profile,headset,endpoints,own_pids,steam_pids=()):
    validate(profile,headset)
    if profile=='steam_pcvr':raise ValueError('Dos clientes locales requieren captura por proceso, no rutas compartidas de Windows')
    if not own_pids:raise ValueError('Abre '+('VRChat local de Briana' if profile=='steam_quest' else 'VRChat en GFN')+' y vuelve a pulsar el perfil.')
    def unique(flow,name):
        found=[r['id'] for r in endpoints if r['flow']==flow and r['name'].casefold().startswith(name)]
        if len(found)!=1:raise ValueError('Falta un dispositivo único '+name)
        return found[0]
    vaio=unique(0,'voicemeeter vaio3 input (');cable=unique(1,'cable output (')
    actions=[];detected=None
    # Resolve the user's full headset pair before changing ANY application.
    if profile=='gfn_pcvr' and steam_pids:
        detected,out,mic=headset_pair(endpoints,headset)
        for pid in steam_pids:actions.extend([(pid,0,out),(pid,1,mic)])
    for pid in own_pids:actions.extend([(pid,0,vaio),(pid,1,cable)])
    return {'actions':actions,'target':vaio,'microphone':cable,'headset':detected}

def apply_routes(policy,actions,valid,normalize):
    """All-route preflight and rollback; don't overwrite concurrent user changes."""
    before={(pid,flow,role):policy.get(pid,flow,role) for pid,flow,_ in actions for role in range(3)}
    if not all(isinstance(v,str) for v in before.values()):raise RuntimeError('No se pudieron leer las rutas previas')
    changed=[]
    try:
        for pid,flow,target in actions:
            for role in range(3):
                key=(pid,flow,role);old=before[key]
                if not valid(pid) or policy.get(*key)!=old:raise RuntimeError('El proceso o sus rutas cambiaron durante la reparación')
                if normalize(old)!=target:
                    changed.append((key,target));policy.set(*key,target)
        if any(not valid(pid) or normalize(policy.get(pid,flow,r))!=target for pid,flow,target in actions for r in range(3)):
            raise RuntimeError('Windows no confirmó todas las rutas')
    except Exception:
        for key,target in reversed(changed):
            if valid(key[0]) and normalize(policy.get(*key))==target:policy.set(*key,normalize(before[key]) or '')
        raise
    return {'changed':len(changed),'before':[{'pid':k[0],'flow':k[1],'role':k[2],'endpoint':v} for k,v in before.items()]}

def process(profile,headset):
    import subprocess,sys
    data=validate(profile,headset)
    env=os.environ.copy();env['BRIANA_GAME_TARGET']=data['mode']
    p=subprocess.run([sys.executable,'-B','-m','brujula.audio_profiles_windows'],input=json.dumps(data),
        cwd=Path(__file__).resolve().parents[1],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        text=True,encoding='utf8',timeout=55,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if p.returncode:raise RuntimeError('La comprobación del perfil no terminó')
    return json.loads(p.stdout)


def quiet_obs_monitor(rows,target,exe,valid):
    """Mute only OBS's render session on our dedicated endpoint, not its inputs."""
    changed=[]
    try:
        for row in rows:
            if row['endpoint']!=target or row.get('muted') or not valid(row['pid']):continue
            if exe(row['pid']).replace('\\','/').casefold()!='c:/program files/obs-studio/bin/64bit/obs64.exe':continue
            row['volume'].SetMute(1,None);changed.append(row)
            if not row['volume'].GetMute():raise RuntimeError('No se pudo aislar la monitorización de OBS')
        return changed
    except Exception:
        for row in reversed(changed):
            if valid(row['pid']):row['volume'].SetMute(0,None)
        raise
