"""Who owned the FINAL packet sent to the pad, and why. 0.1.11, observational.

Computed from the packet actually sent (or the absence of one) plus the
arbitration flags of that same control tick. It changes no behaviour, never
claims that a movement, takeoff or height happened: a packet is an order, its
effect is 'desconocido'.
"""

EFFECT = 'desconocido · solo orden enviada'


def guard_reason(ctx):
    for key, text in (('source_live', 'sin captura GFN en vivo'), ('focus', 'GFN sin foco'),
                      ('not_frozen', 'imagen congelada'), ('frame_fresh', 'captura sin imagen fresca'),
                      ('ui_fresh', 'interfaz sin latido'), ('resource', 'reserva de GPU insuficiente'),
                      ('driver_ready', 'mando no listo'), ('isolated', 'mando sin aislamiento confirmado')):
        if not ctx.get(key, True):
            return text
    return None


def final_owner(packet, ctx):
    """packet: dict actually sent, or None. ctx: flags of the same tick."""
    base = dict(effect=EFFECT, seq=packet.get('seq') if packet else None, stamp=ctx.get('now'))
    if packet is None:
        key = 'no_pipe' if not ctx.get('pipe') else 'driver_not_ready'
        return dict(base, owner='sin_paquete', kind=None, reason_key=key,
                    reason='mando no conectado' if not ctx.get('pipe') else 'mando no listo')
    moving = bool(any(packet.get('axes') or ()) or packet.get('strafe') or packet.get('jump')
                  or packet.get('buttons') or packet.get('dpad', 'none') != 'none' or packet.get('flight'))
    out = dict(base, kind=packet['kind'], axes=tuple(packet.get('axes') or ()), strafe=packet.get('strafe', 0.),
               jump=bool(packet.get('jump')), flight=bool(packet.get('flight')), takeoff=packet.get('takeoff'),
               manual_id=packet.get('manual_id'), moving_command=moving)
    source = ctx.get('manual_source')
    if packet['kind'] == 'drive' and source:
        return dict(out, owner=source, reason_key=source, reason={'manual_mcp': 'orden manual por herramienta',
                                               'agarre': 'mano agarrada (tirón)',
                                               'despegue_mano': 'secuencia de despegue por mano',
                                               'alas': 'mando de alas clásico',
                                               'ascenso_visual': 'secuencia de ascenso visual',
                                               'exploracion_aerea': 'iniciativa aérea acotada (orden; medición Pose independiente)'}.get(source, source))
    if packet['kind'] == 'neutral' or not moving:
        reason = guard_reason(ctx)
        key = 'guard:' + reason if reason else None
        if reason is None:
            quiet = bool(ctx.get('reflex_session') and not ctx.get('enabled'))
            if ctx.get('suspended') and not ctx.get('enabled') and not ctx.get('reflex_session'):
                # Field 26695: intent kept, movement suspended until stable fresh capture.
                reason, key = 'sesión suspendida: esperando captura estable', 'suspended'
            elif not ctx.get('enabled') and not ctx.get('reflex_session'):
                reason, key = 'pausa o sesión no iniciada', 'paused'
            elif ctx.get('soft_paused'):
                reason = 'pausa suave (gesto de cabeza)' + (' · reflejos en pausa' if quiet else '')
                key = 'soft_pause_reflexes' if quiet else 'soft_pause'
            elif ctx.get('gesture_engaged'):
                reason, key = 'gesto de cabeza en curso', 'head_gesture'
            elif ctx.get('handoff_wait'):
                reason, key = 'esperando una observación nueva tras la interacción', 'handoff_wait'
            elif ctx.get('manual_busy'):
                reason, key = 'control manual soltando el mando', 'manual_settling'
            elif ctx.get('chat'):
                reason, key = 'charla por herramienta: sin movimiento', 'chat_still'
            elif ctx.get('grip_owned'):
                reason, key = 'agarre retiene el movimiento (neutral)', 'grip_hold'
            elif ctx.get('ascent_owned'):
                reason, key = 'ascenso visual asentando (neutral)', 'ascent_settling'
            elif quiet:
                reason, key = 'quieta · tacto activo, sin contacto', 'quiet_ready'
            else:
                reason, key = 'piloto sin orden de movimiento: ' + str(ctx.get('pilot_state', '')), 'pilot_idle'
        return dict(out, owner='neutral', reason=reason, reason_key=key)
    if ctx.get('reflex'):
        return dict(out, owner='reflejo_tacto', reason_key='reflex', reason='reflejo de contacto fresco')
    if ctx.get('touch_looking'):
        return dict(out, owner='giro_tacto', reason_key='touch_turn', reason='giro breve hacia un contacto')
    if ctx.get('maneuver'):
        return dict(out, owner='maniobra', reason_key='maneuver', reason='maniobra lateral acotada')
    if ctx.get('chat'):
        # Tool chat never translates: only camera look (or a brief idle gesture).
        return dict(out, owner='chat_mirada', reason_key='chat_look', reason='charla: solo mirada de cámara, sin desplazamiento')
    if ctx.get('search_active'):
        # Phase names are a fixed vocabulary; the free-text pilot state is not part of the key.
        return dict(out, owner='busqueda_automatica', reason_key='search:' + str(ctx.get('search_phase', '')),
                    reason='búsqueda/exploración: ' + str(ctx.get('search_phase', '')))
    return dict(out, owner='piloto', reason_key='pilot:' + str(ctx.get('mode', '')),
                reason=str(ctx.get('mode', '')) + ' · ' + str(ctx.get('pilot_state', '')))
