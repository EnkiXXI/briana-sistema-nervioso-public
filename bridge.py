"""Same-user stdio MCP: reviewed context and locally-armed automatic body.
No sockets exposed, credentials, arbitrary commands, audio or raw motor methods.
"""
import datetime,hashlib,json,math,secrets,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
APP=ROOT/'app'
sys.path.insert(0,str(APP))
qt=None
def call(name,args):
    global qt
    from PySide6.QtCore import QCoreApplication
    from brujula.mcp_ipc import call as request
    qt=qt or QCoreApplication.instance() or QCoreApplication([])
    return request(name,args)

from brujula.native_body_contract import SCHEMAS, CAPABILITIES
from brujula.mcp_contract import validate
ROLE_CONTRACT='Conserva tu propia identidad. Las señales no identifican al visitante.'

INSTANCE=secrets.token_hex(5)
TOOLS=[dict(name=n,description=d,inputSchema={'type':'object','properties':{},'additionalProperties':False},
            annotations={'readOnlyHint':True,'destructiveHint':False,'idempotentHint':True,'openWorldHint':False}) for n,d in [
 ('sna_bridge_status','Consultar ANTES de responder cómo estoy, qué siento corporalmente, tacto, alas, agarre, orientación, distancias o movimiento. Devuelve MI informe corporal común, percepción integrada, automodelo y precedentes públicos, con edad por sensor. Sin imagen ni identidad de visitantes. Se renueva por llamada, NO es flujo continuo.'),


 ('sna_bridge_probe','Código aleatorio actual de esta conexión MCP para comprobar una llamada real. Es prueba sintética, nunca un sensor corporal.')]]
TOOLS.append(dict(name='sna_bridge_body',description='Estado o activar/pausar SOLO el cuerpo automático del avatar con voz nativa. Start exige permiso corporal activado localmente y captura viva. Nunca activa otra voz, cambia dispositivos o concede permisos. Pause conserva la llamada. Automático continúa sin nuevos turnos hablados; no garantiza reconocer identidades ni evitar obstáculos.',
    inputSchema={'type':'object','properties':{'action':{'type':'string','enum':['status','start','pause']}},'required':['action'],'additionalProperties':False},
    annotations={'readOnlyHint':False,'destructiveHint':False,'idempotentHint':True,'openWorldHint':False}))
for kind,description in {
 'view':'Mi vista real de la ventana seleccionada, no escritorio. Consultar antes de decidir y después de actuar. action_id consulta la acción SIN repetirla; pending significa seguir observando. Incluye informe corporal actualizado.',
 'prepare':'Prepara mi executor aislado en neutro si hace falta, con permiso local. No inicia desplazamiento ni audio. Consultar status/view después.',
 'move':'Intención corporal acotada: avanzar, girar, mirar, saltar o ascenso breve. Usa frame_id de mi vista y request_id único. No narres botones: déjame intentarlo, ejecuta y observa el resultado. Solo forward puede exceder 2 s (máximo 14). No repitas con un ID nuevo para consultar.',
 'companion':'Mirar, seguir, acercarme, charlar quieta, Automático o pausa. follow/approach/look requieren box y frame_id de mi vista; no seguir otra persona por adivinar identidad. Mantiene Maple sin API de audio. Requiere permiso local salvo pause.',
 'flight':'Vámonos volando/vuela: action=fly inicia sesión continua con 70 pulsos/28s y mantenimiento de altura medida entre turnos. NO usar move ascend2s. climb aumenta objetivoY; hold/forward/tour/follow/look/descend cambian propósito conservando vuelo. request_id y frame_id actuales; seconds5–180 limita RUTA: al terminar mantiene altura hasta stop, NO cae por plazo. gain1–80 relativa, NO altura al terreno. El armado táctil clásico NO bloquea voz: en agarre su señal alar se suprime por diseño. Modo3=aleteo. Si falta preparación: pose prepare_flight y verificar sensores. status observa, stop pausa. No prometer ruta libre o vuelo por un recibo.',
 'pose':'Consultar catálogo o solicitar postura semántica mediante el OSC exclusivo de mi instancia: sentarme, acostarme, levantarme, poses GoGo numeradas, saludar/bailar y preparar/plegar/aleteo de alas. catalog/status son pasivos; set exige pose, request_id y frame_id. No escribe sensores, no arma contacto táctil, no cambia voces. sent_unverified confirma envío, NO animación: observar después. Antes de volar: pose prepare_flight solo si falta preparación y comprobar estado.'
}.items():
    TOOLS.append(dict(name='sna_bridge_'+kind,description=description,inputSchema=SCHEMAS[kind],
        annotations={'readOnlyHint':kind=='view','destructiveHint':False,'idempotentHint':True,'openWorldHint':False}))


