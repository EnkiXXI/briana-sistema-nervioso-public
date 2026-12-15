"""Desktop voice handoff and local MCP connection, without account token copying."""
from pathlib import Path
import json
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget,QVBoxLayout,QLabel,QCheckBox,QPushButton,QPlainTextEdit
from .mcp_ipc import Server
from .mcp_cabina import Cabina
from .desktop_audio import DesktopAudioMonitor

class MCPPanel(QWidget):
    def __init__(self,window):
        super().__init__();self.w=window;self.server=None;self.cabina=Cabina(window)
        layout=QVBoxLayout(self)
        title=QLabel('Briana desde Codex / ChatGPT');title.setObjectName('title');layout.addWidget(title)
        note=QLabel('Usa la voz y la cuenta de tu aplicación de escritorio.\nBrújula aporta visión, estado, tacto, memoria y controles mediante MCP; no importa tu sesión ni cobra una segunda API de voz.');note.setWordWrap(True);layout.addWidget(note)
        self.enabled=QCheckBox('Permitir conexión MCP local · solo procesos de mi usuario de Windows');self.enabled.toggled.connect(self.toggle);layout.addWidget(self.enabled)
        self.owner=QCheckBox('La voz la lleva ChatGPT / Codex · detener voz y escucha API de Brújula');self.owner.toggled.connect(self.change_owner);layout.addWidget(self.owner)
        self.desktop_audio=DesktopAudioMonitor()
        self.audio_recovery=QCheckBox('Recuperar automáticamente la escucha de invitados GFN en modo Codex')
        self.audio_recovery.setChecked(True);layout.addWidget(self.audio_recovery)
        self.audio_label=QLabel('Escucha GFN desktop sin comprobar');self.audio_label.setWordWrap(True);layout.addWidget(self.audio_label)
        self.audio_button=QPushButton('Comprobar / reconectar escucha GFN');self.audio_button.clicked.connect(lambda:self.request_audio(True));layout.addWidget(self.audio_button)
        self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        help=QPlainTextEdit();help.setReadOnly(True);help.setPlainText(
          '1. Abre una tarea de Codex en ChatGPT de escritorio y activa el servidor briana-brujula en Ajustes → MCP.\n'
          '2. Si acabamos de añadirlo, reinicia esa conexión o abre una tarea nueva.\n'
          '3. Al conectar, el servidor entrega automáticamente las instrucciones de modo cabina. Si el cliente no las aplica, usa el prompt MCP «briana».\n'
          '4. Control nativo: briana_view → briana_act → briana_view(action_id). Cámara, caminar, saltar, sticks, botones, gatillos y cruceta del DS4 aislado.\n'
          '5. «Estoy detrás»: mirar por pulsos y localizar visualmente. «Sígueme»: briana_companion(follow) marca y entrega al seguidor. «Aquí nos quedamos»: briana_companion(chat) mantiene Mirar sin caminar, con gestos de cámara opcionales.\n'
          '6. briana_controls explica el mando. Pausa/F8 cancela también gestos. Los menús dependen del mapeo VRChat y se comprueban con una imagen; no se envían teclas globales.\n\n'
          'El asistente debe llamar briana_bootstrap y briana_voice_owner (desktop). No basta con mencionar la cabina. '
          'La disponibilidad de voz y herramientas depende de tu aplicación/cuenta; la prueba real se hace desde esa sesión.\n\n'
          'AUDIO · Escucha: Voicemeeter Out B2. Habla: CABLE Input → CABLE Output → micrófono de GFN. '
          'La ruta de ChatGPT es independiente de los dispositivos elegidos para API. El recuperador comprueba la captura real de B2 y reactiva el puente local GFN si falta. No cambia el mezclador ni el VRChat local. '
          'No devolver CABLE a B2 para evitar eco.\n\n'
          'RECUPERACIÓN · Funciona solo cuando la voz la lleva Codex. No inicia Grok, TTS ni otro micrófono API. Desmarcar recuperación detiene la supervisión, no silencia un puente que también puede usar el directo. Un nivel de señal no demuestra que Codex haya comprendido palabras.\n\n'
          'MEMORIA · El arranque recupera recuerdos; los turnos de voz desktop solo quedan guardados si el asistente llama briana_memory(record). '
          'MCP no graba ni intercepta tu sesión de voz.\n\n'
          'TACTO EN CODEX · El modelo recibe zonas, frescura y permiso de reacción; crea su propia respuesta. '
          'La voz desktop desactiva clips locales. Las notificaciones MCP dependen de que el cliente las atienda; conectar el servidor no mantiene al modelo despierto.\n\n'
          'API · OpenAI sigue disponible para conversación/TTS. Grok está en los selectores de lenguaje, TTS y Live; necesita una clave válida propia. '
          'Introduce las claves únicamente en la ventana privada, nunca en ChatGPT ni en argumentos de herramientas.\n\n'
          'F8/Pausa conserva prioridad. El servidor no ofrece comandos de sistema, no acepta claves y no inventa funciones de navegación, amigos o mundos.')
        native=getattr(self.w,'native_audio',None)
        if native and native.enabled():
            help.appendPlainText('\nMAPLE LOCAL · Este perfil sustituye la ruta B2/GFN descrita arriba. Mi audio interno de VRChat se captura por proceso y llega al micrófono virtual Steam en estéreo 48 kHz; Codex habla por CABLE al avatar. El botón Recuperar audio Maple local comprueba cuenta/instancia, alinea formatos y renueva el puente sin duplicarlo. No inicia una API de voz ni cambia los dispositivos de tu visor. Una llamada ajena no se cambia. Pausa/F8 también detiene esta voz.')
        layout.addWidget(help,1)
        button=QPushButton('Configurar Grok · introducir clave privada…');button.clicked.connect(self.grok);layout.addWidget(button)
        button=QPushButton('Volver a conversación API · sin iniciar micrófono');button.clicked.connect(lambda:self.owner.setChecked(False));layout.addWidget(button)
        self.config_path=window.profile_path.parent/'mcp.json'
        try:self.saved_config=json.loads(self.config_path.read_text(encoding='utf8'))
        except (OSError,ValueError):self.saved_config={}
        if not isinstance(self.saved_config,dict):self.saved_config={}
        self.audio_recovery.setChecked(bool(self.saved_config.get('desktop_audio_recovery',True)))
        desktop_owner=bool(self.saved_config.get('desktop_voice',False))
        self.enabled.setChecked(bool(self.saved_config.get('enabled',True)))
        self.owner.setChecked(desktop_owner)
        self.audio_recovery.toggled.connect(self.save_audio_options)
        self.audio_timer=QTimer(self);self.audio_timer.timeout.connect(self.refresh_audio);self.audio_timer.start(1000)
        self.refresh_audio()
    def save_audio_options(self,*_):
        self.saved_config.update(enabled=self.enabled.isChecked(),desktop_audio_recovery=self.audio_recovery.isChecked(),
                                 desktop_voice=self.w.conversation.service.external_voice)
        self.config_path.write_text(json.dumps(self.saved_config),encoding='utf8')
    def refresh_audio(self):
        desktop=self.w.conversation.service.external_voice
        native=getattr(self.w,'native_audio',None)
        if native and native.enabled():
            from .native_voice import snapshot
            self.desktop_audio.set_active(False)
            self.audio_recovery.setEnabled(False)
            self.audio_button.setEnabled(desktop);self.audio_button.setText('Recuperar audio Maple local')
            self.audio_label.setText(snapshot(native.root)['detail']);return
        self.audio_recovery.setEnabled(True)
        self.audio_button.setText('Comprobar / reconectar escucha GFN')
        self.desktop_audio.set_active(desktop and self.audio_recovery.isChecked())
        self.audio_button.setEnabled(desktop)
        result=self.desktop_audio.snapshot()
        self.audio_label.setText(result['detail'] if desktop else 'Escucha desktop en espera · selecciona la voz ChatGPT / Codex')
    def request_audio(self,repair=False):
        if repair and not self.w.conversation.service.external_voice:
            raise ValueError('Selecciona primero la voz ChatGPT / Codex; no se abrirá una voz paralela')
        native=getattr(self.w,'native_audio',None)
        if native and native.enabled():
            if repair:return native.recover()
            from .native_voice import snapshot
            return snapshot(native.root)
        self.desktop_audio.request(repair)
        self.audio_label.setText('Comprobando escucha GFN sin cambiar el mezclador…')
        return {'scheduled':True,'repair_missing_bridge':bool(repair),'heard':False}
    def audio_snapshot(self):
        native=getattr(self.w,'native_audio',None)
        if native and native.enabled():
            from .native_voice import snapshot
            return snapshot(native.root)
        return self.desktop_audio.snapshot()
    def toggle(self,on):
        if self.server:self.server.close();self.server.deleteLater();self.server=None
        if on:
            self.server=Server(self.dispatch,self)
            self.status.setText('MCP disponible · espera conexión de tu aplicación' if self.server.active else 'No se pudo abrir MCP; comprueba si otra Brújula ya está abierta')
        else:self.status.setText('MCP desactivado')
        self.save_audio_options()
    def dispatch(self,name,args):
        result=self.cabina.dispatch(name,args)
        self.status.setText('Conectada · última herramienta: '+name)
        return result
    def change_owner(self,on):
        try:self.w.conversation.service.set_external_voice(on)
        except ValueError as exc:self.status.setText(str(exc));self.sync_owner();return
        native=getattr(self.w,'native_audio',None)
        if native and not on and native.enabled():
            native.stop()
            from .native_voice import configure
            configure(native.root,False)
            native.status.setText('Perfil API seleccionado · Maple detenida; el botón local conserva la ruta API.')
            native.w.local_audio_button.setText('Audio · dos VRChat: preparar / restaurar')
        self.status.setText('Voz desktop seleccionada · audio API detenido; rutas de Windows intactas' if on else 'Modo API disponible · escucha detenida')
        self.save_audio_options();self.refresh_audio()
    def sync_owner(self):
        self.owner.blockSignals(True);self.owner.setChecked(self.w.conversation.service.external_voice);self.owner.blockSignals(False)
        self.save_audio_options();self.refresh_audio()
    def grok(self):
        self.w.tabs.setCurrentWidget(self.w.conversation);self.w.conversation.provider.setCurrentText('Grok');self.w.conversation.store_key()
    def close_server(self):
        self.audio_timer.stop();self.desktop_audio.close()
        if self.server:self.server.close()
