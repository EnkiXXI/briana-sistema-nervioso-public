"""Align only the private Steam virtual pair. No default-device/mixer changes.

That driver's raw loopback reinterprets bytes when render/capture formats differ:
stereo 48k -> mono 44.1k was measured at 336 Hz for an injected 733 Hz tone.
"""
import ctypes as C,struct,time
from .native_voice import atomic,formats_aligned

class Formats:
    def __init__(self):
        import comtypes
        from comtypes import GUID
        from pycaw.api.policyconfig import IPolicyConfig
        self.policy=comtypes.CoCreateInstance(GUID('{870af99c-171d-4f9e-af0d-e63df40c2bc9}'),interface=IPolicyConfig,clsctx=comtypes.CLSCTX_ALL)
        self.raw=C.cast(self.policy,C.c_void_p);v=C.cast(self.raw,C.POINTER(C.POINTER(C.c_void_p))).contents
        self.get=C.WINFUNCTYPE(C.c_long,C.c_void_p,C.c_wchar_p,C.c_int,C.POINTER(C.c_void_p))(v[4])
        self.mix=C.WINFUNCTYPE(C.c_long,C.c_void_p,C.c_wchar_p,C.POINTER(C.c_void_p))(v[3])
        self.set=C.WINFUNCTYPE(C.c_long,C.c_void_p,C.c_wchar_p,C.c_void_p,C.c_void_p)(v[6])
        self.ole=C.OleDLL('ole32');self.ole.CoTaskMemFree.argtypes=[C.c_void_p]
    def read(self,endpoint):
        row={'endpoint':endpoint}
        for kind in ('device','mix'):
            ptr=C.c_void_p();hr=self.get(self.raw,endpoint,0,C.byref(ptr)) if kind=='device' else self.mix(self.raw,endpoint,C.byref(ptr))
            if hr<0:raise RuntimeError('No pude consultar el formato del cable virtual')
            try:
                f=struct.unpack('<HHIIHHH',C.string_at(ptr,18))
                if f[-1]>128:raise RuntimeError('Formato de audio no admitido')
                row[kind]=dict(hex=C.string_at(ptr,18+f[-1]).hex(),rate=f[2],channels=f[1],bits=f[5],tag=f[0])
            finally:self.ole.CoTaskMemFree(ptr)
        return row
    def align(self,render,capture,backup):
        if formats_aligned(render['device'],capture['device']) and formats_aligned(render['mix'],capture['mix']):return False
        if render['device']['rate']!=48000 or render['device']['channels']!=2:
            raise RuntimeError('El cable de salida Steam no está en estéreo 48 kHz; no supuse otro formato')
        atomic(backup,dict(time=time.time(),render=render,capture=capture,default_devices_changed=False))
        d=C.create_string_buffer(bytes.fromhex(render['device']['hex']));m=C.create_string_buffer(bytes.fromhex(render['mix']['hex']))
        hr=self.set(self.raw,capture['endpoint'],d,m)
        if hr<0:raise RuntimeError('Windows rechazó alinear el micrófono virtual Steam')
        time.sleep(.2);after=self.read(capture['endpoint'])
        if not formats_aligned(render['device'],after['device']) or not formats_aligned(render['mix'],after['mix']):
            raise RuntimeError('El micrófono virtual no confirmó el formato; no abrí la llamada')
        return True
