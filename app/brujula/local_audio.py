"""Decisions for two local clients. Never route a shared executable by PID."""
INPUT_KEY='VRChat local | audio interno de la instancia seleccionada'

def selected_devices(devices):
    matches=[d['key'] for d in devices if d['outputs'] and
        d['key'].startswith('Windows WASAPI | CABLE Input (')]
    if len(matches)!=1:raise ValueError('No aparece una salida CABLE Input única')
    return {'input':INPUT_KEY,'output':matches[0]}

def with_process_input(devices):
    return [d for d in devices if d['key']!=INPUT_KEY]+[
        {'key':INPUT_KEY,'inputs':1,'outputs':0,'rate':16000,'index':None}]

def validate_desktop(binding,args):
    from .window_target import validate
    result=validate(binding)
    if result['kind']!='vrchat' or '--no-vr' not in args:
        raise ValueError('Elige la instancia PLANA de Briana en Acompañar; no se modifica el cliente VR de Companion')
    return result

def assess(rows,pid,cable,target='private-bus'):
    own=[r for r in rows if r['pid']==pid and r['state']==1]
    playback=[r for r in own if r['flow']==0]
    mics=[r for r in own if r['flow']==1]
    mic_ok=bool(mics) and all(r['endpoint']==cable and not r['muted'] for r in mics)
    output_ok=bool(playback) and all(r['endpoint']==target and not r['muted'] for r in playback)
    missing=[]
    if not mic_ok:missing.append('micrófono interno de la instancia: selecciona CABLE Output')
    if not output_ok:missing.append('reproducción del cliente plano hacia VAIO3, sin silenciar su señal')
    return dict(state='checked' if mic_ok and output_ok else 'partial',
        microphone_verified=mic_ok,playback_isolated=output_ok,heard=False,
        detail='Micrófono CABLE y escucha por proceso verificados; tu cliente VR se conserva' if not missing else '; '.join(missing))
