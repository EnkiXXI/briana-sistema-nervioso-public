"""Explicit endpoints, bounded buffers, no mixer or system default changes."""
import math, queue, threading,time
import numpy as np
from scipy.signal import resample_poly

class AudioDiscontinuity(RuntimeError):
    """Discard the incomplete utterance after a bounded input gap, then resume."""

def devices():
    import sounddevice as sd
    hosts=sd.query_hostapis();result=[]
    for index,d in enumerate(sd.query_devices()):
        host=hosts[d['hostapi']]['name']
        if 'WASAPI' not in host and 'DirectSound' not in host:continue
        result.append(dict(index=index,key=host+' | '+d['name'],inputs=d['max_input_channels'],
                           outputs=d['max_output_channels'],rate=int(d['default_samplerate'])))
    return result

def resolve(key, direction):
    matches=[d for d in devices() if d['key']==key and d[direction]>0]
    if len(matches)!=1:raise ValueError('Selecciona un dispositivo de audio presente y único')
    return matches[0]

def resample(pcm, source, target):
    if source==target:return pcm
    g=math.gcd(source,target)
    values=np.frombuffer(pcm,dtype='<i2').astype(np.float32)
    if not len(values):return b''
    return np.clip(resample_poly(values,target//g,source//g),-32768,32767).astype('<i2').tobytes()

class StreamResampler:
    """Continuous polyphase resampling across blocks (0.1.9).

    0.1.8 resampled every 20 ms block on its own, so the FIR saw zeros at both
    block edges: a transient every block. Here a short input history is kept
    and only outputs whose filter support is complete are emitted; the rest
    wait for the next block (delay ~1-2 ms). Interior samples equal one
    resample_poly over the whole signal. reset() after any discontinuity.
    """
    def __init__(self,source,target):
        self.source,self.target=int(source),int(target)
        g=math.gcd(self.source,self.target);self.up=self.target//g;self.down=self.source//g
        # resample_poly's default FIR half length is 10*max(up,down) upsampled taps.
        self.pad=math.ceil(10*max(self.up,self.down)/self.up)+self.down
        self.reset()
    def reset(self):
        self.buf=np.zeros(0,np.float32);self.base=0;self.next=0;self.total=0
    def _emit(self,end_in):
        if self.source==self.target:return b''
        y=resample_poly(self.buf,self.up,self.down)
        out0=self.base*self.up//self.down
        last=min(out0+len(y),(end_in*self.up)//self.down)
        part=y[max(0,self.next-out0):max(0,last-out0)]
        self.next=max(self.next,last)
        keep=max(0,(self.next*self.down//self.up-self.pad)//self.down*self.down)
        if keep>self.base:self.buf=self.buf[keep-self.base:];self.base=keep
        return np.clip(np.round(part),-32768,32767).astype('<i2').tobytes()
    def feed(self,pcm):
        if self.source==self.target:return pcm
        values=np.frombuffer(pcm,dtype='<i2').astype(np.float32)
        if not len(values):return b''
        self.buf=np.concatenate((self.buf,values));self.total+=len(values)
        return self._emit(self.total-self.pad)
    def flush(self):
        """End of stream: emit the tail (true end of signal, zero-padded once)."""
        if self.source==self.target or not len(self.buf):return b''
        out=self._emit(self.total+self.pad);self.reset();return out

class Microphone:
    def __init__(self,key,rate=16000):
        self.device=resolve(key,'inputs');self.rate=rate;self.queue=queue.Queue(maxsize=100)
        self.stream=None;self.overflow=False;self.last_received=time.monotonic()
        self.resampler=StreamResampler(self.device['rate'],rate)
    def start(self):
        import sounddevice as sd
        def callback(data,frames,stamp,status):
            if status:self.overflow=True
            try:self.queue.put_nowait(bytes(data))
            except queue.Full:self.overflow=True
        self.stream=sd.RawInputStream(device=self.device['index'],samplerate=self.device['rate'],
             channels=1,dtype='int16',blocksize=self.device['rate']//50,callback=callback)
        self.stream.start();return self
    def read(self,timeout=.15):
        if self.overflow:
            # A single PortAudio xrun must not permanently poison the microphone.
            # Never replay the stale queue after recovering.
            self.overflow=False
            while True:
                try:self.queue.get_nowait()
                except queue.Empty:break
            self.resampler.reset()  # never bridge the filter across a gap
            raise AudioDiscontinuity('Se descartó una frase incompleta por un salto de audio')
        try:
            data=self.queue.get(timeout=timeout);self.last_received=time.monotonic()
            return self.resampler.feed(data)
        except queue.Empty:
            if self.stream and (not self.stream.active or time.monotonic()-self.last_received>2):
                raise RuntimeError('La entrada de audio dejó de entregar muestras')
            return None
    def close(self):
        if self.stream:self.stream.abort();self.stream.close();self.stream=None

class Speaker:
    def __init__(self,key):
        self.device=resolve(key,'outputs');self.buffer=bytearray();self.lock=threading.Lock();self.stream=None
        self.receipts=[];self.last_receipt=None;self.output_gaps=0;self.meter={}
        self.streams={}  # id(receipt) -> StreamResampler for streamed (chunked) speech
    def start(self):
        import sounddevice as sd
        def callback(out,frames,stamp,status):
            needed=len(out)
            with self.lock:
                n=min(needed,len(self.buffer));data=bytes(self.buffer[:n]);del self.buffer[:n]
                if status:self.output_gaps+=1
                left=n
                for receipt in self.receipts:
                    if receipt['state'] not in ('queued','playing','buffering'):continue
                    played=min(left,receipt['remaining']);receipt['remaining']-=played;left-=played
                    if played:
                        receipt['state']='playing';receipt['played_bytes']+=played
                        receipt.setdefault('first_output_at',time.monotonic())
                    if receipt['remaining']==0:receipt['state']='buffering' if receipt.get('streaming') else 'output-submitted'
                    if left<=0:break
            out[:]=data+b'\0'*(needed-n)
            from .audio_health import meter
            self.meter=meter(data)
        self.stream=sd.RawOutputStream(device=self.device['index'],samplerate=self.device['rate'],
            channels=1,dtype='int16',blocksize=self.device['rate']//50,callback=callback)
        self.stream.start();return self
    def put(self,pcm,rate,receipt=None,streaming=False):
        if streaming and rate!=self.device['rate']:
            key=id(receipt) if receipt is not None else None
            resampler=self.streams.get(key) if key is not None else None
            if resampler is None or resampler.source!=rate:resampler=StreamResampler(rate,self.device['rate'])
            data=resampler.feed(pcm)
        else:
            resampler=None;data=resample(pcm,rate,self.device['rate'])
        with self.lock:
            if len(self.buffer)+len(data)>self.device['rate']*2*90:
                self.buffer.clear();raise RuntimeError('Respuesta de voz demasiado larga')
            self.buffer.extend(data)
            if receipt is None:
                receipt=dict(state='queued',remaining=len(data),played_bytes=0,total_bytes=len(data),rate=self.device['rate'],heard=False,streaming=streaming)
                self.receipts=[r for r in self.receipts if r['state'] in ('queued','playing','buffering')]+[receipt]
            else:
                receipt['remaining']+=len(data);receipt['total_bytes']+=len(data);receipt['state']='queued'
            self.last_receipt=receipt
            if resampler is not None:self.streams[id(receipt)]=resampler
            return receipt
    def finish_stream(self,receipt):
        resampler=self.streams.pop(id(receipt),None)
        if resampler is not None:
            tail=resampler.flush()
            with self.lock:
                if tail and receipt['state']!='cancelled':
                    self.buffer.extend(tail);receipt['remaining']+=len(tail);receipt['total_bytes']+=len(tail)
        with self.lock:
            receipt['streaming']=False
            if receipt['state']!='cancelled' and receipt['remaining']==0:receipt['state']='output-submitted'
    def clear(self):
        with self.lock:
            self.buffer.clear();self.streams.clear()
            for receipt in self.receipts:
                if receipt['state'] in ('queued','playing','buffering'):receipt['state']='cancelled'
    def pending(self):
        with self.lock:return bool(self.buffer)
    def close(self):
        self.clear()
        if self.stream:self.stream.abort();self.stream.close();self.stream=None

class TurnDetector:
    """20 ms PCM chunks, pre-roll + hangover, bounded utterance duration."""
    def __init__(self,rate=16000,threshold=.012,silence=.8):
        self.rate=rate;self.threshold=threshold;self.silence=silence;self.reset()
    def reset(self):self.pre=[];self.parts=[];self.quiet=0.;self.duration=0.;self.speech=0.
    def feed(self,pcm):
        data=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
        dt=len(data)/self.rate;voiced=bool(len(data) and np.sqrt(np.mean(data*data))>self.threshold)
        if not self.parts:
            self.pre=(self.pre+[pcm])[-10:]
            if not voiced:return None
            self.parts=self.pre[:];self.pre=[]
        else:self.parts.append(pcm)
        self.duration+=dt;self.quiet=0. if voiced else self.quiet+dt
        if voiced:self.speech+=dt
        if self.quiet>=self.silence or self.duration>=20:
            result=b''.join(self.parts) if self.duration-self.quiet>=.20 else None
            self.reset();return result
        return None
