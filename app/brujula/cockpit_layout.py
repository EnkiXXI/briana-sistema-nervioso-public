"""Camera-first layout. Reparents existing controls; changes no body/voice state."""
from PySide6.QtCore import Qt,QObject,QEvent
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QTabWidget,
    QToolBox,QScrollArea,QSplitter,QPushButton,QSizePolicy,QComboBox)

class NoWheel(QObject):
    def eventFilter(self,obj,event):
        return event.type()==QEvent.Wheel or super().eventFilter(obj,event)

def sensor_crop(e):
    """Copy only the displayed strip; never draw on the decoder's source array."""
    with e.lock:
        frame=getattr(e,'frame_native',None)
        if frame is None:frame=e.frame
        if frame is None:return None
        h,width=frame.shape[:2];top=int(h*.70)
        return frame[top:].copy(),width,h,top


def scroll_page(items):
    page=QWidget();layout=QVBoxLayout(page);layout.setContentsMargins(10,10,10,10);layout.setSpacing(8)
    for item in items:
        if item.widget():
            widget=item.widget()
            if isinstance(widget,QLabel):widget.setWordWrap(True)
            layout.addWidget(widget)
        elif item.layout():layout.addLayout(item.layout())
    layout.addStretch()
    scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(page)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return scroll


def organize(w,left,row,side,s,panel,old_scroll,actions,header,layout):
    # Capture readers see Engine.frame_native; this is a display-only reflow.
    for widget in (w.picker,w.local_audio_button,w.native_audio.status,w.companion_voice):left.removeWidget(widget)
    controls=QTabWidget();controls.setObjectName('cockpitControls')
    sections=[[],[],[]];group=0
    while s.count():
        item=s.takeAt(0);widget=item.widget()
        if isinstance(widget,QLabel) and widget.objectName()=='eyebrow':
            if widget.text().startswith('02'):group=1
            elif widget.text().startswith('03'):group=2
        if item.spacerItem():continue
        sections[group].append(item)
    toolbox=QToolBox();toolbox.setObjectName('bodyControlSections')
    for label,items in zip(('Objetivo y mirada','Cómo me muevo','Conexión y transporte'),sections):
        toolbox.addItem(scroll_page(items),label)
    controls.addTab(toolbox,'Cuerpo')
    voice=QWidget();v=QVBoxLayout(voice);v.setContentsMargins(10,10,10,10);v.setSpacing(10)
    for widget in (w.companion_voice,w.local_audio_button,w.native_audio.status):v.addWidget(widget)
    w.native_audio.status.setWordWrap(True);v.addStretch();controls.addTab(voice,'Voz')
    source=QWidget();v=QVBoxLayout(source);v.setContentsMargins(10,10,10,10)
    # Stack the existing source controls on narrow docks. Never change selection.
    original=w.picker.layout();flat=[]
    while original.count():
        item=original.takeAt(0)
        if item.layout():
            sub=item.layout()
            while sub.count():
                child=sub.takeAt(0)
                if child.widget():flat.append(child.widget())
        elif item.widget():flat.append(item.widget())
    for widget in flat:
        if isinstance(widget,QComboBox):
            widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(12);widget.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        original.addWidget(widget)
    v.addWidget(w.picker);note=QLabel('La lectura de sensores usa la resolución de captura original. El tamaño de esta vista no reduce los datos que decodifico.');note.setWordWrap(True);v.addWidget(note);v.addStretch()
    controls.addTab(source,'Fuente')
    actions.removeWidget(old_scroll);old_scroll.hide();old_scroll.setParent(w)
    actions.insertWidget(0,controls,1)
    # Permission and stop are visible regardless of the selected controls tab.
    permission=w.companion_voice.permission
    permission.setText('Permitir órdenes corporales externas')
    actions.insertWidget(1,permission)
    actions.insertWidget(1,w.mode)
    w.mode.setToolTip('Modo de acompañamiento. Cambiarlo pausa el cuerpo; no activa movimiento por sí solo.')
    w.auto_people.setText('Buscar compañía en Automático')
    w.profile_auto.setText('Solo este perfil · búsqueda estricta')
    for widget in (panel,side):widget.setMinimumWidth(295);widget.setMaximumWidth(700)
    controls.setMinimumWidth(295)
    left_widget=QWidget();row.removeItem(left);left_widget.setLayout(left)
    row.removeWidget(panel)
    split=QSplitter(Qt.Horizontal);split.setObjectName('cameraControlsSplit')
    split.addWidget(left_widget);split.addWidget(panel);split.setStretchFactor(0,4);split.setStretchFactor(1,1)
    split.setSizes([1250,330]);split.setChildrenCollapsible(False);row.addWidget(split)
    w.cockpit_controls=controls;w.camera_splitter=split
    # A reversible focus mode hides only the dock, never the stop controls.
    focus=QPushButton('Ampliar vista');focus.setObjectName('focusCamera');focus.setCheckable(True)
    stop=QPushButton('Pausar cuerpo');stop.setObjectName('cameraPause');stop.clicked.connect(w.companion_voice.pause_body)
    def toggle(on):
        panel.setVisible(not on);focus.setText('Mostrar controles' if on else 'Ampliar vista')
    focus.toggled.connect(toggle);header.addWidget(focus);header.addWidget(stop)
    w.camera_focus=focus
    permission_note=QLabel();permission_note.setObjectName('cameraPermissionReadOnly')
    def permission_status(on):permission_note.setText('Permiso corporal: '+('activo' if on else 'apagado'))
    permission_status(permission.isChecked());permission.toggled.connect(permission_status);header.addWidget(permission_note)
    w.no_wheel=NoWheel(w)
    for combo in w.findChildren(QComboBox):combo.installEventFilter(w.no_wheel)
    flight_note=QLabel();flight_note.setObjectName('lastFlightEnd');flight_note.setWordWrap(True);left.addWidget(flight_note)
    from PySide6.QtCore import QTimer
    def show_end():
        from time import monotonic
        e=w.engine
        with e.lock:end=e.native_flight.status(monotonic()).get('last_end')
        if not end:flight_note.setText('Último fin de vuelo: sin episodio registrado');return
        ago=max(0,monotonic()-end['at'])
        flight_note.setText('Último fin de vuelo: %s · %s · Y última medida %s · hace %.0f s (no prueba aterrizaje)' %
            (end['code'],end['reason'],end['measured_root_y'],ago))
    w.flight_end_timer=QTimer(w);w.flight_end_timer.timeout.connect(show_end);w.flight_end_timer.start(500)
    w.setStyleSheet(w.styleSheet()+'''QToolBox::tab {padding:8px;border:1px solid #304757;border-radius:5px;background:#172432;}
        QToolBox::tab:selected {color:#83f5dc;background:#203747;}
        QSplitter::handle {background:#304757;width:5px;}''')
    layout.setContentsMargins(16,10,16,10);layout.setSpacing(8)
    w.setMinimumSize(1000,680)


