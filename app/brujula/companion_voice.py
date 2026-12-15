"""Automatic body ownership is independent of the conversation's voice owner."""
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget,QHBoxLayout,QVBoxLayout,QComboBox,QLabel,QCheckBox,QPushButton
from . import native_voice as nv

def external_selected(w):
    recovery=getattr(w,'native_audio',None)
    return bool(getattr(getattr(w.conversation,'service',None),'external_voice',False) or (recovery and recovery.enabled()))

def start_problem(w,title,text):
    if getattr(w,'body_start_via_tool',False):raise ValueError(text)
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.information(w,title,text)

def global_stop_key(w,pressed):
    # Same complete stop even while VRChat or ChatGPT has keyboard focus.
    # Holding F8 must not enqueue a new native-call stop every GUI tick.
    rising=bool(pressed and not getattr(w,'f8_down',False))
    w.f8_down=bool(pressed)
    if rising:w.emergency()
    return rising

def body_status(w):
    e=w.engine;c=w.conversation.service
    return dict(body_enabled=bool(e.enabled),body_armed=bool(c.allow_voice_actions),mode=e.pilot.mode,
                preparing=bool(w.start_pending),voice_owner='codex-native' if external_selected(w) else 'cabina',
                api_audio_blocked=bool(c.external_voice),
                api_audio_open=bool(c.live or c.speaker or (c.mic_thread and c.mic_thread.is_alive())),
                body_independent_of_speech=True,movement_observed=False)

