"""Decode the experimental local-only, single-float ray snapshot.

VRCRaycast MUST use SnapToEnd. The sender copies Ratio into a different
phase band every sample. End-of-range is unknown, including an exact-max hit.
No geometry is inferred from absent packets or from separate native fields.
"""
import math

def decode_packet(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    scaled=float(value)*16
    if not 0<=scaled<16:
        return None
    phase=math.floor(scaled);fraction=scaled-phase
    if not .1-2e-6<=fraction<=.9+2e-6:
        return None
    ratio=max(0.,min(1.,(fraction-.1)/.8))
    return dict(frame=phase,ratio=ratio,hit=True if ratio<1.-1e-5 else None)
