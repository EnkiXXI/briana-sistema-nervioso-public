"""Capture adapter: externally bound epoch and capture timestamp, tick rollover.
Never obtains epoch/identity from shader bytes; no motor authority.
"""
import math
from .pose_xyz import decode
class PoseStream:
 def __init__(self,epoch,max_age=.25):
  if not isinstance(epoch,str) or not epoch:raise ValueError('explicit epoch required')
  self.epoch=epoch;self.max_age=max_age;self.last_tick=None;self.seq=0;self.last_capture=None
 def ingest(self,frame,capture_stamp,now):
  if not all(isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v) for v in (capture_stamp,now)):return dict(valid=False,reason='clock_invalid')
  if capture_stamp>now+.02 or now-capture_stamp>self.max_age:return dict(valid=False,reason='capture_stale_or_future')
  if self.last_capture is not None and capture_stamp<=self.last_capture:return dict(valid=False,reason='capture_not_advancing')
  d=decode(frame)
  if not d['valid']:return d
  tick=d['seq']
  if self.last_tick is not None:
   delta=(tick-self.last_tick)%65536
   if delta==0:return dict(valid=False,reason='tick_repeated')
   if delta>=32768:return dict(valid=False,reason='tick_backwards_requires_new_epoch')
   # Prevent impossible tick jumps being accepted as continuous samples.
   if delta>max(3,(capture_stamp-self.last_capture)*10+3):return dict(valid=False,reason='tick_jump_requires_new_epoch')
  self.last_tick=tick;self.last_capture=capture_stamp;self.seq+=1
  return dict(d,raw_tick=tick,seq=self.seq,stamp=capture_stamp,epoch=self.epoch)