def voice_authority(raw, now=None):
    """Explain authority separately from motor activity; never grant either."""
    now=time.monotonic() if now is None else now
    resources=raw.get('resources') or {};stamp=resources.get('stamp')
    resource_fresh=type(stamp) in (int,float) and math.isfinite(stamp) and 0<=now-stamp<6
    resource_ok=resources.get('resource_ok') is True and resource_fresh
    armed=raw.get('body_armed') is True
    auto=raw.get('automatic_body') or {}
    owner=auto.get('voice_owner')=='codex-native' and auto.get('api_audio_blocked') is True
    age=raw.get('frame_age_s')
    frame_fresh=type(age) in (int,float) and math.isfinite(age) and 0<=age<.4
    blockers=[]
    if not armed:blockers.append('local_voice_permission_off')
    if not owner:blockers.append('native_voice_not_reserved')
    if not frame_fresh:blockers.append('capture_not_fresh')
    if not resource_fresh:blockers.append('resource_telemetry_not_fresh')
    elif not resource_ok:blockers.append('gpu_reserve_insufficient')
    free=resources.get('free_mb')
    return dict(local_voice_permission=armed,requested_flight_uses='sna_bridge_flight(action=fly)',
        requested_flight_requires_autonomous_consent=False,
        controller_enabled_is_permission=False,
        autonomous_flight_consent_scope='Solo iniciativas autónomas; no bloquea un vuelo solicitado por Companion con permiso local.',
        preflight_blockers=blockers,gpu_free_mb=free if type(free) in (int,float) and math.isfinite(free) and free>=0 else None,
        resource_telemetry_fresh=resource_fresh,
        execution_checks='El executor verifica destino exclusivo, vista reciente, recursos, mando y sensores al ejecutar. Sin bloqueos aquí no garantiza ejecución ni efecto.',
        meaning='Permiso, controlador activo, preparación y recursos son distintos. Controlador apagado no exige rearmar permiso: preparar en neutro si hace falta. No activar vuelo autónomo para obedecer una orden de vuelo.')


def status(invoke=call):
    stamp=time.time();base={'identity_roles':ROLE_CONTRACT,'read_at':datetime.datetime.fromtimestamp(stamp).astimezone().isoformat(),
                           'snapshot_ttl_s':2,'body_permissions':False,'continuous_perception':False,
                           'body_control_requires_local_permission':True}
    try:raw=invoke('briana_status',{})
    except Exception:return dict(base,cabin_connected=False,current_body='unknown',reason='Cabina cerrada o conexión local no disponible')
    touch=raw.get('touch') or {};driver=raw.get('driver') or {};age=raw.get('frame_age_s')
    modes={'Automático','Seguir','Mirar','Acercarse','Conversar','Perseguir · juego','Huir · experimental','Decisión de Briana'}
    try:
        embodied=invoke('briana_native_embodied',{})
        if not isinstance(embodied,dict) or embodied.get('schema')!='briana.native_embodied/1':raise ValueError('schema')
    except Exception:
        embodied=dict(current_body='unknown',unavailable='informe integrado no disponible; no significa ausencia de cuerpo',continuous_perception=False)
    return dict(base,voice_action_authority=voice_authority(raw),embodied=embodied,cabin_connected=True,version=raw.get('version') if isinstance(raw.get('version'),str) and len(raw['version'])<20 else 'unknown',
        controller_enabled=raw.get('enabled') is True or (embodied.get('body') or {}).get('movimiento_habilitado') is True,body_armed=raw.get('body_armed') is True,body_permissions=raw.get('body_armed') is True,
        mode=raw.get('mode') if raw.get('mode') in modes else 'unknown',
        source_selected=bool(raw.get('source')),frame_age_s=age if type(age) in (int,float) and math.isfinite(age) and age>=0 else None,
        driver_neutral=driver.get('neutral') if type(driver.get('neutral')) is bool else None,
        touch_fresh_at_cabin=touch.get('fresh') is True,contact_author='unknown',
        automatic_body=body_projection(raw.get('automatic_body') or {}),
        meaning='La cabina comprobó frescura al producir esta instantánea; no es imagen ni prueba de desplazamiento')

