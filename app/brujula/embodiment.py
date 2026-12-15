"""Grounded first-person identity and compact, replaceable bodily context."""
import json
import time
from .touch import ZONES, LABELS

IDENTITY = 'Usa tu identidad local. Informa únicamente señales recientes y verificadas.'

from .touch_context import REACTION_STYLE
IDENTITY+='\n\nACTUACIÓN TÁCTIL\n'+REACTION_STYLE

def body_context(state, contacts=(), now=None):
    """0.1.12: formatter of the single dated report (brujula.body_report).

    The old version stamped the QUERY time as observation time and trusted
    snapshot flags of any age (a 120 s old contact was presented as current).
    """
    from .body_report import body_report, body_text
    return body_text(body_report(state, contacts, now))
