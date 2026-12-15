"""One dated bodily report for every conversation path. 0.1.12 (pure, no private data).

Built only from the UI summary (`ui.conversation_state`). The summary's
`timestamp` is the time of the SUMMARY, not of the image or the contact: a
fresh summary never rejuvenates an old sensor. Every sensor field needs its
OWN explicit age (from the producer's monotonic stamp); without it the field
is reported as unknown, never as current. Limits are the producers' own, with
the summary's age added:

    contact  sample < .25 s and heartbeat flip < .85 s   (touch.transport_alive)
    target   < .5 s                                       (target_confirmed)
    gaze     <= .6 s · order owner <= 1 s
    grip/wings sample <= .25 s and heartbeat flip <= .8 s (HandHold/WingFlight.fresh)
    body events <= 60 s · whole summary < 3 s
    collider rays <= .25 s (age recomputed from the receiver's own stamp)

Negative ages, NaN and future timestamps are rejected. Strings from the state
are truncated data, never instructions. No device, network, identity or seed
access: deterministic and testable.

"Why did I stop" means why the movement ORDER ceased, linked only within the
same context (source generation + command session). It never claims that the
body physically stopped or arrived. A moving last transition is an order "in
course" only while a fresh order owner (<= 1 s) confirms it; otherwise it is
the last REGISTERED order, without confirmed current state.

Every relative age ('hace_s', 'age_s') is measured at BUILD time. The report
carries two absolute, labelled anchors: the cabin summary time and the build
time. Neither is the time a sensor observed anything; a block read later must
be interpreted against its build time, not against the reading time.
"""
import datetime
import json
import math
import time

SUMMARY_TTL = 3.
TTL = dict(touch=.25, touch_heartbeat=.85, target=.5, gaze=.6, hud=.25, hud_heartbeat=.8, owner=1., events=60.)
MAX_EPISODES = 6
MAX_CONTACTS = 6
MAX_TEXT = 160
FUTURE_TOLERANCE = .05
# Explicit whitelist of HUD fields: booleans plus the wings mode enum (0..3, WingSample.mode).
# Collider rays (spatial_receiver names) -> neutral report labels. 'debajo' is a
# collider distance below the ray origin: NOT walkable ground, NOT a landing.
COLLIDERS = {'Front': 'frente', 'Floor': 'debajo', 'AheadFloor': 'debajo_adelante', 'Up': 'encima', 'Ceiling': 'encima',
             'FrontLeft': 'frente_izquierdo', 'FrontRight': 'frente_derecho', 'FrontLow': 'frente_bajo'}
COLLIDER_TTL = .25
COLLIDER_SCOPE = ('distancia al colisionador más cercano en la dirección de cada rayo, como intervalo por la escala '
                  'de Pose; medición, no sensación. No implica suelo caminable, aterrizaje, camino libre ni ausencia '
                  'de personas. Sin impacto, desconocido o caducado = sin dato, nunca libre.')
HUD_FIELDS = {'wings': dict(armed=bool, prepared=bool, grounded=bool, mode=(0, 1, 2, 3)),
              'grip': dict(enabled=bool, left=bool, right=bool, armed=bool, prepared=bool, grounded=bool)}


def _num(v):
    return v if type(v) in (int, float) and math.isfinite(v) else None


def wall_iso(t):
    """ISO-8601 local time with explicit UTC offset; None if not a valid epoch."""
    t = _num(t)
    if t is None or t <= 0:
        return None
    try:
        return datetime.datetime.fromtimestamp(t).astimezone().isoformat(timespec='milliseconds')
    except (OverflowError, OSError, ValueError):
        return None


def valid_stamp(t, now=None):
    """A wall-clock summary stamp usable as a marker: finite, positive, not in the future."""
    t = _num(t)
    now = time.time() if now is None else now
    return t is not None and t > 0 and t <= now + FUTURE_TOLERANCE


def _hud(name, sig):
    out = {}
    for key, kind in HUD_FIELDS[name].items():
        v = sig.get(key)
        if kind is bool and type(v) is bool:
            out[key] = v
        elif isinstance(kind, tuple) and type(v) is int and v in kind:
            out[key] = v
    return out


