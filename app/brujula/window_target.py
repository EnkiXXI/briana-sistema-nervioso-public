"""Explicit HWND/PID/birth selection; no account inference or automatic attachment."""
import json, math, os
from pathlib import Path

ENV='BRIANA_SELECTED_WINDOW'

def validate(row):
    if not isinstance(row,dict) or row.get('kind') not in ('gfn','vrchat'):raise ValueError('Destino desconocido')
    for key in ('hwnd','pid'):
        if type(row.get(key)) is not int or row[key]<=0:raise ValueError('Identidad de ventana incompleta')
    if type(row.get('birth')) not in (int,float) or not math.isfinite(row['birth']) or row['birth']<=0:raise ValueError('Identidad de proceso incompleta')
    if not isinstance(row.get('exe'),str) or not row['exe']:raise ValueError('Ejecutable no verificado')
    return {k:row[k] for k in ('kind','hwnd','pid','birth','exe')}

def selected():
    raw=os.environ.get(ENV)
    return validate(json.loads(raw)) if raw else None

def matches(row,hwnd,pid,birth,exe):
    return bool(row and row['hwnd']==hwnd and row['pid']==pid and row['birth']==birth and
                row['exe'].replace('\\','/').casefold()==str(exe).replace('\\','/').casefold())

def remembered_mode(root):
    try:
        data=json.loads((Path(root)/'data/window-target.json').read_text(encoding='utf-8'))
        return data['mode'] if data['mode'] in ('gfn','vrchat-local') else None
    except (OSError,ValueError,KeyError,TypeError):return None

def remember(root,kind):
    p=Path(root)/'data/window-target.json';p.parent.mkdir(parents=True,exist_ok=True)
    t=p.with_suffix('.tmp');t.write_text(json.dumps({'mode':'vrchat-local' if kind=='vrchat' else 'gfn'}),encoding='utf-8');os.replace(t,p)

def label(row):
    game='GeForce NOW' if row['kind']=='gfn' else 'VRChat local'
    profile=(' · perfil '+row['profile']) if row.get('profile') else ''
    mode=' · plano' if row.get('desktop') else ''
    state=' · minimizada' if row.get('minimized') else ''
    if row.get('width',1000)<100 or row.get('height',1000)<100:state+=' · sin superficie de imagen'
    return f"{game}{mode}{profile} · PID {row['pid']} · ventana {row['hwnd']}{state}"
