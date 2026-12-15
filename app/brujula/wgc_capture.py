"""Opt-in Steam window capture; exact identity, original timestamps, no desktop fallback."""
import threading,time
from .capture_clock import source_stamp,FrameTimeUnavailable

class WindowCapture:
    def __init__(self,hwnd,identity,factory=None,clock=time.monotonic,qpc=time.perf_counter,sleeper=time.sleep,available=None):
        if factory is None:
            from windows_capture import WindowsCapture
            factory=WindowsCapture
        self.hwnd=hwnd;self.identity=identity;self.scope=identity(hwnd)
        if self.scope is None:raise RuntimeError('Capture target unavailable')
        self.clock=clock;self.qpc=qpc;self.cv=threading.Condition()
        self.available=available or (lambda _:True)
        self.latest=None;self.seq=0;self.consumed=0;self.last_tick=-1
        self.received=0;self.time_rejections=0;self.image_rejections=0;self.availability_rejections=0
        self.presentation_waits=0;self.presentation_wait_s=0.
        self.error=None;self.closed=False;self.control=None
        self.capture=factory(window_hwnd=hwnd,cursor_capture=False,draw_border=False,
                             secondary_window=False,minimum_update_interval=33)
        @self.capture.event
        def on_frame_arrived(frame,control):
            try:
                self.received+=1
                if self.closed or self.identity(self.hwnd)!=self.scope:
                    raise RuntimeError('Capture window identity changed')
                if not self.available(self.hwnd):
                    self.availability_rejections+=1
                    with self.cv:self.consumed=self.seq;self.latest=None
                    return
                arrived=self.clock()
                if frame.timespan<=self.last_tick:return  # never renew an old frame
                if not 100<=frame.width<=7680 or not 100<=frame.height<=4320:
                    raise RuntimeError('Invalid capture dimensions')
                buf=frame.frame_buffer
                if buf.shape[2]==4:
                    import cv2
                    image=cv2.cvtColor(buf,cv2.COLOR_BGRA2BGR)
                else:
                    image=buf[:,:,:3].copy()
                a=self.clock();p=self.qpc();b=self.clock()
                # WGC presentation stamps can briefly be ahead of QPC at arrival.
                # Never publish one until its original timestamp is nonfuture;
                # retain the earlier callback bound, not the later copy time.
                ahead=frame.timespan/10_000_000-p
                if 0<ahead<=.05:
                    self.presentation_waits+=1;self.presentation_wait_s+=ahead
                    sleeper(ahead)
                    a=self.clock();p=self.qpc();b=self.clock()
                stamp=min(arrived,source_stamp(frame.timespan,a,p,b))
                if image.shape!=(frame.height,frame.width,3) or image[::8,::8].std()<2:
                    self.image_rejections+=1
                    with self.cv:self.consumed=self.seq;self.latest=None
                    return  # loading/fade: no fresh image, but a later valid one may recover
                with self.cv:
                    if self.closed:return
                    if not self.available(self.hwnd):
                        self.availability_rejections+=1;self.consumed=self.seq;self.latest=None
                        return
                    self.last_tick=frame.timespan;self.seq+=1
                    self.latest=(image,stamp);self.cv.notify_all()
            except FrameTimeUnavailable:
                self.time_rejections+=1
                return  # no fresh-frame notification; read() still expires
            except Exception as exc:
                with self.cv:self.error=type(exc).__name__+': '+str(exc);self.cv.notify_all()
                control.stop()
        @self.capture.event
        def on_closed():
            with self.cv:self.closed=True;self.cv.notify_all()
        self.control=self.capture.start_free_threaded()

    def read(self,timeout=None):
        # Window capture startup may take longer; no cached frame is delivered
        # and the controller's independent freshness gate stays neutral.
        if timeout is None:timeout=2. if self.consumed==0 else .4
        deadline=self.clock()+timeout
        with self.cv:
            if not self.available(self.hwnd):
                self.consumed=self.seq;self.latest=None
                raise RuntimeError('WGC window temporarily unavailable')
            while self.seq==self.consumed and not self.error and not self.closed:
                left=deadline-self.clock()
                if left<=0:raise RuntimeError(f'No fresh WGC frame ({self.received} received, {self.time_rejections} clock rejects)')
                self.cv.wait(left)
            if self.error or self.closed:raise RuntimeError(self.error or 'WGC source closed')
            if self.identity(self.hwnd)!=self.scope:raise RuntimeError('Capture window identity changed')
            if not self.available(self.hwnd):
                self.consumed=self.seq;self.latest=None
                raise RuntimeError('WGC window temporarily unavailable')
            image,stamp=self.latest
            if not 0<=self.clock()-stamp<=.4:raise RuntimeError('WGC frame expired')
            self.consumed=self.seq
            return image,stamp

    def close(self):
        with self.cv:self.closed=True;self.latest=None;self.cv.notify_all()
        if self.control:self.control.stop()
