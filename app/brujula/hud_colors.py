"""Colour signature recognition under bounded world colour grading.

Only the eight fixed colour cells are classified here. Payload thresholds,
complements, version markers, CRC and freshness are checked by each decoder.
No pixel repair, location learning or predicted bits. Binary contrast may be
calibrated separately from a fixed, known header; never from payload guesses.
"""
import numpy as np

def signature_matches(observed, expected, tolerance=55):
    a=np.asarray(observed,dtype=float);b=np.asarray(expected,dtype=float)
    if a.shape!=(8,3) or b.shape!=(8,3):return False
    if not np.isfinite(a).all() or np.min(a)<0 or np.max(a)>255:return False
    if np.max(np.abs(a-b))<=tolerance:return True
    # Retain the ordered RGB primary/secondary pattern after colour grading.
    # Every intended bright channel must stay bright and separated from EVERY
    # intended dark channel; a washed-out/grey or swapped colour fails closed.
    for rgb,ref in zip(a,b):
        high=rgb[ref>127];low=rgb[ref<=127]
        if not len(high) or not len(low):return False
        separation=min(high)-max(low)
        # A dimmed but strongly separated primary survives the shrine's
        # grading. Dimmer colours need MORE channel separation, not less.
        if min(high)<165 or max(high)-min(high)>55 or separation<45:return False
        if min(high)<180 and separation<80:return False
    return True


def binary_reader(reference_cells, expected_bits, dark_limit=75, light_limit=185):
    """Bounded per-frame bloom calibration from the immutable header only.

    Clean headers retain the original thresholds. Lifted blacks are admitted
    only with >=90 levels separation and a >=40-level undecided band after a
    bounded row-variation allowances (32 dark, 40 light). Shrine flight recordings
    measured up to 30 levels of dark-row variation; the absolute 120 ceiling and
    >=40-level undecided band are unchanged. Each payload/complement cell is still
    decoded independently; all protocol checks remain the caller's job.
    """
    def strict(v):
        if np.max(v)<dark_limit:return False
        if np.min(v)>light_limit:return True
        return None
    a=np.asarray(reference_cells,dtype=float);b=np.asarray(expected_bits,dtype=bool)
    if (a.shape!=(len(b),3) or not np.isfinite(a).all()
            or np.min(a)<0 or np.max(a)>255 or min(b.sum(),(~b).sum())<2):
        return strict
    if all(strict(v)==bool(bit) for v,bit in zip(a,b)):return strict
    dark=float(a[~b].max());light=float(a[b].min())
    low=min(dark+32.,120.);high=min(max(light-40.,155.,low+40.),light_limit)
    if light-dark<90 or dark>=120 or high<155 or high-low<40:
        # Warm grading can offset RGB channels differently. Compare black and
        # white within EACH channel, never red-black against blue-white.
        # All three channels still need >=90 separation, <=120 dark ceiling,
        # >=155 white floor and >=40 undecided band. No inferred payload bits.
        dark_rgb=a[~b].max(axis=0);light_rgb=a[b].min(axis=0)
        low_rgb=np.minimum(dark_rgb+32.,120.)
        high_rgb=np.minimum(np.maximum.reduce([light_rgb-40.,np.full(3,155.),low_rgb+40.]),light_limit)
        if (np.any(light_rgb-dark_rgb<90) or np.any(dark_rgb>=120)
                or np.any(high_rgb-low_rgb<40)):return strict
        def per_channel(v):
            if np.all(v<low_rgb):return False
            if np.all(v>high_rgb):return True
            return None
        return per_channel
    def calibrated(v):
        if np.max(v)<low:return False
        if np.min(v)>high:return True
        return None
    return calibrated
