"""MCP allowlist shared by the stdio adapter and the same-user desktop endpoint."""
import math
from .manual import ACTIONS,BUTTONS,DPAD
from .touch_context import REACTION_STYLE

INSTRUCTIONS='Comprueba el origen y la vigencia de cada señal. Respeta permisos locales, pausa y F8.'

from .game_target import SOURCE_KIND, GAME_LABEL
if SOURCE_KIND=='vrchat':
    INSTRUCTIONS=INSTRUCTIONS.replace('ni control del VRChat local','ni control de otras aplicaciones').replace('nunca el VRChat local','solo el VRChat local autorizado de Steam').replace('por GFN','en Steam local').replace('puente GFN','puente de audio del juego')
    INSTRUCTIONS='MODO LOCAL EXPLÍCITO: ventana elegida por el operador y puerto OSC verificado por PID; no GFN ni DS4 compartido. Solo caminar, mirar y saltar; los botones de menús no están disponibles por esta ruta. La selección no identifica cuentas. '+INSTRUCTIONS

def string(maximum=2000,enum=None):
    d={'type':'string','maxLength':maximum}
    if enum:d['enum']=enum
    return d
def number(low,high):return {'type':'number','minimum':low,'maximum':high}
BOOL={'type':'boolean'}
BOX={'type':'array','items':number(0,10000),'minItems':4,'maxItems':4}
POINT={'type':'array','items':number(0,10000),'minItems':2,'maxItems':2}
def obj(fields,required=()):return {'type':'object','properties':fields,'required':list(required),'additionalProperties':False}
def tool(name,description,fields=None,required=(),read=False):
    return {'name':name,'description':description,'inputSchema':obj(fields or {},required),
      'annotations':{'readOnlyHint':read,'destructiveHint':False,'openWorldHint':not read}}

SETTINGS={'mode':string(enum=['Automático','Seguir','Mirar','Acercarse','Conversar','Perseguir · juego','Huir · experimental']),
 'speed':number(30,75),'camera':number(45,75),'pitch':number(15,35),'target_height':number(.1,.9),
 **{k:BOOL for k in ('run','jumps','head','auto_people','profile_auto','game_voice')},
 'model':string(enum=['MixFormerV2','ViTTrack']),'cuda':BOOL}
CONFIG={**{k:string(180) for k in ('provider','endpoint','model','voice_provider','voice_model','voice','reasoning','live_model','live_voice','live_reasoning','input_device','output_device')},
 'auto_gfn_audio':BOOL,'speak':BOOL,'interrupt_on_voice':BOOL,'auto_start':BOOL,'audio_mode':string(enum=['turns','live']),
 'turn_silence':number(.35,1.2),'mic_threshold':number(.003,.05)}
