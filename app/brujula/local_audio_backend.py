"""AdaptiveMicrophone adapter. No endpoint mix or microphone fallback."""
import time,threading
from .gfn_audio_windows import WindowsRouteInspector
from .local_audio_windows import binding,check,verify_binding

class Backend:
    def __init__(self,input_key,rate):
        self.rate=rate;self.i=WindowsRouteInspector(input_key,rate,capture_only=True)
        self.binding=None
        # Missing/restarted game is a waiting state, not a reason to exhaust
        # the conversation's provider retry budget.
        try:self.binding=binding(self.i)
        except Exception:pass
        self.stop=threading.Event();self.latest=None;self.stamp=0.;self.last_error=''
        def monitor():
            inspector=None
            try:
                inspector=WindowsRouteInspector(input_key,rate,monitor_only=True)
                while not self.stop.is_set():
                    try:self.latest=self.inspect(inspector);self.last_error=''
                    except Exception as exc:
                        self.last_error=type(exc).__name__+': '+str(exc)[:120]
                        self.latest={'target':None,'detail':self.last_error}
                    self.stamp=time.monotonic();self.stop.wait(1.5)
            finally:
                if inspector:inspector.close()
        self.thread=threading.Thread(target=monitor,daemon=True,name='Local-process-audio-inventory');self.thread.start()
    def valid(self):
        try:return self.binding is not None and verify_binding(self.i,self.binding)==self.binding
        except Exception:return False
    def inspect(self,inspector):
        if not self.valid():
            from .local_listening_recovery import recover_binding
            self.binding=recover_binding(inspector)
        state=check(inspector,self.binding,repair_route=True)
        ready=state['microphone_verified'] and state['playback_isolated']
        return dict(target='process:'+str(self.binding['pid'])+':'+str(self.binding['birth']),foreign=False,
            gfn_active=ready,on_target=ready,mix_ready=False,input_key='',source_peak=0.,time=time.time())
    def snapshot(self):
        if not self.valid() or self.latest is None or time.monotonic()-self.stamp>15 or not self.thread.is_alive():
            return {'target':None}
        return dict(self.latest)
    def open(self,mode,key):
        if mode!='direct' or not self.valid() or key!='process:'+str(self.binding['pid'])+':'+str(self.binding['birth']):
            raise RuntimeError('La instancia de audio cambió: no se usa la mezcla del escritorio')
        from .process_loopback import ProcessLoopback
        current=dict(self.binding)
        def valid_stream():
            try:return self.binding==current and verify_binding(self.i,current)==current
            except Exception:return False
        return ProcessLoopback(self.i.decoder,current['pid'],self.rate,valid_stream)
    def close(self):self.stop.set();self.thread.join();self.i.close()
