import json,time,os,ctypes,shutil,math
from pathlib import Path
from .game_target import live_source, SOURCE_KIND, GAME_LABEL

import cv2
from PySide6.QtWidgets import (QMainWindow,QWidget,QLabel,QPushButton,QComboBox,QVBoxLayout,QHBoxLayout,
    QFrame,QFileDialog,QMessageBox,QSlider,QInputDialog,QTabWidget,QPlainTextEdit,QScrollArea,QCheckBox,QListWidget)
from PySide6.QtCore import Qt,QTimer,QRectF,Signal
from PySide6.QtGui import QPainter,QImage,QColor,QPen,QFont,QKeySequence,QShortcut,QIcon
from .engine import Engine
from .vision import ROOT
from . import native,VERSION
from .companion_voice import external_selected,start_problem,global_stop_key

STYLE='''
QWidget { background:#101923; color:#e7edf4; font-family:Segoe UI; font-size:13px; }
QMainWindow { background:#101923; }
QLabel {background:transparent;}
QFrame#card { background:#172432; border:1px solid #2b3a48; border-radius:14px; }
QLabel#eyebrow {color:#5fdbc7;font-weight:700;font-size:11px;letter-spacing:2px;}
QLabel#title {font-size:30px;font-weight:700;color:#f5f0e5;}
QLabel#subtitle {color:#a8b9c8;font-size:13px;}
QLabel#metric {color:#f5cf86;font-size:22px;font-weight:600;}
QPushButton {background:#263848;border:1px solid #375063;border-radius:8px;padding:10px 14px;font-weight:600;}
QPushButton:hover {background:#335163;border-color:#6acdbf;}
QPushButton:disabled {color:#687681;background:#1a2733;border-color:#253440;}
QPushButton#primary {background:#60dcc2;color:#082b29;border:0;}
QPushButton#primary:disabled {background:#284c48;color:#81a19c;}
QPushButton#stop {background:#813948;color:white;border:1px solid #b85768;}
QComboBox,QPlainTextEdit {background:#0f1a24;border:1px solid #3a4e5e;border-radius:7px;padding:8px;}
QComboBox QAbstractItemView {background:#20303f;selection-background-color:#365b67;}
QTabWidget::pane {border:0;}
QTabBar::tab {background:#172432;padding:10px 18px;border-bottom:2px solid transparent;}
QTabBar::tab:selected {color:#61dfc5;border-bottom:2px solid #61dfc5;}
QSlider::groove:horizontal {height:5px;background:#364756;border-radius:2px;}
QSlider::handle:horizontal {background:#62dbc3;width:15px;margin:-5px 0;border-radius:7px;}
QCheckBox {spacing:10px;padding:5px;}
QCheckBox::indicator {width:24px;height:24px;border:2px solid #93a9ba;border-radius:6px;background:#182330;}
QCheckBox::indicator:checked {background:#60dcc2;border:3px solid #e9fff9;image:url(__CHECK_ICON__);}
QCheckBox::indicator:unchecked {background:#182330;border:2px solid #93a9ba;}
QCheckBox:checked {color:#83f5dc;font-weight:600;}
QCheckBox:disabled {color:#768895;}
QProgressBar {border:1px solid #577080;border-radius:5px;background:#101923;min-height:14px;}
QProgressBar::chunk {background:#60dcc2;border-radius:4px;}
'''
STYLE=STYLE.replace('__CHECK_ICON__',(ROOT/'assets/check.svg').as_posix())