TOOLS=[
 tool('briana_controls','Mapa del mando nativo, límites y recetas: buscar detrás, marcar/seguir, menús y charla sin caminar.',read=True),
 tool('briana_act','Un pulso del DS4 aislado. Pausa seguimiento y no lo reanuda. Requiere briana_view reciente; espera neutral y devuelve recibo + imagen posterior automáticamente. Si observation_pending, consulta briana_view(action_id), nunca repitas el movimiento. Un recibo no prueba efecto visual. Repetir request_id no repite. pad permite ejes y botones físicos; menús dependen del juego.',
      {'request_id':string(80),'frame_id':{'type':'integer'},'action':string(enum=list(ACTIONS)),
       'seconds':number(.05,14.),'strength':number(.15,1.),'forward':number(-1,1),'yaw':number(-1,1),
       'pitch':number(-.4,.4),'strafe':number(-.4,.4),
       'buttons':{'type':'array','items':string(enum=list(BUTTONS)),'minItems':0,'maxItems':4},
       'dpad':string(enum=list(DPAD))},['request_id','frame_id','action']),
 tool('briana_companion','manual/stop pausa todo. follow/automatic marcan box [x,y,w,h] sobre briana_view y esperan tracker fresco antes de iniciar. chat activa Mirar sin caminar ni saltar, keepalive opcional (por defecto sí), incluso sin objetivo. No cambia voz/audio.',
      {'mode':string(enum=['manual','follow','approach','look','automatic','chat','stop']),'frame_id':{'type':'integer'},
       'box':BOX,'anchor':POINT,'keepalive':BOOL},['mode']),
 tool('briana_step_side','Paso lateral breve para salir de una oclusión observada. Requiere briana_view reciente, GFN Iniciar y mando listo. No detecta obstáculos ni permite navegación ciega; vuelve a mirar después.',{'side':string(enum=['left','right']),'seconds':number(.1,.6),'frame_id':{'type':'integer'}},['side','seconds','frame_id']),
 tool('briana_events','Contactos para respuesta original del modelo, con frescura y permiso de reacción. Guarda el cursor; no repitas eventos ni reproduzcas clips. No genera voz por sí solo.',{'after':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':100}},read=True),
 tool('briana_output','Coordinador de salida: conversación y reacciones, solo reacciones o silencio total local. La voz desktop debe respetar esta política; MCP no puede detener su reproductor.',{'mode':string(enum=['all','reactions','silent'])},['mode']),
 tool('briana_touch_map','Mapa de zonas, formato publicado detectado y diagnóstico de permisos separado del audio. No cambia permisos de VRChat.',read=True),
 tool('briana_bootstrap','Identidad, capacidades, memoria relevante con procedencia, audio y estado. Llamar al conectar.',{'query':string(500)},read=True),
 tool('briana_status','Estado actual: objetivo, mando, modo, tacto, audio, latencia. Sin claves.',read=True),
 tool('briana_view','Captura actual GFN/replay con frame_id, dimensiones y recibos. action_id opcional comprueba una acción: mientras siga activa devuelve pending; al terminar devuelve imagen posterior y neutral. Nunca escritorio completo.',{'action_id':string(80)},read=True),
 tool('briana_sources','Ventanas GFN disponibles. No selecciona ni mueve.',read=True),
 tool('briana_connect','Selecciona una ventana GFN enumerada. Pausa, no mueve.',{'hwnd':{'type':'integer','minimum':1}},['hwnd']),
 tool('briana_target','Selecciona box [x,y,w,h] en píxeles de briana_view. Requiere frame_id reciente. Anchor opcional [x,y]. Pausa.',{'box':BOX,'frame_id':{'type':'integer'},'anchor':POINT},['box','frame_id']),
 tool('briana_gaze','Fija el punto de mirada dentro del objetivo actual, en fracciones 0..1 de su caja. Pausa y requiere objetivo fresco.',{'x':number(0,1),'y':number(0,1)},['x','y']),
 tool('briana_control','Control del modo autónomo. start requiere GFN, evidencia viva, mando listo y recursos. No acepta ejes arbitrarios.',{'action':string(enum=['prepare','start','pause','emergency','disconnect','calibrate','search','clear'])},['action']),
 tool('briana_settings','Ajusta los controles existentes y guarda preferencias. Pausa antes de cambiar.',SETTINGS),
 tool('briana_touch','Lectura del indicador virtual y reacciones. simulate_zone solo muestra texto, sin sonido ni movimiento.',{'enabled':BOOL,'turn':BOOL,'voice':BOOL,'back_turn_seconds':number(.7,2.),'simulate_zone':string(60)}),
 tool('briana_profiles','Perfiles etiquetados por usuario. add_sample usa la última captura entregada y su frame_id, no una imagen posterior. Retirar muestra conserva su PNG.',
   {'action':string(enum=['list','create','select','add_sample','remove_sample','view_sample']), 'name':string(60),'id':string(32),'sample':string(32),'box':BOX,'frame_id':{'type':'integer'},'label':string(80),'role':string(enum=['body','head'])},['action']),
 tool('briana_conversation','API de conversación independiente de movimiento. configure valida opciones, no recibe claves. En voz desktop no iniciar API simultánea.',
   {'action':string(enum=['status','configure','send','listen','live','stop','finish','retry_summaries','discover','refresh_devices']),'config':obj(CONFIG),'text':string(8000)},['action']),
 tool('briana_memory','Contexto y memoria local. record guarda solo un turno efectivamente dicho, con procedencia desktop-reported; no registra automáticamente la voz de ChatGPT. import_public guarda texto explícitamente destinado a memoria pública.',
   {'action':string(enum=['context','report','record','import_public']),'query':string(500),'text':string(12000),'role':string(enum=['user','assistant']),'source':string(120)},['action']),
 tool('briana_voice_owner','desktop detiene audio local y reserva conversación a ChatGPT/Codex. local libera la reserva pero NO arranca micrófono. No cambia rutas Windows.',{'owner':string(enum=['desktop','local'])},['owner']),
 tool('briana_desktop_audio','status devuelve diagnóstico con antigüedad. En GFN, check inspecciona y reconnect reactiva su puente sin cambiar mezcla. En el perfil Maple local guardado, check solo lee estado y reconnect solicita la recuperación nativa: instancia/cuenta verificadas, formatos Steam alineados, CABLE y llamada de su tarea dedicada. Puede reabrir esa llamada, nunca una ajena; no inicia TTS/Live API. Consultar status después; señal no demuestra comprensión.',{'action':string(enum=['status','check','reconnect'])},['action']),
 tool('briana_audio_devices','Dispositivos enumerados y selección actual. No cambia mezcla ni dispositivos.',read=True),
 tool('briana_ui','Abre pestaña, carpeta de datos o entrada privada de credencial dentro de Brújula. Nunca enviar claves en argumentos MCP.',{'tab':string(enum=['Acompañar','Laboratorio','Perfiles','Conversación','Tacto virtual','Codex / MCP','Guía de prueba']),'credential_provider':string(enum=['Gemini','OpenAI','Grok']),'open_data':BOOL}),
 tool('briana_lab','Abre una grabación local para diagnóstico, sin movimiento. Solo vídeos existentes.',{'path':string(1000)},['path']),
 tool('briana_presets','Guardar/listar/cargar ajustes visuales o exportar diagnóstico sin secretos en data/mcp-presets. import_legacy lee un perfil JSON antiguo sin ejecutar código.',
   {'action':string(enum=['list','save','load','export_diagnostic','import_legacy']),'name':string(60),'path':string(1000)},['action']),
 tool('briana_help','Manual completo de la cabina y alcance de las herramientas.',read=True),
]
TOOLS.append(tool('briana_expression','Intención explícita del mismo agente, fuera del texto hablado. request NO reproduce: devuelve ruta del menú GFN. Usa view/act/view por paso. confirm requiere imagen posterior, acción completed/neutral y gesto observado. Nunca OSC local ni etiquetas en TTS.',
    {'action':string(enum=['status','request','confirm','cancel']),'request_id':string(100),'frame_id':{'type':'integer'},
     'mood':string(enum=['neutral','contenta','alegre','dudosa','molesta','triste']),
     'gesture':string(enum=['contenta','alegre','dudosa','queja','molesta','triste','saludo','acuerdo','negativa']),
     'intensity':number(0,1),'ttl_seconds':number(1,15),'action_id':string(100),'observed_code':{'type':'integer','minimum':13,'maximum':24}},['action']))
BY_NAME={t['name']:t for t in TOOLS}

def validate(value,schema):
    kind=schema['type']
    if kind=='object':
        if not isinstance(value,dict) or set(value)-set(schema['properties']):raise ValueError('Argumentos no admitidos')
        if any(k not in value for k in schema['required']):raise ValueError('Falta un argumento obligatorio')
        for key,item in value.items():validate(item,schema['properties'][key])
    elif kind=='array':
        if not isinstance(value,list) or not schema['minItems']<=len(value)<=schema['maxItems']:raise ValueError('Lista inválida')
        for item in value:validate(item,schema['items'])
    elif kind=='string':
        if not isinstance(value,str) or len(value)>schema.get('maxLength',2000):raise ValueError('Texto fuera de límites')
    elif kind=='boolean':
        if type(value)!=bool:raise ValueError('Se esperaba booleano')
    elif kind in ('integer','number'):
        if type(value) not in ((int,) if kind=='integer' else (int,float)) or not math.isfinite(value):raise ValueError('Número inválido')
        if not schema.get('minimum',-1e20)<=value<=schema.get('maximum',1e20):raise ValueError('Número fuera de límites')
    if 'enum' in schema and value not in schema['enum']:raise ValueError('Opción no admitida')

def validate_call(name,args):
    if name not in BY_NAME:raise ValueError('Herramienta desconocida')
    validate(args,BY_NAME[name]['inputSchema'])