def _txt(v, n=MAX_TEXT):
    return None if v is None else str(v)[:n]


def _age(summary_age, field_age):
    """Total age of a sensor field, or None if the field age is missing/invalid."""
    f = _num(field_age)
    if summary_age is None or f is None or f < 0:
        return None
    return summary_age + f


def _within(total, limit, strict=False):
    return total is not None and (total < limit if strict else total <= limit)


def collider_snapshot(status, now):
    """Compact copy of Engine.spatial_status for the UI summary.

    Ages are recomputed from the producer's own monotonic stamp at summary time
    (`now` = time.monotonic()); a precomputed age from an older snapshot is
    ignored, so neither the snapshot nor the summary can rejuvenate a ray."""
    sensors = status.get('sensors') if isinstance(status, dict) else None
    if not isinstance(sensors, dict) or _num(now) is None:
        return {}
    out = {}
    for name in COLLIDERS:
        r = sensors.get(name)
        if not isinstance(r, dict):
            continue
        stamp = _num(r.get('stamp'))
        out[name] = dict(state=_txt(r.get('state'), 20), age_s=None if stamp is None else round(now - stamp, 4),
                         distance_min=_num(r.get('distance_min')), distance_max=_num(r.get('distance_max')))
    return out


def colliders(state, s_age):
    """(measured, missing): only fresh, finite, ordered 'hit' intervals are measurements."""
    cs = state.get('collider_sensors') if isinstance(state.get('collider_sensors'), dict) else {}
    measured, missing = {}, {}
    for name, label in COLLIDERS.items():
        r = cs.get(name)
        if not isinstance(r, dict):
            continue
        total = _age(s_age, r.get('age_s'))
        lo, hi = _num(r.get('distance_min')), _num(r.get('distance_max'))
        if r.get('state') != 'hit':
            missing[label] = 'sin impacto decidible: desconocido, no libre'
        elif total is None:
            missing[label] = 'edad desconocida'
        elif total > COLLIDER_TTL:
            missing[label] = 'caducado'
        elif lo is None or hi is None or lo < 0 or lo > hi:
            missing[label] = 'distancia inválida'
        else:
            measured[label] = dict(distancia_min_u=round(lo, 3), distancia_max_u=round(hi, 3), hace_s=round(total, 3))
    return measured, missing


def summary_age(state, now):
    stamp = _num((state or {}).get('timestamp'))
    if stamp is None:
        return None, 'sin fecha de resumen'
    age = now - stamp
    if age < -FUTURE_TOLERANCE:
        return None, 'fecha de resumen en el futuro'
    return max(0., age), None


def _sensor(state, flag, ages, s_age):
    """(valid, status, total_age). ages: [(key, limit, strict)], ALL required and explicit."""
    if not state.get(flag):
        return False, 'no', None
    totals = []
    for key, limit, strict in ages:
        total = _age(s_age, state.get(key))
        if total is None:
            return False, 'edad desconocida', None
        if not _within(total, limit, strict):
            return False, 'vencido', round(total, 3)
        totals.append(total)
    return True, 'vigente', round(totals[0], 3)


def episodes(state, s_age, now=None):
    """Recorded owner transitions (stable keys), labelled current or past context,
    with the wall-clock time they were REGISTERED (after the send)."""
    now = time.time() if now is None else now
    out = []
    current = state.get('session_token')
    current = list(current) if isinstance(current, (list, tuple)) else None
    for e in list(state.get('owner_history') or [])[-MAX_EPISODES * 2:]:
        if not isinstance(e, dict):
            continue
        age = _age(s_age, e.get('age_s'))
        if age is None:
            continue
        ctx = list(e['session']) if isinstance(e.get('session'), (list, tuple)) else None
        wall = e.get('recorded_wall')
        out.append(dict(owner=_txt(e.get('owner'), 40), reason_key=_txt(e.get('reason_key'), 80),
                        reason=_txt(e.get('reason')), moving=bool(e.get('moving')), age_s=round(age, 2),
                        registrado_en=wall_iso(wall) if valid_stamp(wall, now) else None,
                        contexto=ctx, session='actual' if ctx is not None and ctx == current else 'pasada',
                        result='desconocido'))
    return out


