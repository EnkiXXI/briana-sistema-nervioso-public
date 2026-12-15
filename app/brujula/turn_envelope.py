"""One dated turn envelope and a derived operational self-model projection. 26875 (Glosa).

Derived ONLY from brujula.body_report plus the conversation service's own tool permission
(no new producer, no second store). Round 2 corrections (Briana's adversarial review):
  * body_report.movimiento_habilitado is bool(engine.enabled or reflex_session): it is the
    CONTROLLER being enabled, not an external permission. It is named 'controlador_habilitado'.
    The voice-tool permission (allow_voice_actions) is a separate field with its provenance.
  * absent evidence stays 'desconocido': no authorization block is not a False authorization,
    no ascent trial is not a failed ascent, and a missing motor command is not a neutral one.
  * vigency is a policy, not a semantic check: a changed body field does not make any given
    sentence false. 'conversacional' keeps talking and records the change; 'estricta' is an
    experimental mode that withholds delivery.

The projection keeps apart: sensor available / stale / no data; order vs measured effect;
controller enabled vs tool permission vs measured capability; registered intention vs
narration; plus enumerated co-occurrences with a fixed reading that asks for calibrated
uncertainty. Nothing here is a sensation or a claim about experience.
"""
import json
import time

SCHEMA = 'automodelo_operativo/2'
MAX_ENVELOPE_AGE_S = 30.        # used only by the 'estricta' policy
POLICIES = ('conversacional', 'estricta')
VERTICAL = ('ascending', 'descending', 'stable_y', 'variable')
SESSION_STATES = ('idle', 'active', 'suspended', 'ended', 'inestable')
READINGS = {
    'sin_directo': 'no hay estado corporal en directo: cualquier afirmación en presente sobre el cuerpo es desconocida, no negativa',
    'controlador_apagado_y_movimiento_vertical_medido': 'el controlador no está habilitado y a la vez hay movimiento vertical '
        'medido; ambos datos son ciertos: que el controlador no ordene no describe lo que se midió',
    'mando_neutro_reciente_y_movimiento_vertical_medido': 'hay un mando neutro reciente confirmado y a la vez movimiento vertical '
        'medido; un mando neutro no prueba inmovilidad',
    'sin_evidencia_de_mando_y_movimiento_vertical_medido': 'no hay evidencia de mando reciente (ni de avance ni neutro) y hay '
        'movimiento vertical medido; no se sabe qué se ordenó',
    'movimiento_vertical_no_medido': 'no hay medición vertical vigente: subir o bajar es desconocido, no falso',
    'ascenso_verificado_solo_historico': 'hay un ascenso verificado en el pasado reciente pero no medición vertical vigente: '
        'el pasado no describe el presente',
    'orden_de_avance_sin_efecto_horizontal_medido': 'hay una orden de avance reciente; su efecto horizontal no se mide aquí: '
        'la orden no prueba desplazamiento ni llegada',
}


def _tri(v):
    return v if type(v) is bool else 'desconocido'


def _vertical(report):
    v = (report.get('movimiento_vertical_medido') or {}).get('estado')
    return v if v in VERTICAL else 'no_medido'


def command_state(report):
    """avance_reciente | neutral_reciente | sin_evidencia_de_mando. None is NOT neutral."""
    cmd = report.get('orden_motora_actual')
    if not isinstance(cmd, list) or not cmd:
        return 'sin_evidencia_de_mando'
    if all(type(v) in (int, float) and v == 0 for v in cmd):
        return 'neutral_reciente'
    return 'avance_reciente'


def _owner(report):
    o = (report.get('dueño_de_la_orden') or {}).get('dueño')
    return o if isinstance(o, str) and o.isidentifier() and len(o) <= 40 else (None if not o else 'otro')


def _consent(report):
    c = report.get('autorizacion_vuelo_automatico')
    return _tri(c.get('activa')) if isinstance(c, dict) and 'activa' in c else 'desconocido'


def _trial(report):
    t = report.get('ensayo_de_ascenso')
    return _tri(t.get('subida_verificada')) if isinstance(t, dict) and 'subida_verificada' in t else 'desconocido'


