"""Integrated, dated perception over ONE body report. 26998 (Glosa). Pure, bounded.

Sorts what the cabin already knows into four kinds, each item with its age:

    observado    fresh sensor of THIS report (TTLs already applied by body_report)
    recordado    registered history: contacts, orders, trials, the local map
    inferido     a combination that is plausible but not measured (cause, place)
    desconocido  what nothing here measures (author of a contact, rising, place...)

plus 'discrepancias': prediction errors between what an order / the map expects
and what a FRESH sensor says (a stale or uncalibrated source is 'desconocido',
not a discrepancy, so it adds no rule to the turn). The fresh sensor always wins; the map never
places me somewhere by itself, an order never proves I rose, a contact never
identifies who touched me.

Sources: the already-validated body report, plus two OPTIONAL summary fields
produced by the UI summary (see spatial_memory_snapshot / support_snapshot).
Their absence adds one short 'desconocido' line and changes nothing else:
the old sensors, their TTLs, the envelope signature and exploration are
untouched. Nothing here commands motion, grants permission or reaches a device.
"""
import json
import math

from .body_report import COLLIDERS, COLLIDER_TTL, FUTURE_TOLERANCE, _age, _num, _txt

SCHEMA = 'percepción_integrada/1'
MAP_SCHEMA = 'spatial_memory/1'
MAP_TTL = 30.           # never exceed producer voxel TTL
PLACE_TTL = 2.          # the map's own localisation estimate
SUPPORT_TTL = COLLIDER_TTL
CABIN_SUPPORT_TTL = .1
COLLIDER_TOLERANCE_U = .5
MAX_PLACES = 3
MAX_ITEMS = dict(observado=7, recordado=4, inferido=3, desconocido=5, discrepancias=4)
MAX_BLOCK_CHARS = 1400  # explicit prompt budget of the whole block (JSON characters)
ITEM = 150
ASCENT_OWNERS = ('ascenso_visual', 'exploracion_aerea', 'despegue_mano')   # motion_owner.final_owner sources
SUPPORT_STATES = {'near_root': 'rayo inferior toca un colisionador a ras de la raíz (no prueba suelo caminable ni apoyo estable)',
                  'separated': 'separada del colisionador inferior (no prueba vuelo ni altura al suelo)'}
LECTURA = ('hay discrepancia entre lo esperado y lo medido: prevalece el sensor fresco; dilo con naturalidad '
           '(«noto X aunque esperaba Y»), no confirmes lo que falta y, si interesa, propone mirar o comprobar '
           'con los controles actuales. No es una orden ni un permiso: la conversación no mueve el cuerpo.')
# Fixed cabin rule added to the prompt core ONLY when there is a discrepancy (no disclaimer per turn).
CONDUCT = ('Si percepción_integrada trae discrepancias: el sensor fresco manda sobre la orden, el mapa o el recuerdo. '
           'Cuéntalo en primera persona y con naturalidad, sin confirmar datos ausentes; puedes proponer observar o '
           'verificar, pero no ordenes movimiento ni concedas permisos.')


def _s(v):
    return None if v is None else round(v, 2)


def _label(entry, public):
    """Place label; private (default) labels never reach a public prompt."""
    if not isinstance(entry, dict):
        return None
    label = _txt(entry.get('label'), 40)
    if not label:
        return None
    return label if not public or entry.get('privacy') == 'public' else 'lugar privado'


def _epoch(v):
    return str(v)[:40] if type(v) in (str, int) and str(v) else None


def _interval(v):
    if isinstance(v, (list, tuple)) and len(v) == 2:
        lo, hi = _num(v[0]), _num(v[1])
        if lo is not None and hi is not None and 0 <= lo <= hi:
            return lo, hi
    return None


