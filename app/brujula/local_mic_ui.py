"""Bounded, visually verified microphone repair; no blind menu coordinates.

Only invoked by the explicit local restore button, with locomotion paused.
Unknown layout/language/focus fails closed with one manual instruction.
"""
import ctypes as C,time
from pathlib import Path
import cv2

def locate(frame,name):
    path=Path(__file__).with_name('audio_templates')/(name+'.png')
    template=cv2.imread(str(path),cv2.IMREAD_GRAYSCALE)
    if template is None:raise RuntimeError('Plantilla visual de micrófono ausente')
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY);best=None
    for scale in (.65,.75,.85,1.,1.15,1.3,1.5):
        t=cv2.resize(template,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA if scale<1 else cv2.INTER_CUBIC)
        if min(t.shape)<8 or t.shape[0]>gray.shape[0] or t.shape[1]>gray.shape[1]:continue
        _,score,_,point=cv2.minMaxLoc(cv2.matchTemplate(gray,t,cv2.TM_CCOEFF_NORMED))
        if best is None or score>best[0]:best=(score,(point[0]+t.shape[1]//2,point[1]+t.shape[0]//2))
    return best[1] if best and best[0]>=.88 else None

def repair(binding,verified,cancel=lambda:False):
    from . import native as n
    from .window_target import selected
    hwnd=binding['hwnd'];touched=False
    def guard():
        if cancel() or selected()!=binding:raise RuntimeError('La selección cambió; no se toca otra ventana')
        n.verify_target(binding)
        if not n.foreground(hwnd):raise RuntimeError('Cambió el foco: reparación visual detenida')
    def frame():guard();return n.capture(hwnd)
    def escape():
        guard();n.U.keybd_event.argtypes=[C.c_ubyte,C.c_ubyte,C.c_uint,C.c_size_t]
        n.U.keybd_event(0x1b,1,0,0)
        try:time.sleep(.22)
        finally:n.U.keybd_event(0x1b,1,2,0)
        time.sleep(.35)
    def click(point):
        guard();p=C.wintypes.POINT(*point)
        n.U.ClientToScreen.argtypes=[C.c_void_p,C.POINTER(C.wintypes.POINT)]
        n.U.ClientToScreen(hwnd,C.byref(p));n.U.SetCursorPos(p.x,p.y);time.sleep(.08);guard()
        n.U.mouse_event(2,0,0,0,0)
        try:time.sleep(.1)
        finally:n.U.mouse_event(4,0,0,0,0)
        time.sleep(.35)
    def scroll(anchor,amount):
        guard();p=C.wintypes.POINT(*anchor);n.U.ClientToScreen(hwnd,C.byref(p));n.U.SetCursorPos(p.x,p.y)
        n.U.mouse_event(0x800,0,0,C.c_uint(amount).value,0);time.sleep(.3)
    if verified():return {'changed':False}
    n.verify_target(binding)
    if not n.activate_gfn(hwnd):raise RuntimeError('No pude enfocar la instancia plana seleccionada')
    guard();image=frame()
    # Already in the microphone picker is a supported starting state.
    choice=locate(image,'cable_mic')
    if not choice:
        audio=locate(image,'audio_tab')
        if audio is None:
            escape();image=frame();audio=locate(image,'audio_tab')
        if audio is None:raise RuntimeError('Abre Audio en el menú rápido de esta instancia y pulsa Restaurar audio')
        click(audio);touched=True
        change=None
        for _ in range(4):
            image=frame();change=locate(image,'change_mic')
            if change:break
            scroll((audio[0],audio[1]-140),-360)
        if not change:raise RuntimeError('No reconocí Cambiar dispositivo: no elegí otro micrófono')
        click(change)
        for _ in range(4):
            image=frame();choice=locate(image,'cable_mic')
            if choice:break
            scroll(change,-360)
    if not choice:raise RuntimeError('No reconocí CABLE Output en la lista; selección manual necesaria')
    click(choice);touched=True
    for _ in range(10):
        if verified():
            # Close only the menu of the same verified foreground window.
            escape();return {'changed':True,'live_verified':True}
        time.sleep(.3)
    raise RuntimeError('VRChat no confirmó CABLE Output como captura activa')