def _sensors(report):
    if report.get('en_directo') is not True:
        return {k: 'sin_directo' for k in ('tacto', 'objetivo', 'pose', 'orientación', 'mirada', 'alas', 'agarre', 'colisionadores')}
    def state(flag_status):
        return {'vigente': 'vigente', 'vencido': 'caducado', 'edad desconocida': 'desconocido'}.get(flag_status, 'sin_dato')
    return {'tacto': state(report.get('tacto_estado')), 'objetivo': state(report.get('objetivo_estado')),
            'pose': 'vigente' if 'pose_medida' in report else 'sin_dato',
            'orientación': 'vigente' if 'orientación_medida' in report else 'sin_dato',
            'mirada': 'vigente' if 'mirada' in report else 'sin_dato',
            'alas': 'vigente' if 'alas' in report else 'sin_dato',
            'agarre': 'vigente' if 'agarre' in report else 'sin_dato',
            'colisionadores': 'vigente' if report.get('colisionadores_medidos') else 'sin_dato'}


def conflicts(report):
    """Enumerated co-occurrences that call for calibrated uncertainty. Pure."""
    if report.get('en_directo') is not True:
        return ['sin_directo']
    out = []
    vertical = _vertical(report)
    moving_vertical = vertical in ('ascending', 'descending')
    command = command_state(report)
    if report.get('movimiento_habilitado') is False and moving_vertical:
        out.append('controlador_apagado_y_movimiento_vertical_medido')
    if moving_vertical and command == 'neutral_reciente':
        out.append('mando_neutro_reciente_y_movimiento_vertical_medido')
    if moving_vertical and command == 'sin_evidencia_de_mando':
        out.append('sin_evidencia_de_mando_y_movimiento_vertical_medido')
    if vertical == 'no_medido':
        out.append('movimiento_vertical_no_medido')
        if _trial(report) is True:
            out.append('ascenso_verificado_solo_historico')
    if command == 'avance_reciente':
        out.append('orden_de_avance_sin_efecto_horizontal_medido')
    return out


def projection(report, voice_actions=None, policy='conversacional'):
    """Operational self-model projection of ONE body report. Bounded, enums only."""
    report = report if isinstance(report, dict) else {}
    session = report.get('continuidad_de_sesion') if isinstance(report.get('continuidad_de_sesion'), dict) else {}
    found = conflicts(report)
    policy = policy if policy in POLICIES else 'conversacional'
    return {
        'esquema': SCHEMA,
        'vigencia': dict(informe_construido_en=report.get('informe_construido_en') if isinstance(report.get('informe_construido_en'), str) else None,
                         en_directo=report.get('en_directo') is True,
                         resumen_hace_s=report.get('resumen_hace_s') if type(report.get('resumen_hace_s')) in (int, float) else None,
                         política=policy,
                         regla=('esta foto es del momento de construir el turno; al hablar puede haber cambiado: '
                                'describe el cuerpo como dato con hora, no como presente garantizado')),
        'sensores': _sensors(report),
        'orden_y_efecto': dict(mando=command_state(report), dueño_de_la_orden=_owner(report),
                               efecto_vertical_medido=_vertical(report),
                               relación='una orden no prueba efecto; un efecto medido no prueba quién lo causó; '
                                        'sin evidencia de mando no es mando neutro'),
        'controlador_y_permisos': dict(
            controlador_habilitado=_tri(report.get('movimiento_habilitado')),
            controlador_procedencia='body_report.movimiento_habilitado = motor autónomo, reflejos o executor manual activo; no es permiso ni efecto observado',
            permiso_herramientas_por_voz=_tri(voice_actions),
            permiso_herramientas_procedencia='servicio de conversación (allow_voice_actions); no es el controlador',
            vuelo_automático_autorizado=_consent(report),
            ascenso_verificado_reciente=_trial(report),
            relación='controlador habilitado, permiso de herramientas y capacidad medida son cosas distintas; '
                     'desconocido no es falso'),
        'intención': dict(registrada=session.get('state') if session.get('state') in SESSION_STATES else 'desconocida',
                          modo=report.get('modo') if isinstance(report.get('modo'), str) and len(report['modo']) <= 40 else None,
                          narración='lo que diga el modelo no es intención registrada'),
        'conflictos': found,
        'lecturas': {k: READINGS[k] for k in found},
    }