def spatial_memory(raw, s_age, live, public=True):
    """(summary, usable, why_not). usable = may support an INFERENCE of place this turn."""
    if not isinstance(raw, dict) or not raw:
        return None, False, 'sin mapa local en el resumen'
    if not live:return None,False,'sin percepción actual'
    unavailable = {
        'calibration_missing': 'mapa sin calibración',
        'calibration_invalid': 'calibración del mapa inválida',
        'world_or_body_unknown': 'mundo o cuerpo sin identificar',
        'body_changed_requires_calibration': 'cuerpo cambiado: falta recalibración',
        'context_changed': 'vínculo del mapa con el contexto actual no vigente',
    }
    if raw.get('reason') in unavailable:
        return None,False,unavailable[raw['reason']]
    # An accepted pose without any ray evidence is not a malformed timestamp.
    if raw.get('age_s') is None and raw.get('cells_total') == 0 and not raw.get('places'):
        return None,False,'mapa sin impactos vigentes'
    age = _age(s_age, raw.get('age_s'))
    epoch, live_epoch = _epoch(raw.get('epoch')), _epoch(raw.get('live_epoch'))
    same = 'desconocido' if epoch is None or live_epoch is None else epoch == live_epoch
    calibrated = raw.get('calibrated') if type(raw.get('calibrated')) is bool else 'desconocido'
    if raw.get('schema') != MAP_SCHEMA:
        state = 'esquema_desconocido'
    elif not live:
        state = 'sin_directo'
    elif age is None:
        state = 'edad_inválida'
    elif same is False:
        state = 'época_distinta'
    elif same is not True:
        state = 'época_desconocida'
    elif calibrated is not True:
        state = 'no_calibrado'
    elif raw.get('localized') is False:
        state = 'sin_pose_vigente'
    elif age > MAP_TTL:
        state = 'caducado'
    else:
        state = 'utilizable'
    places = []
    for p in list(raw.get('places') or [])[:MAX_PLACES]:
        label = _label(p, public)
        if label:
            places.append(dict(etiqueta=label, hace_s=_s(_age(s_age, p.get('age_s')))))
    out = dict(estado=state, procedencia=_txt(raw.get('provenance'), 60) or 'desconocida',
               solo_sombra=raw.get('shadow_only') if type(raw.get('shadow_only')) is bool else 'desconocido',
               calibrado=calibrated, misma_época=same, actualizado_hace_s=_s(age), lugares=places,
               uso='recuerdo del espacio; no guía el motor ni autoriza movimiento')
    return out, state == 'utilizable', None if state == 'utilizable' else state


def _ascent_ordered(report):
    """Only a FRESH order owner (<= 1 s, body_report) from an ascent source. 'ascenso_visual' and
    'exploracion_aerea' blocks exist while idle and keep the last episode: they are not an order."""
    owner = report.get('dueño_de_la_orden') or {}
    return owner.get('dueño') in ASCENT_OWNERS and owner.get('tipo') == 'drive'


def cabin_support_value(state, s_age, live):
    """Read the cabin's boolean, never derive support from a ray or an order."""
    raw = state.get('cabin_support') or {}
    age = _age(s_age, raw.get('age_s'))
    if (not live or raw.get('context_valid') is not True or age is None
            or age > CABIN_SUPPORT_TTL or type(raw.get('ready')) is not bool):
        return 'sin dato'
    return 'comprobado' if raw['ready'] else 'no comprobado'


