"""Shared bounded body vocabulary; no shell, files, permissions or audio controls."""
from .mcp_contract import obj, string, number, BOOL, BOX
from .native_posture import POSES

FRAME={'type':'integer','minimum':1}
REQUEST=string(80)
MOVES=['forward','backward','left','right','turn_left','turn_right','look_up','look_down','jump','jump_forward','ascend','ascend_forward']
SCHEMAS={
 'view':obj({'action_id':REQUEST}),
 'prepare':obj({}),
 'move':obj({'request_id':REQUEST,'frame_id':FRAME,'action':string(enum=MOVES),
             'seconds':number(.05,14),'strength':number(.15,1)},['request_id','frame_id','action']),
 'companion':obj({'mode':string(enum=['follow','approach','look','chat','automatic','pause']),
                  'frame_id':FRAME,'box':BOX,'anchor':{'type':'array','items':number(0,16384),'minItems':2,'maxItems':2}},['mode']),
 'flight':obj({'action':string(enum=['fly','takeoff','climb','descend','hold','forward','tour','follow','look','status','stop']),
               'request_id':REQUEST,'frame_id':FRAME,'seconds':number(5,180),'gain':number(1,80),
               'box':BOX,'anchor':{'type':'array','items':number(0,16384),'minItems':2,'maxItems':2}},['action']),
 'pose':obj({'action':string(enum=['catalog','status','set']),'request_id':REQUEST,'frame_id':FRAME,
             'pose':string(enum=list(POSES)+['prepare_flight','fold_wings','spread_wings','flap_wings']),
             'variant':number(0,1)},['action']),
}

CAPABILITIES={
 'scope':'Mi cuerpo; permiso local obligatorio. Solo el VRChat plano de Briana verificado por proceso/cuenta. No cambia voces ni dispositivos.',
 'workflow':['Observar con sna_bridge_view','Preparar si falta mando con sna_bridge_prepare (neutro, no mueve)',
             'Decidir y ejecutar con frame_id reciente y request_id único','Observar el resultado con sna_bridge_view(action_id) y consultar status'],
 'movement':MOVES,
 'following':'sna_bridge_companion follow/approach/look: box y frame_id de mi vista; sigue la referencia marcada, no cambia a otra persona si se pierde. chat mira sin caminar; automatic usa el modo existente; pause conserva Maple.',
 'flight':'sna_bridge_flight(takeoff,request_id,frame_id) usa la secuencia aprendida existente de 70 pulsos/28 s, causa explícita voz. Exige alas preparadas modo 3 y agarre preparado con señales frescas. No falsifica gestos ni concede vuelo autónomo. El executor revisa señal/permisos cada tick. Consultar view(action_id), no repetir el despegue. Después comprobar Y, orientación y resultado antes de seguir.',
 'flying':'Ascender no prueba vuelo. Si hay ascenso medido puedo describirlo. Tras despegar puedo orientar la mirada y avanzar con move; hacer tramos y observar entre ellos. No reiniciar saltos por estar en el aire ni prometer aterrizaje.',
 'move_limits':'move: normalmente 0.05–2 s; solo forward hasta 14 s. ascend/ascend_forward son intentos cortos de hasta 2 s, no sustituyen el despegue completo. Un ID repetido consulta el recibo, nunca vuelve a ejecutar.',
 'speech':'Di «déjame intentarlo», «voy contigo» o «voy a girarme» y usa las herramientas sin narrar botones. No digas que buscas un control que ya está disponible. Si hay un bloqueo concreto, explícalo brevemente; no finjas éxito.',
 'unavailable':'Sin navegación de obstáculos ni identidad infalible. OSC local no ofrece botones de menús del mando: no inventar esa capacidad. F8 detiene cuerpo y audio; retirar permiso local cancela estas acciones.',
}
CAPABILITIES.update(
 flight='Para vámonos volando / vuela usa flight(action=fly), NO move ascend. Es una sesión con 70 pulsos/28 s y correcciones por Pose entre turnos; plazo 120 s por defecto, hasta 180 s por petición. No necesita el bit armado táctil. Modo 3 significa aleteo, no fase pendiente. Si falta preparación, pose(set,prepare_flight) la solicita por OSC y luego se consulta estado hasta confirmarla.',
 flying='Mientras flight.active: climb eleva el objetivo relativo (gain por defecto25, máximo80); hold mantiene altura; forward avanza recto; tour alterna giros acotados; follow/look usan referencia marcada. No usar move ni volver a despegar, porque interrumpen la sesión. status devuelve evolución medida. No confundir Y relativa con altura al terreno.',
 following='En tierra companion look/chat mantienen mirada sin caminar ni saltar. anchor permite fijar un rostro dentro de box. No usar follow si Companion pide grabar quietos. En aire flight follow/look conservan altura; requiere referencia visual actual, sin inventar identidad. Si no hay objetivo, sigue solo la ruta explícitamente pedida con forward/tour, no una persona elegida a ciegas.',
 posture='pose(catalog/status/set): sentarme, acostarme, ponerme de pie, poses numeradas GoGo, saludar, bailar, alas. Catálogo cerrado y contrato OSC comprobado del avatar ACTUAL; mismo executor por PID/puerto. Recibo sent_unverified confirma envío, NO animación observada. No controla sensores ni arma el gesto táctil.',
 correction='Si Companion informa que caigo, consultar recent_vertical (historia) además de estado actual; stable_y después de caer no niega que hubo caída. armed falso en alas con agarre enabled es supresión de compatibilidad, no bloqueo de voz ni prueba de ausencia de aleteo.')
CAPABILITIES['flight_continuity']='seconds limita la ruta solicitada, NO provoca caída: al terminar, mantengo la Y actual hasta stop/F8/retirada de permiso o pérdida de señales. Cada corrección tiene lease0.6s y límite160pulsos/min; no es una orden motora indefinida. holds_until_stop lo indica. No fingir que el plazo equivale a aterrizar.'
CAPABILITIES['flight_compatibility']='fly y takeoff son alias de una ÚNICA sesión sostenida. Durante vuelo, move/approach/automatic/prepare/pose/reconfiguración se rechazan SIN cancelarlo; usa flight. Hold cancela el tren y conserva la Y medida; si no hubo ascenso medido, termina sin afirmar vuelo. Descend baja el objetivo desde la Y actual, incluso bajo la base (hasta base−80), sin inferir suelo ni aterrizaje. Pose ausente durante el tren solo tolera0.45s, no28s a ciegas; ruptura de cadena cancela sin rebaselinar. last_end conserva motivo y última medición fechada.'