def why_order_ceased(eps, owner_fresh=None):
    """Why the last movement ORDER ceased. A cessation links two consecutive
    transitions of the SAME context (generation + session): a pause closes its
    own session; a source change or new start is never linked to an older order.
    owner_fresh: name of the order owner confirmed fresh (<= 1 s) in this report,
    or None. History alone never proves that an order is still in course."""
    if not eps:
        return dict(status='desconocido', note='sin transiciones de mando registradas')
    last = eps[-1]
    if last['moving'] and last['session'] == 'actual':
        if owner_fresh is not None and owner_fresh == last['owner']:
            return dict(status='orden_en_curso', owner=last['owner'], age_s=last['age_s'],
                        registrado_en=last['registrado_en'], result='desconocido')
        return dict(status='última_orden_registrada_sin_estado_actual', owner=last['owner'], age_s=last['age_s'],
                    registrado_en=last['registrado_en'], result='desconocido',
                    note='el historial es pasado; ningún dueño de orden reciente confirma que siga en curso')
    stop = None
    for prev, cur in zip(eps, eps[1:]):
        if prev['moving'] and not cur['moving'] and prev['contexto'] is not None and prev['contexto'] == cur['contexto']:
            stop = (prev, cur)          # neutral -> neutral, or across contexts, is never a stop
    if stop is not None:
        prev, cur = stop
        out = dict(order_owner=prev['owner'], reason=cur['reason'], reason_key=cur['reason_key'],
                   age_s=cur['age_s'], registrado_en=cur['registrado_en'], result='desconocido',
                   meaning='cesó la orden de movimiento; no prueba que el cuerpo se detuviera ni llegara')
        if cur['reason_key'] == 'pilot_idle':
            out['caveat'] = 'el piloto dejó de ordenar avance según su estimación visual; no es una llegada verificada'
        if cur['session'] == 'actual':
            return dict(out, status='cesó')
        past = dict(status='sin_cese_en_esta_sesion', last_past_stop=dict(out, session='pasada'))
    else:
        past = None
    last_moving = next((e for e in reversed(eps) if e['moving']), None)
    if last_moving is not None and last_moving['session'] == 'pasada' and (stop is None or last_moving is not stop[0]):
        unlinked = dict(owner=last_moving['owner'], age_s=last_moving['age_s'],
                        registrado_en=last_moving['registrado_en'], session='pasada',
                        note='orden de un contexto anterior (otra fuente o sesión); su cese no se vincula causalmente al actual')
        return dict(past or dict(status='sin_cese_en_esta_sesion'), last_unlinked_order=unlinked)
    return past or dict(status='desconocido', note='sin cese de una orden de movimiento registrado')