def integrate(report, state, s_age, public=True):
    """The block. `report` is body_report's own output; `state` is read ONLY for the
    two optional fields spatial_memory / surface_support."""
    report = report if isinstance(report, dict) else {}
    state = state if isinstance(state, dict) else {}
    live = report.get('en_directo') is True
    obs, mem, inf, unk, disc = [], [], [], [], []
    checked_support = cabin_support_value(state, s_age, live)
    if checked_support == 'sin dato':
        unk.append('apoyo estable comprobado por la cabina: sin dato vigente')
    else:
        # First so a rich sensor report cannot trim away the independent cabin verdict.
        if (state.get('cabin_support') or {}).get('scope')=='capture_segment':
            obs.append(('apoyo próximo estable en neutro observado en este tramo de captura; no prueba mismo cuerpo, mundo ni lugar'
                if checked_support=='comprobado' else 'cabina aún comprobando apoyo en este tramo; no prueba ausencia de superficie'))
        else:
            obs.append('apoyo estable según la cabina: %s (no clasifica la superficie ni prueba su ausencia)' % checked_support)
    if not live:
        unk.append('estado corporal actual (%s)' % _txt(report.get('motivo') or 'sin directo', 80))
    else:
        if report.get('tacto_vigente'):
            zones = ', '.join(report.get('zonas_activas') or []) or 'sin zona activa'
            obs.append('tacto: %s (hace %s s; HUD de contacto)' % (zones, report.get('tacto_hace_s')))
        if report.get('objetivo_visible'):
            obs.append('referencia visual «%s» visible (hace %s s)' % (report.get('referencia_elegida') or '?', report.get('objetivo_hace_s')))
        if report.get('mirada'):
            obs.append('mirada sobre el centro ocular aproximado (hace %s s)' % report['mirada'].get('hace_s'))
        v = report.get('movimiento_vertical_medido')
        if v:
            obs.append('movimiento vertical %s (hace %s s)' % (v.get('estado'), v.get('hace_s')))
        o = report.get('orientación_medida')
        if o and o.get('rumbo_cuerpo_grados') is not None:
            obs.append('orientación: rumbo del cuerpo %s° (hace %s s)' % (o.get('rumbo_cuerpo_grados'), o.get('hace_s')))
        cm = report.get('colisionadores_medidos') or {}
        if cm:
            obs.append('rayos: ' + ', '.join('%s %.2f–%.2f u' % (k, r['distancia_min_u'], r['distancia_max_u'])
                                              for k, r in list(cm.items())[:4]) + ' (distancia, no camino libre)')
        sup = state.get('surface_support') if isinstance(state.get('surface_support'), dict) else {}
        sup_age = _age(s_age, sup.get('age_s'))
        if sup.get('state') in SUPPORT_STATES and sup_age is not None and sup_age <= SUPPORT_TTL:
            obs.append('%s (hace %.2f s)' % (SUPPORT_STATES[sup['state']], sup_age))
        else:
            unk.append('apoyo bajo el cuerpo (sin dato vigente)')
        # Order vs measured effect (vertical): an order never proves rising.
        if _ascent_ordered(report):
            if not v:
                unk.append('si la orden de ascenso me elevó (sin medición vertical vigente)')
            elif v.get('estado') == 'ascending':
                inf.append('la subida medida coincide con una orden de ascenso; la causa no se mide')
            else:
                disc.append(dict(clave='orden_de_ascenso_sin_subida_medida',
                                 nota='hay orden de ascenso vigente pero la pose mide %s: no confirmo que esté subiendo '
                                      '(el efecto puede tardar)' % v.get('estado')))
        elif not v:
            unk.append('subir o bajar ahora (sin medición vertical)')
    # Contacts: present or remembered, never an identified author.
    recent = report.get('contactos_recientes') or []
    for c in recent[-2:]:
        mem.append('contacto registrado en %s hace %s s' % (c.get('zonas') or 'zona sin nombre', c.get('hace_s')))
    if report.get('tacto_vigente') or recent:
        unk.append('quién me tocó (el contacto no identifica autor)')
        if live and report.get('objetivo_visible') and report.get('tacto_vigente'):
            inf.append('el contacto coincide con una referencia visible: coincidencia, no autoría')
    why = report.get('por_qué_cesó_la_orden') or {}
    if why.get('status') == 'cesó':
        mem.append('orden de %s cesó hace %s s (%s); no prueba llegada' % (why.get('order_owner'), why.get('age_s'), why.get('reason_key')))
    elif why.get('status') in ('orden_en_curso', 'última_orden_registrada_sin_estado_actual'):
        mem.append('orden de %s registrada hace %s s; efecto desconocido' % (why.get('owner'), why.get('age_s')))
    trial = report.get('ensayo_de_ascenso')
    if trial:
        mem.append('ensayo de ascenso %s hace %s s (histórico)' % ('verificado' if trial.get('subida_verificada') else 'no verificado', trial.get('hace_s')))
    # Local map: memory, at best an inference of place, never an observation.
    raw = state.get('spatial_memory')
    summary, usable, why_not = spatial_memory(raw, s_age, live, public)
    if summary is None:
        unk.append('lugar actual (%s)' % why_not)
    else:
        names = ', '.join(p['etiqueta'] for p in summary['lugares']) or 'sin lugares con nombre'
        count=raw.get('cells_total')
        if type(count) is int and 0<count<=4096:
            mem.append('registré impactos en %s celdas; el más reciente hace %s s (recuerdo, no medición actual)' % (count,summary['actualizado_hace_s']))
        elif summary['lugares']:
            mem.append('mapa local (%s, %s): %s' % (summary['procedencia'], summary['estado'], names))
        cur = raw.get('current_place') if isinstance(raw.get('current_place'), dict) else {}
        label = _label(cur, public)
        cur_age = _age(s_age, cur.get('age_s'))
        conf = _num(cur.get('confidence'))
        pose_ok = report.get('posición_o_ángulo_medido') is True
        if label and usable and pose_ok and cur_age is not None and cur_age <= PLACE_TTL and conf is not None and 0 <= conf <= 1:
            inf.append('probablemente en «%s» según el mapa calibrado de esta época (confianza %.2f, hace %.2f s)' % (label, conf, cur_age))
        elif label:
            # A validity limit, not a prediction error: 'desconocido', so an uncalibrated or old map
            # does not add a rule/reading to every turn.
            reason = why_not or ('sin pose vigente' if not pose_ok else 'estimación sin edad/confianza válida o vieja')
            unk.insert(0, 'lugar actual: el mapa nombra «%s» pero %s; no afirmo estar allí' % (label, reason))
        else:
            unk.append('lugar actual (el mapa no estima posición)')
        pred = raw.get('predicted_colliders') if isinstance(raw.get('predicted_colliders'), dict) else {}
        measured = report.get('colisionadores_medidos') or {}
        if usable:
            for name, label_c in COLLIDERS.items():
                p, m = _interval(pred.get(name)), measured.get(label_c)
                if p and m and (p[1] + COLLIDER_TOLERANCE_U < m['distancia_min_u'] or m['distancia_max_u'] + COLLIDER_TOLERANCE_U < p[0]):
                    disc.append(dict(clave='mapa_contradice_rayo',
                                     nota='el mapa esperaba %s a %.2f–%.2f u y el rayo mide %.2f–%.2f u: prevalece el rayo'
                                          % (label_c, p[0], p[1], m['distancia_min_u'], m['distancia_max_u'])))
        elif pred:
            unk.append('si el mapa coincide con los rayos (mapa %s: sin comparar)' % summary['estado'])
    block = dict(esquema=SCHEMA, observado=obs, recordado=mem, inferido=inf, desconocido=unk,
                 discrepancias=[dict(clave=d['clave'], nota=_txt(d['nota'], ITEM)) for d in disc])
    for key, limit in MAX_ITEMS.items():
        block[key] = [x if key == 'discrepancias' else _txt(x, ITEM) for x in block[key][:limit]]
    # Invalid/expired map metadata remains diagnostic, not a large repeated prompt block.
    if summary is not None and usable:
        block['memoria_espacial'] = summary
    if block['discrepancias']:
        block['lectura'] = LECTURA
    return bound(block)


