"""Birth-bound process audio -> format-matched virtual mic. No recorded audio."""
import ctypes as C,importlib.util,json,os,sys,time
from pathlib import Path
import numpy as np,psutil,sounddevice as sd
from .native_voice import atomic,folder,normalized,load
from .gfn_audio_windows import BRIDGE,AUDIO_ROOT
sys.path.insert(0,str(AUDIO_ROOT/'libs'))
from .process_loopback import ProcessLoopback
from .audio_io import AudioDiscontinuity
from .native_voice_format import Formats
from .native_voice_loop import pump

def valid(source,app,profile='CONFIGURE_PROFILE'):
    try:
        p=psutil.Process(source['pid']);a=psutil.Process(app['pid'])
        return p.create_time()==source['birth'] and normalized(p.exe())==normalized(source['exe']) and '--no-vr' in p.cmdline() and '--profile='+profile in p.cmdline() and a.create_time()==app['birth'] and normalized(a.exe())==normalized(app['exe'])
    except psutil.Error:return False
def run(path):
    import comtypes
    comtypes.CoInitialize();path=Path(path).resolve();base=folder().resolve()
    if path.parent!=base or not path.name.startswith('binding-'):raise ValueError('Descriptor fuera del recuperador')
    cfg=json.loads(path.read_text(encoding='utf8'));source,app=cfg['source'],cfg['app'];instance=cfg['instance']
    profile=cfg.get('profile','CONFIGURE_PROFILE')
    stop=base/('stop-'+instance+'.request');metrics=base/('metrics-'+instance+'.json')
    cap=render=lock=None
    k=C.WinDLL('kernel32',use_last_error=True);k.CreateMutexW.argtypes=[C.c_void_p,C.c_int,C.c_wchar_p];k.CreateMutexW.restype=C.c_void_p;k.CloseHandle.argtypes=[C.c_void_p]
    state=dict(instance=instance,pid=os.getpid(),birth=psutil.Process().create_time(),source=source,app=app,audio_saved=False,format='PCM estéreo 48 kHz → micrófono estéreo 48 kHz',blocks=0,blocks_delta=0,discontinuities=0,peak=0.,last_signal_at=None)
    def write(status,error=None):
        state.update(status=status,updated=time.time())
        if error:state['error']=error
        atomic(metrics,state)
    try:
        lock=k.CreateMutexW(None,False,'Local\\Briana_NativeLocal_27541')
        if not lock or C.get_last_error()==183:raise RuntimeError('Ya hay otro puente nativo; no se duplicó')
        if not valid(source,app,profile):raise RuntimeError('La instancia cambió')
        ds=sd.query_devices();apis=sd.query_hostapis()
        targets=[i for i,d in enumerate(ds) if d['name']==cfg['render_name'] and apis[d['hostapi']]['name']=='Windows WASAPI' and d['max_output_channels']==2 and int(d['default_samplerate'])==48000]
        inputs=[d for d in ds if d['name']==cfg['capture_name'] and apis[d['hostapi']]['name']=='Windows WASAPI' and d['max_input_channels']==2 and int(d['default_samplerate'])==48000]
        if len(targets)!=1 or len(inputs)!=1:raise RuntimeError('El cable virtual no confirmó dos canales a 48 kHz')
        formats=Formats()
        spec=importlib.util.spec_from_file_location('native_voice_decoder',BRIDGE);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        cap=ProcessLoopback(m,source['pid'],48000,valid=lambda:valid(source,app,profile))
        render=sd.RawOutputStream(device=targets[0],samplerate=48000,channels=2,dtype='int16',latency=.04);render.start();write('running')
        pump(cap,render,formats,cfg,state,lambda:valid(source,app,profile) and not stop.exists(),write)
        write('stopped')
    except Exception as exc:write('error',type(exc).__name__+': '+str(exc)[:160]);raise
    finally:
        if render:render.stop();render.close()
        if cap:cap.close()
        if lock:k.CloseHandle(lock)
        comtypes.CoUninitialize()
if __name__=='__main__':run(sys.argv[1])
