"""Reject ordinary ownership changes before they silently cancel sustained flight."""

def require_ground(e,operation):
    if getattr(getattr(e,'native_flight',None),'active',False):
        raise ValueError('Vuelo activo: '+operation+' no lo sustituye. Usa flight forward/look/hold/descend, o pausa explícita para detenerlo.')