def bound(block):
    """Explicit budget: drop least decisive data first, never cut JSON."""
    if len(json.dumps(block, ensure_ascii=False)) > MAX_BLOCK_CHARS and 'memoria_espacial' in block:
        block['memoria_espacial'] = {k: block['memoria_espacial'][k] for k in ('estado', 'calibrado', 'misma_época', 'uso')}
    if len(json.dumps(block, ensure_ascii=False)) > MAX_BLOCK_CHARS:
        block.pop('memoria_espacial', None)
    for key in ('desconocido', 'recordado', 'inferido', 'observado'):
        while len(json.dumps(block, ensure_ascii=False)) > MAX_BLOCK_CHARS and len(block[key]) > 1:
            block[key].pop()
    if len(json.dumps(block, ensure_ascii=False)) > MAX_BLOCK_CHARS:
        return stub('presupuesto', [d['clave'] for d in block['discrepancias']])
    return block


def stub(reason, keys=()):
    return dict(esquema=SCHEMA, omitido=reason, discrepancias=[dict(clave=k) for k in list(keys)[:4]],
                nota='sin bloque integrado en este turno: no significa ausencia de cuerpo ni de discrepancias')


# ---------------------------------------------------------------- producer interface (for ui.conversation_state)
def _age_of(stamp, now):
    s = _num(stamp)
    if s is None or _num(now) is None or s > now + FUTURE_TOLERANCE:
        return None
    return round(max(0., now - s), 4)


def spatial_memory_snapshot(status, now):
    """Compact copy of the local map status for the UI summary. Ages are computed HERE
    from the producer's monotonic stamps (as collider_snapshot); a future/NaN stamp
    gives age None (reported as invalid). Empty dict when there is no map."""
    if callable(getattr(status, 'status', None)):
        status = status.status()
    if not isinstance(status, dict) or not status:
        return {}
    def place(p):
        return dict(label=_txt(p.get('label'), 40), privacy='public' if p.get('privacy') == 'public' else 'private',
                    age_s=_age_of(p.get('stamp'), now), confidence=_num(p.get('confidence')))
    cur = status.get('current_place')
    return dict(schema=_txt(status.get('schema'), 30), provenance=_txt(status.get('provenance'), 60),
                reason=_txt(status.get('reason'),60),localized=status.get('localized'),
                cells_total=status.get('cells_total') if type(status.get('cells_total')) is int else 0,
                shadow_only=status.get('shadow_only'), calibrated=status.get('calibrated'),
                epoch=_epoch(status.get('epoch')), live_epoch=_epoch(status.get('live_epoch')),
                age_s=_age_of(status.get('stamp'), now),
                places=[place(p) for p in list(status.get('places') or [])[:MAX_PLACES] if isinstance(p, dict)],
                current_place=place(cur) if isinstance(cur, dict) else None,
                predicted_colliders={k: list(_interval(v)) for k, v in (status.get('predicted_colliders') or {}).items()
                                     if k in COLLIDERS and _interval(v)} if isinstance(status.get('predicted_colliders'), dict) else {})


def support_snapshot(state, stamp, now):
    """{'state': near_root|separated|unknown, 'age_s'} from surface_support results."""
    return dict(state=state if state in SUPPORT_STATES else 'unknown', age_s=_age_of(stamp, now))
