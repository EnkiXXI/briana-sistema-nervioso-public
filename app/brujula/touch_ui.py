"""GFN tactile telemetry panel. Preview is text-only and cannot drive hardware."""
from .game_target import live_source, SOURCE_KIND, GAME_LABEL

import time,json
from PySide6.QtWidgets import QWidget,QVBoxLayout,QLabel,QCheckBox,QComboBox,QPushButton,QPlainTextEdit,QDoubleSpinBox
from .touch import ZONES,LABELS,PHRASES,VoiceReactionQueue,CLIP_PREFIX

def contact_batch_state(engine,events):
    if not events:return None
    from .ui import conversation_state
    try:return conversation_state(engine)
    except Exception:
        # Explicit unbound receipt: never fall back to the older cached snapshot.
        return {'flow_context':{'schema':'capture_context/1','frame_fresh':False}}

class TouchPanel(QWidget):
    def __init__(self,engine,conversation,root):
        super().__init__();self.engine=engine;self.conversation=conversation;self.root=root
        self.voice_queue=VoiceReactionQueue(max_age=8.)
        self.control_queue=VoiceReactionQueue(max_age=1.5)
        self.last_sensor_values=None;self.last_valid=False
        layout=QVBoxLayout(self)
        title=QLabel('Tacto virtual · experimental');title.setObjectName('title');layout.addWidget(title)
        note=QLabel('Detecta contactos del avatar, no sensaciones físicas.\nNecesita el kit BrianaTouchHUD en el avatar de GFN. Sin marcador no hay detección.\nNo escucha el OSC de tu VRChat local ni identifica automáticamente quién tocó.');note.setWordWrap(True);layout.addWidget(note)
        self.monitor=QCheckBox('Leer indicador del avatar');self.monitor.toggled.connect(self.monitor_changed);layout.addWidget(self.monitor)
        self.turn=QCheckBox('Mirar hacia el contacto · solo al Iniciar');self.turn.toggled.connect(lambda v:self.option_changed('allow_turn',v));layout.addWidget(self.turn)
        self.voice=QCheckBox('Reacciones pregrabadas · también estando quieta');self.voice.toggled.connect(lambda v:self.option_changed('allow_voice',v));layout.addWidget(self.voice)
        self.reflex=QCheckBox('Reacciones corporales · también estando quieta');self.reflex.setToolTip('Tras Iniciar o Preparar mi control: reflejos en todos los modos, incluida conversación y mando neutro. Pecho: retirada de 1,2 s; contacto trasero: apartarse y girar. No inicia seguimiento. Pausa/F8, pérdida de foco o señal cancela. El salto respeta Saltos ocasionales.');self.reflex.toggled.connect(lambda v:self.option_changed('allow_reflex',v));layout.addWidget(self.reflex)
        self.flight=QCheckBox('Permitir órdenes de despegue · requiere Iniciar');layout.addWidget(self.flight)
        self.flight.setToolTip('Permite órdenes manuales y automáticas de despegue tras Iniciar. El gesto de mano conserva su armado de hombro. Una orden enviada no prueba elevación; Pausa/F8 detiene el movimiento.')
        self.visual_ascent=QCheckBox('Ascenso visual automático · Companion lejos y arriba (requiere permiso de despegue)');layout.addWidget(self.visual_ascent)
        self.visual_ascent.setToolTip('En Automático, con Companion confirmado por apariencia y observado arriba, realiza un ensayo de diez pulsos. Solo continúa como seguimiento aéreo tras acuse del mando y subida medida con Pose continua. Respeta un presupuesto compartido entre intentos y cede ante pérdida, ambigüedad, contacto y paradas. Necesita vuelo preparado y armado de hombro o autorización automática de sesión.')
        self.air_explore=QCheckBox('Exploración libre · paseo, vuelo curvo y descenso (requiere permiso de despegue)');layout.addWidget(self.air_explore)
        self.air_explore.setToolTip('Solo en Automático y sin personas: paseo por corredor observado, diez pulsos, ascenso y descenso de hasta 30 s por fase con curvas. Usa Pose viva para medir Y relativa, no distancia al terreno. Cede inmediatamente a personas, charla, contacto, manos, pausa/F8 o señal perdida. Tras cancelar espera 4 s y vuelve a observar; nunca repite la fase anterior. La estabilidad vertical no confirma por sí sola aterrizaje.')
        self.visual_status=QLabel();self.visual_status.setWordWrap(True);layout.addWidget(self.visual_status)
        self.consent_error='';self.auto_consent=QCheckBox('Autorizar vuelo automático en esta sesión');layout.addWidget(self.auto_consent)
        self.auto_consent.setToolTip('Con Vuelo GoGo + alas preparado, permite explorar y seguir en el aire sin el gesto del hombro. No inicia el movimiento ni se guarda al cerrar. Pausa conserva el permiso; F8, parada hablada o recarga detectada lo retiran.')
        self.auto_consent.toggled.connect(self.auto_consent_changed)
        self.consent_status=QLabel('Vuelo automático: sin autorización de sesión');self.consent_status.setWordWrap(True);layout.addWidget(self.consent_status)
        stop_flight=QPushButton('Parar mando de alas y movimiento');stop_flight.clicked.connect(engine.pause);layout.addWidget(stop_flight)
        self.flight_status=QLabel();self.flight_status.setWordWrap(True);layout.addWidget(self.flight_status)
        guide=QLabel('Interacción continua: una mano agarrada toma el control; al soltar vuelve el paseo con imagen nueva.\nCabeza: cuatro segundos y soltar para pausa suave o continuar. F8/Pausa no se reanuda con gestos.\nAvisos: tono corto = agarre; ascendente = listo para soltar; doble = orden enviada, no altura comprobada.')
        guide.setWordWrap(True);layout.addWidget(guide)
        layout.addWidget(QLabel('Duración del giro por la espalda'))
        self.back_turn=QDoubleSpinBox();self.back_turn.setRange(.7,2.);self.back_turn.setSingleStep(.1);self.back_turn.setSuffix(' s');self.back_turn.setValue(1.6);layout.addWidget(self.back_turn)
        hint=QLabel('Giro breve de 220 ms; después retoma el modo activo.\nToques simultáneos: una respuesta conjunta, sin elegir un lado.\nLa frase iniciada termina aunque se oculte el indicador. Pausa/F8 sí la detiene.\nCola de hasta 3 respuestas, sin solapar voces; caducan a los 12 s. Live excluye estas voces.');hint.setWordWrap(True);layout.addWidget(hint)
        self.status=QLabel('Apagado');layout.addWidget(self.status)
        self.expression_status=QLabel('Expresión: sin solicitud');self.expression_status.setWordWrap(True);layout.addWidget(self.expression_status)
        self.zones=QLabel('Sin contacto');layout.addWidget(self.zones)
        self.cache=QLabel();layout.addWidget(self.cache)
        self.voice_status=QLabel();layout.addWidget(self.voice_status)
        self.choice=QComboBox()
        for zone,label in zip(ZONES,LABELS):self.choice.addItem(label,zone)
        layout.addWidget(self.choice)
        demo=QPushButton('Simular en este panel · sin sonido ni movimiento');demo.clicked.connect(self.demo);layout.addWidget(demo)
        self.map_label=QLabel();self.map_label.setWordWrap(True);layout.addWidget(self.map_label)
        layout.addWidget(QLabel('Permisos: señal viva sin contactos de invitados → revisar interacción de avatares / solo amigos en VRChat.\nEs independiente de la salida de voz; no identifica una incompatibilidad con Quest.'))
        self.log=QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(100);layout.addWidget(self.log,1)
        hint.setText('Espalda, nuca y cola: sobresalto y giro ajustable. Hombros: 220 ms.\nPecho, pelvis y muslos internos: reflejo de retirada conservado.\nGlúteos: apartarse hacia delante, giro breve y pausa. Quejarse no implica rechazo.\nGestos corporales: requieren la candidata expresiva; las grabaciones existentes no cambian.\nNo mide pasos, vueltas ni obstáculos. Abdomen: cosquillas, sin distinguir costados.\nPausa/F8 detiene los movimientos, no la voz. Para callar: desactiva reacciones o usa Silencio total. Charla MCP no camina.')
        self.settings_path=root/'data/touch-settings.json'
        try:settings=json.loads(self.settings_path.read_text(encoding='utf8'))
        except (OSError,ValueError):settings={'enabled':True,'allow_turn':True,'allow_voice':True}
        for widget,key in ((self.monitor,'enabled'),(self.turn,'allow_turn'),(self.voice,'allow_voice'),(self.reflex,'allow_reflex')):
            value=bool(settings.get(key,key!='allow_reflex'));widget.blockSignals(True);widget.setChecked(value);widget.blockSignals(False)
            setattr(self.engine.touch,key,value)
        self.back_turn.setValue(float(settings.get('back_turn_seconds',1.6)))
        self.flight.setChecked(bool(settings.get('allow_flight',True)))
        self.engine.wing_flight.enabled=self.flight.isChecked()
        self.flight.toggled.connect(self.flight_changed)
        self.visual_ascent.setChecked(bool(settings.get('allow_visual_ascent',True)))
        if hasattr(self.engine,'visual_ascent'):self.engine.visual_ascent.enabled=self.visual_ascent.isChecked()
        else:self.visual_ascent.setEnabled(False)
        self.visual_ascent.toggled.connect(self.visual_ascent_changed)
        # 26704: explicit, default OFF (generic installs); enabled only by a saved choice.
        self.air_explore.setChecked(bool(settings.get('allow_air_explore',False)))
        if hasattr(self.engine,'air_explore'):self.engine.air_explore.set_enabled(self.air_explore.isChecked(),time.monotonic())
        else:self.air_explore.setEnabled(False)
        self.air_explore.toggled.connect(self.air_explore_changed)
        self.engine.touch.back_turn_seconds=self.back_turn.value()
        self.back_turn.valueChanged.connect(lambda v:self.option_changed('back_turn_seconds',v))
        self.save_settings()

    def save_settings(self):
        if not hasattr(self,'settings_path'):return
        self.settings_path.parent.mkdir(parents=True,exist_ok=True)
        data={k:bool(getattr(self.engine.touch,k)) for k in ('enabled','allow_turn','allow_voice','allow_reflex')}
        data['back_turn_seconds']=self.engine.touch.back_turn_seconds
        data['allow_flight']=self.engine.wing_flight.enabled
        if hasattr(self.engine,'visual_ascent'):data['allow_visual_ascent']=self.engine.visual_ascent.enabled
        if hasattr(self.engine,'air_explore'):data['allow_air_explore']=self.engine.air_explore.enabled
        tmp=self.settings_path.with_suffix('.tmp');tmp.write_text(json.dumps(data),encoding='utf8');tmp.replace(self.settings_path)

    def option_changed(self,key,value):
        setattr(self.engine.touch,key,value);self.save_settings()

    def auto_consent_changed(self,value):
        self.consent_error=''
        try:
            state=self.engine.authorize_auto_flight(value)
        except ValueError as exc:
            self.auto_consent.blockSignals(True);self.auto_consent.setChecked(False);self.auto_consent.blockSignals(False)
            self.consent_error=str(exc);self.consent_status.setText(self.consent_error)
            return
        self.consent_status.setText(('Autorizado: ' if state['authorized'] else 'Sin autorización: ')+state['reason'])

    def flight_changed(self,value):
        with self.engine.lock:
            self.engine.pause();self.engine.wing_flight.enabled=value
        self.save_settings()

    def visual_ascent_changed(self,value):
        if not hasattr(self.engine,'visual_ascent'):return
        with self.engine.lock:
            self.engine.visual_ascent.cancel(time.monotonic(),'Ascenso visual desactivado' if not value else 'Ascenso visual activado')
            self.engine.visual_ascent.enabled=value
        self.save_settings()

    def air_explore_changed(self,value):
        if not hasattr(self.engine,'air_explore'):return
        with self.engine.lock:self.engine.air_explore.set_enabled(value,time.monotonic())
        self.save_settings()

    def monitor_changed(self,value):
        with self.engine.lock:
            self.engine.pause();self.engine.touch.reset();self.engine.touch.enabled=value
        self.save_settings()

    def demo(self):
        event=self.engine.touch.demo(self.choice.currentData())
        self.log.appendPlainText('SIMULACIÓN · '+event.label+' → '+event.phrase)

    def update_status(self):
        e=self.engine;now=time.monotonic()
        if hasattr(e,'expression'):
            state=e.expression.status(now);pending=state['pending']
            self.expression_status.setText('Ánimo: '+state['mood']+' · '+state['note']+('\nSolicitado: '+pending['label']+' · aún sin reproducción confirmada' if pending else ''))
        with e.lock:
            consent=getattr(e,'auto_flight_consent',None)
            if consent is not None:
                cs=consent.status_dict(now)
                self.auto_consent.blockSignals(True);self.auto_consent.setChecked(cs['authorized']);self.auto_consent.blockSignals(False)
                self.consent_status.setText(('Autorizado: '+cs['reason']) if cs['authorized'] else (self.consent_error or 'Sin autorización: '+cs['reason']))
            touch=e.touch
            self.status.setText(touch.status if touch.enabled else 'Apagado')
            self.zones.setText(' / '.join(label for label,v in zip(LABELS,touch.values) if v) if touch.fresh(now) else 'Sin contacto confirmado')
            events=list(touch.events);touch.events.clear()
            wing_events=list(e.wing_flight.events);e.wing_flight.events.clear()
            wing_active=e.wing_flight.owns_motion
            grip=getattr(e,'hand_hold',None)
            interaction=getattr(e,'interaction',None)
            control_events=[]
            if grip:control_events.extend(grip.events);grip.events.clear()
            if interaction:control_events.extend(interaction.events);interaction.events.clear()
            state=grip.status if grip and grip.sample and grip.sample.enabled else e.wing_flight.status
            if grip and grip.side:
                state+='\nDespegue: %.1f / 5 s · %s'%(max(0.,grip.now-grip.arm_since) if grip.arm_since is not None else 0.,grip.reason or 'señal válida')
            if interaction and (interaction.engaged or interaction.soft_paused):
                state+='\n'+interaction.status+' · %d%%'%round(100*interaction.progress)
            self.flight_status.setText(state)
            ascent=getattr(e,'visual_ascent',None)
            if ascent is not None:
                missing=ascent.missing if not ascent.owns_motion else []
                self.visual_status.setText(ascent.status+(('\nFalta: '+' · '.join(missing[:5])) if missing else ''))
        cache=self.root/'data/touch_audio'
        alive=touch.fresh(now)
        if live_source(e.source) and hasattr(self.conversation,'journal'):
            if alive and self.last_valid and self.last_sensor_values is not None:
                ended=[z for z,a,b in zip(ZONES,self.last_sensor_values,touch.values) if a and not b]
                if ended:self.conversation.journal.append('contact',phase='release',zones=ended,source='avatar-contact-hud',actor=None)
            if self.last_valid and not alive:self.conversation.journal.append('contact_signal',phase='lost',source='avatar-contact-hud')
        self.last_valid=alive;self.last_sensor_values=tuple(touch.values) if alive else None
        count=touch.format_count or 0
        self.map_label.setText('Mapa · '+str(count)+' zonas detectadas / '+str(len(ZONES))+' compatibles\n'+' · '.join(('● ' if alive and i<len(touch.values) and touch.values[i] else '○ ' if i<count else '— ')+label for i,label in enumerate(LABELS)))
        # A single corrupt frame forbids new output, but doesn't chop speech
        # already playing. Loss of transport still cancels within 250 ms.
        authorized=bool(live_source(e.source) and touch.enabled and touch.allow_voice)
        permitted=authorized and not self.conversation.external_voice and getattr(self.conversation,'output_mode','all')!='silent'
        if not authorized:
            self.conversation.cancel_cached()
        self.cache.setText(f'Voces pregrabadas disponibles: {len(list(cache.glob(CLIP_PREFIX+"_*.wav")))}/{sum(map(len,PHRASES.values()))} · Indicador: {touch.format_count or 0} zonas')
        # Events may be newer than Window.body_snapshot from the start of this UI
        # cycle. Certify the drained batch AFTER the drain, never with that cache.
        contact_state=contact_batch_state(e,events)
        for event in events:
            if (wing_active or wing_events) and any(z in ('shoulder_left','shoulder_right','hand_left','hand_right') for z in (event.zones or (event.zone,))):continue
            self.log.appendPlainText(event.source+' · '+event.label+' → '+event.phrase)
            e.event('virtual_contact',zone=event.zone,zones=event.zones or (event.zone,),source=event.source,phrase=event.phrase,actor=None,cadence=event.cadence,gesture_intent=event.gesture)
            self.conversation.observe_contact(event,state=contact_state)
            if permitted and touch.fresh(now) and 0<=now-event.stamp<.5:
                previous=len(self.voice_queue.items);self.voice_queue.offer(event)
                if hasattr(self.conversation,'journal'):self.conversation.journal.append('reaction',phase='accepted' if len(self.voice_queue.items)>previous else 'grouped-or-full',zones=list(event.zones or (event.zone,)),text=event.phrase)
            elif hasattr(self.conversation,'journal'):self.conversation.journal.append('reaction',phase='omitted',reason='voice-policy-or-inactive-source',zones=list(event.zones or (event.zone,)))
        def play(event):
            if not touch.fresh(now):return False
            path=cache/event.clip
            if not path.exists():
                self.log.appendPlainText('Sin clip local: '+event.clip);return False
            try:
                result=self.conversation.try_cached(path,event.phrase,allow_thinking=True)
                if result:e.event('contact_voice',zone=event.zone,clip=event.clip,status='queued')
                return result
            except Exception as exc:
                self.log.appendPlainText('No se reprodujo la reacción: '+type(exc).__name__);return False
        if wing_events or wing_active:
            self.voice_queue.items=__import__('collections').deque(ev for ev in self.voice_queue.items
                if not any(z in ('shoulder_left','shoulder_right','hand_left','hand_right') for z in (ev.zones or (ev.zone,))))
        for event in wing_events:
            if not permitted:continue
            if event.zone=='wing_stop':self.voice_queue.items.clear()
            self.voice_queue.offer(event)
        previous_status=self.voice_queue.status
        # Feedback expires quickly and is revalidated, never announces an old
        # ready/paused state after a release, F8 or failed transport.
        def current(ev):
            if not e.enabled:return False
            if ev.cadence=='paused':return bool(interaction and interaction.soft_paused)
            if ev.cadence=='resume':return bool(interaction and not interaction.soft_paused)
            if not grip or not grip.fresh(now):return False
            return ((ev.cadence=='grab' and grip.side is not None) or
                    (ev.cadence=='ready' and grip.phase=='ready') or
                    (ev.cadence=='sent' and grip.phase=='takeoff_request'))
        self.control_queue.items=__import__('collections').deque(ev for ev in self.control_queue.items if current(ev))
        for ev in control_events:
            if current(ev):
                self.control_queue.items.clear();self.control_queue.offer(ev)
        control_played=self.control_queue.tick(now,permitted,play)
        if not control_played and not self.control_queue.pending:self.voice_queue.tick(now,permitted,play)
        if self.voice_queue.status!=previous_status and hasattr(self.conversation,'journal'):
            self.conversation.journal.append('reaction_queue',status=self.voice_queue.status)
        reason=('Activa lectura y voz de tacto' if not touch.enabled or not touch.allow_voice else
                'Voz cedida a Codex/ChatGPT' if self.conversation.external_voice else
                'Voz sintética desactivada en Comunicación' if not self.conversation.config.speak else
                'Esperando señal viva del avatar' if not touch.transport_alive(now) else self.voice_queue.status)
        self.voice_status.setText(reason)
