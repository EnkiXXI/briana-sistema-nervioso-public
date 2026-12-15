"""Windows APIs. No global keyboard/mouse injection; only exact GFN windows."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import subprocess,json,os,time
import numpy as np
import psutil

U=C.WinDLL('user32',use_last_error=True);K=C.WinDLL('kernel32',use_last_error=True);G=C.WinDLL('gdi32',use_last_error=True)
from .game_target import GAME_PATH, GAME_LABEL, SOURCE_KIND, GFN_PATH, VRCHAT_PATH,VRCHAT_EXECUTABLES,allowed_executable
GFN=GAME_PATH  # legacy internal symbol; the dedicated launcher selects one process
HID=Path('C:/Program Files/Nefarius Software Solutions/HidHide/x64/HidHideCLI.exe')
U.GetForegroundWindow.restype=W.HWND
K.CreateMutexW.argtypes=[C.c_void_p,W.BOOL,W.LPCWSTR];K.CreateMutexW.restype=W.HANDLE
K.CloseHandle.argtypes=[W.HANDLE]
U.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
for name in ('IsWindow','IsIconic','IsWindowVisible'):
    getattr(U,name).argtypes=[W.HWND]
U.GetClientRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
U.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
U.GetWindowTextLengthW.argtypes=[W.HWND]
U.GetWindowTextW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
U.PrintWindow.argtypes=[W.HWND,W.HDC,W.UINT]
U.GetDC.argtypes=[W.HWND];U.GetDC.restype=W.HDC
U.ReleaseDC.argtypes=[W.HWND,W.HDC]
G.CreateCompatibleDC.argtypes=[W.HDC];G.CreateCompatibleDC.restype=W.HDC
G.CreateCompatibleBitmap.argtypes=[W.HDC,C.c_int,C.c_int];G.CreateCompatibleBitmap.restype=W.HBITMAP
G.SelectObject.argtypes=[W.HDC,W.HANDLE];G.SelectObject.restype=W.HANDLE
G.DeleteObject.argtypes=[W.HANDLE];G.DeleteDC.argtypes=[W.HDC]
G.GetDIBits.argtypes=[W.HDC,W.HBITMAP,W.UINT,W.UINT,C.c_void_p,C.c_void_p,W.UINT]

def path_of(hwnd):
    pid=W.DWORD();U.GetWindowThreadProcessId(hwnd,C.byref(pid))
    try:return Path(psutil.Process(pid.value).exe())
    except (psutil.Error,OSError):return None

def valid(hwnd):
    p=path_of(hwnd)
    if not (hwnd and U.IsWindow(hwnd) and not U.IsIconic(hwnd) and p and allowed_executable(p)):return False
    from .window_target import selected,matches
    row=selected()
    if row:
        ident=window_identity(hwnd)
        return bool(ident and row['kind']==SOURCE_KIND and matches(row,int(hwnd),*ident))
    return True

def window_identity(hwnd):
    pid=W.DWORD();U.GetWindowThreadProcessId(hwnd,C.byref(pid))
    try:
        p=psutil.Process(pid.value);return p.pid,p.create_time(),p.exe()
    except (psutil.Error,OSError):return None

def verify_target(row):
    from .window_target import validate,matches
    row=validate(row);ident=window_identity(row['hwnd'])
    expected=(GFN_PATH,) if row['kind']=='gfn' else VRCHAT_EXECUTABLES
    if not ident or not U.IsWindow(row['hwnd']) or not any(str(ident[2]).casefold()==str(p).casefold() for p in expected) or not matches(row,row['hwnd'],*ident):
        raise ValueError('La ventana cambió o se cerró. Actualiza la lista y elige de nuevo.')
    return row

def bind_target(row):
    from .window_target import ENV,remember
    row=verify_target(row)
    if row['kind']!=SOURCE_KIND:raise ValueError('Este destino requiere reiniciar la cabina')
    os.environ[ENV]=json.dumps(row);remember(Path(__file__).resolve().parents[1],row['kind'])
    return row

def control_focus(hwnd):
    # Local inputs go only to the verified OSC port of this process; no global pad.
    return valid(hwnd) if SOURCE_KIND=='vrchat' else foreground(hwnd)

def foreground(hwnd):return bool(valid(hwnd) and U.GetForegroundWindow()==hwnd)

def activate_gfn(hwnd):
    """Explicit one-shot focus recovery, exact verified GFN HWND only.

    Windows can reject SetForegroundWindow from a background Qt pipe callback.
    Temporarily join input queues for activation; never synthesize keys/mouse.
    """
    if not valid(hwnd):return False
    if foreground(hwnd):return True
    U.SetForegroundWindow.argtypes=[W.HWND]
    U.BringWindowToTop.argtypes=[W.HWND]
    U.AttachThreadInput.argtypes=[W.DWORD,W.DWORD,W.BOOL]
    K.GetCurrentThreadId.restype=W.DWORD
    current=K.GetCurrentThreadId();attached=[]
    foreground_window=U.GetForegroundWindow()
    target_thread=U.GetWindowThreadProcessId(hwnd,None)
    foreground_thread=U.GetWindowThreadProcessId(foreground_window,None) if foreground_window else 0
    try:
        for other in dict.fromkeys((foreground_thread,target_thread)):
            if other and other!=current and U.AttachThreadInput(current,other,True):attached.append(other)
        if not valid(hwnd):return False
        U.BringWindowToTop(hwnd);U.SetForegroundWindow(hwnd)
    finally:
        for other in reversed(attached):U.AttachThreadInput(current,other,False)
    return foreground(hwnd)

def windows(all_targets=False):
    out=[]
    @C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    def callback(hwnd,_):
        identity=window_identity(hwnd) if U.IsWindowVisible(hwnd) else None
        kind=None
        if identity:
            if str(identity[2]).casefold()==str(GFN_PATH).casefold():kind='gfn'
            elif any(str(identity[2]).casefold()==str(p).casefold() for p in VRCHAT_EXECUTABLES):kind='vrchat'
        if kind and (all_targets or valid(hwnd)):
            r=W.RECT();U.GetClientRect(hwnd,C.byref(r))
            s=C.create_unicode_buffer(512);U.GetWindowTextW(hwnd,s,512)
            # VR's desktop mirror can exist as a zero-sized window. Still list
            # that instance, without accepting IME/helper windows as game views.
            if (r.right>300 and r.bottom>200) or (all_targets and s.value=='VRChat'):
                args=[]
                try:args=psutil.Process(identity[0]).cmdline()
                except psutil.Error:pass
                profiles=[a.partition('=')[2] for a in args if a.startswith('--profile=')]
                out.append({'hwnd':int(hwnd),'title':s.value,'width':r.right,'height':r.bottom,
                    'kind':kind,'pid':identity[0],'birth':identity[1],'exe':identity[2],
                    'profile':profiles[0] if len(profiles)==1 else None,'desktop':'--no-vr' in args,'minimized':bool(U.IsIconic(hwnd))})
        return True
    U.EnumWindows(callback,0)
    return out

class Mutex:
    def __init__(self,name):
        self.handle=K.CreateMutexW(None,False,name)
        if not self.handle:raise OSError('No se pudo reservar el mando')
        if C.get_last_error()==183:
            self.close();raise RuntimeError('Otra cabina tiene el mando. Ciérrala antes de conectar Brújula.')
    def close(self):
        if self.handle:K.CloseHandle(self.handle);self.handle=None

def hidden(args,timeout=6):
    return subprocess.run(list(map(str,args)),capture_output=True,text=True,encoding='utf-8',errors='replace',
        creationflags=subprocess.CREATE_NO_WINDOW,timeout=timeout,check=True).stdout

def capture(hwnd):
    if not valid(hwnd):raise RuntimeError('La ventana '+GAME_LABEL+' ya no está disponible o está minimizada')
    r=W.RECT();U.GetClientRect(hwnd,C.byref(r));w,h=r.right,r.bottom
    if not 100<=w<=7680 or not 100<=h<=4320:raise RuntimeError('Tamaño de captura no válido')
    dc=U.GetDC(hwnd);mem=G.CreateCompatibleDC(dc);bmp=G.CreateCompatibleBitmap(dc,w,h)
    old=G.SelectObject(mem,bmp)
    try:
        if not U.PrintWindow(hwnd,mem,3):raise RuntimeError(GAME_LABEL+' no respondió a la captura')
        class Header(C.Structure):
            _fields_=[('size',W.DWORD),('width',W.LONG),('height',W.LONG),('planes',W.WORD),('bits',W.WORD),('compression',W.DWORD),('image',W.DWORD),('x',W.LONG),('y',W.LONG),('used',W.DWORD),('important',W.DWORD)]
        header=Header(40,w,-h,1,32,0,0,0,0,0,0)
        data=np.empty((h,w,4),np.uint8)
        if G.GetDIBits(mem,bmp,0,h,data.ctypes.data,C.byref(header),0)!=h:raise RuntimeError('Captura incompleta')
        result=data[:,:,:3].copy()
        if result.std()<2:raise RuntimeError('Captura negra. Restaura la ventana '+GAME_LABEL)
        return result
    finally:
        G.SelectObject(mem,old);G.DeleteObject(bmp);G.DeleteDC(mem);U.ReleaseDC(hwnd,dc)

_wgc_session=None

def wgc_enabled():
    # Explicit field opt-in. GFN and the ordinary launcher keep PrintWindow.
    return SOURCE_KIND=='vrchat' and os.environ.get('BRIANA_CAPTURE_BACKEND')=='wgc'

def _capture_identity(hwnd):
    p=path_of(hwnd)
    if not (hwnd and U.IsWindow(hwnd) and p and allowed_executable(p)):return None
    pid=W.DWORD();U.GetWindowThreadProcessId(hwnd,C.byref(pid))
    try:return (pid.value,psutil.Process(pid.value).create_time())
    except psutil.Error:return None

def capture_wgc(hwnd):
    global _wgc_session
    if not wgc_enabled():raise RuntimeError('WGC is not enabled for this process')
    if _wgc_session is not None and _wgc_session.hwnd!=hwnd:
        close_wgc_capture()
    if _wgc_session is None:
        from .wgc_capture import WindowCapture
        _wgc_session=WindowCapture(hwnd,_capture_identity,available=valid)
    return _wgc_session.read()

def close_wgc_capture():
    global _wgc_session
    old=_wgc_session;_wgc_session=None
    if old is not None:old.close()

def isolation_config():
    import re
    raw=hidden([HID,'--cloak-state','--inv-state','--app-list','--dev-list'])
    if '--cloak-on' not in raw or '--inv-off' not in raw:raise RuntimeError('HidHide no está en modo aislado')
    apps=re.findall(r'--app-reg "([^"]+)"',raw)
    if str(GFN).lower() not in [a.lower() for a in apps]:raise RuntimeError(GAME_LABEL+' no está autorizado en HidHide')
    # A broad allowlist is not a confirmed isolation policy.
    if any(str(Path(a)).casefold() not in (str(GFN).casefold(),str(HID).casefold()) for a in apps):
        raise RuntimeError('HidHide permite otras aplicaciones. Revisa el aislamiento antes de usar el mando.')
    return raw,{p.upper() for p in re.findall(r'--dev-hide "([^"]+)"',raw)}

def devices():
    # Instance ID and verified ViGEm ancestor, independent of HID visibility.
    script="""$ErrorActionPreference='Stop'; $out=@(); Get-PnpDevice -PresentOnly | Where-Object InstanceId -Like 'HID\\VID_054C&PID_05C4*' | ForEach-Object { $id=$_.InstanceId; $p=$id; $virtual=$false; for($i=0;$i -lt 8;$i++){ $svc=(Get-PnpDeviceProperty -InstanceId $p -KeyName 'DEVPKEY_Device_Service' -ErrorAction SilentlyContinue).Data; if($svc -eq 'ViGEmBus'){$virtual=$true}; $p=(Get-PnpDeviceProperty -InstanceId $p -KeyName 'DEVPKEY_Device_Parent' -ErrorAction SilentlyContinue).Data; if(!$p){break}; if($p -like 'ROOT\\VIGEMBUS*'){$virtual=$true} }; $out+=@{id=$id;virtual=$virtual} }; ConvertTo-Json -InputObject $out -Compress"""
    return json.loads(hidden(['powershell.exe','-NoProfile','-Command',script],20) or '[]')

def denied(instance):
    # Standard HID device interface symbolic link, verified by ERROR_ACCESS_DENIED.
    p='\\\\?\\'+instance.replace('\\','#')+'#{4d1e55b2-f16f-11cf-88cb-001111000030}'
    K.CreateFileW.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,C.c_void_p,W.DWORD,W.DWORD,W.HANDLE]
    K.CreateFileW.restype=W.HANDLE
    handle=K.CreateFileW(p,0x80000000,3,None,3,0x40000000,None)
    if handle==C.c_void_p(-1).value:return C.get_last_error()==5
    K.CloseHandle(handle);return False
