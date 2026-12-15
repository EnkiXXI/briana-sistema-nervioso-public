"""Explicit, time-limited local copy of already-isolated GFN PCM; no audio device.

Absent a fresh local request this does nothing. World speech cannot start it.
Failure stops recording only, never capture/conversation. One capture owner.
"""
from pathlib import Path
import json,time,wave,re

class FieldAudioTap:
    def __init__(self,rate,root=None):
        self.rate=rate;self.root=Path(root) if root is not None else Path(__file__).resolve().parents[1]/'data/field_recording'
        self.writer=None;self.seen=set();self.poll_at=0.;self.frames=0;self.meta=None

    def _poll(self,wall,mono):
        if mono<self.poll_at:return
        self.poll_at=mono+.25
        try:r=json.loads((self.root/'request.json').read_text('utf8'))
        except (OSError,ValueError):return
        name=r.get('id','')
        if self.writer is not None:
            if name==self.meta['id'] and r.get('stop') is True:self.close(wall,mono,'requested')
            return
        if name in self.seen or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]{0,63}',name):return
        try:created=float(r['created']);duration=float(r['duration'])
        except (KeyError,TypeError,ValueError):return
        if not (0<=wall-created<=10 and 1<=duration<=1200) or r.get('stop'):return
        self.seen.add(name)
        folder=self.root/name;folder.mkdir(parents=True,exist_ok=False)
        self.writer=wave.open(str(folder/'audio.wav'),'wb');self.writer.setparams((1,2,self.rate,0,'NONE','not compressed'))
        self.frames=0;self.start=mono;self.end=mono+duration;self.folder=folder
        self.meta=dict(id=name,rate=self.rate,start_unix=wall,start_monotonic=mono,duration_limit=duration,
                       source='copy of isolated GFN input before ASR; no second audio client',pcm_frames=0,silence_frames=0,modes=[])
        (folder/'started.json').write_text(json.dumps(self.meta),encoding='utf8')

    def feed(self,pcm,mode,wall=None,mono=None):
        wall=time.time() if wall is None else wall;mono=time.monotonic() if mono is None else mono
        try:
            self._poll(wall,mono)
            if self.writer is None:return
            if mono>=self.end:self.close(wall,mono,'deadline');return
            if mode not in self.meta['modes']:self.meta['modes'].append(mode)
            data=pcm if mode in ('direct','mix') and pcm else b''
            target=max(0,int((mono-self.start)*self.rate));count=len(data)//2
            # Align the recorded blocks to the capture clock. Explicit silence
            # marks unavailable audio; it is never replayed as heard speech.
            gap=max(0,target-count-self.frames)
            if gap>self.rate*.06:
                self.writer.writeframesraw(b'\0\0'*gap);self.frames+=gap;self.meta['silence_frames']+=gap
            room=max(0,int(self.meta['duration_limit']*self.rate)-self.frames)
            data=data[:room*2]
            if data:
                self.writer.writeframesraw(data);self.frames+=len(data)//2;self.meta['pcm_frames']+=len(data)//2
        except Exception as exc:
            self.close(wall,mono,'recording_error:'+type(exc).__name__)

    def close(self,wall=None,mono=None,reason='capture_closed'):
        wall=time.time() if wall is None else wall;mono=time.monotonic() if mono is None else mono
        writer=self.writer;self.writer=None
        if writer is None:return
        try:
            elapsed=max(0,min(mono-self.start,self.meta['duration_limit']))
            gap=max(0,int(elapsed*self.rate)-self.frames)
            if gap:writer.writeframesraw(b'\0\0'*gap);self.frames+=gap;self.meta['silence_frames']+=gap
            writer.close()
            self.meta.update(end_unix=wall,end_monotonic=mono,frames=self.frames,seconds=self.frames/self.rate,reason=reason)
            (self.folder/'finished.json').write_text(json.dumps(self.meta,indent=2),encoding='utf8')
        except Exception:
            try:writer.close()
            except Exception:pass
