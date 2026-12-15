"""Observed target geometry and semantic events. 0.1.9 (first TargetBelief step).

Small, pure helpers extracted from the engine so appearance evidence (which
gallery reference matched) is kept separate from geometry evidence (what the
tracked box actually shows). A face or torso never sets walking distance.

`SemanticEvents` keeps a short, attributed list of what the body subsystem knows
(target confirmed/lost, contact, grip, takeoff requested/finished) for the
dialogue and the session log. Each entry states its evidence; a command sent is
never reported as a physical result.
"""
import time
from collections import deque

PARTIAL_ASPECT = 1.35      # same threshold the engine already uses for head-sized boxes
EDGE = .015


def body_geometry(box, shape):
    """'full_body', 'cropped', 'partial' (face/torso/close) or 'too_small'."""
    H, W = shape[:2]
    x, y, w, h = map(float, box[:4])
    if h < 24 or w < 8:
        return 'too_small'
    if h / max(1., w) < PARTIAL_ASPECT:
        return 'partial'
    if y <= H * EDGE or y + h >= H * (1 - EDGE):
        return 'cropped'
    return 'full_body'


def distance_usable(geometry):
    """Only a whole, uncropped body may set walking distance."""
    return geometry == 'full_body'


class SemanticEvents:
    """Bounded, attributed body events for dialogue/memory. No images, no claims of effect."""
    EVIDENCE = {
        'target_confirmed': 'prioridad visual por apariencia; no identifica a la persona',
        'target_lost': 'rastreo visual sin evidencia fresca',
        'takeoff_requested': 'orden enviada al mando; consultar medición Pose independiente para el efecto',
        'takeoff_finished': 'secuencia terminada; resultado físico desconocido',
        'takeoff_cancelled': 'secuencia cancelada por una condición de seguridad',
        'grip_started': 'indicador de agarre del avatar',
        'grip_released': 'indicador de agarre del avatar',
        'stop': 'parada local solicitada',
        'session_suspended': 'orden motora neutralizada por interrupción de captura; intención conservada',
        'session_resumed': 'sesión reanudada con capturas nuevas; movimiento físico no verificado',
        'explore_started': 'iniciativa aérea sin objetivo: orden emitida; consultar medición Pose independiente para el efecto',
        'explore_finished': 'episodio de exploración terminado; cambio de vista no confirmado salvo que se indique',
        'explore_cancelled': 'episodio de exploración cancelado por prioridad o condición; no se reanuda',
    }

    def __init__(self, maxlen=24):
        self.items = deque(maxlen=maxlen)
        self.last = {}

    def add(self, kind, detail='', now=None, min_interval=1.):
        now = time.time() if now is None else now
        key = (kind, detail)
        if now - self.last.get(key, -1e9) < min_interval:
            return None
        self.last[key] = now
        item = dict(kind=kind, detail=detail, time=now,
                    evidence=self.EVIDENCE.get(kind, 'evento interno'), result='unknown' if 'takeoff' in kind else None)
        self.items.append(item)
        return item

    def recent(self, now=None, window=60.):
        now = time.time() if now is None else now
        return [dict(i, age_s=round(now - i['time'], 1)) for i in self.items if 0 <= now - i['time'] <= window]