def body_report(state, contacts=(), now=None):
    """Pure, bounded, dated bodily report (dict). Same content for all paths."""
    now = time.time() if now is None else now
    state = state if isinstance(state, dict) else {}
    s_age, problem = summary_age(state, now)
    gfn = state.get('source_type') in ('gfn','vrchat')
    live = bool(gfn and s_age is not None and s_age < SUMMARY_TTL)
    flow=state.get('flow_context')
    # Legacy summaries retain their contract. New summaries carry a capture receipt;
    # a fresh UI timestamp cannot turn a stale/wrong-window image into live perception.
    if isinstance(flow,dict) and flow.get('schema')=='capture_context/1':
        frame_age=_age(s_age,flow.get('frame_age_s'))
        live=bool(live and flow.get('flow_epoch') and flow.get('frame_bound') is True and
            flow.get('frame_fresh') is True and frame_age is not None and frame_age<=.4)
    report = {'informe': 'corporal', 'en_directo': live,
              'informe_construido_en': wall_iso(now),
              'resumen_de_cabina_en': wall_iso(state.get('timestamp')) if s_age is not None else None,
              'anclas_temporales': ('horas de construcción del informe y del resumen de la cabina; no son horas de '
                                    'observación de ningún sensor. Toda edad relativa (hace_s, age_s) se mide en '
                                    'informe_construido_en, no al leer este bloque'),
              'resumen_hace_s': None if s_age is None else round(s_age, 2),
              'fuente': ('mi cuerpo virtual en VRChat local (Steam)' if state.get('source_type')=='vrchat' else 'mi cuerpo virtual en GFN') if gfn else 'sin cuerpo en directo confirmado',
              'posición_o_ángulo_medido': False, 'autor_del_contacto': 'no identificado',
              'resultado_físico': 'desconocido'}
    recent = []
    if isinstance(flow,dict) and flow.get('schema')=='capture_context/1':
        report['vínculo_de_captura']=(flow.get('flow_epoch'),state.get('perception_context'))
    for c in list(contacts or [])[-MAX_CONTACTS * 3:]:
        if not isinstance(c, dict):
            continue
        if isinstance(flow,dict) and flow.get('schema')=='capture_context/1':
            from .capture_context import contact_key
            key=contact_key(state)
            if key is None or c.get('capture_context')!=key:continue
        # An absolute event time wins over a precomputed age: no path re-ages a contact.
        t = _num(c.get('time'))
        age = now - t if t is not None else _num(c.get('age_s'))
        if age is not None and 0 <= age <= TTL['events']:
            contact_source=_txt(c.get('source'),40) or 'avatar-contact-hud'
            if isinstance(flow,dict) and flow.get('schema')=='capture_context/1':
                signal=c.get('signal_transport')
                contact_source='señal de contacto '+signal if signal in ('visual','osc') else 'señal de contacto; procedencia no registrada'
            recent.append({'zonas': _txt(c.get('zonas') or c.get('label'), 120), 'hace_s': round(age, 1),
                           'registrado_en': wall_iso(now - age),
                           'fuente': contact_source})
    report['contactos_recientes'] = recent[-MAX_CONTACTS:]
    if not live:
        report['motivo'] = problem or ('captura sin vínculo/frescura vigente' if isinstance(flow,dict) else
            'resumen de más de %.0f s' % SUMMARY_TTL if gfn else 'fuente virtual no confirmada')
        report.update(tacto_vigente=False, tacto_estado='sin directo', zonas_activas=[], objetivo_visible=False,
                      objetivo_estado='sin directo', orden_motora_actual=None,
                      orden_motora_estado='sin evidencia de mando reciente')
        eps = episodes(state, s_age, now) if s_age is not None else []
        report['episodios_de_mando'] = [dict(e, session='pasada') for e in eps]
        report['por_qué_cesó_la_orden'] = dict(status='desconocido', note='sin estado corporal en directo')
        return _integrated(report, state, s_age)
    touch_ok, touch_status, touch_age = _sensor(state, 'touch_fresh', [('touch_age_s', TTL['touch'], True),
                                                                        ('touch_flip_age_s', TTL['touch_heartbeat'], True)], s_age)
    target_ok, target_status, target_age = _sensor(state, 'target_confirmed', [('target_age_s', TTL['target'], True)], s_age)
    values = state.get('touch_values') if isinstance(state.get('touch_values'), list) else []
    from .touch import LABELS
    report.update(
        modo=_txt(state.get('mode'), 40), movimiento_habilitado=bool(state.get('movement_enabled')),
        acción_motora=_txt(state.get('state')),
        tacto_vigente=touch_ok, tacto_estado=touch_status, tacto_hace_s=touch_age,
        zonas_activas=[LABELS[i] for i, v in enumerate(values[:len(LABELS)]) if v] if touch_ok else [],
        objetivo_visible=target_ok, objetivo_estado=target_status, objetivo_hace_s=target_age,
        referencia_elegida=_txt(state.get('target_name'), 80) if target_ok else None)
    spatial = state.get('spatial') if isinstance(state.get('spatial'), dict) else {}
    pose = state.get('pose') if isinstance(state.get('pose'), dict) else {}
    p_age, tick_age = _age(s_age, pose.get('age_s')), _age(s_age, pose.get('tick_age_s'))
    if pose.get('valid') is True and _within(p_age, .4) and _within(tick_age, .4):
        v = pose.get('values') or {}
        if all(_num(v.get(k)) is not None for k in ('root_y', 'camera_y')):
            # heading candidate: Pose v2 can carry heights without a valid pitch.
            pitch_ok = _num(v.get('pitch_deg')) is not None and v.get('pitch_valid', True) is not False
            report['posición_o_ángulo_medido'] = True
            report['pose_medida'] = dict(raíz_y=v['root_y'], cámara_y=v['camera_y'],
                inclinación_grados=v['pitch_deg'] if pitch_ok else None,
                inclinación_estado='medida' if pitch_ok else 'no válida en el paquete (desconocida, no cero)',
                hace_s=round(p_age,3), unidad='unidades del mundo, NO distancia al suelo')
            o = pose.get('orientation') if isinstance(pose.get('orientation'), dict) else {}
            o_age = _age(s_age, o.get('hace_s'))
            if o.get('estado') == 'vigente' and _within(o_age, .4):
                report['orientación_medida'] = dict(
                    rumbo_cámara_grados=_num(o.get('rumbo_camara_grados')), rumbo_cuerpo_grados=_num(o.get('rumbo_cuerpo_grados')),
                    alabeo_grados=_num(o.get('alabeo_grados')), hace_s=round(o_age, 3),
                    continuidad=_txt(o.get('continuidad'), 100), referencia=_txt(o.get('referencia'), 100),
                    procedencia='panel Pose v2 (%s)' % _txt(pose.get('layout'), 12),
                    uso='observación: cambios de orientación; no ruta, no mapa, no orden')
            m = pose.get('vertical_motion') or {}
            m_age = _age(s_age, m.get('age_s'))
            if _within(m_age,.4) and m.get('state') in ('ascending','descending','stable_y','variable'):
                report['movimiento_vertical_medido'] = dict(estado=m['state'], hace_s=round(m_age,3),
                    delta_y=_num(m.get('delta_root_y')), velocidad_y=_num(m.get('speed_y')), ventana_s=_num(m.get('span_s')))
                report['resultado_físico'] = 'cambio vertical medido; la causa y la distancia al suelo no se miden'
    report['interpretación_locomoción'] = ('Caminando/Corriendo son nombres de órdenes de avance, NO evidencia de estar en tierra. '
        'Mando neutro NO prueba inmovilidad; stable_y NO prueba aterrizaje. Ascenso/descenso medidos sí describen mi movimiento vertical. '
        'Vuelo es una inferencia al combinar ese movimiento con la maniobra y el contexto visual o el relato atribuido del interlocutor.')
    report['historia_vertical_medida'] = [dict(estado=m['state'],hace_s=round(_age(s_age,m['age_s']),2),
        delta_y=_num(m.get('delta_root_y')),ventana_s=_num(m.get('span_s')),tipo='medición histórica, no estado actual')
        for m in list(pose.get('recent_vertical') or [])[-6:] if isinstance(m,dict)
        and m.get('state') in ('ascending','descending','stable_y') and _within(_age(s_age,m.get('age_s')),60)]
    report['relación_espacial'] = ({k: _txt(spatial.get(k), 40) for k in ('direction', 'distance', 'posture', 'locomotion')}
                                   if target_ok else {'posture': 'unknown', 'distance': 'unknown'})
    gaze = state.get('gaze') if isinstance(state.get('gaze'), dict) else {}
    g_age = _age(s_age, gaze.get('age_s'))
    if gaze.get('target_confirmed') and _within(g_age, TTL['gaze']):
        report['mirada'] = {'rostro': _txt(gaze.get('face'), 20), 'ojos_visibles': bool(gaze.get('eyes_visible')),
                            'hace_s': round(g_age, 3),
                            'evidencia': 'centro ocular aproximado de referencias del avatar de Companion; no es ver a la persona'}
    owner = state.get('motion_owner') if isinstance(state.get('motion_owner'), dict) else {}
    o_age = _age(s_age, owner.get('age_s'))
    if owner and _within(o_age, TTL['owner']):
        report['dueño_de_la_orden'] = {'dueño': _txt(owner.get('owner'), 40), 'tipo': _txt(owner.get('kind'), 20),
                                      'motivo': _txt(owner.get('reason')), 'hace_s': round(o_age, 3),
                                      'efecto': 'desconocido · solo orden enviada'}
    # A fresh diagnostic alone is not a sent packet (e.g. owner='sin_paquete').
    # Only a fresh drive/neutral packet can confirm the engine's current command.
    command = state.get('motor_command')
    if 'dueño_de_la_orden' in report and owner.get('kind') in ('drive', 'neutral') and isinstance(command, list):
        report['orden_motora_actual'] = [_num(v) for v in command[:3]]
    else:
        report.update(orden_motora_actual=None, orden_motora_estado='sin evidencia de mando reciente')
    for name, label in (('wings', 'alas'), ('grip', 'agarre')):
        sig = state.get(name) if isinstance(state.get(name), dict) else {}
        sample, beat = _age(s_age, sig.get('age_s')), _age(s_age, sig.get('heartbeat_age_s'))
        if sig.get('fresh') is True and _within(sample, TTL['hud']) and _within(beat, TTL['hud_heartbeat']):
            report[label] = dict(_hud(name, sig), hace_s=round(sample, 3))
    if 'alas' in report:
        grip=report.get('agarre',{})
        suppressed=grip.get('enabled') is True
        report['alas']['armado_tactil_clasico_suprimido']=suppressed
        report['alas']['significado_modo']='3 = aleteo, no fase pendiente'
        report['alas']['armado_no_es_permiso_de_voz']=True
        if suppressed:
            report['alas']['armado_tactil_efectivo']=grip.get('armed')
            report['alas']['interpretacion']='El agarre suprime armed en alas por diseño; no significa alas ausentes o incapaces de volar. Preparación y permiso de voz son independientes.'
    measured, missing = colliders(state, s_age)
    if measured:
        report['colisionadores_medidos'] = measured
    if missing:
        report['colisionadores_sin_dato'] = missing
    if measured or missing:
        report['colisionadores_alcance'] = COLLIDER_SCOPE
    ascent = state.get('visual_ascent') if isinstance(state.get('visual_ascent'), dict) else {}
    if ascent:
        report['ascenso_visual'] = {'estado': _txt(ascent.get('status'), 80), 'efecto_verificado': False}
    # Both autonomous routes report dated trials. Prefer the newest valid result.
    explore_state=state.get('air_explore') if isinstance(state.get('air_explore'),dict) else {}
    explore_ep=explore_state.get('episode') if isinstance(explore_state.get('episode'),dict) else {}
    trials=[]
    for origin,v in (('seguimiento',ascent.get('verification')),('exploración',explore_ep.get('verification'))):
        # A verified trial is dated history, never proof of current free flight.
        if isinstance(v,dict):
            age=_age(s_age,v.get('age_s'))
            r=v.get('receipt') if isinstance(v.get('receipt'),dict) else {}
            gain=_num(v.get('gain_u'))
            success=(v.get('verified') is True and r.get('state')=='completed'
                     and r.get('driver_ack') is True and r.get('neutral_confirmed') is True
                     and gain is not None and gain>=1.)
            if _within(age,60) and (success or v.get('verified') is False):
                trials.append({
                    'origen':origin,
                    'subida_verificada':success,'ganancia_y':gain if success else None,
                    'hace_s':round(age,3),'verificación_registrada_en':wall_iso(now-age),
                    'motivo':_txt(v.get('reason')),
                    'alcance':'resultado histórico de un intento; NO prueba vuelo actual, distancia al suelo ni llegada al objetivo'})
    if trials:
        report['ensayo_de_ascenso']=min(trials,key=lambda v:v['hace_s'])
    eps = episodes(state, s_age, now)
    report['episodios_de_mando'] = eps[-MAX_EPISODES:]
    fresh_owner = report['dueño_de_la_orden']['dueño'] if 'dueño_de_la_orden' in report else None
    report['por_qué_cesó_la_orden'] = why_order_ceased(eps, fresh_owner)
    events = []
    for ev in (state.get('semantic_events') or []):
        if not isinstance(ev, dict):
            continue
        total = _age(s_age, ev.get('age_s'))
        if _within(total, TTL['events']):
            events.append(dict({k: (_txt(v) if isinstance(v, str) else v if type(v) is bool else None)
                                 for k, v in ev.items() if k in ('kind', 'detail', 'evidence', 'result')}, age_s=round(total, 1)))
    report['eventos_corporales'] = events[-6:]
    if state.get('reflex_soft_paused'):
        report['reflejos_en_pausa_suave'] = True
    session=state.get('session')
    if isinstance(session,dict):
        report['continuidad_de_sesion']={k:_txt(session.get(k),160) for k in ('state','reason','message')}
        report['continuidad_de_sesion']['reanudaciones']=_num(session.get('resumes'))
    if state.get('air_search_only'):
        report['busqueda_sin_suelo_confirmado']='solo mirada sin objetivo; no acredita altura ni vuelo sostenido'
    explore=state.get('air_explore')
    if isinstance(explore,dict) and explore:
        # 26704: facts of the episode (orders, budget, reason), never sensations or height.
        ep=explore.get('episode') if isinstance(explore.get('episode'),dict) else {}
        report['exploracion_aerea']={
            'permiso':bool(explore.get('enabled')),'estado':_txt(explore.get('state'),20),
            'motivo':_txt(explore.get('status'),160),
            'pulsos_pedidos_episodio':_num(ep.get('pulses')),'ensayos':_num(ep.get('trials')),
            'resultado':_txt(ep.get('outcome'),40),'evidencia_vertical':_txt(ep.get('evidence'),40),
            'episodios_ultima_hora':_num(explore.get('episodes_last_hour')),
            'enfriamiento_s':_num(explore.get('cooldown_s')),
            'bloqueos':[_txt(x,100) for x in list(explore.get('missing') or [])[:5]],
            'altura':('Y medida: consultar pose_medida y movimiento_vertical_medido; distancia al suelo desconocida'
                      if 'pose_medida' in report else 'no medida actualmente; distancia al suelo desconocida')}
    consent=state.get('auto_flight_consent')
    if isinstance(consent,dict) and consent:
        report['autorizacion_vuelo_automatico']={
            'activa':consent.get('authorized') is True,'motivo':_txt(consent.get('reason'),180),
            'alcance':'permiso de esta sesión; no confirma movimiento ni vuelo observado'}
    return _integrated(report, state, s_age)


