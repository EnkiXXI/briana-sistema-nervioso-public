"""Voice capability only. No agent session, history, tools or chat requests."""
from .session_link import SessionLink, LinkError

class VoiceLink(SessionLink):
    bridge_script='voice_bridge.mjs'
    allowed=frozenset(('briana.voice.status','briana.voice.start','briana.voice.cancel','tts.speak'))
    def request(self,method,params=None):
        if method not in self.allowed:raise LinkError('El enlace de voz no admite conversaciones de agente')
        return super().request(method,params)
    def stream(self,*args,**kwargs):
        raise LinkError('La conversación se resuelve en la cabina')
    def abort(self,*args,**kwargs):
        raise LinkError('No existe un turno de agente que cancelar')
