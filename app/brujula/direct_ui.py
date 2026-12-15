"""Dedicated conversation UI. Independent operator text-model and voice selectors."""
from dataclasses import replace
import threading,time
from PySide6.QtCore import Signal,QTimer
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QLineEdit,QPushButton,QPlainTextEdit,QCheckBox,QProgressBar,QScrollArea,QGroupBox,QFormLayout
from .audio_health import level,refresh_devices
from .standalone_conversation import StandaloneConversation
from .audio_io import devices
from .language_profiles import PROFILES as LANGUAGE_PROFILES

class ConversationPanel(QWidget):
    notice=Signal(str,str);voice_owner_changed=Signal();repaired=Signal(object);profile_requested=Signal(str,str);profile_view_requested=Signal()
    microsoft_catalog_ready=Signal(object);diagnosed=Signal(object)
    def __init__(self,root):
        super().__init__();self.root=root;self.notice.connect(self.show_notice)
        self.service=StandaloneConversation(root/'data/conversation',self.notice.emit)
        self.repair=None;self.repair_verification=None;self.buttons={};self.repaired.connect(self.repair_done)
        self.diagnostic_report={};self.diagnostic_busy=False;self.diagnosed.connect(self.diagnostic_done)
        outer=QVBoxLayout(self);scroll=QScrollArea();scroll.setWidgetResizable(True);inner=QWidget();scroll.setWidget(inner);outer.addWidget(scroll)
        l=QVBoxLayout(inner);title=QLabel('Comunicación de Briana');title.setObjectName('title');l.addWidget(title)
        note=QLabel('Escucha, transcripción, modelo y voz se comprueban por separado. Cerrar micrófono o F8 cancelan la recuperación; el cuerpo tiene sus propios controles.');note.setWordWrap(True);l.addWidget(note)
        health=QGroupBox('Estado de comunicación');health.setObjectName('communicationHealth');form=QFormLayout(health)
        self.health_labels={}
        for key,label in [('capture','Entrada'),('asr','Transcripción'),('model','Conversación'),('voice','Voz de salida')]:
            value=QLabel('Comprobando estado local…');value.setWordWrap(True);value.setObjectName('communication_'+key)
            form.addRow(label,value);self.health_labels[key]=value
        l.addWidget(health)
        self.status=QLabel('Preparada · micrófono apagado');self.status.setWordWrap(True);l.addWidget(self.status)
        self.repair_button=self.button('Diagnosticar y recuperar',self.recover_communication)
        self.repair_button.setObjectName('recoverCommunication');l.addWidget(self.repair_button)
        self.repair_button.setToolTip('Un único flujo: revisa la instancia y sus rutas, renueva los vínculos de audio y prueba el modelo. Conserva la voz elegida y no abre un micrófono que hayas cerrado. No cambia tus dispositivos predeterminados.')
        self.repair_status=QLabel('Sin recuperación pendiente. Los silencios no se consideran fallos.');self.repair_status.setWordWrap(True);l.addWidget(self.repair_status)
        self.source=QComboBox();self.source.setObjectName('conversationScope')
        self.source.addItem('Voces en el mundo · hablante no identificado','world');self.source.addItem('Conversación privada en la PC','private_pc')
        self.source.currentIndexChanged.connect(self.change_scope);l.addWidget(self.source)
        selectors=QFormLayout()
        self.language_style=QComboBox();self.language_style.setObjectName('responseLanguageSelector')
        for key,(label,provider,model,reasoning) in LANGUAGE_PROFILES.items():self.language_style.addItem(label,key)
        self.language_style.setCurrentIndex(max(0,self.language_style.findData(self.service.language_profile)))
        self.language_style.setToolTip('Modelo de conversación independiente de la voz. Codex usa un runtime verificado y aislado; nunca se adoptan actualizaciones desconocidas ni herramientas de PC.')
        self.language_style.currentIndexChanged.connect(self.change_language_style);selectors.addRow('Modelo de conversación',self.language_style)
        self.voice_style=QComboBox();self.voice_style.setObjectName('responseVoiceSelector')
        self.voice_style.addItem('Google Gemini');self.voice_style.model().item(0).setEnabled(False)
        self.voice_style.addItem('Google Gemini · Leda','original');self.voice_style.insertSeparator(2)
        self.voice_style.addItem('xAI');self.voice_style.model().item(3).setEnabled(False)
        self.voice_style.addItem('xAI · Eve','agil');self.voice_style.addItem('xAI · Ara','xai_ara');self.add_microsoft_voices()
        selected_voice=self.voice_style.findData(self.service.voice_profile)
        self.voice_style.setCurrentIndex(selected_voice if selected_voice>=0 else self.voice_style.findData('original'))
        self.voice_style.currentIndexChanged.connect(self.change_voice_style);selectors.addRow('Voz de respuesta',self.voice_style);l.addLayout(selectors)
        c=self.service.config
        row=QHBoxLayout();self.speak=QCheckBox('Responder con mi voz');self.speak.setChecked(c.speak);row.addWidget(self.speak)
        row.addWidget(self.button('Probar voz seleccionada',self.preview_voice));l.addLayout(row)
        self.microsoft_catalog_ready.connect(self.apply_microsoft_catalog)
        self.output_policy=QComboBox()
        for label,value in [('Conversación y reacciones','all'),('Solo reacciones','reactions'),('Silencio','silent')]:self.output_policy.addItem(label,value)
        self.output_policy.currentIndexChanged.connect(lambda:self.service.set_output_mode(self.output_policy.currentData()))
        self.output_policy.setCurrentIndex(max(0,self.output_policy.findData(self.service.output_mode)));l.addWidget(self.output_policy)
        self.auto_audio=QCheckBox('Reanudar escucha autorizada tras cortes o reinicios');self.auto_audio.setChecked(c.auto_gfn_audio)
        self.auto_audio.setToolTip('Solo la instancia autorizada del juego. Cerrar micrófono y F8 siempre cancelan la reanudación.');l.addWidget(self.auto_audio)
        self.input_level=QProgressBar();self.output_level=QProgressBar()
        for title,bar in (('Entrada recibida',self.input_level),('Voz entregada al dispositivo',self.output_level)):
            l.addWidget(QLabel(title));bar.setRange(0,100);bar.setTextVisible(False);l.addWidget(bar)
        self.audio_state=QLabel('Entrada cerrada · salida en reposo');self.audio_state.setWordWrap(True);l.addWidget(self.audio_state)
        self.advanced_toggle=QPushButton('Ajustes de audio y diagnóstico ▸');self.advanced_toggle.setCheckable(True);l.addWidget(self.advanced_toggle)
        self.advanced=QWidget();self.advanced.setObjectName('communicationAdvanced');a=QVBoxLayout(self.advanced);a.setContentsMargins(8,0,8,8)
        from .audio_profiles import load,LABELS,MODES
        from .game_target import GAME_LABEL,MODE
        selected=load(root) or {}
        self.profile_label=QLabel('Juego: '+GAME_LABEL+' · se conserva el cliente VR del operador');self.profile_label.setWordWrap(True);a.addWidget(self.profile_label)
        self.profile_choice=QComboBox();self.profile_choice.setObjectName('communicationAudioProfile')
        allowed=('steam_pcvr',) if MODE=='vrchat-local' else ('gfn_pcvr',)
        for key in allowed:self.profile_choice.addItem(LABELS[key],key)
        self.profile_choice.setCurrentIndex(max(0,self.profile_choice.findData(selected.get('profile'))));a.addWidget(self.profile_choice)
        self.headset=QComboBox()
        for label,key in [('Visor PCVR: detectar el conectado','auto'),('Virtual Desktop','virtual_desktop'),('Meta Horizon Link','meta_link')]:self.headset.addItem(label,key)
        self.headset.setCurrentIndex(max(0,self.headset.findData(selected.get('headset','auto'))));self.headset.setVisible(MODE=='gfn');a.addWidget(self.headset)
        self.profile_buttons=[]
        self.input=QComboBox();self.output=QComboBox()
        for box in (self.input,self.output):box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);box.setMinimumContentsLength(24)
        for item in devices():
            if item['inputs']:self.input.addItem(item['key'])
            if item['outputs']:self.output.addItem(item['key'])
        for box,key in ((self.input,c.input_device),(self.output,c.output_device)):
            if key and box.findText(key)<0:box.addItem(key)
            box.setCurrentText(key)
        a.addWidget(QLabel('Entrada elegida'));a.addWidget(self.input);a.addWidget(QLabel('Salida elegida'));a.addWidget(self.output)
        a.addWidget(self.button('Comprobar solo modelo',self.check));a.addWidget(self.button('Actualizar voces Microsoft',self.refresh_microsoft_voices))
        note=QLabel('Microsoft Edge sintetiza en la nube. Probar voz es una acción explícita; el diagnóstico no reproduce voces ni abre llamadas paralelas.');note.setWordWrap(True);a.addWidget(note)
        l.addWidget(self.advanced);self.advanced.hide()
        def advanced(on):self.advanced.setVisible(on);self.advanced_toggle.setText('Ajustes de audio y diagnóstico '+('▾' if on else '▸'))
        self.advanced_toggle.toggled.connect(advanced)
        # One visible body-permission control lives in Acompañar. Keep this
        # backing checkbox for the existing controller's signal/guard contract.
        self.actions=QCheckBox('Permitir control corporal externo por herramientas',self);self.actions.hide();self.actions.toggled.connect(self.set_actions)
        self.log=QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(400);self.log.setMinimumHeight(120);l.addWidget(self.log,1)
        self.partial=QLabel('');self.partial.setWordWrap(True);l.addWidget(self.partial)
        self.message=QLineEdit();self.message.setPlaceholderText('Escríbeme aquí…');self.message.returnPressed.connect(self.send);outer.addWidget(self.message)
        row=QHBoxLayout()
        for label,fn in [('Enviar',self.send),('Escuchar',self.listen),('Interrumpir',self.interrupt),('Cerrar micrófono',self.service.stop_audio)]:row.addWidget(self.button(label,fn))
        outer.addLayout(row);self.auto_audio.toggled.connect(self.auto_recovery_changed)
        self.health_poll_at=0.;self.timer=QTimer(self);self.timer.timeout.connect(self.audio_tick);self.timer.start(80)

    def resume_local_listening(self):
        from .local_listening_recovery import should_resume
        s=self.service
        if not s.closed and not s.external_voice and s.output_mode=='all' and self.source.currentData()=='world' and should_resume(s.config,s.root):
            s.start_listening()
    def auto_recovery_changed(self,on):
        self.save()
        from .game_target import MODE
        if MODE=='vrchat-local':
            from .local_listening_recovery import policy,policy_path
            from .native_voice import atomic
            value=policy(self.service.root)
            # Reuse only the explicitly enrolled account/instance specification.
            if all(value.get(k) for k in ('source_exe','profile','local_name')):
                value.update(enabled=bool(on),resume=bool(on and self.service.wanted_audio=='turns'),updated=time.time())
                atomic(policy_path(self.service.root),value)
        self.repair_status.setText('Reanudación '+('habilitada para la escucha solicitada' if on else 'desactivada')+'. Cerrar micrófono y F8 tienen prioridad.')
    def recover_communication(self):
        if self.repair or self.diagnostic_busy:return
        native=getattr(self.window(),'native_audio',None)
        if native and native.enabled() and self.source.currentData()=='world':
            native.recover();return
        self.diagnose_after_repair=True
        self.repair_audio()
        if not self.repair:self.diagnose_after_repair=False
    def start_diagnostics(self):
        if self.diagnostic_busy or self.service.closed:return
        self.diagnostic_busy=True;self.repair_button.setEnabled(False)
        revision=self.service.audio_control_revision
        self.repair_status.setText('Audio revisado; comprobando el modelo sin historial ni reproducción de voz…')
        def work():
            from .communication_recovery import diagnose
            try:value=diagnose(self.service,revision)
            except Exception as exc:value={'revision':revision,'error_type':type(exc).__name__}
            self.diagnosed.emit(value)
        threading.Thread(target=work,daemon=True,name='communication-diagnosis').start()
    def diagnostic_done(self,result):
        self.diagnostic_busy=False;self.repair_button.setEnabled(self.repair is None)
        s=self.service
        if s.closed:return
        if result.get('cancelled') or result.get('revision')!=s.audio_control_revision:
            self.repair_status.setText('Diagnóstico descartado tras una parada o cambio de configuración.');return
        self.diagnostic_report=result
        from .native_voice import atomic
        atomic(s.root/'communication-recovery.json',result)
        model=result.get('model',{})
        if model.get('state')=='ready':detail='Modelo verificado. La salida audible se comprueba con Probar voz.'
        elif model.get('state')=='waiting':detail='Modelo ocupado; no se duplicó su turno.'
        else:detail=model.get('detail','Diagnóstico parcial; revisa el estado de cada etapa.')
        self.repair_status.setText(detail+(' Escucha solicitada.' if s.wanted_audio else ' Micrófono cerrado por elección.'))
    def refresh_health(self):
        from .communication_recovery import summary
        for key,value in summary(self.service,self.diagnostic_report).items():
            if key in self.health_labels:self.health_labels[key].setText(value)
    def button(self,text,fn):
        b=QPushButton(text);b.clicked.connect(fn);self.buttons[text]=b;return b
    def change_language_style(self):
        profile=self.language_style.currentData()
        if not profile:return
        self.service.interrupt_for_user(self.service.epoch)
        self.service.apply_language_profile(profile)
        self.status.setText('Modelo seleccionado y guardado; voz y controles conservados')
        threading.Thread(target=self.service.prepare_inference,daemon=True,name='selected-model-preparation').start()
    def change_voice_style(self):
        profile=self.voice_style.currentData()
        if not profile:return
        self.service.interrupt_for_user(self.service.epoch)
        self.service.apply_voice_profile(profile)
        self.status.setText('Voz seleccionada y guardada; no inicia escucha ni movimiento')
    def add_microsoft_voices(self,rows=None):
        from .microsoft_voice import catalog,PREFIX
        self.voice_style.insertSeparator(self.voice_style.count())
        index=self.voice_style.count();self.voice_style.addItem('Microsoft Edge · femeninas en español');self.voice_style.model().item(index).setEnabled(False)
        rows=catalog() if rows is None else rows
        for row in rows:
            short=row['id'].split('-')[-1].removesuffix('Neural')
            self.voice_style.addItem('Microsoft · '+short+' · '+row['locale'],PREFIX+row['id'])
        saved=self.service.voice_profile
        if saved.startswith(PREFIX) and self.voice_style.findData(saved)<0:self.voice_style.addItem('Microsoft · '+saved.split(':',1)[1],saved)
    def refresh_microsoft_voices(self):
        button=self.buttons['Actualizar voces Microsoft'];button.setEnabled(False)
        self.status.setText('Consultando voces femeninas en español…')
        def run():
            from .microsoft_voice import catalog
            try:self.microsoft_catalog_ready.emit({'rows':catalog(refresh=True)})
            except Exception:self.microsoft_catalog_ready.emit({'error':True})
        threading.Thread(target=run,daemon=True,name='microsoft-catalog').start()
    def apply_microsoft_catalog(self,result):
        self.buttons['Actualizar voces Microsoft'].setEnabled(True)
        if result.get('error'):
            self.status.setText('Microsoft no respondió; se conserva el catálogo y la voz elegida');return
        current=self.voice_style.currentData();self.voice_style.blockSignals(True)
        # Existing Google/xAI rows and their separator remain exactly as installed.
        while self.voice_style.count()>6:self.voice_style.removeItem(6)
        self.add_microsoft_voices(result['rows']);self.voice_style.setCurrentIndex(max(0,self.voice_style.findData(current)))
        self.voice_style.blockSignals(False)
        self.status.setText(str(len(result['rows']))+' voces Microsoft disponibles; selección conservada')
    def preview_voice(self):
        if self.service.output_mode!='all' or self.service.repairing_audio or self.service.external_voice:
            self.status.setText('Prueba no iniciada: requiere voz local, conversación y audio preparado');return
        self.save()
        self.service.interrupt_for_user(self.service.epoch)
        self.service.queue_voice('Soy Briana. Esta es una prueba de mi voz. Podemos conversar con calma, con carácter y sin perder el hilo.',
                                 replace(self.service.config,speak=True),self.service.epoch)
        self.status.setText('Prueba encolada hacia la salida elegida; Interrumpir o F8 la detienen')
    def change_scope(self):
        # Invalidate queued/playing output immediately, not only on the next Send.
        self.service.interrupt_for_user(self.service.epoch)
        self.service.source=self.source.currentData()
    def show_notice(self,kind,text):
        if kind=='stop_body':
            self.actions.setChecked(False)
            if hasattr(self,'on_disarm'):self.on_disarm()
            self.status.setText('Parada solicitada · cuerpo desarmado')
        elif kind=='status':self.status.setText(text)
        elif kind=='partial':self.partial.setText(text[-1000:])
        else:self.partial.clear();self.log.appendPlainText(('Briana' if kind=='assistant' else 'Tú / voz recibida')+': '+text+'\n')
    def set_actions(self,on):
        self.service.allow_voice_actions=on
        if not on and hasattr(self,'on_disarm'):self.on_disarm()
    def save(self):
        self.service.source=self.source.currentData()
        self.service.save(replace(self.service.config,input_device=self.input.currentText(),output_device=self.output.currentText(),speak=self.speak.isChecked(),auto_start=False,interrupt_on_voice=True,auto_gfn_audio=self.auto_audio.isChecked() and self.source.currentData()=='world'))
    def send(self):
        self.save()
        if self.service.send_text(self.message.text()):self.message.clear()
    def listen(self):self.save();self.service.start_listening()
    def interrupt(self):self.service.interrupt_for_user(self.service.epoch)
    def select_profile(self,profile):
        if self.repair:return
        from .audio_profiles import validate,save,MODES
        from .game_target import MODE
        headset=self.headset.currentData();validate(profile,headset)
        if profile=='steam_pcvr' and MODE!='vrchat-local':
            self.repair_status.setText('Primero elige la ventana local plana en Acompañar. Este botón no cambia HidHide ni el mando.');return
        if MODES[profile]!=MODE:
            self.profile_requested.emit(profile,headset);return
        save(profile,headset,self.root)
        self.source.setCurrentIndex(self.source.findData('world'));self.auto_audio.setChecked(True)
        self.profile_view_requested.emit();self.repair_audio()
    def apply_startup_profile(self,resume=False):
        from .audio_profiles import load
        selected=load(self.root)
        if not selected:return
        self.source.setCurrentIndex(self.source.findData('world'));self.auto_audio.setChecked(True)
        if resume:self.service.wanted_audio='turns'
        self.profile_view_requested.emit();self.repair_audio()
    def repair_audio(self):
        if self.repair:return
        if getattr(getattr(getattr(self.window(),'engine',None),'native_flight',None),'active',False):
            self.repair_status.setText('Vuelo activo: recupera la comunicación después de pausar el cuerpo. No abrí ajustes.');return
        native=getattr(self.window(),'native_audio',None)
        if native and native.enabled() and self.source.currentData()=='world':
            native.recover();return
        from .audio_profiles import load
        from .game_target import MODE
        selected=load(self.root)
        if MODE=='vrchat-local' and self.source.currentData()=='world':
            from .window_target import selected as selected_window
            if not selected_window():
                self.repair_status.setText('Selecciona y abre la instancia plana de Briana en Acompañar antes de restaurar audio.');return
            if not selected or selected['mode']!=MODE:
                from .audio_profiles import save
                selected=save('steam_pcvr',self.headset.currentData(),self.root)
            self.profile_view_requested.emit()  # release locomotion before microphone-menu UI
            self.auto_audio.setChecked(True)
        if selected and selected['mode']!=MODE:
            self.repair_status.setText('Elige el perfil del juego que usará Briana para completar el cambio.');return
        self.save();s=self.service
        s.repairing_audio=True
        s.external_voice=False;self.voice_owner_changed.emit()
        self.repair_verification=None
        resume=s.wanted_audio
        if not resume and MODE=='vrchat-local' and self.source.currentData()=='world':
            from .local_listening_recovery import should_resume
            if should_resume(s.config,s.root):resume='turns'
        self.repair={'revision':s.audio_control_revision,'resume':resume,'phase':'closing',
                     'diagnose':bool(getattr(self,'diagnose_after_repair',False)),
                     'started':time.monotonic(),'world':self.source.currentData()=='world',
                     'input':s.config.input_device,'output':s.config.output_device,'profile':selected}
        s.wanted_audio=None;s.stop_audio(preserve_request=True)
        self.repair_controls(False)
        self.repair_button.setEnabled(False);self.repair_status.setText('Cerrando los vínculos anteriores…')
        self.diagnose_after_repair=False
    def repair_controls(self,enabled):
        for w in (self.input,self.output,self.source,self.speak,self.auto_audio,self.output_policy,
                  self.buttons['Escuchar'],self.buttons['Enviar'],self.headset,self.profile_choice,*self.profile_buttons):w.setEnabled(enabled)
    def audio_tick(self):
        s=self.service;self.input_level.setValue(level(s.input_meter))
        if time.monotonic()>=self.health_poll_at:
            self.health_poll_at=time.monotonic()+.5;self.refresh_health()
        self.output_level.setValue(level(s.speaker.meter if s.speaker else {}))
        route=s.audio_route.get('mode')
        incoming='Entrada esperando el juego' if route in ('waiting','starting','recovering') else ('Entrada abierta' if s.audio_connected else 'Entrada cerrada')
        self.audio_state.setText(incoming+' · '+('voz en salida' if self.output_level.value() else 'salida en reposo'))
        v=self.repair_verification
        if v:
            if s.audio_control_revision!=v['revision']:
                self.repair_status.setText('Restauración terminada · se respeta tu parada; micrófono apagado.')
                self.repair_verification=None
            elif s.audio_connected:
                self.repair_status.setText(v['detail']+' · Escucha abierta.')
                self.repair_verification=None
            elif time.monotonic()>v['deadline']:
                self.repair_status.setText(v['detail']+' · La entrada aún no abrió. Comprueba el juego seleccionado y pulsa Diagnosticar y recuperar.')
                self.repair_verification=None
        r=self.repair
        if not r or r['phase']!='closing':return
        if s.audio_control_revision!=r['revision']:
            self.repair_done({'error':'Parada solicitada'});return
        if not s.stop_audio(preserve_request=True):
            if time.monotonic()-r['started']>12:self.repair_done({'error':'Los vínculos anteriores no terminaron de cerrar'})
            return
        r['phase']='refreshing';self.repair_status.setText('Buscando de nuevo tus entradas y salidas…')
        def work():
            try:
                from .audio_restore import restore
                found=refresh_devices()
                if s.audio_control_revision!=r['revision']:
                    self.repaired.emit({'error':'Parada solicitada'});return
                if r.get('profile') and r['world']:
                    from .audio_profiles import process
                    from .audio_restore import gfn_devices
                    if r['profile']['mode']=='vrchat-local':
                        from .local_audio import with_process_input,selected_devices
                        found=with_process_input(found);endpoints=selected_devices(found)
                    else:endpoints=gfn_devices(found)
                    result={'devices':found,'selected':endpoints,'world':process(r['profile']['profile'],r['profile']['headset'])}
                else:result=restore(found,r['world'],r['input'],r['output'])
                self.repaired.emit(result)
            except Exception as exc:self.repaired.emit({'error':str(exc) if isinstance(exc,ValueError) else type(exc).__name__})
        threading.Thread(target=work,daemon=True).start()
    def repair_done(self,result):
        previous=self.repair
        self._finish_audio_repair(result)
        if previous and previous.get('diagnose') and not self.service.closed and self.service.audio_control_revision==previous['revision']:
            self.start_diagnostics()
    def _finish_audio_repair(self,result):
        r,self.repair=self.repair,None;self.repair_button.setEnabled(True);self.repair_controls(True)
        if not r:return
        s=self.service
        s.repairing_audio=False
        if s.closed or s.audio_control_revision!=r['revision']:
            self.repair_status.setText('Revisión terminada · se respeta tu parada; micrófono apagado.');return
        if 'error' in result:
            self.repair_status.setText('No pude reabrir el audio: '+result['error']+'. El micrófono sigue apagado.');return
        for box,direction,field in ((self.input,'inputs','input'),(self.output,'outputs','output')):
            selected=result.get('selected',{}).get(field,box.currentText());box.clear()
            for d in result['devices']:
                if d[direction]:box.addItem(d['key'])
            if selected and box.findText(selected)<0:box.addItem(selected)
            box.setCurrentText(selected)
        if result.get('selected'):
            self.save()  # Explicit world restore selects only the unique B2/CABLE pair.
        missing=[]
        for key,direction,label in ((s.config.input_device,'inputs','entrada'),(s.config.output_device,'outputs','salida')):
            if not any(d['key']==key and d[direction] for d in result['devices']):missing.append(label)
        if missing:
            self.repair_status.setText('No aparece tu '+ ' y '.join(missing)+'. Reconecta el dispositivo y pulsa Diagnosticar y recuperar. No elegí otro.');return
        world=result.get('world',{})
        if world.get('state') in ('error','blocked'):
            self.repair_status.setText('Restauración incompleta · '+world.get('detail','No se pudo verificar GFN')+'. Micrófono apagado.');return
        if (r.get('profile') or {}).get('mode')=='vrchat-local' and world.get('state')!='checked':
            self.repair_status.setText('Restauración local incompleta · '+world.get('detail','Revisa CABLE Output en Audio')+'. Escucha y voz de la cabina cerradas.');return
        if s.config.speak and s.output_mode=='all':
            try:
                from .audio_io import Speaker
                s.speaker=Speaker(s.config.output_device).start()
            except Exception:
                self.repair_status.setText('Dispositivo encontrado, pero no pude abrir la salida.');return
        if r['resume'] and s.output_mode=='all':s.wanted_audio='turns';s.audio_retries=0;s.audio_retry_at=0
        detail=('Restauración parcial' if world.get('state')=='partial' else 'Vínculos renovados')
        if world:detail+=' · '+world.get('detail','')
        if s.speaker:detail+=' · Salida abierta'
        self.repair_status.setText(detail+'. '+('Retomando escucha…' if r['resume'] else 'Pulsa Escuchar cuando quieras.'))
        if r['resume'] and s.output_mode=='all':
            self.repair_verification={'revision':r['revision'],'deadline':time.monotonic()+15,'detail':detail}
    def start_with_cabina(self):pass
    def check(self):
        self.start_diagnostics()
    def close(self):self.timer.stop();self.service.close()
