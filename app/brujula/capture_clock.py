"""Convert WGC's QPC timestamp without treating delivery time as image time."""
import math

class FrameTimeUnavailable(ValueError):
    """Do not deliver this frame; a later original frame may be usable."""

def source_stamp(timespan, mono_before, qpc_now, mono_after, max_age=.4):
    values=(timespan,mono_before,qpc_now,mono_after,max_age)
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
        raise ValueError('Invalid capture clock')
    if type(timespan) is not int or timespan<=0 or not 0<=mono_after-mono_before<=.05:
        raise ValueError('Unbounded capture clock bracket')
    age=qpc_now-timespan/10_000_000
    if not 0<=age<=max_age:
        raise FrameTimeUnavailable('Future or stale WGC frame')
    # Python 3.11 Windows monotonic uses GetTickCount64, not QPC. Taking
    # the lower bracket deliberately makes age conservative, never fresher.
    return mono_before-age
