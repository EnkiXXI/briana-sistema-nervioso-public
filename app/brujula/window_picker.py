"""User-facing source selector; enumerating never starts capture or movement."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QComboBox,QPushButton,QLabel
from .window_target import label

class WindowPicker(QWidget):
    chosen=Signal(object);selection_changed=Signal()
    def __init__(self,provider,parent=None):
        super().__init__(parent);self.provider=provider;self.rows=[]
        l=QVBoxLayout(self);l.setContentsMargins(0,0,0,0)
        row=QHBoxLayout();self.filter=QComboBox();self.filter.setObjectName('windowTargetFilter')
        for text,key in [('Todas las ventanas compatibles','all'),('GeForce NOW','gfn'),('VRChat local · todas las instancias','vrchat')]:self.filter.addItem(text,key)
        row.addWidget(self.filter,1);refresh=QPushButton('Actualizar ventanas');refresh.clicked.connect(self.refresh);row.addWidget(refresh);l.addLayout(row)
        row=QHBoxLayout();self.sources=QComboBox();self.sources.setObjectName('windowInstanceSelector');row.addWidget(self.sources,1)
        self.connect_button=QPushButton('Ver ventana seleccionada');self.connect_button.clicked.connect(self.choose);row.addWidget(self.connect_button);l.addLayout(row)
        self.hint=QLabel('Elige destino e instancia. Cambiar la selección pausa; ver no inicia movimiento.');self.hint.setWordWrap(True);l.addWidget(self.hint)
        self.filter.currentIndexChanged.connect(self.refresh);self.sources.currentIndexChanged.connect(lambda _:self.selection_changed.emit())
    def refresh(self,*args):
        old=self.sources.currentData();self.rows=self.provider();kind=self.filter.currentData()
        rows=[r for r in self.rows if kind=='all' or r['kind']==kind]
        self.sources.blockSignals(True);self.sources.clear();self.sources.addItem('Selecciona una ventana…',None)
        for r in rows:self.sources.addItem(label(r),r)
        if old:
            for i in range(1,self.sources.count()):
                r=self.sources.itemData(i)
                if (r['hwnd'],r['pid'],r['birth'])==(old['hwnd'],old['pid'],old['birth']):self.sources.setCurrentIndex(i);break
        self.sources.blockSignals(False)
        if old and self.sources.currentData() is None:self.selection_changed.emit()
        self.hint.setText('No hay ventanas compatibles. Abre GFN o VRChat y pulsa Actualizar ventanas.' if not rows else 'Instancias separadas por PID y ventana. Las minimizadas se muestran; restáuralas para capturar.')
    def choose(self):
        target=self.sources.currentData()
        if target:self.chosen.emit(dict(target))
