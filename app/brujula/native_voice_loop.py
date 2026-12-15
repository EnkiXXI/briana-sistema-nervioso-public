"""Audio pump with a heartbeat independent of sound. No device creation or ASR."""
import time
import numpy as np
from .audio_io import AudioDiscontinuity
from .native_voice import formats_aligned

def pump(cap,render,formats,cfg,state,alive,write,clock=time.monotonic,wall=time.time,sleep=time.sleep):
    last=clock();checked=float('-inf');written_blocks=state.get('blocks',0)
    while alive():
        now=clock()
        if now-last>=1.:
            state['blocks_delta']=state['blocks']-written_blocks
            written_blocks=state['blocks'];write('running');last=now;state['peak']=0.
        if now-checked>=2.:
            output=formats.read(cfg['render_id']);incoming=formats.read(cfg['capture_id'])
            if not formats_aligned(output['device'],incoming['device']) or not formats_aligned(output['mix'],incoming['mix']):
                raise RuntimeError('El formato cambió: puente detenido para no enviar voz ralentizada; pulsa recuperar')
            checked=now
        try:block=cap.read()
        except AudioDiscontinuity:state['discontinuities']+=1;continue
        if not block:sleep(.003);continue
        a=np.frombuffer(block,dtype='<i2')
        peak=float(np.max(np.abs(a.astype(np.int32))))/32768 if len(a) else 0.
        state['peak']=max(state['peak'],peak)
        if peak>.001:state['last_signal_at']=wall()
        if render.write(np.repeat(a[:,None],2,axis=1).tobytes()):state['discontinuities']+=1
        state['blocks']+=1
