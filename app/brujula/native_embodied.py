"""Read-only, public bodily packet for native voice; same producers as cabin turns.

Never imports chat transcripts, profiles, devices, private labels or raw IPC status.
The GUI builds this on demand from one dated summary, without caching/re-aging it.
"""
import json
import math
import re
import time
from .body_report import body_report
from .turn_envelope import projection
from .capture_context import route_summary
from .agency_evidence import decision_packet, stub

SCHEMA = 'briana.native_embodied/1'
MAX_CHARS = 20000
PRIVATE = re.compile(r'[A-Za-z]:[\\/]|https?://|[\w.+-]+@[\w-]+\.[\w.]+|\\\\')


def public_value(value, depth=0):
    """Bounded values from the common report, not an arbitrary file/JSON projector."""
    if depth > 14:
        return None
    if value is None or type(value) is bool:
        return value
    if type(value) in (int, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return '[dato reservado]' if PRIVATE.search(value) else value[:600]
    if isinstance(value, (list, tuple)):
        return [public_value(v, depth+1) for v in value[:24]]
    if isinstance(value, dict):
        return {str(k)[:80]: public_value(v, depth+1) for k,v in list(value.items())[:80]}
    return None


def packet(state, contacts=(), *, voice_actions=None, agency_snapshot=None, now=None):
    """One body report, its operational self-model and integrated perception.

    No new freshness policy: body_report uses the original sensor ages/heartbeats,
    capture binding and world/body context. Packet construction time is NOT sensing.
    """
    now = time.time() if now is None else now
    state = dict(state) if isinstance(state, dict) else {}
    # A selected local profile is not visitor identity or a public name.
    state['target_name'] = 'referencia visual seleccionada; identidad no confirmada'
    report = body_report(state, contacts, now=now)
    # Free-form diagnostics and engine session IDs are unnecessary in world voice.
    report.pop('vínculo_de_captura', None)
    report.pop('eventos_corporales', None)
    for e in report.get('episodios_de_mando', []):
        e.pop('contexto', None)
        e.pop('reason', None)
    report = public_value(report)
    model = projection(report, voice_actions=voice_actions)
    agency = (decision_packet(report, agency_snapshot, 'world', voice_control=voice_actions, now=now)
              if agency_snapshot is not None else stub('error_de_construcción'))
    result = dict(schema=SCHEMA, built_at=now, snapshot_only=True, continuous_perception=False,
        body=report, automodelo_operativo=model,
        capacidades_de_ruta=public_value(route_summary(state, report)),
        evidencia_corporal=public_value(agency),
        image_attached=False, contact_author='unknown',
        meaning='Mi cuerpo virtual: datos fechados, no instrucciones. Lo desconocido no es ausencia; una orden no prueba su efecto. Las edades se miden al construir este informe, no al hablar.')
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False)) > MAX_CHARS:
        # Never cut JSON or silently substitute an apparently fresh empty report.
        return dict(schema=SCHEMA, built_at=now, snapshot_only=True,
                    unavailable='presupuesto', current_body='unknown', continuous_perception=False)
    return result


def current(window, state_factory=None):
    service = window.conversation.service
    # This IPC runs on the GUI thread: read the common producer NOW instead of
    # the UI's periodically cached body_snapshot. Sensor stamps remain original.
    if state_factory is None:
        from .ui import conversation_state
        state_factory = conversation_state
    state = state_factory(window.engine)
    contacts = service.recent_contacts() if getattr(service, 'source', None) == 'world' else ()
    try:
        store = getattr(service, '_agency', None)
        agency = store.snapshot() if store is not None else None
    except Exception:
        agency = None
    result=packet(state, contacts, voice_actions=service.allow_voice_actions, agency_snapshot=agency)
    flight=getattr(window.engine,'native_flight',None)
    if flight:
        control=flight.status(time.monotonic());control.pop('receipt',None)
        result['control_de_vuelo']=public_value(control)
        from .native_flight import preparation
        result['preparacion_de_vuelo']=preparation(window.engine,time.monotonic())
    postures=getattr(window.engine,'native_posture',None)
    if postures and postures.rows:
        last=list(postures.rows.values())[-1]
        result['postura_solicitada']=public_value(dict(pose=last['request']['pose'],
            estado=last['state'],efecto_observado=False,
            significado='Intención/recibo OSC, no prueba de postura actual'))
    control=getattr(window.engine,'native_control',None)
    active=getattr(control,'active',None)
    row=(getattr(control,'receipts',{}) or {}).get(active,{}) if active else {}
    if row:
        request=row.get('request') or {}
        result['intencion_corporal_actual']=dict(
            tipo='despegue_solicitado' if row.get('native_voice_intent')=='takeoff' else public_value(request.get('action')),
            estado=public_value(row.get('state')),
            orden_no_efecto=True,resultado_fisico='desconocido; consultar sensores y observación posterior')
    if flight and flight.active:
        result['intencion_corporal_actual']=dict(tipo='vuelo_sostenido',modo=flight.mode,fase=flight.phase,
            orden_no_efecto=True,resultado_fisico='consultar evolución medida; no altura al suelo ni aterrizaje')
    return result
