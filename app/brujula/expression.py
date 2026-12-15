"""Explicit same-agent expression intent. No text classification or device I/O.

GFN has no local OSC endpoint. Delivery uses the existing guarded gamepad and
the avatar menu, one observed step at a time. Only a post-action visual receipt
may mark delivery; creating an intent never means an animation played.
"""
from collections import OrderedDict
import math
import random

LABELS = {13:'Contenta',14:'Reír',15:'Dudar',16:'Preguntar',17:'Quejarme',
          18:'Explicarme',19:'Celebrar',20:'Saludar',21:'Triste',22:'Asentir',
          23:'Negar',24:'Molesta'}
FAMILIES = {'contenta':(13,22), 'alegre':(14,19), 'dudosa':(15,16),
            'queja':(17,18), 'molesta':(24,17), 'triste':(21,),
            'saludo':(20,), 'acuerdo':(22,), 'negativa':(23,)}
MOODS = ('neutral','contenta','alegre','dudosa','molesta','triste')

class ExpressionCoordinator:
    def __init__(self, choose=None):
        self.choose=choose or random.choice
        self.mood='neutral';self.mood_until=0.;self.last={};self.pending=None
        self.receipts=OrderedDict();self.next_after=0.;self.note='Sin gesto solicitado'

    def tick(self, now):
        if now>=self.mood_until:self.mood='neutral'
        if self.pending and now>=self.pending['deadline']:
            self.pending.update(state='expired',reason='Caducó sin confirmación visual',played=False)
            self.pending=None

    def cancel(self, now, reason='Pausa/F8 o cambio de fuente'):
        if self.pending:self.pending.update(state='cancelled',reason=reason,played=False)
        self.pending=None;self.mood='neutral';self.mood_until=0.;self.note=reason

    def request(self, args, now, generation):
        self.tick(now)
        key=args.get('request_id','')
        if not isinstance(key,str) or not key.strip() or len(key)>100:raise ValueError('request_id requerido')
        payload=dict(args)
        if key in self.receipts:
            row=self.receipts[key]
            if row['request']!=payload:raise ValueError('request_id ya usado con otra intención')
            return dict(row,replayed_receipt=True)
        mood=args.get('mood',self.mood);family=args.get('gesture')
        if mood not in MOODS:raise ValueError('Ánimo no admitido')
        if family is None:family=mood if mood!='neutral' else None
        if family is not None and family not in FAMILIES:raise ValueError('Familia no admitida')
        intensity=args.get('intensity',.5);ttl=args.get('ttl_seconds',15.)
        if type(intensity) not in (int,float) or not math.isfinite(intensity) or not 0<=intensity<=1:raise ValueError('Intensidad inválida')
        if type(ttl) not in (int,float) or not math.isfinite(ttl) or not 1<=ttl<=15:raise ValueError('Caducidad inválida')
        if self.pending:raise ValueError('Termina o cancela el gesto pendiente')
        self.mood=mood;self.mood_until=now+45
        row=dict(request_id=key,request=payload,source='same-agent-explicit',mood=mood,
                 family=family,generation=generation,created_at=now,deadline=now+ttl,
                 state='pending_menu',played=False,visual_effect_verified=False,
                 intensity=intensity,intensity_note='Selecciona variante; no escala huesos ni fuego')
        if family is None:row.update(state='neutral',reason='Sin gesto corporal')
        elif now<self.next_after:row.update(state='suppressed',reason='Pausa expresiva entre gestos')
        else:
            choices=list(FAMILIES[family])
            # Subdued joy is not a full celebration. Never infer anger from touch.
            if family=='alegre' and intensity<.5:choices=[14]
            variants=[c for c in choices if c!=self.last.get(family)] or choices
            code=self.choose(variants)
            route=['Expresarme']+(['Más gestos'] if code>=20 else [])+[LABELS[code]]
            row.update(code=code,label=LABELS[code],menu_path=route,
                       transport='gfn-observed-menu',next='sna_view → sna_act(pad) → sna_view; confirma solo si ves el gesto')
            self.pending=row
        self.receipts[key]=row
        while len(self.receipts)>128:self.receipts.popitem(last=False)
        self.note=row.get('reason','Esperando menú GFN y comprobación visual')
        return dict(row)

    def confirm(self, key, code, now, generation, action_completed, image_after_action):
        self.tick(now)
        row=self.receipts.get(key)
        if not row or row is not self.pending:raise ValueError('No hay gesto pendiente vigente')
        if row['generation']!=generation:raise ValueError('La fuente cambió')
        if not action_completed or not image_after_action:raise ValueError('Falta recibo neutral e imagen posterior')
        if type(code)!=int or row['code']!=code:raise ValueError('El gesto observado no coincide')
        row.update(state='visually_confirmed',played=True,visual_effect_verified=True,
                   confirmation='agent-observed, not avatar telemetry',confirmed_at=now)
        self.last[row['family']]=code;self.next_after=now+4.;self.pending=None
        self.note='Gesto confirmado visualmente por el agente'
        return dict(row)

    def status(self, now):
        self.tick(now)
        return dict(mood=self.mood,mood_remaining_s=max(0,round(self.mood_until-now,1)),
                    pending=dict(self.pending) if self.pending else None,note=self.note,
                    receipts=[dict(r) for r in list(self.receipts.values())[-6:]],
                    transport='GFN menu via isolated gamepad; no local OSC',
                    automatic_background_delivery=False)
