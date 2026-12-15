"""Perception recovery under an existing native owner, never motor authority.

Native flight intentionally keeps Engine.enabled=False (the ground pilot must
not own the body). That must not disable recovery of the already selected visual
reference. An idle/paused/stale owner never requests perception recovery here.
"""
import math

def recovery_requested(engine, now, *, lost, has_reference):
    if not lost or not has_reference or engine.target_origin != 'manual':
        return False
    if not getattr(engine, 'native_body_permission', False):
        return False
    flight = getattr(engine, 'native_flight', None)
    if (flight is not None and flight.active and flight.mode in ('follow', 'look')
            and isinstance(flight.row, dict)
            and flight.row.get('token') == (engine.source, engine.generation)):
        return True
    pending = getattr(getattr(engine, 'native_control', None), 'intent', None)
    if not isinstance(pending, dict):
        return False
    deadline = pending.get('deadline')
    return bool(pending.get('mode') in ('follow', 'approach', 'look')
        and pending.get('revision') == engine.selection_revision
        and type(deadline) in (int, float) and math.isfinite(deadline)
        and 0 <= deadline-now <= 5)