class CompanionVoice(QWidget):
    def __init__(self,w):
        super().__init__(w);self.w=w;self.pending_api=False;self.claim_pending=False;self.pending_tool_start=False
        self.root=w.native_audio.root
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0)
        row=QHBoxLayout();row.addWidget(QLabel('Voz del acompañamiento'))
        self.choice=QComboBox();self.choice.setObjectName('companionVoiceOwner')
        self.choice.addItem('Cabina · voces existentes','api');self.choice.addItem('Codex / ChatGPT · Maple nativa','native')
        self.choice.setCurrentIndex(1 if w.native_audio.enabled() else 0)
        row.addWidget(self.choice,1);layout.addLayout(row)
        row=QHBoxLayout();self.permission=QCheckBox('Permitir órdenes de cuerpo desde MCP');self.permission.setObjectName('mapleBodyPermission')
        self.permission.setChecked(w.conversation.actions.isChecked());self.permission.toggled.connect(w.conversation.actions.setChecked)
        w.conversation.actions.toggled.connect(self.sync_permission);row.addWidget(self.permission)
        self.pause_button=QPushButton('Pausar solo cuerpo');self.pause_button.setObjectName('pauseBodyKeepVoice');self.pause_button.clicked.connect(self.pause_body)
        row.addWidget(self.pause_button);layout.addLayout(row)
        self.note=QLabel('Automático reconoce y sigue sin esperar turnos de voz. F8 detiene cuerpo y audio.');self.note.setWordWrap(True);layout.addWidget(self.note)
        self.choice.currentIndexChanged.connect(self.select)
        w.native_audio.completed.connect(self.audio_finished)
        if w.native_audio.enabled():QTimer.singleShot(0,self.claim_native)

    def sync_permission(self,on):
        self.permission.blockSignals(True);self.permission.setChecked(on);self.permission.blockSignals(False)
        if not on and self.pending_tool_start:
            self.w.start_pending=None;self.pending_tool_start=False

    def claim_native(self):
        if not self.w.native_audio.enabled() or self.pending_api:return
        if not self.claim_pending:self.claim_deadline=time.monotonic()+10;self.claim_pending=True
        try:self.w.conversation.service.set_external_voice(True)
        except ValueError:
            if time.monotonic()<self.claim_deadline:QTimer.singleShot(100,self.claim_native);return
            self.claim_pending=False;self.note.setText('El audio API no confirmó su cierre; cuerpo no iniciado. Vuelve a elegir Maple.');return
        self.claim_pending=False;self.w.conversation.voice_owner_changed.emit()
        self.note.setText('Maple conserva la voz. Automático controla solo el cuerpo; no inicia escucha ni síntesis API.')

    def select(self):
        if getattr(getattr(self.w.engine,'native_flight',None),'active',False):
            self.choice.blockSignals(True);self.choice.setCurrentIndex(1 if self.w.native_audio.enabled() else 0);self.choice.blockSignals(False)
            self.note.setText('Vuelo conservado: cambia la voz después de una pausa explícita.');return
        self.w.start_pending=None;self.pending_tool_start=False;self.w.engine.pause(reason='Cambiar propietario de voz')
        if self.choice.currentData()=='native':
            nv.configure(self.root,True);self.w.native_audio.relabel();self.claim_native()
        else:
            # Do not release API voice until the native worker AND owned call
            # confirm their stop. Selection itself never opens an API mic.
            self.pending_api=True;self.choice.setEnabled(False)
            self.note.setText('Deteniendo Maple antes de habilitar las voces de la cabina…')
            self.w.native_audio.stop()

    def audio_finished(self,result):
        if not self.pending_api:return
        if result.get('state')!='stopped':
            # A queued stop after a recovery has its own completion signal.
            if self.w.native_audio.pending_stop or self.w.native_audio.busy:return
            self.pending_api=False;self.choice.setEnabled(True)
            self.choice.blockSignals(True);self.choice.setCurrentIndex(1);self.choice.blockSignals(False)
            self.note.setText('Maple no confirmó su parada. Se conserva el bloqueo de voz API; no se abrió otra voz.');return
        self.pending_api=False;nv.configure(self.root,False)
        self.w.native_audio.relabel();self.w.conversation.service.set_external_voice(False)
        self.w.conversation.voice_owner_changed.emit();self.choice.setEnabled(True)
        self.note.setText('Voces de cabina disponibles, sin micrófono abierto. Sus modelos y preferencias se conservan.')

    def before_start(self):
        if getattr(getattr(self.w.engine,'native_flight',None),'active',False):
            self.note.setText('Vuelo activo: usa flight para dirigirlo; no inicié otro modo corporal.');return False
        if self.pending_tool_start:
            if not self.w.conversation.service.allow_voice_actions or self.w.engine.pilot.mode!='Automático':
                self.w.start_pending=None;self.pending_tool_start=False
                self.note.setText('Inicio corporal cancelado: cambió el permiso o el modo.');return False
        if self.pending_api or self.claim_pending:
            self.note.setText('Espera a que termine el cambio de voz; no se inició el cuerpo.');return False
        if self.w.native_audio.enabled():
            if not self.w.conversation.service.external_voice:
                self.claim_native()
                if not self.w.conversation.service.external_voice:return False
            self.guard_target()
        return True

    def guard_target(self):
        from . import native
        from .window_target import selected
        from .native_voice_windows import source_identity
        spec=nv.load(self.root)
        own=nv.select_source(native.windows(all_targets=True),spec)
        chosen=selected()
        if not chosen or not nv.same_binding(chosen,own) or tuple(self.w.engine.source or ())!=('vrchat',own['hwnd']):
            raise ValueError('Selecciona y abre la ventana plana de Briana antes de iniciar su cuerpo con Maple. No se controlará tu cliente VR.')
        native.verify_target(own);source_identity(own,spec)

    def pause_body(self):
        self.w.start_pending=None;self.pending_tool_start=False;self.w.engine.pause(reason='Pausar solo cuerpo')
        self.note.setText('Cuerpo en pausa; la voz seleccionada se conserva. F8 detiene también el audio.')

    def command(self,args):
        if not isinstance(args,dict) or set(args)!={'action'} or args['action'] not in ('status','start','pause'):
            raise ValueError('Solo se admite action=status, start o pause; no cambia voces ni permisos.')
        action=args['action']
        if action=='status':return body_status(self.w)
        if action=='pause':self.pause_body();return dict(body_status(self.w),accepted=True)
        w=self.w;e=w.engine;c=w.conversation.service
        from .flight_compatibility import require_ground
        require_ground(e,'Automático')
        if not c.allow_voice_actions:raise ValueError('Cuerpo desarmado: activa localmente Permitir órdenes de cuerpo desde MCP.')
        if not w.native_audio.enabled() or not c.external_voice:
            raise ValueError('Selecciona Maple nativa localmente; esta orden nunca cambia el propietario de voz.')
        if self.pending_api or self.claim_pending:raise ValueError('Cambio de voz pendiente; cuerpo no iniciado.')
        self.guard_target()
        if e.enabled and e.pilot.mode=='Automático':return dict(body_status(w),accepted=True,already_running=True)
        from .game_target import live_source
        if not live_source(e.source) or not 0<=time.monotonic()-e.frame_stamp<.4:
            raise ValueError('Falta una captura viva de la ventana seleccionada; cuerpo no iniciado.')
        if not e.metrics.get('resource_ok'):raise ValueError('Recursos no disponibles; cuerpo no iniciado.')
        w.mode.setCurrentText('Automático')
        w.body_start_via_tool=True;self.pending_tool_start=True
        try:w.start()
        finally:
            w.body_start_via_tool=False
            if not w.start_pending:self.pending_tool_start=False
        result=body_status(w)
        return dict(result,accepted=result['body_enabled'] or result['preparing'])
