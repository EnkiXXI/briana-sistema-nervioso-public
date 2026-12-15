"""Windows 10 build 20348+ process-only WASAPI capture; no routing/injection.

Uses Microsoft's documented ActivateAudioInterfaceAsync process-loopback API.
Buffers never leave this process; caller controls ASR and persistence.
"""
import ctypes as C
from ctypes import POINTER,HRESULT
import threading,time
import comtypes
from comtypes import GUID,IUnknown,COMMETHOD,COMObject
from pycaw.api.audioclient import IAudioClient
from pycaw.api.audioclient.depend import WAVEFORMATEX

class IAgileObject(IUnknown):
    _iid_=GUID('{94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90}')
    _methods_=[]

class IActivateAudioInterfaceAsyncOperation(IUnknown):
    _iid_=GUID('{72a22d78-cde4-431d-b8cc-843a71199b6d}')
    _methods_=[COMMETHOD([],HRESULT,'GetActivateResult',
        (['out'],POINTER(HRESULT),'activateResult'),
        (['out'],POINTER(POINTER(IUnknown)),'activatedInterface'))]

class IActivateAudioInterfaceCompletionHandler(IUnknown):
    _iid_=GUID('{41d949ab-9862-444a-80f6-c261334da5eb}')
    _methods_=[COMMETHOD([],HRESULT,'ActivateCompleted',
        (['in'],POINTER(IActivateAudioInterfaceAsyncOperation),'operation'))]

class Completion(COMObject):
    _com_interfaces_=[IActivateAudioInterfaceCompletionHandler,IAgileObject]
    def __init__(self):
        super().__init__();self.event=threading.Event();self.client=None;self.error=None
    def ActivateCompleted(self,operation):
        try:
            result,unknown=operation.GetActivateResult()
            if result<0:raise OSError('Process-loopback activation: '+hex(result&0xffffffff))
            self.client=unknown.QueryInterface(IAudioClient)
        except Exception as e:self.error=e
        finally:self.event.set()
        return 0

class Params(C.Structure):
    _fields_=[('activation',C.c_uint32),('pid',C.c_uint32),('mode',C.c_uint32)]
class Blob(C.Structure):
    _fields_=[('size',C.c_uint32),('data',C.c_void_p)]
class Value(C.Union):
    _fields_=[('blob',Blob),('padding',C.c_ubyte*16)]
class PropVariant(C.Structure):
    _fields_=[('vt',C.c_uint16),('r1',C.c_uint16),('r2',C.c_uint16),('r3',C.c_uint16),('value',Value)]

def activate(pid):
    params=Params(1,pid,0)  # include only this process tree; never exclusion mode
    prop=PropVariant();prop.vt=65;prop.value.blob=Blob(C.sizeof(params),C.addressof(params))
    handler=Completion();operation=POINTER(IActivateAudioInterfaceAsyncOperation)()
    dll=C.OleDLL('Mmdevapi')
    fn=dll.ActivateAudioInterfaceAsync
    fn.argtypes=[C.c_wchar_p,POINTER(GUID),POINTER(PropVariant),
        POINTER(IActivateAudioInterfaceCompletionHandler),POINTER(POINTER(IActivateAudioInterfaceAsyncOperation))]
    fn.restype=HRESULT
    fn('VAD\\Process_Loopback',C.byref(IAudioClient._iid_),C.byref(prop),
        handler.QueryInterface(IActivateAudioInterfaceCompletionHandler),C.byref(operation))
    if not handler.event.wait(8):raise RuntimeError('Process-loopback activation timed out')
    if handler.error:raise handler.error
    return handler.client,handler,operation

class ProcessLoopback:
    def __init__(self,module,pid,rate=16000,valid=lambda:True):
        from brujula.audio_io import StreamResampler
        self.m,self.rate,self.valid=module,rate,valid
        self.pending=bytearray();self.running=False;self.closed=False;self.client=self.capture=None
        self.event=None;self.last_check=0
        self.resampler=StreamResampler(48000,rate)
        try:
            if not valid():raise RuntimeError('Selected process changed')
            self.client,self.handler,self.operation=activate(pid)
            self.format_buffer=WAVEFORMATEX(1,2,48000,192000,4,16,0)
            self.fmt=dict(tag=1,channels=2,sample_rate=48000,bits=16,block_align=4)
            self.client.Initialize(0,0x80060000,0,0,C.byref(self.format_buffer),None)
            kernel=C.WinDLL('kernel32',use_last_error=True)
            kernel.CreateEventW.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_wchar_p]
            kernel.CreateEventW.restype=C.c_void_p
            self.event=kernel.CreateEventW(None,False,False,None)
            if not self.event:raise C.WinError(C.get_last_error())
            self.client.SetEventHandle(self.event)
            self.capture=self.client.GetService(module.IAudioCaptureClient._iid_).QueryInterface(module.IAudioCaptureClient)
            self.client.Start();self.running=True
        except Exception:self.close();raise
    def read(self):
        from brujula.gfn_audio_windows import Loopback
        if time.monotonic()-self.last_check>.25:
            self.last_check=time.monotonic()
            if not self.valid():raise RuntimeError('Selected process changed; stopped capture')
        return Loopback.read(self)
    def close(self):
        if self.closed:return
        self.closed=True
        try:
            if self.running:self.client.Stop()
        finally:
            self.capture=self.client=None;self.pending.clear()
            if self.event:
                k=C.WinDLL('kernel32');k.CloseHandle.argtypes=[C.c_void_p];k.CloseHandle(self.event);self.event=None
            self.handler=self.operation=None