class View(QWidget):
    selected=Signal(tuple);anchor=Signal(tuple)
    def __init__(self):
        super().__init__();self.frame=None;self.obs=None;self.head_box=None;self.suggestions=[];self.start=None;self.end=None;self.rect=QRectF()
        self.setMinimumSize(570,340);self.setMouseTracking(True)
    def point(self,p):
        if self.frame is None or not self.rect.contains(p):return None
        return ((p.x()-self.rect.x())*self.frame.shape[1]/self.rect.width(),(p.y()-self.rect.y())*self.frame.shape[0]/self.rect.height())
    def mousePressEvent(self,e):
        p=self.point(e.position())
        if p is None:return
        if e.button()==Qt.RightButton:self.anchor.emit(p);return
        self.start=p;self.end=p;self.update()
    def mouseMoveEvent(self,e):
        if self.start:
            self.end=self.point(e.position()) or self.end;self.update()
    def mouseReleaseEvent(self,e):
        if not self.start:return
        a,b=self.start,self.end;self.start=None;self.end=None
        x,y=min(a[0],b[0]),min(a[1],b[1]);w,h=abs(b[0]-a[0]),abs(b[1]-a[1])
        if w>12 and h>12:self.selected.emit((x,y,w,h))
        else:
            candidates=[s for s in self.suggestions if s[0]<=a[0]<=s[0]+s[2] and s[1]<=a[1]<=s[1]+s[3]]
            if candidates:self.selected.emit(tuple(min(candidates,key=lambda s:s[2]*s[3])[:4]))
        self.update()
    def paintEvent(self,e):
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing);p.fillRect(self.rect if self.rect.isValid() else self.rect_fn(),QColor('#0a111a'))
        if self.frame is None:
            p.setPen(QColor('#5b788b'));p.setFont(QFont('Segoe UI',40));p.drawText(self.rect_fn(),Qt.AlignCenter,'◈')
            p.setFont(QFont('Segoe UI',13));p.drawText(0,self.height()//2+52,self.width(),50,Qt.AlignHCenter,'Tu mundo, a la vista\nElige GeForce NOW, una instancia local de VRChat o una grabación')
            return
        f=self.frame;scale=min(self.width()/f.shape[1],self.height()/f.shape[0]);w,h=f.shape[1]*scale,f.shape[0]*scale
        self.rect=QRectF((self.width()-w)/2,(self.height()-h)/2,w,h)
        rgb=cv2.cvtColor(f,cv2.COLOR_BGR2RGB)
        img=QImage(rgb.data,rgb.shape[1],rgb.shape[0],rgb.strides[0],QImage.Format_RGB888)
        p.drawImage(self.rect,img)
        def box(b,color,thickness=2):
            p.setPen(QPen(QColor(color),thickness));x,y,bw,bh=b
            p.drawRoundedRect(QRectF(self.rect.x()+x*scale,self.rect.y()+y*scale,bw*scale,bh*scale),5,5)
        for s in self.suggestions:box(s[:4],'#e9c480',1)
        if self.head_box:box(self.head_box,'#ffc960',1)
        if self.obs:
            o=self.obs;box(o.box,'#62edc2' if o.confidence>=.35 else '#f79888')
            x,y,bw,bh=o.box;ax=self.rect.x()+(x+bw*o.anchor[0])*scale;ay=self.rect.y()+(y+bh*o.anchor[1])*scale
            p.setPen(QPen(QColor('#fff2c5'),2));p.drawEllipse(QRectF(ax-5,ay-5,10,10))
        if self.start and self.end:
            a,b=self.start,self.end;box((min(a[0],b[0]),min(a[1],b[1]),abs(a[0]-b[0]),abs(a[1]-b[1])),'#ffffff')
        p.setPen(QPen(QColor(255,255,255,80),1));cx=self.rect.center().x();cy=self.rect.center().y()
        p.drawLine(int(cx-9),int(cy),int(cx+9),int(cy));p.drawLine(int(cx),int(cy-9),int(cx),int(cy+9))
    def rect_fn(self):return QRectF(0,0,self.width(),self.height())

class Window(QMainWindow):
    def __init__(self):
        super().__init__();self.setWindowTitle('Briana · Sistema Nervioso · '+VERSION+' · '+GAME_LABEL);self.resize(1240,840);self.setMinimumSize(1080,760)
        self.setWindowIcon(QIcon(str(ROOT/'assets/brujula.ico')))
        self.setStyleSheet(STYLE);self.engine=Engine();self.last_frame=-1;self.window_list=[];self.profile_path=ROOT/'data/preferences.json'
        self.start_pending=None
        central=QWidget();self.setCentralWidget(central);layout=QVBoxLayout(central);layout.setContentsMargins(25,18,25,18);layout.setSpacing(14)
        header=QHBoxLayout();h=QVBoxLayout();h.addWidget(self.label('BRIANA / MOVIMIENTO CON CONTINUIDAD','eyebrow'));h.addWidget(self.label('Sistema Nervioso','title'))
        h.addWidget(self.label('Acompañarte. Mirarte. Llegar con calma.','subtitle'));header.addLayout(h);header.addStretch()
        self.badge=self.label('◉  OBSERVACIÓN','metric');header.addWidget(self.badge);layout.addLayout(header)
        tabs=QTabWidget();layout.addWidget(tabs,1)
        live=QWidget();row=QHBoxLayout(live);row.setContentsMargins(0,14,0,0);row.setSpacing(18)
        from .window_picker import WindowPicker
        left=QVBoxLayout();self.picker=WindowPicker(lambda:native.windows(all_targets=True))
        self.sources=self.picker.sources;self.picker.chosen.connect(self.accept_window_target)
        self.picker.selection_changed.connect(self.pause_window_selection);left.addWidget(self.picker)
        self.local_audio_button=self.button('Audio · dos VRChat: preparar / restaurar',self.restore_local_audio)
        self.local_audio_button.setObjectName('restoreLocalAudio')
        self.local_audio_button.setEnabled(SOURCE_KIND=='vrchat')
        self.local_audio_button.setToolTip('Mi voz por CABLE; mi escucha solo desde el proceso plano elegido. Pausa el cuerpo durante la restauración; no modifica el audio de tu cliente VR.')
        left.addWidget(self.local_audio_button)
        from .native_voice_ui import NativeVoiceRecovery
        self.native_audio=NativeVoiceRecovery(self);left.addWidget(self.native_audio.status)
        self.sample_frame=None;self.sample_spec=None
        self.view=View();self.view.selected.connect(self.selected_box);self.view.anchor.connect(self.set_anchor);left.addWidget(self.view,1)
        left.addWidget(self.label('Arrastra sobre la persona • Clic derecho para fijar la mirada en su rostro','subtitle'))
        self.state=self.label('Preparada para observar','metric');left.addWidget(self.state)
        self.error=self.label('Sin movimiento hasta que pulses Iniciar','subtitle');self.error.setWordWrap(True);left.addWidget(self.error)
        metrics=QHBoxLayout();self.speed_label=self.label('VISIÓN —','subtitle');self.gpu_label=self.label('GPU —','subtitle');self.conf_label=self.label('OBJETIVO —','subtitle')
        for t in (self.speed_label,self.gpu_label,self.conf_label):metrics.addWidget(t)
        left.addLayout(metrics);row.addLayout(left,1)
        side=QFrame();side.setObjectName('card');side.setFixedWidth(310);s=QVBoxLayout(side);s.setContentsMargins(18,20,18,20);s.setSpacing(12)
        s.addWidget(self.label('01  ELIGE TU COMPAÑÍA','eyebrow'))
        self.people=QComboBox();self.people.currentIndexChanged.connect(self.person_changed);s.addWidget(self.people)
        s.addWidget(self.button('Crear / enseñar perfil…',lambda:self.tabs.setCurrentIndex(2)))
        self.profile_auto=QCheckBox('Solo mi perfil · búsqueda estricta');self.profile_auto.setChecked(False)
        self.profile_auto.toggled.connect(self.profile_auto_changed);s.addWidget(self.profile_auto)
        self.auto_people=QCheckBox('Buscar personas nuevas en Automático')
        self.auto_people.toggled.connect(lambda v:setattr(self.engine,'auto_acquire',v));s.addWidget(self.auto_people)
        hint=self.label('Automático confirma y elige una figura clara. Otros modos solo sugieren. Tu objetivo manual tiene prioridad.','subtitle');hint.setWordWrap(True);s.addWidget(hint)
        self.auto_people.setToolTip('No asigna nombres. Confirma cuatro capturas y sigue con MixFormer. Tras perder la referencia al menos 8 s, puede elegir otra figura aislada y estable durante 2 s. No sustituye objetivos manuales ni Solo mi perfil. Dos avatares idénticos pueden confundirse.')
        s.addWidget(self.button('Soltar objetivo · pausa',self.engine.clear_target))
        s.addWidget(self.button('Buscar nueva compañía · preparar',self.new_company))
        s.addWidget(self.button('Buscar este perfil · pausa',self.engine.search_again))
        self.person_status=self.label('Marca manualmente o elige un perfil','subtitle');self.person_status.setWordWrap(True);s.addWidget(self.person_status)
        self.head=QCheckBox('Seguir cabeza al estar cerca');self.head.setChecked(True);self.head.toggled.connect(lambda v:setattr(self.engine,'head_assist',v));s.addWidget(self.head)
        self.headlabel=self.label('Cabeza: pendiente','subtitle');self.headlabel.setWordWrap(True);s.addWidget(self.headlabel)
        s.addWidget(self.label('02  CÓMO TE ACOMPAÑO','eyebrow'));self.mode=QComboBox();self.mode.addItems(['Decisión de Briana','Automático','Seguir','Mirar','Acercarse','Conversar','Perseguir · juego','Huir · experimental']);self.mode.currentTextChanged.connect(self.set_mode);self.engine.pilot.mode='Decisión de Briana';s.addWidget(self.mode)
        self.game_voice=QCheckBox('Bromas de juego con mi voz');s.addWidget(self.game_voice)
        self.game_voice.setToolTip('Usa los ajustes de Comunicación. Desactivado al abrir. Huida: evasiones cortas, no navegación de obstáculos.')
        s.addWidget(self.button('Esta distancia es cómoda',self.calibrate))
        self.distance=self.label('Tamaño objetivo: 48 % de la imagen','subtitle');s.addWidget(self.distance)
        s.addWidget(self.label('Paso cercano · frena al llegar','subtitle'));self.speed=QSlider(Qt.Horizontal);self.speed.setRange(30,75);self.speed.setValue(55);self.speed.valueChanged.connect(lambda v:setattr(self.engine.pilot,'speed',v/100));s.addWidget(self.speed)
        self.run=QCheckBox('Correr lejos · caminar al acercarse');self.run.setChecked(True);self.run.toggled.connect(lambda v:setattr(self.engine.pilot,'auto_run',v));s.addWidget(self.run)
        self.jumps=QCheckBox('Saltos espaciados al correr');self.jumps.setChecked(True);self.jumps.toggled.connect(lambda v:setattr(self.engine.pilot,'occasional_jumps',v));s.addWidget(self.jumps)
        s.addWidget(self.label('Giro horizontal · fuerza mínima','subtitle'));self.camera=QSlider(Qt.Horizontal);self.camera.setRange(45,75);self.camera.setValue(65);self.camera.valueChanged.connect(lambda v:setattr(self.engine.pilot,'camera_floor',v/100));s.addWidget(self.camera)
        s.addWidget(self.label('Inclinación vertical · fuerza mínima','subtitle'));self.pitch=QSlider(Qt.Horizontal);self.pitch.setRange(15,35);self.pitch.setValue(24);self.pitch.valueChanged.connect(lambda v:setattr(self.engine.pilot,'pitch_floor',v/100));s.addWidget(self.pitch)
        s.addWidget(self.label('Giro e inclinación independientes.\nClic derecho fija la mirada manual.','subtitle'))
        s.addWidget(self.label('03  PRUEBA EN '+GAME_LABEL.upper(),'eyebrow'));self.pad_button=self.button('Preparar OSC de esta instancia' if SOURCE_KIND=='vrchat' else 'Preparar mando aislado',self.prepare);s.addWidget(self.pad_button)
        self.padlabel=self.label('Mando desconectado','subtitle');self.padlabel.setWordWrap(True);s.addWidget(self.padlabel)
        # 26803 briana-body/2: transport DESIRE only; hiding needs validation + lease (Steam-local only).
        self.body_osc=QCheckBox('Solicitar modo OSC · el HUD solo se oculta tras validar')
        self.body_osc.setToolTip('Escribe Briana/TransportMode en el avatar de ESTE proceso Steam. No cambia proceso, ventana ni cuenta. El radial puede cambiarlo; perder el receptor restaura el HUD.')
        self.body_osc.setEnabled(SOURCE_KIND=='vrchat');self.body_osc.toggled.connect(lambda v:self.engine.request_body_mode(v));s.addWidget(self.body_osc)
        self.body_label=self.label('Transporte corporal: HUD visual','subtitle');self.body_label.setWordWrap(True);s.addWidget(self.body_label)
        self.start_button=self.button('Iniciar en '+GAME_LABEL,self.start,'primary')
        s.addStretch()
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(332);scroll.setWidget(side)
        panel=QWidget();panel.setFixedWidth(332);actions=QVBoxLayout(panel);actions.setContentsMargins(0,0,0,0)
        actions.addWidget(scroll,1);actions.addWidget(self.start_button)
        actions.addWidget(self.button('Pausa · F8 para liberar mando',self.stop,'stop'))
        actions.addWidget(self.label('Al cambiar de ventana se pausa.\nControl aislado de '+GAME_LABEL+'.','subtitle'));row.addWidget(panel)
        tabs.addTab(live,'Acompañar')
        lab=QWidget();l=QVBoxLayout(lab);l.setContentsMargins(20,20,20,20)
        l.addWidget(self.label('Ensaya sin mover nada','title'));txt=self.label('Abre una grabación de VRChat, selecciona el avatar y observa la caja de seguimiento.\nLos vídeos de prueba nunca pueden activar el mando.','subtitle');l.addWidget(txt)
        l.addWidget(self.button('Abrir vídeo de prueba…',self.replay));self.model=QComboBox();self.model.addItems(['MixFormerV2','ViTTrack']);self.model.currentTextChanged.connect(self.change_model);l.addWidget(self.label('Seguidor visual','eyebrow'));l.addWidget(self.model)
        self.backend=QComboBox();self.backend.addItems(['CUDA · RTX 3060','CPU · diagnóstico']);self.backend.currentIndexChanged.connect(self.change_model);l.addWidget(self.backend)
        l.addWidget(self.label('MixFormerV2: plantilla inicial + plantilla reciente.\nViTTrack: alternativa compacta para comparar.\nNinguno garantiza identidad tras una oclusión o un cruce.','subtitle'))
        l.addWidget(self.button('Importar ajustes de perfil antiguo',self.load_profile))
        l.addWidget(self.button('Exportar diagnóstico',self.export));l.addWidget(self.button('Abrir carpeta de perfiles y registros',lambda:os.startfile(str(ROOT/'data'))));l.addStretch();tabs.addTab(lab,'Laboratorio')
        people_tab=QWidget();pl=QVBoxLayout(people_tab);pl.setContentsMargins(20,20,20,20)
        pl.addWidget(self.label('Personas y referencias','title'))
        self.active_person_label=self.label('Sin perfil seleccionado','metric');pl.addWidget(self.active_person_label)
        hint=self.label('1. Crea un nombre y elígelo en Acompañar.\n2. Abre GFN y coloca a la persona en una pose clara.\n3. Pulsa Añadir: la vista se congela para marcar exactamente esa muestra.\nUsa cuerpo completo de frente, espalda, cerca y lejos. Guarda la cabeza como tipo Cabeza.','subtitle');hint.setWordWrap(True);pl.addWidget(hint)
        pl.addWidget(self.button('Crear perfil con nombre…',self.create_person))
        self.samples=QListWidget();pl.addWidget(self.samples,1)
        pl.addWidget(self.button('Ver referencia seleccionada',self.preview_sample))
        self.sample_role=QComboBox();self.sample_role.addItem('Cuerpo · seguimiento y distancia','body');self.sample_role.addItem('Cabeza · solo reconocimiento visual','head');pl.addWidget(self.sample_role)
        pl.addWidget(self.button('Añadir referencia: congelar y marcar',self.begin_sample,'primary'))
        pl.addWidget(self.button('Cancelar captura de referencia',self.cancel_sample))
        pl.addWidget(self.button('Retirar muestra seleccionada',self.remove_sample))
        note=self.label('Los nombres los asignas tú. No entrena un modelo ni distingue dos avatares idénticos.\nUna cabeza sola no habilita caminar. Una coincidencia ambigua se deja sin seleccionar.\nLas muestras y ajustes quedan guardados en esta PC. El movimiento siempre requiere Iniciar.','subtitle');note.setWordWrap(True);pl.addWidget(note)
        tabs.addTab(people_tab,'Perfiles')
        from .direct_ui import ConversationPanel
        self.conversation=ConversationPanel(ROOT);tabs.addTab(self.conversation,'Comunicación')
        self.conversation.notice.connect(self.engine.voice_notice)
        self.conversation.profile_requested.connect(self.switch_game_profile)
        self.conversation.profile_view_requested.connect(self.profile_view)
        from .touch_ui import TouchPanel
        self.touch_panel=TouchPanel(self.engine,self.conversation.service,ROOT)
        touch_scroll=QScrollArea();touch_scroll.setWidgetResizable(True);touch_scroll.setWidget(self.touch_panel);tabs.addTab(touch_scroll,'Tacto virtual')
        helpw=QWidget();hl=QVBoxLayout(helpw);guide=QPlainTextEdit();guide.setReadOnly(True);guide.setPlainText(HELP);hl.addWidget(guide);tabs.addTab(helpw,'Guía de prueba')
        self.tabs=tabs
        from .sna_mcp_ui import MCPPanel
        self.mcp_panel=MCPPanel(self);tabs.insertTab(5,self.mcp_panel,'Mi cuerpo')
        self.conversation.voice_owner_changed.connect(self.mcp_panel.sync_owner)
        self.conversation.service.state_provider=lambda:dict(getattr(self,'body_snapshot',{}))
        self.conversation.service.visual_provider=self.conversation_image
        self.conversation.on_disarm=self.engine.pause
        from .companion_voice import CompanionVoice
        self.companion_voice=CompanionVoice(self);left.insertWidget(3,self.companion_voice)
        from .cockpit_layout import organize,add_sensor_inspector
        organize(self,left,row,side,s,panel,scroll,actions,header,layout)
        add_sensor_inspector(self)
        # Leave room for the independent voice controls without squeezing the
        # minimum-sized camera preview underneath the status labels.
        self.resize(1240,min(960,max(760,self.screen().availableGeometry().height()-80)))
        # 0.1.9: spoken stop pauses the engine from the ASR thread (lock-protected),
        # independent of the Qt event loop.
        self.conversation.service.on_urgent_stop=self.engine.pause
        footer=self.label('SISTEMA NERVIOSO '+VERSION+'  •  Audio y cuerpo independientes  •  F8 detiene ambos','subtitle');layout.addWidget(footer)
        QShortcut(QKeySequence('Space'),self).activated.connect(self.stop)
        QShortcut(QKeySequence('F8'),self).activated.connect(self.emergency)
        self.reload_people();self.restore();self.refresh();self.timer=QTimer(self);self.timer.timeout.connect(self.update_ui);self.timer.start(50)

    def conversation_state(self):
        return conversation_state(self.engine,self.people.currentText())
    def conversation_image(self):
        import base64
        import cv2
        e=self.engine
        with e.lock:
            if not live_source(e.source) or e.frame is None or not 0<=time.monotonic()-e.frame_stamp<.5:return None
            ok,data=cv2.imencode('.jpg',e.frame,[cv2.IMWRITE_JPEG_QUALITY,70])
        return base64.b64encode(data).decode('ascii') if ok else None
    def label(self,text,name):
        x=QLabel(text);x.setObjectName(name);x.setMinimumHeight(18*max(1,text.count('\n')+1));return x
    def button(self,text,callback,name=''):
        b=QPushButton(text);b.setMinimumHeight(40);b.setObjectName(name);b.clicked.connect(callback);return b
    def refresh(self):
        self.picker.refresh();self.window_list=list(self.picker.rows)
    def pause_window_selection(self,preserve_audio_request=False):
        self.start_pending=None;self.engine.set_source(None)
        self.engine.disconnect_request=True
        if hasattr(self,'conversation'):
            self.conversation.actions.setChecked(False)
            self.conversation.service.stop_audio(preserve_request=preserve_audio_request)
        from .window_target import ENV
        os.environ.pop(ENV,None)
    def restore_local_audio(self):
        self.tabs.setCurrentWidget(self.conversation)
        self.conversation.recover_communication()
    def accept_window_target(self,target,preserve_audio_request=False):
        self.pause_window_selection(preserve_audio_request=preserve_audio_request)
        try:
            target=native.verify_target(target)
            bounds=ctypes.wintypes.RECT();native.U.GetClientRect(target['hwnd'],ctypes.byref(bounds))
            if bounds.right<100 or bounds.bottom<100:
                self.error.setText('La instancia existe, pero su ventana no expone imagen. Restaura su vista de escritorio y actualiza; no elegiré otro proceso.');return
            if target['kind']!=SOURCE_KIND:
                self.window_restart_request=target
                self.conversation.save();self.close();return
            if native.U.IsIconic(target['hwnd']):
                self.error.setText('La ventana está minimizada. Restáurala y vuelve a pulsar Ver ventana seleccionada.');return
            target=native.bind_target(target)
            for i in range(self.sources.count()):
                row=self.sources.itemData(i)
                if isinstance(row,dict) and row.get('hwnd')==target['hwnd']:
                    self.sources.blockSignals(True);self.sources.setCurrentIndex(i);self.sources.blockSignals(False);break
            self.engine.set_source((SOURCE_KIND,target['hwnd']));self.tabs.setCurrentIndex(0)
            self.error.setText('Captura de PID '+str(target['pid'])+' · control detenido. '+('Control local por OSC exclusivo; no usa el mando compartido.' if SOURCE_KIND=='vrchat' else 'Mando aislado GFN.'))
        except (ValueError,OSError) as exc:self.error.setText(str(exc))
    def profile_view(self):
        self.engine.pause(reason='Perfil de juego');self.engine.disconnect_request=True
        self.refresh()
        # An audio profile never guesses the window/account to capture.
    def switch_game_profile(self,profile,headset):
        from .audio_profiles import validate
        validate(profile,headset)
        self.profile_restart_request={'profile':profile,'headset':headset,'resume':bool(self.conversation.service.wanted_audio)}
        self.engine.pause(reason='Cambio de juego');self.engine.disconnect_request=True
        self.conversation.save();self.close()
    def connect_view(self):
        target=self.sources.currentData()
        if target:self.accept_window_target(target)
    def replay(self):
        path,_=QFileDialog.getOpenFileName(self,'Vídeo de prueba','','Vídeo (*.mp4 *.mkv *.avi *.mov)')
        if path:self.engine.set_source(('video',path));self.tabs.setCurrentIndex(0)
    def profile_auto_changed(self,value):
        self.engine.profile_auto=value
        if not value:self.engine.profile_search=False

    def reload_people(self,key=None):
        self.people.blockSignals(True);self.people.clear();self.people.addItem('Selección manual · sin perfil',None)
        for d in self.engine.profile_store.list():self.people.addItem(d['name'],d['id'])
        self.people.setCurrentIndex(max(0,self.people.findData(key)));self.people.blockSignals(False)
        self.person_changed()

    def person_changed(self,*args):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.people.blockSignals(True);self.people.setCurrentIndex(max(0,self.people.findData(self.engine.profile_id)));self.people.blockSignals(False)
            self.error.setText('Vuelo conservado: cambia el perfil después de una pausa explícita.');return
        self.cancel_sample();self.engine.choose_profile(self.people.currentData());self.refresh_samples()

    def refresh_samples(self):
        self.samples.clear();key=self.people.currentData()
        self.active_person_label.setText('Perfil: '+self.people.currentText() if key else 'Sin perfil seleccionado')
        if not key:return
        for sample in self.engine.profile_store.load(key)['samples']:
            self.samples.addItem(('Cabeza' if sample['role']=='head' else 'Cuerpo')+' · '+sample['label']+' · '+str(sample['width'])+'×'+str(sample['height']))
            self.samples.item(self.samples.count()-1).setData(Qt.UserRole,sample['id'])

    def create_person(self):
        name,ok=QInputDialog.getText(self,'Nuevo perfil','Nombre de la persona:')
        if not ok:return
        try:
            d=self.engine.profile_store.create(name);self.reload_people(d['id'])
        except Exception as exc:QMessageBox.warning(self,'Perfil',str(exc))

    def begin_sample(self):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo conservado: guarda referencias después de una pausa explícita.');return
        key=self.people.currentData();e=self.engine
        if not key or e.frame is None:
            QMessageBox.information(self,'Referencia','Crea o elige un perfil y abre una imagen de GFN o un vídeo.');return
        label,ok=QInputDialog.getText(self,'Referencia','Descripción (frente, espalda, cerca, lejos…):')
        if not ok:return
        e.clear_target()
        with e.lock:self.sample_frame=e.frame.copy()
        self.sample_spec=(key,label,self.sample_role.currentData(),e.pilot.target_height)
        self.tabs.setCurrentIndex(0);e.status='Imagen congelada · arrastra un rectángulo para guardar la referencia'

    def cancel_sample(self):self.sample_frame=None;self.sample_spec=None

    def selected_box(self,box):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo conservado: marca el objetivo mediante flight follow/look.');return
        if self.sample_frame is None:self.engine.select(box);return
        try:
            key,label,role,height=self.sample_spec
            self.engine.profile_store.add(key,self.sample_frame,box,label,role,height)
            self.engine.profile_revision+=1;self.refresh_samples()
            self.engine.status='Referencia guardada · añade otra pose o busca el perfil'
        except Exception as exc:QMessageBox.warning(self,'Referencia',str(exc))
        finally:self.cancel_sample()

    def preview_sample(self):
        item=self.samples.currentItem();key=self.people.currentData()
        if item and key:os.startfile(str(self.engine.profile_store.path(key)/(item.data(Qt.UserRole)+'.png')))

    def remove_sample(self):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo conservado: cambia referencias después de una pausa explícita.');return
        item=self.samples.currentItem();key=self.people.currentData()
        if not item or not key:return
        self.engine.clear_target();self.engine.profile_store.remove(key,item.data(Qt.UserRole))
        self.engine.profile_revision+=1;self.refresh_samples()
    def set_anchor(self,p):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo conservado: usa flight look con box y anchor.');return
        if self.sample_frame is not None:return
        self.engine.pause();o=self.engine.obs
        if not o:return
        x,y,w,h=o.box
        self.engine.anchor=(max(0,min(1,(p[0]-x)/w)),max(0,min(1,(p[1]-y)/h)))
        self.engine.manual_anchor=True
    def set_mode(self,value):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.mode.blockSignals(True);self.mode.setCurrentText(self.engine.pilot.mode);self.mode.blockSignals(False)
            self.error.setText('Vuelo activo: cambia el propósito con flight; Pausar cuerpo lo detiene.');return
        self.engine.pause();self.engine.pilot.mode=value
    def new_company(self):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo conservado: no busqué otra persona ni cambié el modo.');return
        self.engine.clear_target();self.profile_auto.setChecked(False)
        self.mode.setCurrentText('Automático');self.auto_people.setChecked(True)
        self.engine.auto_acquire=True
        self.engine.acquisition_state='Buscaré una persona visible al pulsar Iniciar'
    def calibrate(self):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo conservado: calibra después de una pausa explícita.');return
        try:
            self.engine.calibrate()
            self.profile_path.write_text(json.dumps(self.preferences(),indent=2),encoding='utf8')
        except (ValueError,OSError) as e:QMessageBox.information(self,'Calibración',str(e))
    def prepare(self):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo conservado: el executor ya está en uso.');return
        if not live_source(self.engine.source):
            QMessageBox.information(self,'Control','Elige primero una ventana compatible y pulsa Ver ventana seleccionada. Los replays son solo de observación.');return
        self.engine.connect_request=True
    def start(self):
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.error.setText('Vuelo activo: usa flight para dirigirlo o Pausar cuerpo para detenerlo.');return
        voice=getattr(self,'companion_voice',None)
        if voice:
            try:
                if not voice.before_start():return
            except ValueError as exc:
                start_problem(self,'Cuerpo y voz',str(exc));return
        if self.engine.pilot.mode=='Decisión de Briana':
            self.engine.pause();self.conversation.actions.setChecked(True);self.prepare()
            if live_source(self.engine.source):
                self.engine.reflex_session=True
                if SOURCE_KIND=='gfn':native.activate_gfn(self.engine.source[1])
            return
        e=self.engine
        e.pause()
        if not live_source(e.source):
            start_problem(self,'Antes de empezar','Selecciona la ventana que quieres controlar y abre su vista.');return
        if e.driver_status.get('state')!='ready':
            self.start_pending=(time.monotonic()+20,tuple(e.source))
            if e.driver_status.get('state')!='connecting':e.connect_request=True
            self.error.setText('Preparando mando aislado; después iniciará la cabina…');return
        self.start_pending=None
        visual_target=bool(e.obs and e.obs.confidence>=.35 and 0<=time.monotonic()-e.obs.stamp<.35)
        touch_ready=e.touch.fresh(time.monotonic()) and (e.touch.allow_turn or e.touch.allow_voice)
        conversation_ready=e.pilot.mode in ('Conversar','Automático') and 0<=time.monotonic()-e.frame_stamp<.4
        if not live_source(e.source) or not (visual_target or touch_ready or conversation_ready):
            start_problem(self,'Antes de empezar','Necesito la ventana seleccionada y un objetivo visible, o un indicador de tacto vivo con reacciones activadas.');return
        if e.driver_status.get('state')!='ready':
            start_problem(self,'Mando','Prepara primero el mando aislado.');return
        if not e.metrics['resource_ok']:
            start_problem(self,'Memoria','Mantén al menos 2 GB de memoria gráfica libres.');return
        # Explicit button action may activate GFN exactly once; no repeated focus stealing.
        if SOURCE_KIND=='gfn':native.activate_gfn(e.source[1])
        if not native.control_focus(e.source[1]):
            start_problem(self,'Ventana','No se pudo activar la ventana seleccionada. Restáurala e inténtalo otra vez.');return
        e.pilot.reset();e.touch_hold=False;e.error='';e.enabled=True;e.event('start',mode=e.pilot.mode)
        if voice:voice.pending_tool_start=False
        try:
            if not external_selected(self):self.conversation.start_with_cabina()
        except Exception as exc:self.conversation.status.setText('Conversación no iniciada: '+type(exc).__name__+'. El mando sigue disponible.')
    def stop(self):
        if hasattr(self,'native_audio'):self.native_audio.stop()
        self.conversation.actions.setChecked(False)
        self.start_pending=None;self.engine.pause();self.conversation.service.stop_audio()
    def emergency(self):
        if hasattr(self,'native_audio'):self.native_audio.stop()
        self.conversation.actions.setChecked(False)
        self.start_pending=None
        self.engine.pause(reason='F8');self.engine.disconnect_request=True;self.conversation.service.stop_audio()
    def change_model(self,*args):
        if not hasattr(self,'backend'):return
        if getattr(getattr(self.engine,'native_flight',None),'active',False):
            self.model.blockSignals(True);self.backend.blockSignals(True)
            self.model.setCurrentText(self.engine.model);self.backend.setCurrentIndex(0 if self.engine.cuda else 1)
            self.model.blockSignals(False);self.backend.blockSignals(False)
            self.error.setText('Vuelo activo: conserva el modelo de visión hasta una pausa explícita.');return
        self.engine.pause();self.engine.model=self.model.currentText();self.engine.cuda=self.backend.currentIndex()==0
        self.engine.model_revision+=1;self.engine.clear_target()
    def preferences(self):
        e=self.engine
        return dict(version=VERSION,mode=self.mode.currentText(),speed=self.speed.value(),height=e.pilot.target_height,
                    look_y=.5,model=e.model,cuda=e.cuda,auto_run=self.run.isChecked(),camera_floor=self.camera.value(),
                    pitch_floor=self.pitch.value(),auto_acquire=self.auto_people.isChecked(),head_assist=self.head.isChecked(),occasional_jumps=self.jumps.isChecked(),
                    active_person=self.people.currentData(),profile_auto=self.profile_auto.isChecked())
    def restore(self):
        try:
            d=json.loads(self.profile_path.read_text(encoding='utf8'));self.mode.setCurrentText(d.get('mode','Automático'))
            self.speed.setValue(int(d.get('speed',55)));self.engine.pilot.target_height=max(.1,min(.9,float(d.get('height',.48))))
            self.engine.pilot.look_y=.5;self.run.setChecked(bool(d.get('auto_run',True)));self.restore_options(d)
            self.model.setCurrentText(d.get('model','MixFormerV2'));self.backend.setCurrentIndex(0 if d.get('cuda',True) else 1)
            self.profile_auto.setChecked(bool(d.get('profile_auto',False)))
            # This is a user preference, not a release-specific capability.
            # Updating the app must preserve both explicit opt-in and opt-out.
            self.auto_people.setChecked(d.get('auto_acquire') is True)
            self.reload_people(d.get('active_person'))
        except (OSError,ValueError):pass
    def restore_options(self,d):
        # Old shared deadzone was not a horizontal calibration. Preserve distance,
        # but migrate to independent axes after real GFN response measurements.
        modern='pitch_floor' in d
        self.camera.setValue(int(d.get('camera_floor',65)) if modern else 65)
        self.pitch.setValue(int(d.get('pitch_floor',24)))
        self.engine.auto_acquire=False
        self.head.setChecked(bool(d.get('head_assist',True)))
        self.jumps.setChecked(bool(d.get('occasional_jumps',True)))
    def save_profile(self):
        e=self.engine
        if e.obs is None or e.frame is None:return
        name,ok=QInputDialog.getText(self,'Perfil','Nombre del objetivo (por ejemplo, Companion):')
        if not ok or not name.strip():return
        import re
        name=re.sub(r'[^\w -]','',name)[:60] or 'perfil'
        p=ROOT/'data/profiles'/name;p.mkdir(parents=True,exist_ok=True)
        d=self.preferences();d.update(name=name,box=e.obs.box,anchor=e.anchor,shape=e.frame.shape[:2])
        (p/'profile.json').write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf8')
        cv2.imwrite(str(p/'reference.jpg'),e.frame)
        QMessageBox.information(self,'Perfil guardado','Referencia y distancia guardadas. Al recuperarlo, vuelve a señalar a la persona en la vista actual.')
    def load_profile(self):
        path,_=QFileDialog.getOpenFileName(self,'Perfil',str(ROOT/'data/profiles'),'Perfil (*.json)')
        if not path:return
        try:
            d=json.loads(Path(path).read_text(encoding='utf8'));self.engine.clear_target()
            self.engine.pilot.target_height=max(.1,min(.9,float(d['height'])));self.engine.pilot.look_y=.5
            self.mode.setCurrentText(d.get('mode','Seguir'));self.speed.setValue(int(d.get('speed',55)))
            self.run.setChecked(bool(d.get('auto_run',True)));self.restore_options(d)
            self.engine.status='Perfil recuperado · vuelve a señalar al objetivo'
            QMessageBox.information(self,'Perfil',d.get('name','Perfil')+': distancia recuperada. Selecciona a la persona de nuevo; una imagen antigua no confirma su identidad actual.')
        except Exception as exc:QMessageBox.warning(self,'Perfil no válido',str(exc))
    def export(self):
        path,_=QFileDialog.getSaveFileName(self,'Diagnóstico',str(ROOT/'data/diagnostico.json'),'JSON (*.json)')
        if path:
            d=self.preferences();d.update(provider=self.engine.provider,metrics=self.engine.metrics,driver=self.engine.driver_status,
                inference_ms=self.engine.inference_ms,fps=self.engine.fps,error=self.engine.error,log=str(self.engine.log_path))
            Path(path).write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf8')
    def update_ui(self):
        e=self.engine;e.ui_stamp=time.monotonic();self.body_snapshot=self.conversation_state()
        f8=bool(native.U.GetAsyncKeyState(0x77)&0x8000)
        global_stop_key(self,f8)
        if self.start_pending:
            deadline,source=self.start_pending
            if time.monotonic()>deadline or tuple(e.source or ())!=source or e.driver_status.get('state')=='error':
                self.start_pending=None;e.error='Inicio cancelado: revisa el mando y la vista de GFN'
            elif e.driver_status.get('state')=='ready':self.start()
        self.conversation.service.maintain_audio()
        policy=self.conversation.output_policy
        if policy.currentData()!=self.conversation.service.output_mode:
            policy.blockSignals(True);policy.setCurrentIndex(policy.findData(self.conversation.service.output_mode));policy.blockSignals(False)
        self.touch_panel.update_status()
        self.conversation.service.refresh_body()
        frozen=self.sample_frame is not None
        self.view.frame=self.sample_frame if frozen else e.frame;self.view.obs=None if frozen else e.obs;self.view.head_box=None if frozen else e.head_box;self.view.suggestions=[] if frozen else e.suggestions;self.view.update()
        while e.pilot.events:
            event=e.pilot.events.popleft()
            if e.enabled and time.monotonic()-event['stamp']<1:
                self.conversation.log.appendPlainText('Juego: '+event['text'])
                if self.game_voice.isChecked() and not self.conversation.service.busy:
                    c=self.conversation.service
                    if c.config.speak and not c.live:c.speak(event['text'])
        self.person_status.setText(e.acquisition_state if e.target_origin=='anonymous' or (e.auto_acquire and e.pilot.mode=='Automático' and e.target_origin is None and not e.profile_auto) else e.profile_state)
        priority=getattr(e,'priority_state',{})
        if e.pilot.mode=='Automático' and priority.get('available') and not e.profile_auto:
            self.person_status.setText('Prioridad Companion · '+('referencia visual activa' if e.target_origin=='priority' else 'disponible automáticamente'))
        self.state.setText('Contacto · seguimiento retenido hasta Iniciar' if e.touch_hold else e.pilot.state if e.enabled or e.reflex_session or e.obs else e.status)
        self.error.setText(e.error or ('Replay: ningún movimiento sale al mando' if e.source and e.source[0]=='video' else 'Señala el objetivo y calibra cuando esté a una distancia cómoda'))
        self.badge.setText('◉  ACOMPAÑANDO' if e.enabled else '◉  QUIETA · TACTO ACTIVO' if e.reflex_session else '◉  OBSERVACIÓN')
        if getattr(getattr(e,'native_flight',None),'active',False):
            self.badge.setText('◉  VUELO · '+e.native_flight.phase.upper())
            self.state.setText(e.native_flight.note)
        if getattr(e,'intent',None) is not None and e.intent.suspended:
            self.state.setText(e.intent.message);self.badge.setText('◉  SUSPENDIDA · RECUPERACIÓN AUTOMÁTICA')
        self.setWindowTitle('Briana · Sistema Nervioso · '+VERSION+' · '+('Vuelo' if getattr(getattr(e,'native_flight',None),'active',False) else 'Acompañando' if e.enabled else 'Quieta · tacto activo' if e.reflex_session else 'Observación'))
        self.speed_label.setText(f'{e.provider.replace("ExecutionProvider","")} · {e.inference_ms:.0f} ms · {e.fps:.1f} fps')
        self.gpu_label.setText(f'GPU libre {e.metrics["free_mb"] or 0:,} MiB')
        self.conf_label.setText(f'Confianza {e.obs.confidence:.0%}' if e.obs else 'Sin objetivo')
        self.headlabel.setText(e.head_state)
        from .body_link import summary as body_summary
        self.body_label.setText(body_summary(e.body_status()) if hasattr(e,'body_status') else 'Transporte corporal: HUD visual')
        if hasattr(e,'body_status'):
            from .body_link import sync_desire
            sync_desire(self.body_osc,e.body_status())     # 26803: observed desire, never re-sent
        self.distance.setText(f'Tamaño objetivo: {e.pilot.target_height:.0%} de la imagen')
        d=e.driver_status;self.padlabel.setText(d.get('message') or ('OSC · PID '+str(d.get('target_pid'))+' · puerto '+str(d.get('port'))+' · '+('neutral' if d.get('neutral') else 'moviendo') if d.get('state')=='ready' and d.get('transport')=='osc' else {'disconnected':'Control desconectado','connecting':'Comprobando aislamiento…','ready':'Mando listo · '+('neutral' if d.get('neutral') else 'moviendo')}.get(d.get('state'),'Control no disponible')))
        touch_ready=e.touch.fresh(time.monotonic()) and (e.touch.allow_turn or e.touch.allow_voice)
        self.start_button.setEnabled(self.start_pending is None and live_source(e.source))
        self.start_button.setText('Preparando control…' if self.start_pending else 'Iniciar cuerpo automático' if e.pilot.mode=='Automático' else 'Preparar mi control · sin movimiento' if e.pilot.mode=='Decisión de Briana' else 'Iniciar en '+GAME_LABEL)
        self.pad_button.setEnabled(d.get('state') not in ('ready','connecting'))
    def closeEvent(self,event):
        self.start_pending=None
        if not hasattr(self,'closing_since'):
            if hasattr(self,'native_audio'):self.native_audio.stop()
            self.mcp_panel.close_server()
            self.closing_since=time.monotonic();self.timer.stop();self.engine.close();self.conversation.close()
            self.profile_path.write_text(json.dumps(self.preferences(),indent=2),encoding='utf8')
        if (not self.conversation.service.settled() or getattr(getattr(self,'native_audio',None),'busy',False)) and time.monotonic()-self.closing_since<4:
            self.setEnabled(False);self.conversation.status.setText('Cerrando: mando neutral y audio detenido; eventos guardados; resumen recuperable al abrir…')
            event.ignore();QTimer.singleShot(250,self.close);return
        event.accept()

GAZE_MAX_AGE_S = .6


def current_gaze(e, now):
    """Gaze summary only for the CURRENT confirmed target and a fresh estimate.

    Ownership token (source/selection/acquisition/origin) and the frame stamp
    of the estimate must match; otherwise nothing is reported (no stale eyes).
    """
    g = dict(getattr(e, 'gaze', {}) or {})
    obs = getattr(e, 'obs', None)
    owner = (e.generation, e.selection_revision, getattr(e, 'priority_acquisition', 0), e.target_origin)
    if (not g or g.get('owner') != owner or g.get('stamp') is None or not 0 <= now - g['stamp'] <= GAZE_MAX_AGE_S
            or obs is None or obs.confidence < .35 or not 0 <= now - obs.stamp < .5 or getattr(e, 'manual_anchor', False)):
        return {}
    return dict(face=g.get('face'), eyes_visible=bool(g.get('eyes_visible')), confidence=g.get('confidence'),
                age_s=round(now - g['stamp'], 3), target_origin=e.target_origin, target_confirmed=True)


def current_owner(e, now):
    """Owner of the last packet actually sent (0.1.11); command only, effect unknown."""
    o = dict(getattr(e, 'motion_owner', {}) or {})
    if not o or o.get('stamp') is None or not 0 <= now - o['stamp'] <= 1.:
        return {}
    return dict(owner=o.get('owner'), kind=o.get('kind'), reason=o.get('reason'), effect=o.get('effect'),
                age_s=round(now - o['stamp'], 3))

_SNAPSHOT_SEQ = [0]


def _age(now, stamp):
    """Age (s) of a monotonic sensor stamp at summary time; None if unknown/invalid."""
    if not isinstance(stamp, (int, float)) or not stamp or not math.isfinite(stamp) or stamp > now:
        return None
    return round(now - stamp, 3)


def owner_history(e, now):
    """Copy of the stable owner transitions with their age at summary time (0.1.12)."""
    rows = []
    for h in list(getattr(e, 'owner_history', ()) or ()):
        age = _age(now, h.get('mono'))
        if age is None:
            continue
        rows.append(dict(owner=h.get('owner'), kind=h.get('kind'), reason_key=h.get('reason_key'), reason=h.get('reason'),
                         moving=bool(h.get('moving')), age_s=age, recorded_wall=h.get('wall'), session=h.get('session')))
    return rows


def ascent_summary(e, now):
    """Date the producer's verification; a fresh UI snapshot is not a fresh effect."""
    if not hasattr(e,'visual_ascent'):
        return {}
    out=dict(e.visual_ascent.status_dict())
    v=out.get('verification')
    if isinstance(v,dict):
        v=dict(v)
        v['age_s']=_age(now,v.get('stamp'))
        out['verification']=v
    return out


def exploration_summary(e, now):
    if getattr(e,'air_explore',None) is None:
        return {}
    out=dict(e.air_explore.status_dict(now))
    ep=dict(out.get('episode') or {})
    if isinstance(ep.get('verification'),dict):
        v=dict(ep['verification']);v['age_s']=_age(now,v.get('stamp'))
        ep['verification']=v
    out['episode']=ep
    return out


def conversation_state(e, profile_name=''):
    from .events import spatial_state
    from .narrative_memory import avatar_signals
    from .body_report import collider_snapshot
    from .embodied_perception import spatial_memory_snapshot, support_snapshot
    from .surface_support import near_root, separated_below
    from .spatial_memory.runtime import consumer_status, live_epoch, support_consumer, current_context
    from .capture_context import snapshot as capture_snapshot, support_snapshot as cabin_support_snapshot
    with e.lock:
        now = time.monotonic()
        wall = time.time()
        reflex_session=getattr(e,'reflex_session',False)
        manual_active=bool(getattr(getattr(e,'native_control',None),'active',None))
        controller_active=bool(e.enabled or reflex_session or manual_active or getattr(getattr(e,'native_flight',None),'active',False))
        sensors=getattr(e,'spatial_status',{})
        scale=((e.pose.status(now).get('values') or {}).get('scale')) if hasattr(e,'pose') else None
        support='near_root' if near_root(sensors,now,scale) else 'separated' if separated_below(sensors,now) else 'unknown'
        floor=(sensors.get('sensors') or {}).get('Floor',{})
        source,tokens=current_context(e)
        context=live_epoch(source,tokens)
        flow=capture_snapshot(e,now)
        cabin=getattr(e,'cabin_support_observation',{})

        _SNAPSHOT_SEQ[0] += 1
        return {'snapshot_seq':_SNAPSHOT_SEQ[0],
          # 0.1.12: the summary 'timestamp' is the time of THIS summary, not of the
          # image or contact; per-source ages come from the producers' own stamps.
          'frame_age_s':_age(now,getattr(e,'frame_stamp',None)),'touch_age_s':_age(now,getattr(e.touch,'stamp',None)),'touch_flip_age_s':_age(now,getattr(e.touch,'flip_stamp',None)),
          'target_age_s':_age(now,e.obs.stamp) if e.obs else None,
          'owner_history':owner_history(e,now),'session_token':(e.generation,getattr(e,'motion_session',0)),'mode':e.pilot.mode,'movement_enabled':controller_active,
          'autonomous_enabled':e.enabled,'reflex_session':reflex_session,
          # Field 26695: a suspension (intent kept, pad neutral) is not «En pausa».
          'state':e.pilot.state if controller_active else (e.intent.message if getattr(e,'intent',None) is not None and e.intent.suspended else 'En pausa'),
          'session':e.intent.status_dict(now) if getattr(e,'intent',None) is not None else {},
          'air_search_only':bool(getattr(e.pilot,'air_search_only',False)),
          'pose':e.pose.status(now) if hasattr(e,'pose') else {},
          'air_explore':exploration_summary(e,now),
          'auto_flight_consent':e.auto_flight_consent.status_dict(now) if hasattr(e,'auto_flight_consent') else {},
          'motor_command':[round(float(v),2) for v in e.axes] if controller_active else [0.,0.,0.],
          'target_name':('persona nueva · sin identificar' if e.target_origin=='anonymous' else profile_name if e.target_origin=='profile' else 'objetivo señalado manualmente' if e.target_origin=='manual' else 'referencia visual de Companion (apariencia)' if e.target_origin=='priority' else 'sin objetivo'),
          'target_origin':e.target_origin,'acquisition_state':e.acquisition_state,
          'source_type':e.source[0] if e.source else None,'target_confirmed':bool(e.obs and e.obs.confidence>=.35 and 0<=now-e.obs.stamp<.5),
          'touch_fresh':e.touch.fresh(now),'touch_values':list(map(bool,e.touch.values)) if e.touch.fresh(now) else [],
          'actor_identity':'unknown','spatial':spatial_state(e,now),'timestamp':wall,
          # Collider rays: compact copy, ages from the receiver's stamps at THIS
          # monotonic instant (never the control loop's precomputed age_s).
          'collider_sensors':collider_snapshot(getattr(e,'spatial_status',None),now),
          'spatial_memory':spatial_memory_snapshot(consumer_status(getattr(e,'spatial_memory_status',{}),now,
              source,tokens),now),
          'surface_support':support_snapshot(support,floor.get('stamp'),now),
          'perception_context':context,
          'flow_context':flow,
          'cabin_support':cabin_support_snapshot(cabin,now,flow,context) if cabin.get('scope')=='capture_segment' else support_consumer(cabin,now,context),
          # 0.1.9: short attributed body events and a gated gaze summary for the dialogue.
          'semantic_events':e.semantic.recent() if hasattr(e,'semantic') else [],
          'motion_owner':current_owner(e,now),'reflex_soft_paused':bool(reflex_session and e.interaction.soft_paused),
          'gaze':current_gaze(e,now),'visual_ascent':ascent_summary(e,now),
          **avatar_signals(e,now)}

HELP=f"""BRIANA · SISTEMA NERVIOSO {VERSION}

Conversación independiente con el modelo seleccionado (Codex, Gemini o Grok), identidad compacta y memoria local. No usa el historial ni los turnos del agente principal. El modelo de texto y la voz se eligen por separado; Microsoft/Dalia, Google/Leda y xAI siguen sus respectivos perfiles. El Gateway se conserva como transporte protegido de los servicios que lo requieren.

1. Comunicación → Diagnosticar y recuperar es el flujo único. Distingue entrada, transcripción, modelo y voz. No reproduce una voz de prueba automáticamente ni concede permiso corporal.
2. En dos VRChat locales se escucha exclusivamente el proceso plano autorizado de Briana y se entrega la voz a CABLE. B2 es una ruta de GFN, no una exigencia del modo local. En charla privada se conservan tus dispositivos elegidos. Los ajustes están en el panel avanzado.
3. Escuchar abre una sesión solicitada; Interrumpir corta la respuesta, Cerrar micrófono cancela la escucha y su reanudación. Al abrir la cabina solo se retoma la escucha local previamente autorizada. F8 tiene prioridad incluso durante la reparación.
4. Acompañar → Todas las ventanas compatibles, GFN o VRChat local → instancia por PID/ventana → Ver ventana seleccionada. Cambiar de transporte reinicia solo esta cabina; ver no inicia movimiento. La elección no cambia el audio.
5. Decisión de Briana: percepción activa, piloto detenido. Preparar mando conecta en neutro; Iniciar habilita los reflejos de contacto sin pasear. Verás «Quieta · tacto activo». Pausa/F8 cancela también esos reflejos. El permiso corporal externo sigue siendo independiente.
6. Automático, Seguir, Mirar, Acercarse, Conversar y juegos conservan el controlador probado. Selecciona el modo y pulsa Iniciar explícitamente. F8/Pausa cancela voz y movimiento y desarma decisiones.
7. Tacto, alas y agarre aceptan el HUD anterior y el compacto. El despegue completo usa hasta 70 pulsaciones en 28 segundos; requiere permiso y señal viva. Parar los pulsos de salto no garantiza aterrizar.
8. Recuperar comunicación renueva solo los vínculos del modo y propietario actuales. Si falta una instancia/dispositivo, espera o lo indica sin capturar el escritorio ni elegir el cliente del visor. La recuperación local autorizada continúa con espera acotada en vez de abandonarse tras cinco fallos. No repite mensajes ni movimientos.
9. Los medidores muestran audio recibido y voz entregada al dispositivo; no garantizan que el sonido atraviese el micrófono interno de GFN. Las casillas menta están activadas, los contornos vacíos están apagados.
10. Buscar nueva compañía · preparar libera la selección anterior; Iniciar activa la búsqueda con comprobación visual.

La cabina y Brújula tienen datos y conexión diferentes. Comparten un bloqueo del mando: no pueden controlarlo simultáneamente.

La conversación funciona por turnos: transcripción → modelo seleccionado → voz seleccionada por frases. Hay latencia y límites de proveedores. Los tiempos de síntesis no incluyen por sí solos transcripción, cierre del turno ni reproducción audible. Si se pierde conexión no se repiten mensajes ni movimientos automáticamente. El texto permanece disponible cuando falla la voz.

Voces del mundo no identifican a Companion. No son autorización para cambiar la PC, publicar o revelar recuerdos privados. El selector de origen no es reconocimiento de hablante.

La aplicación conserva registros locales de señales y reproducción, sin reemplazar la memoria principal de OpenClaw. Una respuesta generada o en cola no demuestra que se haya escuchado.

Los estados y medidores no identifican al hablante ni certifican audibilidad. Una prueba instrumental no sustituye la comprobación real de quitar/poner el visor.
"""
