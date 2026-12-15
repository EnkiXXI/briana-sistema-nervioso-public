"""Actual PCM levels; no simulated activity or claim of human audibility."""
import math,time
import numpy as np

def meter(pcm):
    values=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
    if not len(values):return {'time':time.monotonic(),'db':-90.,'peak':0.}
    rms=float(np.sqrt(np.mean(values*values)))
    return {'time':time.monotonic(),'db':max(-90.,20*math.log10(max(rms,1e-9))),
            'peak':float(np.max(np.abs(values)))}

def level(snapshot,now=None):
    now=time.monotonic() if now is None else now
    if not snapshot or not 0<=now-snapshot['time']<.4:return 0
    return round(max(0,min(100,(snapshot['db']+60)/60*100)))

def refresh_devices():
    # Called only after this app's input/output owners have fully stopped.
    # PortAudio otherwise keeps the endpoint list from before the headset change.
    import sounddevice as sd
    from .audio_io import devices
    sd._terminate();sd._initialize()
    return devices()