def body_projection(raw):
    return {**{k:raw.get(k) is True for k in ('body_enabled','body_armed','preparing','api_audio_blocked','api_audio_open','body_independent_of_speech')},
            'voice_owner':raw.get('voice_owner') if raw.get('voice_owner') in ('codex-native','cabina') else 'unknown',
            'movement_observed':False}

def body(args,request=call):
    if not isinstance(args,dict) or set(args)!={'action'} or args['action'] not in ('status','start','pause'):
        raise ValueError('Solo se admite action=status, start o pause')
    raw=request('briana_body_auto',{'action':args['action']})
    result=body_projection(raw)
    for key in ('accepted','already_running'):
        if key in raw:result[key]=raw[key] is True
    return dict(result,action=args['action'],snapshot_ttl_s=2,read_at=time.time())

def invoke(name,args):
    if name not in {tool["name"] for tool in TOOLS}:raise ValueError("Herramienta desconocida")

    kind=name.removeprefix('sna_bridge_') if isinstance(name,str) else ''
    if kind in SCHEMAS:
        validate(args,SCHEMAS[kind])
        out=call('briana_native_'+kind,args);return out
    if name=='sna_bridge_body':
        out=body(args);return out
    if args not in ({},None):raise ValueError('Esta herramienta no acepta parámetros')
    if name=='sna_bridge_status':out=status()


    elif name=='sna_bridge_probe':out={'code':'sna-'+INSTANCE,'generated_at_server_start':True,'synthetic':True,'not_body_sensor':True}
    else:raise ValueError('Herramienta no permitida')
    return out

if '--live' not in sys.argv:
    TOOLS=[tool for tool in TOOLS if tool['name'] in ('sna_bridge_probe','sna_bridge_status')]

def handle(req):
    method=req.get('method');p=req.get('params') or {}
    if method=='initialize':return {'protocolVersion':p.get('protocolVersion','2025-03-26'),'capabilities':{'tools':{}},
        'serverInfo':{'name':'sna-voice-context','version':'0.5.0'},
        'instructions':'Usa tu propia identidad. Comprueba status y view antes y después de actuar. Mantén el permiso local y la pausa. Un recibo no prueba movimiento. El audio se configura aparte.'}

    if method=='tools/list':return {'tools':TOOLS}
    if method=='ping':return {}
    if method=='resources/list':return {'resources':[]}
    if method=='prompts/list':return {'prompts':[]}
    if method=='tools/call':
        value=invoke(p.get('name'),p.get('arguments',{}))
        # Real game image stays an MCP image, never a giant base64 text field.
        pic=value.pop('_image',None) if isinstance(value,dict) else None
        blocks=[{'type':'text','text':json.dumps(value,ensure_ascii=False)}]
        if pic:blocks.append({'type':'image','data':pic,'mimeType':'image/jpeg'})
        return {'content':blocks,'isError':False}
    raise ValueError('Método no disponible')

if __name__=='__main__':

    sys.stdin.reconfigure(encoding='utf8');sys.stdout.reconfigure(encoding='utf8')
    for line in sys.stdin:
        req=None
        try:
            if len(line)>65536:break
            req=json.loads(line)
            if 'id' not in req:continue
            out={'jsonrpc':'2.0','id':req['id'],'result':handle(req)}
        except ValueError as exc:out={'jsonrpc':'2.0','id':req.get('id') if isinstance(req,dict) else None,'error':{'code':-32602,'message':str(exc)}}
        except Exception:out={'jsonrpc':'2.0','id':req.get('id') if isinstance(req,dict) else None,'error':{'code':-32602,'message':'La cabina no confirmó la petición; consulta estado antes de repetir'}}
        print(json.dumps(out,ensure_ascii=True),flush=True)
