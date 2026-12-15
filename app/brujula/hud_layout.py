"""Avatar HUD screen layouts, in one place (0.1.9, encargo de compactación).

Formats, signatures, complementary rows and heartbeats are unchanged; only
where the three panels are drawn changes. Normalized (x, y, w, h) ROIs:

* legacy  — 0.1.8 layout, upper-left stack (default for fixtures/tests).
* compact — lower band proposed by Briana for the 960x540 capture:
            touch (.01,.895,.28,.045), wing (.30,.895,.14,.045), grip (.01,.945,.43,.045).

A frame is decoded with ONE layout for all panels. The selector keeps the
active layout and switches only when the other layout yields a complete,
valid packet (signature + version + complementary rows) and the active one
yields none in that frame. A half packet is never accepted; data from two
layouts is never mixed in one frame. No device access.
"""

LAYOUTS = {
    'legacy': dict(touch=(.025, .05, .45, .10), wing=(.025, .165, .22, .06), grip=(.025, .235, .72, .075)),
    'compact': dict(touch=(.01, .895, .28, .045), wing=(.30, .895, .14, .045), grip=(.01, .945, .43, .045)),
}
DEFAULT = 'legacy'
PANELS = ('touch', 'wing', 'grip')
# Enabled only with the validated XYZ avatar deployment, before process start.
# Keeping this false preserves the current avatar's visual mask unchanged.
from pathlib import Path
XYZ_PANEL_ENABLED=(Path(__file__).resolve().parents[1]/'data/spatial_xyz_panel.enabled').is_file()


def roi(panel, layout=DEFAULT):
    return LAYOUTS[layout][panel]


def bands(layout=None, pad=.01):
    """Screen rectangles to exclude from camera-motion estimation.

    With a known active layout only its panels are excluded; unknown -> both.
    """
    names = [layout] if layout in LAYOUTS else list(LAYOUTS)
    out = []
    for name in names:
        for x, y, w, h in LAYOUTS[name].values():
            out.append((max(0., x - pad), max(0., y - pad), min(1., w + 2 * pad), min(1., h + 2 * pad)))
    # Pose is a separate always-fixed panel, not part of the three-panel
    # decoder selector. Its black/white cells must not seed a floor corridor.
    from .pose import ROI as pose_roi
    x, y, w, h = pose_roi
    out.append((max(0., x-pad), max(0., y-pad), min(1., w+2*pad), min(1., h+2*pad)))
    # 26803: the briana-space-visual/1 panel (fixed, above Pose) is ALWAYS excluded, like Pose: its
    # cells must never seed motion/corridor/floor, and a fixed band cannot be missed by callers that
    # cache bands at import (elevation.HUD_BANDS) or build masks once (explore_progress).
    x, y, w, h = SPACE_ROI
    out.append((max(0., x-pad), max(0., y-pad), min(1., w+2*pad), min(1., h+2*pad)))
    if XYZ_PANEL_ENABLED:
        from .spatial_memory.pose_xyz import ROI as xyz_roi
        x,y,w,h=xyz_roi
        out.append((max(0.,x-pad),max(0.,y-pad),min(1.,w+2*pad),min(1.,h+2*pad)))
    return tuple(out)


SPACE_ROI = (.55, .84, .44, .075)          # == space_visual.ROI (asserted by tests)


def other(layout):
    return 'compact' if layout == 'legacy' else 'legacy'


class LayoutSelector:
    """Choose the layout for a frame from complete decodes only.

    When the active layout decodes nothing (no HUD, menu over it, glitch) the
    alternative is probed on the first miss and then every PROBE_EVERY frames,
    so a frame without HUD does not pay a double decode inside the capture lock.
    """
    PROBE_EVERY = 4

    def __init__(self, layout=DEFAULT):
        self.active = layout; self.known = False; self.switches = 0; self.misses = 0

    def choose(self, frame, stamp, decoders):
        """decoders: {panel: callable(frame, stamp, roi) -> sample or None}.

        Returns (layout, {panel: sample or None}) — every sample from that layout.
        """
        first = {p: d(frame, stamp, roi(p, self.active)) for p, d in decoders.items()}
        if any(v is not None for v in first.values()):
            self.known = True; self.misses = 0
            return self.active, first
        self.misses += 1
        if self.misses != 1 and self.misses % self.PROBE_EVERY:
            return self.active, first
        alt = other(self.active)
        second = {p: d(frame, stamp, roi(p, alt)) for p, d in decoders.items()}
        if any(v is not None for v in second.values()):
            self.active = alt; self.known = True; self.switches += 1; self.misses = 0
            return alt, second
        return self.active, first