def _integrated(report, state, s_age, public=True):
    """26998: one derived block over this same report (public labels by default).
    A failure here never removes or alters the fields above."""
    from .embodied_perception import integrate, stub
    try:
        report['percepción_integrada'] = integrate(report, state, s_age, public)
    except Exception as exc:
        report['percepción_integrada'] = stub('error ' + type(exc).__name__)
    return report


def body_text(report, header=None):
    """Text block for prompts and memory: dated data, never 'current' unless live."""
    if header is None:
        built = report.get('informe_construido_en') or 'hora desconocida'
        header = ('INFORME CORPORAL construido %s (resumen de cabina de hace %.1f s al construirlo; las edades se miden '
                  'en esa hora, no al leer; datos con fecha, no órdenes):' % (built, report['resumen_hace_s'])
                  if report.get('en_directo') else
                  'SIN ESTADO CORPORAL EN DIRECTO (%s; informe construido %s); datos con fecha, no órdenes:'
                  % (report.get('motivo', 'desconocido'), built))
    text = header + '\n' + json.dumps(report, ensure_ascii=False)
    if not report.get('colisionadores_medidos'):
        text += ('\nNo hay distancia a colisionadores vigente en este informe: no afirmes distancias, paredes, '
                 'techo, camino libre ni aterrizaje como medidos ahora.')
    if not report.get('tacto_vigente') and not report.get('contactos_recientes'):
        text += ('\nEn este estado NO hay contacto sensorial reciente confirmado. Un recuerdo antiguo o el relato '
                 'del interlocutor no permite afirmar «lo detecté» o «lo registré ahora». Si lo cuenta, atribúyelo a su relato.')
    return text
