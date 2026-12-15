import json, os, threading
from pathlib import Path
from dataclasses import replace
from PySide6.QtCore import Signal, Qt, QTimer
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QComboBox,QLineEdit,
    QPushButton,QPlainTextEdit,QCheckBox,QFileDialog,QInputDialog,QMessageBox,QScrollArea,QSplitter,QSizePolicy,QDoubleSpinBox)
from .conversation import Conversation
from .providers import Config,Client,ENDPOINTS,reasoning_options,live_capable
from .audio_io import devices
from . import credentials

class ConversationPanel(QWidget):
    notice=Signal(str,str)
    discovered=Signal(object)
    voice_owner_changed=Signal()
    def __init__(self,root):
        super().__init__();self.notice.connect(self.show_notice);self.discovered.connect(self.apply_catalog)
        self.service=Conversation(root/'data/conversation',self.notice.emit);self.tasks=[]
        for name in ('identity-public.md','social-public.md'):
            source=root/'data'/name
            if source.exists():self.service.memory.import_text(name,source.read_text(encoding='utf8'))
        layout=QHBoxLayout(self);left=QWidget();form=QFormLayout(left);form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self.provider=QComboBox();self.provider.addItems(list(ENDPOINTS));form.addRow('Modelo de lenguaje',self.provider)
        self.endpoint=QLineEdit();form.addRow('Dirección del servicio',self.endpoint)
        self.model=QComboBox();self.model.setEditable(True);form.addRow('Modelo',self.model)
        self.reason=QComboBox();form.addRow('Razonamiento',self.reason)
        form.addRow(self.button('Guardar credencial de lenguaje…',self.store_key))
        form.addRow(self.button('Consultar modelos y capacidades',self.discover))
        self.voice_provider=QComboBox();self.voice_provider.addItems(['Gemini','OpenAI','Grok']);form.addRow('Proveedor de voz',self.voice_provider)
        self.voice_model=QComboBox();self.voice_model.setEditable(True);form.addRow('Modelo TTS',self.voice_model)
        self.voice=QComboBox();self.voice.setEditable(True);form.addRow('Voz',self.voice)
        form.addRow(self.button('Guardar credencial de voz…',lambda:self.store_key(True)))
        self.live_model=QComboBox();self.live_model.setEditable(True);form.addRow('Modelo Live',self.live_model)
        self.live_voice=QComboBox();self.live_voice.setEditable(True);form.addRow('Voz Live (del proveedor de lenguaje)',self.live_voice)
        self.live_reason=QComboBox();form.addRow('Razonamiento Live',self.live_reason)
        self.input=QComboBox();self.output=QComboBox();form.addRow('Escuchar desde',self.input);form.addRow('Hablar hacia',self.output)
        form.addRow(self.button('Actualizar dispositivos',self.refresh_devices))
        self.auto_gfn_audio=QCheckBox('Recuperar escucha de GFN al desconectar las gafas');form.addRow(self.auto_gfn_audio)
        self.auto_gfn_audio.setToolTip('Conserva B2 si su mezcla esta disponible; si no, escucha VAIO3 directamente. Solo repara la salida de GFN hacia VAIO3; no cambia el mezclador ni VRChat local.')
        self.speak=QCheckBox('Responder con voz sintética');form.addRow(self.speak)
        self.auto_start=QCheckBox('Iniciar conversación al pulsar Iniciar en GFN');form.addRow(self.auto_start)
        self.audio_mode=QComboBox();self.audio_mode.addItem('Por turnos · Leda y tacto pregrabado','turns');self.audio_mode.addItem('Live · voz del proveedor','live');form.addRow('Al iniciar la cabina',self.audio_mode)
        self.turn_silence=QDoubleSpinBox();self.turn_silence.setRange(.35,1.2);self.turn_silence.setSingleStep(.05);self.turn_silence.setSuffix(' s');form.addRow('Pausa para terminar frase',self.turn_silence)
        self.mic_threshold=QDoubleSpinBox();self.mic_threshold.setDecimals(3);self.mic_threshold.setRange(.003,.05);self.mic_threshold.setSingleStep(.001);form.addRow('Umbral de voz · menos = más sensible',self.mic_threshold)
        self.interrupt_on_voice=QCheckBox('Interrumpir mi respuesta al oír una nueva frase');self.interrupt_on_voice.setToolTip('Requiere que B2 no incluya mi salida CABLE. No cancela instantáneamente una petición ya enviada al proveedor.');form.addRow(self.interrupt_on_voice)
        form.addRow(self.button('Conversación ágil · aplicar preset',self.quick_preset))
        form.addRow(self.button('Guardar ajustes',self.save))
        desc=QLabel('Entrada habitual: Voicemeeter Out B2. Salida: CABLE Input.\nRecuperación automática opcional: solo salida de GFN hacia VAIO3. No cambia el mezclador.\nAl iniciar se envían voz/texto y contexto al proveedor elegido.');desc.setWordWrap(True);form.addRow(desc)
        note=QLabel('Una lista de modelos no anuncia siempre sus voces o razonamiento.\nCatálogos documentados + consulta al proveedor; opciones desconocidas no se inventan.\nChatGPT Plus/Pro: login oficial de Codex no equivale a una API de voz. No se importan sus tokens.');note.setWordWrap(True);form.addRow(note)
        for combo in left.findChildren(QComboBox):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);combo.setMinimumContentsLength(12)
            combo.setMinimumWidth(0);combo.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        for edit in left.findChildren(QLineEdit):edit.setMinimumWidth(0);edit.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        for button in left.findChildren(QPushButton):button.setMinimumWidth(0);button.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff);scroll.setWidget(left);scroll.setMinimumWidth(400);layout.addWidget(scroll,1)
        right=QVBoxLayout();title=QLabel('Conversación y continuidad');title.setWordWrap(True);title.setObjectName('title');right.addWidget(title)
        right.addWidget(self.button('Conversación ágil · aplicar preset',self.quick_preset))
        self.output_policy=QComboBox();self.output_policy.addItem('Conversación y reacciones','all');self.output_policy.addItem('Solo reacciones','reactions');self.output_policy.addItem('Silencio total local','silent')
        self.output_policy.currentIndexChanged.connect(lambda:self.service.set_output_mode(self.output_policy.currentData()));right.addWidget(self.output_policy)
        self.status=QLabel('Voz detenida · nada escucha al abrir');self.status.setWordWrap(True);right.addWidget(self.status)
        self.owner_status=QLabel();self.owner_status.setWordWrap(True);right.addWidget(self.owner_status)
        self.local_voice_button=self.button('Usar voz de Brújula y reacciones locales',self.take_local_voice)
        right.addWidget(self.local_voice_button)
        self.log=QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(500);right.addWidget(self.log,1)
        self.message=QLineEdit();self.message.setPlaceholderText('Conversar por texto…');self.message.returnPressed.connect(self.send);right.addWidget(self.message)
        row=QHBoxLayout();row.addWidget(self.button('Enviar',self.send));row.addWidget(self.button('Interrumpir voz',self.service.stop_audio));right.addLayout(row)
        row=QHBoxLayout();row.addWidget(self.button('Escuchar por turnos',self.listen));self.live_button=self.button('Iniciar conversación Live',self.live);row.addWidget(self.live_button);right.addLayout(row)
        right.addWidget(self.button('Terminar conversación y resumir',self.service.finish))
        row=QHBoxLayout();row.addWidget(self.button('Importar recuerdos / manual…',self.import_memory));row.addWidget(self.button('Ver memoria',self.view_memory));right.addLayout(row)
        right.addWidget(self.button('Reintentar resúmenes pendientes',self.retry));layout.addLayout(right,2)
        self.provider.currentTextChanged.connect(self.provider_changed);self.voice_provider.currentTextChanged.connect(self.voice_changed)
        self.model.currentTextChanged.connect(self.reason_changed);self.live_model.currentTextChanged.connect(self.live_changed)
        self.restore()
        self.owner_timer=QTimer(self);self.owner_timer.timeout.connect(self.refresh_owner);self.owner_timer.start(500)
        self.refresh_owner()
        if Client(self.provider.currentText()).via_openclaw():
            self.status.setText('Gemini por turnos conectado mediante OpenClaw. Live usa por separado la credencial directa de Windows.')
    def button(self,text,fn):
        button=QPushButton(text);button.clicked.connect(fn);return button
    def show_notice(self,kind,text):
        if kind=='status':self.status.setText(text)
        else:self.log.appendPlainText(('Briana' if kind=='assistant' else 'Invitado / texto recibido')+': '+text+'\n')
    def provider_changed(self,name):
        self.endpoint.setText(ENDPOINTS[name]);self.endpoint.setReadOnly(name!='Compatible')
        self.model.clear();self.model.addItems({'Gemini':['gemini-2.5-flash'],'OpenAI':['gpt-4.1-mini'],'Grok':['grok-4-1-fast-non-reasoning'],'Compatible':[]}[name])
        self.live_model.clear();self.live_model.addItems({'OpenAI':['gpt-realtime'],'Gemini':['gemini-2.5-flash-native-audio-preview-12-2025'],'Grok':['grok-voice-latest'],'Compatible':[]}[name])
        self.live_voice.clear()
        if name in ('OpenAI','Gemini'):self.live_voice.addItems(Client(name).voices(True)[0])
        elif name=='Grok':self.live_voice.addItems(['eve','ara','rex','sal','leo'])
        self.live_voice.setCurrentText('Leda' if name=='Gemini' else 'marin' if name=='OpenAI' else 'eve')
        self.reason_changed();self.live_changed()
    def voice_changed(self,name):
        self.voice_model.clear();self.voice_model.addItems({'Gemini':['gemini-2.5-flash-preview-tts','gemini-3.1-flash-tts-preview'],
            'OpenAI':['gpt-4o-mini-tts'],'Grok':['tts']}[name]);self.voice.clear()
        if name in ('Gemini','OpenAI'):self.voice.addItems(Client(name).voices()[0])
        else:self.voice.addItems(['eve','ara','rex','sal','leo'])
        self.voice.setCurrentText('Leda' if name=='Gemini' else 'coral' if name=='OpenAI' else 'eve')
    def reason_changed(self,*args):
        old=self.reason.currentText();options=reasoning_options(self.provider.currentText(),self.model.currentText())
        self.reason.clear();self.reason.addItems(options);self.reason.setCurrentText(old if old in options else 'auto')
        self.reason.setToolTip('none: sin razonamiento cuando está soportado. minimal: mínimo, no desactivado. auto: valor del proveedor.')
    def live_changed(self,*args):
        supported=live_capable(self.provider.currentText(),self.live_model.currentText()) and Client(self.provider.currentText()).has_direct_auth();self.live_button.setEnabled(supported)
        self.live_button.setToolTip('Live usa la credencial directa guardada en Windows, independientemente de la ruta de turnos.' if supported else 'Live requiere un modelo compatible y credencial directa en Windows. OpenClaw permite conversación por turnos.')
        self.live_reason.clear();self.live_reason.addItems(reasoning_options(self.provider.currentText(),self.live_model.currentText()))
    def refresh_devices(self):
        old=(self.input.currentText(),self.output.currentText());self.input.clear();self.output.clear()
        self.input.addItem('Selecciona entrada…','');self.output.addItem('Selecciona salida…','')
        try:
            for d in devices():
                if d['inputs']:self.input.addItem(d['key'],d['key'])
                if d['outputs']:self.output.addItem(d['key'],d['key'])
            for widget,value in zip((self.input,self.output),old):
                index=widget.findText(value)
                if index>=0:widget.setCurrentIndex(index)
        except Exception:self.status.setText('No se pudieron enumerar dispositivos de audio')
    def restore(self):
        c=self.service.config;self.provider.setCurrentText(c.provider);self.provider_changed(c.provider)
        self.endpoint.setText(c.endpoint);self.model.setCurrentText(c.model);self.reason.setCurrentText(c.reasoning)
        self.voice_provider.setCurrentText(c.voice_provider);self.voice_changed(c.voice_provider)
        self.voice_model.setCurrentText(c.voice_model);self.voice.setCurrentText(c.voice)
        if c.live_model:self.live_model.setCurrentText(c.live_model)
        self.live_voice.setCurrentText(c.live_voice);self.live_reason.setCurrentText(c.live_reasoning)
        self.refresh_devices()
        for widget,key in ((self.input,c.input_device),(self.output,c.output_device)):
            index=widget.findData(key)
            if index>=0:widget.setCurrentIndex(index)
        self.speak.setChecked(c.speak);self.auto_gfn_audio.setChecked(c.auto_gfn_audio)
        self.auto_start.setChecked(c.auto_start);self.audio_mode.setCurrentIndex(max(0,self.audio_mode.findData(c.audio_mode)))
        self.turn_silence.setValue(c.turn_silence);self.mic_threshold.setValue(c.mic_threshold)
        self.interrupt_on_voice.setChecked(c.interrupt_on_voice)
    def configuration(self):
        return Config(provider=self.provider.currentText(),endpoint=self.endpoint.text().strip(),model=self.model.currentText().strip(),
          voice_provider=self.voice_provider.currentText(),voice_model=self.voice_model.currentText().strip(),voice=self.voice.currentText().strip(),
          reasoning=self.reason.currentText(),live_model=self.live_model.currentText().strip(),input_device=self.input.currentData() or '',
          output_device=self.output.currentData() or '',speak=self.speak.isChecked(),
          live_voice=self.live_voice.currentText(),live_reasoning=self.live_reason.currentText(),
          turn_silence=self.turn_silence.value(),mic_threshold=self.mic_threshold.value(),interrupt_on_voice=self.interrupt_on_voice.isChecked(),
          auto_start=self.auto_start.isChecked(),audio_mode=self.audio_mode.currentData(),auto_gfn_audio=self.auto_gfn_audio.isChecked())
    def quick_preset(self):
        self.turn_silence.setValue(.55);self.mic_threshold.setValue(.012)
        options=reasoning_options(self.provider.currentText(),self.model.currentText())
        self.reason.setCurrentText('none' if 'none' in options else 'minimal' if 'minimal' in options else 'auto')
        if self.save():self.status.setText('Preset ágil guardado: cierre de frase a 0,55 s y razonamiento mínimo compatible. No cambia rutas ni inicia escucha.')
    def save(self):
        try:
            c=self.configuration();client=Client(c.provider,c.endpoint);self.service.save(c);self.status.setText('Ajustes guardados · turnos por OpenClaw; Live usa credencial directa independiente' if client.via_openclaw() else 'Ajustes guardados; claves solo en el almacén de Windows')
            return True
        except Exception as exc:self.status.setText('Ajustes inválidos: '+type(exc).__name__);return False
    def store_key(self,voice=False):
        provider=self.voice_provider.currentText() if voice else self.provider.currentText()
        endpoint=ENDPOINTS[provider] if voice else self.endpoint.text().strip()
        try:endpoint=Client(provider,endpoint).endpoint
        except Exception:self.status.setText('Revisa la URL del proveedor');return
        value,ok=QInputDialog.getText(self,'Credencial privada · '+provider,'Se guarda en Windows; no en archivos ni chat.',QLineEdit.Password)
        if ok and value.strip():
            try:
                credentials.save(provider,endpoint,value.strip());self.status.setText('Credencial guardada de forma protegida')
                if not voice:self.discover()
                else:self.discover_voice(provider)
            except Exception:self.status.setText('No se pudo guardar; sin copia en texto plano')
        value=''
    def discover(self):
        if not self.save():return
        c=replace(self.service.config);self.status.setText('Consultando modelos…')
        def run():
            try:
                models=Client(c.provider,c.endpoint).models()
                try:voices,note=Client(c.voice_provider).voices()
                except Exception:voices=[];note='Modelos consultados; voces pendientes de credencial del proveedor de voz'
                live_voices=[]
                if c.provider=='Grok':live_voices=Client('Grok').voices(True)[0]
                if Client(c.provider,c.endpoint).via_openclaw():note='Catálogo configurado en OpenClaw, no consulta de disponibilidad. Live requiere credencial directa.'
                self.discovered.emit({'config':c,'models':models,'voices':voices,'live_voices':live_voices,'note':note})
            except Exception as exc:self.notice.emit('status',str(exc) if isinstance(exc,ProviderError) else 'Consulta no completada')
        from .providers import ProviderError
        thread=threading.Thread(target=run,daemon=True);self.tasks.append(thread);thread.start()
    def discover_voice(self,provider):
        def run():
            try:
                voices,note=Client(provider).voices();self.discovered.emit({'voice_only':provider,'voices':voices,'note':note})
            except Exception:self.notice.emit('status','Credencial guardada; consulta de voces no completada')
        thread=threading.Thread(target=run,daemon=True);self.tasks.append(thread);thread.start()
    def apply_catalog(self,result):
        if 'voice_only' in result:
            if self.voice_provider.currentText()==result['voice_only']:
                old=self.voice.currentText();self.voice.clear();self.voice.addItems(result['voices']);self.voice.setCurrentText(old)
                self.status.setText(result['note'])
            return
        c=result['config']
        if self.provider.currentText()!=c.provider or self.endpoint.text()!=c.endpoint:return
        self.model.clear();self.model.addItems([m for m in result['models'] if not any(s in m.lower() for s in ('embedding','tts','transcribe','realtime','native-audio','live','imagen','veo'))]);self.model.setCurrentText(c.model)
        self.live_model.clear();self.live_model.addItems([m for m in result['models'] if live_capable(c.provider,m)])
        if c.live_model:self.live_model.setCurrentText(c.live_model)
        if self.voice_provider.currentText()==c.voice_provider and result['voices']:
            self.voice.clear();self.voice.addItems(result['voices']);self.voice.setCurrentText(c.voice)
        if result['live_voices']:self.live_voice.clear();self.live_voice.addItems(result['live_voices'])
        self.status.setText(str(len(result['models']))+' modelos consultados. '+result['note']);self.live_changed()
    def refresh_owner(self):
        desktop=self.service.external_voice
        self.owner_status.setText('Voz: Codex / ChatGPT. Clips, escucha y conversación locales detenidos. Enviar o iniciar escucha recupera la voz de Brújula.' if desktop else 'Voz: Brújula local. Clips disponibles según Tacto y política de salida.')
        self.local_voice_button.setVisible(desktop)
    def take_local_voice(self):
        # Only explicit local UI actions reclaim ownership. MCP and auto-start
        # retain their existing guards and cannot silently open a second voice.
        self.service.set_external_voice(False)
        self.voice_owner_changed.emit();self.refresh_owner()
    def send(self):
        text=self.message.text()
        if text.strip() and self.save():
            self.take_local_voice()
            if self.service.send_text(text):self.message.clear()
    def listen(self):
        self.audio_mode.setCurrentIndex(0)
        if self.save():self.take_local_voice();self.service.start_listening()
    def live(self):
        self.audio_mode.setCurrentIndex(1)
        if not self.save():return
        self.take_local_voice()
        c=self.service.config
        self.service.config=replace(c,voice=c.live_voice,reasoning=c.live_reasoning)
        try:self.service.start_live()
        except Exception as exc:self.status.setText(str(exc) if isinstance(exc,ValueError) else 'No se pudo iniciar Live')
        finally:self.service.config=c
    def start_with_cabina(self):
        if self.service.external_voice or not self.auto_start.isChecked():return
        if self.audio_mode.currentData()=='live':self.live()
        else:self.listen()
    def retry(self):
        if self.save():self.service.recover()
    def import_memory(self):
        paths,_=QFileDialog.getOpenFileNames(self,'Importar recuerdos con procedencia','','Texto (*.md *.txt)')
        for path in paths:
            try:self.service.memory.import_text(Path(path).name,Path(path).read_text(encoding='utf-8-sig'))
            except Exception:self.status.setText('No se pudo importar '+Path(path).name);return
        if paths:self.status.setText('Documentos importados localmente; se recuperarán fragmentos relevantes al conversar')
    def view_memory(self):
        info=self.service.memory.report();self.log.appendPlainText('\nMEMORIA: '+json.dumps(info,ensure_ascii=False)+'\n'+self.service.memory.context()+'\n')
    def close(self):self.owner_timer.stop();self.service.close()