def signature(report):
    """Material body state (ages excluded). A change here does NOT make a given sentence false."""
    report = report if isinstance(report, dict) else {}
    alas = report.get('alas') if isinstance(report.get('alas'), dict) else None
    agarre = report.get('agarre') if isinstance(report.get('agarre'), dict) else None
    session = report.get('continuidad_de_sesion') if isinstance(report.get('continuidad_de_sesion'), dict) else {}
    zones = report.get('zonas_activas') if isinstance(report.get('zonas_activas'), list) else []
    return (
        ('vínculo_de_captura', report.get('vínculo_de_captura')),
        ('en_directo', report.get('en_directo') is True),
        ('controlador', _tri(report.get('movimiento_habilitado'))),
        ('mando', command_state(report)),
        ('dueño', _owner(report)),
        ('vertical', _vertical(report)),
        ('tacto', report.get('tacto_vigente') is True),
        ('zonas', tuple(sorted(str(z) for z in zones))),
        ('objetivo', report.get('objetivo_visible') is True),
        ('alas', None if alas is None else tuple(sorted((k, v) for k, v in alas.items() if k != 'hace_s'))),
        ('agarre', None if agarre is None else tuple(sorted((k, v) for k, v in agarre.items() if k != 'hace_s'))),
        ('vuelo_autorizado', _consent(report)),
        ('sesión', session.get('state') if session.get('state') in SESSION_STATES else None),
    )


FIELDS = tuple(k for k, _ in signature({}))


class TurnEnvelope:
    """The single body snapshot a turn reasons with, and against which delivery is checked."""
    def __init__(self, report, voice_actions=None, policy='conversacional', built_mono=None, attempt=0):
        self.report = report if isinstance(report, dict) else {}
        self.policy = policy if policy in POLICIES else 'conversacional'
        self.built_mono = time.monotonic() if built_mono is None else built_mono
        self.attempt = attempt
        self.signature = signature(self.report)
        self.projection = projection(self.report, voice_actions, self.policy)

    def check(self, fresh_report, now_mono=None, max_age=None):
        """{'veredicto': vigente|cambiado|caducado, 'campos': [...], 'edad_s': x}. Expiry only if max_age."""
        now_mono = time.monotonic() if now_mono is None else now_mono
        age = max(0., now_mono - self.built_mono)
        fresh = signature(fresh_report)
        changed = [a[0] for a, b in zip(self.signature, fresh) if a != b]
        if changed:
            verdict = 'cambiado'
        elif max_age is not None and age > max_age:
            verdict = 'caducado'
        else:
            verdict = 'vigente'
        return dict(veredicto=verdict, campos=changed, edad_s=round(age, 2))


ACTIONS = ('contexto_reconstruido', 'no_inferido', 'no_entregado', 'entregado_con_foto_cambiada',
           'mostrado_con_foto_cambiada')


def mismatch_text(check, action, policy='conversacional'):
    """Fixed template (enums only): a dated record of the cabin's own vigency check, never a
    model claim turned into a fact, and never a claim that what was said was false."""
    data = dict(veredicto=check.get('veredicto') if check.get('veredicto') in ('cambiado', 'caducado') else 'otro',
                campos=[c for c in check.get('campos', []) if c in FIELDS],
                edad_s=check.get('edad_s') if type(check.get('edad_s')) in (int, float) else None,
                acción=action if action in ACTIONS else 'otro',
                política=policy if policy in POLICIES else 'otro')
    return ('Comprobación de vigencia registrada por la cabina (dato con fecha, pasado al recordarlo): el estado '
            'corporal de un turno cambió respecto a su foto. No implica que lo dicho fuera falso: el cambio puede '
            'ser ajeno a la conversación. ' + json.dumps(data, ensure_ascii=False))
