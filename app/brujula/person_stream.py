"""Latest-frame proposals inspired by Navegadora PersonStream; no identity or I/O.

One pending image, captured timestamps retained, bounded crop review, no replay.
The controller remains the sole owner of acquisition and motion authorization.

0.1.11: first shared perception bus (acquisition only). Each result carries a
sequence number and the ORIGINAL frame, capture stamp, token and native crop,
so the Companion priority comparator can reuse the same detections instead of
running a second YOLOX. Reads are non-consuming per consumer cursor. Tokens
include the perception epoch; invalidate() on pause drops pending and late
work. health() distinguishes idle / starting / ok / stale / error at all times.
"""
import threading
import time
from collections import deque

FRESH_S = .4            # total capture age for any use (unchanged)
STALE_S = .6            # active stream without a result for this long is 'stale'
IDLE_S = 1.             # no submission for this long: the stream is not in use
STARTUP_S = 3.          # first detector load: 'starting', not an error


class PersonStream:
    def __init__(self, factory=None, clock=time.monotonic):
        self.factory=factory;self.clock=clock;self.condition=threading.Condition()
        self.pending=None;self.result=None;self.observed=None;self.closed=False;self.token=None
        self.completed=0;self.dropped=0;self.expired=0;self.error='';self.errors=0;self.invalidations=0
        self.seq=0;self.ms=deque(maxlen=120)
        self.last_submit=None;self.active_since=None;self.last_result_at=None;self.error_at=None;self.ready=False
        self.thread=threading.Thread(target=self.run,daemon=True,name='sna-person-proposals')
        self.thread.start()

    def submit(self,frame,stamp,token,cuda=True,native=None,scale=1.):
        with self.condition:
            now=self.clock()
            if self.last_submit is None or now-self.last_submit>IDLE_S:self.active_since=now
            self.last_submit=now
            if self.token!=token:self.result=None;self.token=token
            if self.pending is not None:self.dropped+=1
            self.pending=(frame,stamp,token,cuda,native,scale);self.condition.notify()

    def take(self,token,after):
        """Acquisition read: newest fresh result for this token, newer than `after` (stamp)."""
        with self.condition:
            item=self.result
            if item and item['token']==token and item['stamp']>after and 0<=self.clock()-item['stamp']<FRESH_S:
                return item
        return None

    def latest(self,token,after_seq=0,max_age=FRESH_S):
        """Non-consuming read for another consumer (priority) with its own seq cursor."""
        with self.condition:
            item=self.result
            if (item and item['token']==token and item['seq']>after_seq
                    and 0<=self.clock()-item['stamp']<min(max_age,FRESH_S)):
                return item
        return None

    def people_evidence(self, token=None, min_score=.35):
        """26704, read-only: is ANY person (confirmed or not) in the newest FRESH result?

        Returns None without a fresh result FOR THIS TOKEN (source, selection,
        model, profile, perception epoch): unknown, never 'nobody'. Else
        dict(seq, stamp, age_s, people). people counts raw detector boxes with
        score >= min_score plus crop-reviewed figures; identity plays no role.
        """
        with self.condition:
            now=self.clock()
            items=[i for i in (self.result,self.observed) if i is not None
                   and 0<=now-i['stamp']<FRESH_S and (token is None or i['token']==token)]
            if not items:return None
            # Any fresh positive wins over a simultaneous empty result. Tracking
            # contributes every raw box, conservatively including weak candidates.
            counts=[i['people'] if 'people' in i else
                    len([c for c in (i.get('candidates') or []) if len(c)==5 and c[4]>=min_score])
                    +len((i.get('review') or {}).get('reviewed') or []) for i in items]
            newest=max(items,key=lambda i:i['stamp'])
            from .distant import figures
            eligible=[]
            for index,item in enumerate(items):
                if 'eligible_people' in item:
                    eligible.append(item['eligible_people'])
                elif item.get('frame') is not None:
                    eligible.append(len(figures(item.get('candidates') or [],item['frame'].shape,confidence=min_score,nearby=True))
                                    +len((item.get('review') or {}).get('reviewed') or []))
                else:eligible.append(counts[index])
            out=dict(seq=max(i['seq'] for i in items),stamp=newest['stamp'],
                     age_s=round(now-newest['stamp'],3),people=max(counts),eligible_people=max(eligible))
            if any(i is self.observed for i in items):out['source']='tracking'
            return out

    def observe_candidates(self,candidates,stamp,token,still_current=lambda:True,shape=None):
        """Reuse actual tracking detections; never run another detector or seed a target.

        Commit guard is checked under the same lock as invalidate. An in-flight
        detection from before pause/source/selection changes cannot restore evidence.
        """
        with self.condition:
            if not still_current() or not 0<=self.clock()-stamp<FRESH_S:return False
            if self.observed is not None and self.observed['token']==token and stamp<=self.observed['stamp']:return False
            self.seq+=1
            self.observed=dict(token=token,stamp=stamp,seq=self.seq,people=len(candidates))
            if shape is not None:
                from .distant import figures
                self.observed['eligible_people']=len(figures(candidates,shape,confidence=.35,nearby=True))
            return True

    def tracking_healthy(self,token,now=None):
        """Detector liveness, NOT fresh people/empty-space evidence.

        Acquisition may be intentionally idle while the tracking path runs
        the same detector. Use the existing .6 s health limit, current token
        and original observation timestamp; never extend FRESH_S (.4 s).
        """
        now=self.clock() if now is None else now
        with self.condition:
            return bool(self.observed is not None and self.observed['token']==token
                        and 0<=now-self.observed['stamp']<=STALE_S)

    def invalidate(self):
        """Pause/F8/stop: drop pending and finished work; late results are discarded."""
        with self.condition:
            self.pending=None;self.result=None;self.observed=None;self.token=None;self.invalidations+=1

    def close(self):
        with self.condition:self.closed=True;self.pending=None;self.condition.notify()

    def health(self,now=None):
        now=self.clock() if now is None else now
        with self.condition:
            ms=sorted(self.ms)
            last=None if self.last_result_at is None else round(now-self.last_result_at,3)
            active_for=now-(self.active_since if self.active_since is not None else now)
            if self.last_submit is None or now-self.last_submit>IDLE_S:state='idle'
            elif self.error_at is not None and (self.last_result_at is None or self.error_at>self.last_result_at):state='error'
            elif self.last_result_at is not None and now-self.last_result_at<=STALE_S:state='ok'
            elif (not self.ready or self.last_result_at is None) and active_for<STARTUP_S:state='starting'
            else:state='stale'
            return dict(state=state,last_result_age_s=last,completed=self.completed,dropped=self.dropped,
                        expired=self.expired,errors=self.errors,error=self.error,invalidations=self.invalidations,
                        ms_p50=ms[len(ms)//2] if ms else None,ms_p95=ms[min(len(ms)-1,int(len(ms)*.95))] if ms else None)

    def run(self):
        from .distant import review
        detector=None;backend=None;next_at=0.
        while True:
            with self.condition:
                self.condition.wait_for(lambda:self.closed or self.pending is not None)
                if self.closed:return
                delay=next_at-self.clock()
                if delay>0:self.condition.wait(delay);continue
                if self.pending is None:continue
                frame,stamp,token,cuda,native,scale=self.pending;self.pending=None
            try:
                if not 0<=self.clock()-stamp<FRESH_S:self.expired+=1;continue
                if detector is None or cuda!=backend:
                    if self.factory is None:
                        from .vision import Detector
                        detector=Detector(cuda)
                    else:detector=self.factory(cuda)
                    backend=cuda;self.ready=True
                if not 0<=self.clock()-stamp<FRESH_S:self.expired+=1;continue
                start=self.clock();candidates=detector.detect(frame)
                checked=(review(frame,candidates,detector,nearby=True) if self.clock()-stamp<.25
                         else dict(reviewed=[],extra_inferences=0,reason='captura caducada'))
                # 26736 addendum: shared own-screen-layer filter (Engine.screen_overlay), applied
                # to the detector AND the distant-figure review, so acquisition and the people
                # count see the same detections. A result already stale for this stream is not
                # shown to the shared filter at all (it would be discarded below anyway).
                overlay=getattr(self,'overlay',None)
                with self.condition:current=token==self.token
                if overlay is not None and current:
                    candidates,reviewed,info=overlay.filter(frame,stamp,token[0],candidates,checked.get('reviewed'))
                    checked=dict(checked,reviewed=reviewed,overlay=info)
                end=self.clock();next_at=start+max(.08 if candidates else .16,(end-start)*1.05)
                with self.condition:
                    # Token includes the perception epoch: work begun before a pause,
                    # source/selection/profile change is never published.
                    if token!=self.token or not 0<=end-stamp<FRESH_S:self.expired+=1;continue
                    self.seq+=1
                    self.result=dict(frame=frame,stamp=stamp,token=token,candidates=candidates,seq=self.seq,
                                     native=native,scale=scale,review=checked,ms=round((end-start)*1000,2))
                    self.completed+=1;self.error='';self.last_result_at=end;self.ms.append(round((end-start)*1000,2))
            except Exception as exc:
                with self.condition:
                    self.error=type(exc).__name__;self.errors+=1;self.error_at=self.clock()
                detector=None;next_at=self.clock()+1.
