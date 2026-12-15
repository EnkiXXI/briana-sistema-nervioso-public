"""Same-user body tools; explicit local arming, no desktop voice takeover."""
from PySide6.QtWidgets import QWidget,QVBoxLayout,QLabel,QCheckBox
from .mcp_ipc import Server
from .mcp_cabina import Cabina

class MCPPanel(QWidget):
    def __init__(self,window):
        super().__init__();self.w=window;self.cabina=Cabina(window);self.server=None
        l=QVBoxLayout(self);title=QLabel('Mi cuerpo · conexión local');title.setObjectName('title');l.addWidget(title)
        note=QLabel('Vista, tacto y estados disponibles sin movimiento.\nEl permiso se gestiona en Acompañar → Permitir órdenes corporales externas.\nF8 detiene audio y cuerpo. Pausar solo cuerpo conserva la voz.\nBrújula y Sistema Nervioso comparten la exclusión del mando aislado: solo una cabina puede poseerlo.');note.setWordWrap(True);l.addWidget(note)
        self.enabled=QCheckBox('Conexión con mis herramientas');self.enabled.toggled.connect(self.toggle);l.addWidget(self.enabled)
        self.status=QLabel();self.status.setWordWrap(True);l.addWidget(self.status);l.addStretch()
        self.enabled.setChecked(True)
        from .native_body import permission_changed
        window.conversation.actions.toggled.connect(lambda on:permission_changed(window,on))
    def toggle(self,on):
        if self.server:self.server.close();self.server.deleteLater();self.server=None
        if on:self.server=Server(self.dispatch,self)
        self.status.setText('Herramientas disponibles · cuerpo desarmado' if self.server and self.server.active else 'Sin conexión local')
    def dispatch(self,name,args):
        if name.startswith('briana_native_') and name!='briana_native_embodied':
            from .native_body import dispatch
            return dispatch(self.w,name.removeprefix('briana_native_'),args)
        if name=='briana_native_embodied':
            if args:raise ValueError('La consulta corporal no acepta parámetros')
            from .native_embodied import current
            return current(self.w)
        if name=='briana_body_auto':
            result=self.w.companion_voice.command(args)
            if args.get('action')=='start' and result.get('accepted'):self.w.native_body_engaged=True
            self.status.setText('Cuerpo automático consultado · voz independiente');return result
        if name=='briana_control' and args.get('action') in ('pause','emergency','disconnect'):
            self.w.conversation.actions.setChecked(False)
        # Tool surface cannot change audio ownership or launch another model.
        if name in ('briana_voice_owner','briana_desktop_audio','briana_conversation','briana_memory'):
            raise ValueError('Usa la conversación local de la cabina; las herramientas no sustituyen su diálogo ni su memoria')
        changing=name in ('briana_act','briana_select','briana_settings','briana_touch_settings') or (name=='briana_companion' and args.get('mode') not in ('manual','stop')) or (name=='briana_control' and args.get('action') not in ('pause','stop','emergency','disconnect'))
        changing=changing or (name=='briana_expression' and args.get('action') not in ('status','cancel'))
        if changing and not self.w.conversation.service.allow_voice_actions:raise ValueError('Cuerpo desarmado: activa el permiso local antes de actuar')
        result=self.cabina.dispatch(name,args)
        if name=='briana_status':
            from . import VERSION
            result['application']='Briana Sistema Nervioso';result['version']=VERSION
            result['body_armed']=self.w.conversation.service.allow_voice_actions
            result['conversation']['session_key']=self.w.conversation.service.session_key
            provider=self.w.conversation.service.config.provider
            result['conversation']['transport']={
                'Gemini':'Google model.run protegido · sin agente ni chat.send',
                'Grok':'xAI texto SSE · sin herramientas',
                'Codex':'Codex App Server · hilo efímero · integraciones desactivadas'
            }.get(provider,'Proveedor de texto: '+provider)
            result['conversation']['memory']='SQLite local propia; historial del agente no importado'
            result['conversation']['voice_owner']='ChatGPT/Codex · Maple nativa' if self.w.conversation.service.external_voice else 'Briana Sistema Nervioso'
            from .companion_voice import body_status
            result['automatic_body']=body_status(self.w)
            result['conversation']['vision']={'conversation':False,'external_tools':'sna_view · ventana seleccionada explícitamente'}
            result['conversation'].pop('config',None)
        self.status.setText('Última consulta: '+name);return result
    def sync_owner(self):pass
    def close_server(self):
        if self.server:self.server.close()
