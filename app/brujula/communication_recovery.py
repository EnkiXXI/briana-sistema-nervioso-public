"""Communication health is distinct from audibility, body permission or identity."""
import time

def model_key(c):return (c.provider,c.model,c.reasoning)

def summary(s,report=None,now=None):
    now=time.time() if now is None else now
    route=s.audio_route or {};active=bool(s.audio_connected and s.mic_thread and s.mic_thread.is_alive())
    if s.external_voice:
        return dict(capture='Voz nativa: consultar su puente; cabina cerrada',asr='Gestionado por la llamada nativa',
                    model='Propietario externo; sin inferencia paralela',voice='La voz elegida en la llamada',heard=False)
    if s.output_mode!='all':capture='Micrófono cerrado por el modo de salida'
    elif active and route.get('mode')=='direct' and 0<=now-route.get('time',0)<8:capture='Recibiendo audio del juego · %s bloques'%route.get('pcm_blocks',0)
    elif active and route.get('mode')=='direct':capture='Captura sin telemetría reciente; comprobación pendiente'
    elif active and route.get('mode') in ('waiting','starting','recovering'):capture='Esperando la instancia o su ruta de audio'
    elif active:capture='Entrada abierta'
    elif s.wanted_audio:capture='Reconexión solicitada; esperando recursos'
    else:capture='Micrófono cerrado; no se abre por diagnosticar'
    asr=(getattr(s,'communication_health',{}) or {}).get('asr',{})
    if asr.get('state')=='error':recognition='Última transcripción falló; se recupera en el siguiente turno'
    elif getattr(s,'asr_busy',False):recognition='Transcribiendo habla recibida'
    elif asr.get('characters',0)>0:recognition='Última frase transcrita hace %.0f s (sin identificar al hablante)'%max(0,now-asr.get('at',now))
    else:recognition='Sin frase verificada todavía; silencio no implica fallo'
    health=(getattr(s,'communication_health',{}) or {}).get('model',{})
    report=report or {}
    if tuple(report.get('model_key',()))==model_key(s.config) and report.get('model',{}).get('at',0)>=health.get('at',0):
        health=report.get('model',{}) or health
    if tuple(health.get('key',()))!=model_key(s.config):model='Sin prueba reciente del modelo seleccionado'
    elif health.get('state')=='ready':model='Respuesta verificada hace %.0f s'%max(0,now-health['at'])
    elif health.get('state')=='error':model=health.get('detail','Modelo no disponible; la escucha se conserva')
    else:model='Conexión pendiente de prueba'
    voice=('Silenciada por elección' if not s.config.speak else s.config.voice_provider+' · '+s.config.voice+' · no acredita audibilidad')
    return dict(capture=capture,asr=recognition,model=model,voice=voice,heard=False)

def diagnose(s,revision):
    """One explicit synthetic model test; no voice playback, mic or body action."""
    key=model_key(s.config)
    result={'at':time.time(),'revision':revision,'model_key':list(key),'heard':False,
            'opens_microphone':False,'plays_test_voice':False,'body_permission_changed':False}
    if s.closed or s.audio_control_revision!=revision:
        return dict(result,cancelled=True)
    if s.external_voice:return dict(result,external_owner=True)
    if s.busy:
        result['model']={'state':'waiting','key':list(key),'at':time.time(),'detail':'Modelo ocupado; no se duplicó el turno'}
        return result
    try:
        if s.config.provider=='Codex':
            from .codex_runtime import executable,VERSION
            result['text_runtime']={'path':str(executable()),'version':VERSION,'stable':True}
        s.check_connection()
        result['model']={'state':'ready','key':list(key),'at':time.time()}
    except Exception as exc:
        result['model']={'state':'error','key':list(key),'at':time.time(),
                         'detail':getattr(exc,'public_message',None) or 'Modelo no disponible ('+type(exc).__name__+'); la escucha sigue independiente'}
    if s.closed or s.audio_control_revision!=revision or model_key(s.config)!=key:return dict(result,cancelled=True)
    return result
