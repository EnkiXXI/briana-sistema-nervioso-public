"""Bounded native UI adapter; no credentials, browser session or raw realtime RPC."""
import ctypes as C,time
from ctypes import wintypes as W
from .native_voice import normalized,main_codex_window

def read_elements(window,kind):
    # Electron replaces UIA nodes while navigating back from settings. A node
    # may disappear between the search and wrapper creation (KeyError: None).
    # Retry only this READ, never the preceding click or any body/audio action.
    deadline=time.monotonic()+1.5
    while True:
        try:return window.descendants(control_type=kind)
        except KeyError as exc:
            if exc.args!=(None,):raise
            if time.monotonic()>=deadline:raise RuntimeError('La interfaz nativa está cambiando; vuelve a recuperar cuando termine de cargar.') from None
            time.sleep(.05)

def press_control(control):
    # Some Electron ARIA buttons expose no Invoke pattern. Detect that BEFORE
    # an action; never retry a possibly-successful Invoke as a second click.
    from pywinauto.uia_defines import NoPatternInterfaceError
    try:control.iface_invoke
    except NoPatternInterfaceError:control.click_input()
    else:control.invoke()

class CodexUI:
    def __init__(self,spec,cancel=lambda:False):
        import psutil
        from pywinauto import Desktop
        self.spec,self.cancel=spec,cancel;self.psutil=psutil
        u=C.WinDLL('user32');u.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
        u.GetClientRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
        u.GetWindowLongW.argtypes=[W.HWND,C.c_int]
        found=[]
        @C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
        def each(hwnd,_):
            if not u.IsWindowVisible(hwnd):return True
            text=C.create_unicode_buffer(128);u.GetWindowTextW(hwnd,text,128)
            if text.value!='ChatGPT':return True
            pid=W.DWORD();u.GetWindowThreadProcessId(hwnd,C.byref(pid))
            try:
                p=psutil.Process(pid.value);rect=W.RECT();u.GetClientRect(hwnd,C.byref(rect))
                if main_codex_window(text.value,p.exe(),rect.right,rect.bottom,ex_style=u.GetWindowLongW(hwnd,-20)):
                    found.append((int(hwnd),dict(pid=p.pid,birth=p.create_time(),exe=p.exe())))
            except psutil.Error:pass
            return True
        u.EnumWindows(each,0)
        if len(found)!=1:raise ValueError('Abre una única ventana principal de ChatGPT/Codex y vuelve a recuperar audio.')
        self.hwnd,self.app=found[0];self.w=Desktop(backend='uia').window(handle=self.hwnd)
    def guard(self):
        if self.cancel():raise RuntimeError('Recuperación cancelada; no se abre el micrófono')
        p=self.psutil.Process(self.app['pid'])
        if p.create_time()!=self.app['birth'] or normalized(p.exe())!=normalized(self.app['exe']):raise RuntimeError('La aplicación cambió durante la recuperación')
    def buttons(self,name):
        self.guard();return [b for b in read_elements(self.w,'Button') if b.window_text()==name]
    def active(self):return bool(self.buttons('Detener chat de voz'))
    def park_pointer(self,move=None,foreground=None):
        """Leave recovery's pointer on this app's header, not VRChat's HUD."""
        self.guard()
        if foreground is None:
            u=C.WinDLL('user32');u.GetForegroundWindow.restype=W.HWND
            foreground=u.GetForegroundWindow
        if foreground()!=self.hwnd:return False  # never fight a user's focus change
        rect=self.w.rectangle()
        if rect.width()<300 or rect.height()<100:return False
        if move is None:
            from pywinauto.mouse import move
        move(coords=(rect.left+rect.width()//2,rect.top+40))
        return True
    def task_current(self):
        r=self.w.rectangle()
        return any(t.window_text()==self.spec['task'] and t.rectangle().top<r.top+110 and t.rectangle().left>r.left+305 for t in read_elements(self.w,'Text'))
    def ensure_task(self):
        if self.task_current():return
        if self.active():raise ValueError('Hay una llamada en otra tarea de Codex; no la cambié ni la cerré.')
        matches=[]
        for b in self.buttons(self.spec['task']):
            parent=b
            for _ in range(5):
                parent=parent.parent()
                if parent.element_info.control_type=='List' and self.spec['project'] in parent.window_text():matches.append(b);break
        if len(matches)!=1:raise ValueError('Abre el proyecto '+self.spec['project']+' y su tarea '+self.spec['task']+'. No creé otra conversación.')
        matches[0].invoke();end=time.monotonic()+6
        while time.monotonic()<end:
            if self.task_current():return
            self.guard();time.sleep(.1)
        raise RuntimeError('Codex no confirmó la tarea dedicada')
    def stop(self):
        if not self.task_current():raise ValueError('La llamada no pertenece a la tarea dedicada; no la detuve.')
        a=self.buttons('Detener chat de voz')
        if a:self.w.set_focus();a[0].click_input()
        end=time.monotonic()+5
        while time.monotonic()<end:
            if not self.active():return
            time.sleep(.1)
        raise RuntimeError('La llamada anterior no confirmó su parada')
    def open_settings(self):
        self.guard();self.w.set_focus()
        p=[b for b in read_elements(self.w,'Button') if 'perfil' in b.window_text().casefold() and b.rectangle().left<self.w.rectangle().left+110]
        if len(p)!=1:raise RuntimeError('No encontré los ajustes de la ventana de Codex')
        press_control(p[0]);s=self.w.child_window(title_re='Configura.*',control_type='MenuItem');s.wait('visible',timeout=5);press_control(s)
        v=self.w.child_window(title='Voz',control_type='Button');v.wait('visible',timeout=6);v.invoke()
        end=time.monotonic()+5
        while time.monotonic()<end:
            voices=[b for b in read_elements(self.w,'Button') if b.window_text() in ('Juniper','Maple','Spruce','Ember','Vale','Breeze','Arbor','Sol','Cove')]
            if len(voices)==1:return voices[0]
            self.guard();time.sleep(.1)
        raise RuntimeError('La página Voz no confirmó su selector')
    def back(self):
        b=[c for c in read_elements(self.w,'Button') if c.window_text().startswith('Atr') and c.rectangle().top<self.w.rectangle().top+45]
        if len(b)!=1:raise RuntimeError('No encontré la vuelta a la tarea')
        b[0].invoke();end=time.monotonic()+5
        while time.monotonic()<end:
            if self.task_current():return
            self.guard();time.sleep(.1)
        self.ensure_task()
    def configure(self,capture_names,desired_mic,force_reopen=False):
        self.ensure_task();was_active=self.active()
        voice=self.open_settings();voice_name=voice.window_text()
        names=set(capture_names)|{'Predeterminado','Default'}
        names|={'Comunicaciones - '+n for n in capture_names}
        microphones=[b for b in read_elements(self.w,'Button') if b.window_text() in names]
        if len(microphones)!=1:raise RuntimeError('No identifiqué un selector único de micrófono; no pulsé otra opción')
        mic=microphones[0].window_text();self.back()
        changed=voice_name!=self.spec['voice'] or mic!=desired_mic
        if was_active and (force_reopen or changed):self.stop()
        if changed:
            voice=self.open_settings()
            if voice.window_text()!=self.spec['voice']:
                voice.click_input();v=self.w.child_window(title=self.spec['voice'],control_type='RadioButton');v.wait('visible',timeout=4);v.click_input()
                self.w.child_window(title='Aceptar',control_type='Button').click_input()
            microphones=[b for b in read_elements(self.w,'Button') if b.window_text() in names]
            if len(microphones)!=1:raise RuntimeError('Cambió el selector de micrófono')
            if microphones[0].window_text()!=desired_mic:
                microphones[0].click_input();v=self.w.child_window(title=desired_mic,control_type='MenuItem');v.wait('visible',timeout=4);v.click_input()
            self.w.child_window(title=desired_mic,control_type='Button').wait('visible',timeout=5)
            self.w.child_window(title=self.spec['voice'],control_type='Button').wait('visible',timeout=5);self.back()
        return dict(was_active=was_active,settings_changed=changed,call_preserved=was_active and not force_reopen and not changed)
    def start(self):
        self.guard();self.ensure_task()
        if not self.active():
            b=self.w.child_window(title='Iniciar chat de voz',control_type='Button');b.wait('visible',timeout=10);self.guard();self.w.set_focus();b.click_input()
            self.w.child_window(title='Detener chat de voz',control_type='Button').wait('visible',timeout=12)
        end=time.monotonic()+6
        while time.monotonic()<end:
            self.guard();buttons=read_elements(self.w,'Button')
            muted=[b for b in buttons if b.window_text().startswith(('Activar micr','Reactivar micr'))]
            live=[b for b in buttons if b.window_text().startswith(('Silenciar micr','Desactivar micr'))]
            if muted:muted[0].click_input();return
            if live:return
            time.sleep(.1)
        raise RuntimeError('La llamada no confirmó su micrófono')