def add_sensor_inspector(w):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QImage,QPixmap
    import cv2
    page=QWidget();l=QVBoxLayout(page)
    note=QLabel('Sensores · captura nativa ampliada sin suavizado. Diagnóstico visual; no altera la lectura ni concede permisos.');note.setWordWrap(True);l.addWidget(note)
    label=QLabel('Esperando captura');label.setAlignment(Qt.AlignCenter);label.setMinimumHeight(150);l.addWidget(label,1)
    status=QLabel();status.setWordWrap(True);l.addWidget(status)
    w.tabs.addTab(page,'Sensores')
    def update():
        if w.tabs.currentWidget() is not page:return
        e=w.engine
        sample=sensor_crop(e)
        if sample is None:label.setText('Sin captura nativa actual');return
        crop,width,height,top=sample
        # HUD is in the lower field, independent of the dock's drawing size.
        # Show a source crop, not a synthetic interpretation of its bits.
        from .pose import ROI
        x,y,rw,rh=ROI
        cv2.rectangle(crop,(int(x*width),int(y*height)-top),
            (int((x+rw)*width),int((y+rh)*height)-top),(0,210,255),1)
        rgb=cv2.cvtColor(crop,cv2.COLOR_BGR2RGB)
        img=QImage(rgb.data,rgb.shape[1],rgb.shape[0],rgb.strides[0],QImage.Format_RGB888).copy()
        label.setPixmap(QPixmap.fromImage(img).scaled(label.size(),Qt.KeepAspectRatio,Qt.FastTransformation))
        now=__import__('time').monotonic()
        from .native_flight import preparation
        p=preparation(e,now)
        pose=e.pose.status(now)
        status.setText('Captura nativa: %d × %d · alas actuales: %s · agarre actual: %s · modo: %s\nPose: %s · %s\n%s' %
            (width,height,p['wing_fresh'],p['grip_fresh'],p['mode'],
             'vigente' if pose.get('valid') and pose.get('tick_live') else 'sin lectura actual',pose.get('reason','desconocido'),p['meaning']))
    timer=QTimer(page);timer.timeout.connect(update);timer.start(150);w.sensor_inspector_timer=timer
