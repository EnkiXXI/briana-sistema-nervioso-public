"""Continuous ground exploration from fresh visual corridors, never a map.

Progress evidence can veto a stalled heading and suggest where to LOOK. It
cannot authorize translation; only the current centre corridor can do that.
No random movement and no elapsed-time permission to walk into unknown space.
"""
import math


class GroundExplorer:
    def __init__(self):self.reset()

    def reset(self):
        self.last=None;self.phase=None;self.phase_start=None;self.direction=1
        self.forward_s=0.;self.cycles=0;self.observe_until=0.
        self.scan_start=None;self.scan_sector=None;self.stuck_count=0;self.stuck_until=0.
        self.retry_started=0.

    def tick(self, now, scene, progress, *, blocked=False, speed=.5, camera=.65):
        stamp=(scene or {}).get('stamp')
        if type(stamp) not in (float,int) or not math.isfinite(stamp) or not 0<=now-stamp<.4:
            self.reset();return (0.,0.,0.),'observar','esperando corredor fresco'
        dt=min(.1,max(0.,now-self.last)) if self.last is not None else 0.
        self.last=now
        p=progress or {};ps=p.get('stamp')
        current=type(ps) in (int,float) and 0<=now-ps<.4
        stalled=bool(scene.get('stalled') or current and p.get('motion')=='stall')
        centre=scene.get('choice')==1 and not stalled and not blocked
        if now<self.observe_until:
            return (0.,0.,0.),'observar','observación breve al terminar tramo'
        if centre:
            self.scan_start=None;self.scan_sector=None;self.stuck_count=0;self.stuck_until=0.
            if self.phase!='caminar':self.forward_s=0.;self.phase_start=now
            self.phase='caminar';self.forward_s+=dt
            if self.forward_s>=8.:
                self.observe_until=now+.3;self.phase='observar';self.forward_s=0.
                return (0.,0.,0.),'observar','comprobando tras avance ordenado; distancia no inferida'
            return (min(.55,speed),0.,0.),'caminar','corredor central observado · detección activa'
        preferred=(p.get('next') or {}).get('turn') or (p.get('next') or {}).get('look_turn') if current else None
        if preferred not in (-1,1):preferred=scene.get('turn')
        if preferred not in (-1,1):preferred=self.direction
        if now<self.stuck_until:
            self.phase='observar activamente'
            # Keep acquisition alive during backoff. A short yaw pulse every
            # two seconds changes the view, then leaves settled frames. No
            # translation, pitch, flight permission or claim of a free path.
            elapsed=max(0.,now-self.retry_started)
            pulse=round(elapsed%2.,6)<.10
            return (0.,self.direction*camera if pulse else 0.,0.),self.phase,'sin ruta confirmada · observación activa, sin avanzar'
        sector=p.get('sector') if current else None
        if self.scan_start is None:
            self.scan_start=now;self.scan_sector=sector
        covered=(type(sector) is int and type(self.scan_sector) is int and abs(sector-self.scan_sector)>=8)
        if now-self.scan_start>=10. or covered:
            self.stuck_count+=1;self.stuck_until=now+min(40.,10.*2**min(2,self.stuck_count-1))
            self.retry_started=now
            self.scan_start=None;self.direction=-self.direction;self.phase='atascada'
            return (0.,0.,0.),'atascada','barrido agotado sin ruta · no avanzar a ciegas'
        if self.phase!='girar':
            self.phase='girar';self.phase_start=now;self.cycles+=1;self.direction=preferred
        elif now-self.phase_start>=3.:
            # Follow measured sector hints; otherwise continue this ONE bounded
            # sweep, rather than retracing the same three-second arc endlessly.
            hint=(p.get('next') or {}).get('look_turn') if current else None
            self.direction=hint if hint in (-1,1) else self.direction
            self.phase_start=now;self.cycles+=1
        pulse=(now-self.phase_start)%.45<.10
        reason=('obstáculo frontal medido' if blocked else 'avance sin progreso estimado' if stalled
                else 'suelo sin corredor central confirmado')
        return (0.,self.direction*camera if pulse else 0.,0.),'girar',reason+' · buscando otro encuadre'
