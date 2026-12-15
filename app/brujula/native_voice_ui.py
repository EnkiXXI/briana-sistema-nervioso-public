"""Asynchronous button controller; call ownership stays separate from API speech."""
import threading,time
from PySide6.QtCore import QObject,Signal,QTimer
from PySide6.QtWidgets import QLabel
from . import native_voice as voice

class NativeVoiceRecovery(QObject):
    completed=Signal(object)
    def __init__(self,window):
        super().__init__(window);self.w=window;self.root=window.profile_path.parent.parent
        self.busy=False;self.pending_stop=False;self.status=QLabel('Maple local: la recuperación detecta la instancia actual; no usa PIDs históricos.')
        self.status.setWordWrap(True);self.completed.connect(self.done);self.relabel()
        self.last_result={};self.monitor=QTimer(self);self.monitor.timeout.connect(self.refresh);self.monitor.start(1000)
    def refresh(self):
        if self.busy or not self.enabled():return
        value=voice.snapshot(self.root);detail=value['detail']
        if value.get('bridge_active'):
            detail+=' · señal '+('reciente' if value.get('signal_recent') else 'sin actividad confirmada')+' · llamada: comprobar en Codex'
        if self.last_result.get('state') in ('blocked','error'):
            detail+='\nÚltima recuperación: '+self.last_result.get('detail','sin confirmar')
        self.status.setText(detail)
    def enabled(self):return voice.load(self.root)['enabled']
    def relabel(self):
        self.status.setVisible(self.enabled())
        if self.enabled():
            self.w.local_audio_button.setText('Maple · recuperar audio local')
            self.w.local_audio_button.setEnabled(True)
            self.w.local_audio_button.setToolTip('Reconstruye la voz nativa Maple: mi VRChat → micrófono virtual estéreo 48 kHz → Codex → CABLE → mi avatar. Conserva tus dispositivos. Abre la llamada de la tarea dedicada si está cerrada. No abre una API de voz.')
        else:
            from .game_target import SOURCE_KIND
            self.w.local_audio_button.setText('Abrir recuperación de comunicación')
            self.w.local_audio_button.setEnabled(SOURCE_KIND in ('vrchat','gfn'))
            self.w.local_audio_button.setToolTip('Abre Comunicación y ejecuta el mismo diagnóstico integrado, sin duplicar la recuperación ni cambiar el propietario de voz.')
    def recover(self):
        if self.busy:return {'scheduled':False,'state':'busy','heard':False}
        if getattr(getattr(self.w.engine,'native_flight',None),'active',False):
            value=dict(state='blocked',scheduled=False,heard=False,detail='Vuelo activo: no pausé el cuerpo ni abrí Ajustes. Recupera audio tras una pausa explícita.')
            self.status.setText(value['detail']);return value
        voice.configure(self.root,True);self.relabel();self.w.engine.pause(reason='Recuperar audio Maple')
        self.busy=True;self.w.local_audio_button.setEnabled(False)
        self.deadline=time.monotonic()+10
        self.status.setText('Cerrando la conversación API anterior antes de recuperar Maple…')
        QTimer.singleShot(0,self.begin)
        return {'scheduled':True,'profile':'native-local-maple','heard':False}
    def begin(self):
        if self.pending_stop:
            self.done(dict(state='stopped',detail='Recuperación cancelada antes de abrir voz.'));return
        try:self.w.conversation.service.set_external_voice(True)
        except ValueError:
            if time.monotonic()<self.deadline:QTimer.singleShot(100,self.begin);return
            self.done(dict(state='blocked',detail='La conversación anterior no terminó de cerrar; no abrí otra voz.'));return
        self.w.conversation.voice_owner_changed.emit()
        self.status.setText('Recuperando Maple: cuenta local, formato, instancia actual y llamada dedicada…')
        def work():
            try:value=voice.process(self.root,'recover')
            except Exception as exc:value=dict(state='error',detail='Recuperación sin confirmar: '+type(exc).__name__,heard=False)
            self.completed.emit(value)
        threading.Thread(target=work,daemon=True,name='Native-voice-recovery').start()
    def stop(self):
        if not self.enabled():return
        base=voice.folder(self.root);base.mkdir(parents=True,exist_ok=True)
        (base/'cancel.request').write_text('explicit stop',encoding='utf8')
        if self.busy:self.pending_stop=True;return
        self.busy=True
        def work():
            try:value=voice.process(self.root,'stop')
            except Exception as exc:value=dict(state='error',detail='Parada nativa sin confirmar: '+type(exc).__name__,heard=False)
            self.completed.emit(value)
        threading.Thread(target=work,daemon=True,name='Native-voice-stop').start()
    def done(self,value):
        self.last_result=value
        self.busy=False;self.relabel()
        detail=value.get('detail','Recuperación sin confirmación')
        self.status.setText(detail)
        if hasattr(self.w,'error'):self.w.error.setText(detail)
        if hasattr(self.w.conversation,'repair_status'):self.w.conversation.repair_status.setText(detail)
        if self.pending_stop:self.pending_stop=False;self.stop()
