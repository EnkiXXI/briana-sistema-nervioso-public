"""Bounded turn-local history. No devices, persistence, identity claims or motor authority."""
from collections import deque
import math

TTL = 120.
MAX_EVENTS = 3


class PerceptionContinuity:
    def __init__(self):
        self.context = None
        self.previous = None
        self.last = None
        self.events = deque(maxlen=MAX_EVENTS)
        self.flow_context = None
        self.flow_previous = None
        self.flow_last = None
        self.flow_events = deque(maxlen=MAX_EVENTS)

    def observe(self, state, report, sid, scope, now, age):
        """Window availability and body history have independent authority."""
        body = self._observe_body(state, report, sid, scope, now, age)
        flow = state.get('flow_context') or {}
        valid = type(now) in (int,float) and math.isfinite(now)
        key = (sid,scope,flow.get('flow_epoch')) if flow.get('schema')=='capture_context/1' and flow.get('flow_epoch') else None
        if not valid or key is None or key!=self.flow_context or (self.flow_last is not None and now<self.flow_last):
            self.flow_events.clear();self.flow_previous=None
        self.flow_context=key;self.flow_last=now if valid else None
        if key is None or not valid:return body
        # These are availability events, NOT motion, location, support or avatar events.
        current={'imagen_disponible':report.get('en_directo') is True}
        if self.flow_previous is not None and current!=self.flow_previous:
            self.flow_events.append((now,{'imagen_disponible':{'antes':self.flow_previous['imagen_disponible'],'ahora':current['imagen_disponible']}}))
        self.flow_previous=current
        while self.flow_events and now-self.flow_events[0][0]>TTL:self.flow_events.popleft()
        window=[dict(cambios=changes,registrado_hace_s=round(now-stamp,2),
            procedencia='disponibilidad del flujo de ventana; no prueba mismo cuerpo, mundo o lugar') for stamp,changes in self.flow_events]
        # Prefer the most recent events; fixed total budget across both authorities.
        return sorted(body+window,key=lambda e:e['registrado_hace_s'],reverse=True)[-MAX_EVENTS:]

    def _observe_body(self, state, report, sid, scope, now, age):
        """Ages mean time since NOTICED at a conversation build, not physical onset.

        Rebuilds/polls never refresh a remembered event. Loss/change of binding,
        session/channel or clock reversal clears history without inventing a change.
        """
        epoch = state.get('perception_context')
        valid = type(now) in (int, float) and math.isfinite(now)
        context = (sid, scope, epoch) if isinstance(epoch, str) and epoch else None
        if context and (state.get('flow_context') or {}).get('schema')=='capture_context/1':
            context += ((state.get('flow_context') or {}).get('pose_segment'),)
        if not valid or context is None or context != self.context or (self.last is not None and now < self.last):
            self.events.clear()
            self.previous = None
        self.context = context
        self.last = now if valid else None
        if context is None or not valid:
            return []
        from .embodied_perception import spatial_memory, cabin_support_value
        # The caller passes the dated report and current summary; never recalculate
        # summary age against monotonic time (the summary uses wall time).
        live = report.get('en_directo') is True
        summary, usable, why = spatial_memory(state.get('spatial_memory'), age, live)
        current = dict(mapa='utilizable' if usable else why,
                       apoyo=cabin_support_value(state, age, live))
        if (state.get('flow_context') or {}).get('schema')!='capture_context/1':current['directo']=live
        if self.previous is not None:
            # An absent/expired support reading is not evidence that support
            # changed. It remains unknown in PRESENT perception; history neither
            # repeats nor turns a brief TTL gap into a bodily event.
            support_known=current['apoyo']!='sin dato' and self.previous['apoyo']!='sin dato'
            changes = {k: {'antes': self.previous[k], 'ahora': value}
                       for k, value in current.items() if value != self.previous[k] and (k!='apoyo' or support_known)}
            if changes:
                self.events.append((now, changes))
            if current['apoyo']=='sin dato':current['apoyo']=self.previous['apoyo']
        self.previous = current
        while self.events and now - self.events[0][0] > TTL:
            self.events.popleft()
        return [dict(cambios=changes, registrado_hace_s=round(now-stamp, 2),
                     procedencia='cambio advertido entre turnos; no mide cuándo ocurrió ni su causa')
                for stamp, changes in self.events]
