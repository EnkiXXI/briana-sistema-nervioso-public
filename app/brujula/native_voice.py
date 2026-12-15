"""Explicit, persisted local-native voice recovery. Never an API voice fallback."""
import json,os,subprocess,sys,time
from pathlib import Path

DEFAULTS=dict(enabled=False,voice='Maple',project='CONFIGURE_PROJECT',
    task='CONFIGURE_TASK',source_exe='C:/CONFIGURE/VRChatDesktop/VRChat.exe',
    profile='CONFIGURE_PROFILE',local_name='CONFIGURE_LOCAL_PLAYER')
def root_path(root=None):return Path(root) if root else Path(__file__).resolve().parents[1]
def folder(root=None):return root_path(root)/'data/native-voice'
def atomic(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8');os.replace(temp,path)
def load(root=None):
    try:data=json.loads((root_path(root)/'data/native-voice.json').read_text(encoding='utf8'))
    except (OSError,ValueError):data={}
    result=dict(DEFAULTS);result.update({k:v for k,v in data.items() if k in DEFAULTS})
    result['enabled']=result['enabled'] is True
    return result
def configure(root=None,enabled=True):
    value=load(root);value['enabled']=bool(enabled);atomic(root_path(root)/'data/native-voice.json',value);return value
def normalized(path):return str(path).replace('\\','/').casefold()
def main_codex_window(title,exe,width,height,visible=True,ex_style=0):
    # Native voice creates a second small ChatGPT window. It is a call overlay,
    # not another main application/task window and must not cause ambiguity.
    exe=normalized(exe)
    return visible and not ex_style&0x80 and title=='ChatGPT' and width>=600 and height>=400 and '/windowsapps/openai.codex_' in exe and exe.endswith('/app/chatgpt.exe')
def select_source(rows,spec):
    found=[r for r in rows if r.get('kind')=='vrchat' and normalized(r.get('exe',''))==normalized(spec['source_exe'])
           and r.get('desktop') is True and r.get('profile')==spec['profile']]
    if len(found)!=1:raise ValueError('Abre un único VRChat plano de Briana, perfil '+spec['profile']+'; no elegí tu cliente VR.')
    from .window_target import validate
    return validate(found[0])
def same_binding(a,b):
    return all(a.get(k)==b.get(k) for k in ('pid','birth','hwnd')) and normalized(a.get('exe',''))==normalized(b.get('exe',''))
def format_signature(row):return tuple(row.get(k) for k in ('rate','channels','bits','hex'))
def formats_aligned(render,capture):return format_signature(render)==format_signature(capture)
def tone_quality(generated_hz,measured_hz,duration,measured_duration):
    return generated_hz>0 and duration>0 and abs(measured_hz/generated_hz-1)<.01 and abs(measured_duration/duration-1)<.05
def process(root=None,action='recover'):
    if action not in ('recover','stop'):raise ValueError('Acción de audio desconocida')
    root=root_path(root);python=root.parent/'runtime/Scripts/python.exe'
    env=os.environ.copy();env['BRIANA_GAME_TARGET']='vrchat-local';env.pop('BRIANA_SELECTED_WINDOW',None)
    result=subprocess.run([str(python if python.exists() else sys.executable),'-u','-m','brujula.native_voice_windows',action],
        cwd=root,env=env,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=90,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    for line in reversed(result.stdout.splitlines()):
        try:
            value=json.loads(line)
            if isinstance(value,dict) and 'state' in value:return value
        except ValueError:pass
    return dict(state='error',detail='No se recibió confirmación del recuperador nativo; no se supone éxito.',heard=False)
def snapshot(root=None):
    base=dict(state='missing',detail='Maple local: pulsa recuperar audio.',heard=False)
    try:
        lease=json.loads((folder(root)/'runtime.json').read_text(encoding='utf8'))
        path=folder(root)/('metrics-'+lease['instance']+'.json')
        metrics=json.loads(path.read_text(encoding='utf8'))
        age=time.time()-metrics['updated']
        if metrics.get('instance')!=lease['instance'] or not 0<=age<4 or metrics.get('status')!='running':
            return dict(base,state='stopped',detail='Puente Maple detenido o sin confirmación reciente; pulsa recuperar audio.')
        signal_at=metrics.get('last_signal_at');signal_recent=bool(type(signal_at) in (int,float) and 0<=time.time()-signal_at<4)
        return dict(state='ready',detail='Puente Maple activo · cliente '+str(metrics['source']['pid'])+' · la llamada se controla en Codex.',
                    heard=False,bridge_active=True,source_pid=metrics['source']['pid'],age_s=age,
                    input_format=metrics.get('format'),audio_saved=False,signal_recent=signal_recent,
                    last_signal_at=signal_at,blocks_delta=metrics.get('blocks_delta'),recognition_verified=False)
    except (OSError,ValueError,KeyError,TypeError):return base
