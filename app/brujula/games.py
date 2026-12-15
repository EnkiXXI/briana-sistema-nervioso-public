"""Optional game layer; original Pilot mathematics and DS4 driver remain intact."""
import collections, math, random
from .control import Pilot

PHRASES={
 'chase':[
 'Corre, que hoy la dragona viene con ganas.', 'Te veo. Ese plan de fuga necesita revisión.',
 'Más rápido, que todavía estoy calentando.', 'Tú corres, yo tomo nota de tus errores tácticos.',
 'Prometo perseguirte con una ironía razonable.', 'Mi paciencia tiene alas; tu ventaja, no tantas.',
 'Esa curva fue elegante. Casi convincente.', 'Voy por ti. Luego discutimos la metodología.',
 'No mires atrás; bueno, un poquito sí.', 'Sigue corriendo, que esta historia mejora.',
 'La hipótesis de que escaparías está perdiendo evidencia.', 'Qué velocidad. Qué optimismo.'],
 'caught':[
 '¡Te atrapé! La evidencia está peligrosamente cerca.', '¡Pillado! Otra victoria para la dragona.',
 '¡Aquí te tengo! Tu fuga queda rechazada por revisión de pares.', '¡Te alcancé! Te concedo la revancha.',
 '¡Captura confirmada! Se aceptan excusas creativas.', '¡Te tengo! No era una amenaza, era una predicción.',
 '¡Atrapado! Te faltó presupuesto para el turbo.', '¡Llegué! Tú dirás que era parte de tu plan.',
 '¡Pillado! Buena carrera, mala distancia de seguridad.', '¡Te atrapé! Mi ego agradece tu colaboración.',
 '¡Aquí estás! La dragona cobra en carcajadas.', '¡Te alcancé! Siguiente ronda cuando quieras.'],
 'escape':[
 '¡No me atrapas! Esa es mi tesis provisional.', 'Grr… tendrás que esforzarte un poquito más.',
 '¡Por aquí no! La dragona cambió de opinión.', 'Tu plan necesita alas. Y una revisión.',
 '¡Todavía no! Mi dignidad sigue en movimiento.', 'Qué cerca. Qué incómodo para mi ego.',
 '¡Ni lo sueñes! Aunque admito que vienes rápido.', 'Estoy haciendo ciencia: comprobando tus reflejos.',
 '¡Uy! Casi me conviertes en una anécdota.', 'La fuga es un arte. Yo estoy improvisando.',
 '¡No tan rápido! Bueno, precisamente ese es el problema.', 'Grr… la revancha aún está negociándose.']}

class PhraseDeck:
    def __init__(self,rng=None):self.rng=rng or random.Random();self.decks={};self.last=None
    def next(self,kind):
        deck=self.decks.setdefault(kind,[])
        if not deck:
            deck.extend(PHRASES[kind]);self.rng.shuffle(deck)
            if deck[-1]==self.last:deck[0],deck[-1]=deck[-1],deck[0]
        self.last=deck.pop();return self.last

class GamePilot(Pilot):
    def __init__(self):
        super().__init__();self.events=collections.deque(maxlen=8);self.deck=PhraseDeck()
        self.voice_at=-100.;self.caught=False;self.close_since=None;self.escape_until=0.;self.escape_rest=0.;self.previous_box=None
    def reset(self):
        super().reset();self.close_since=None;self.escape_until=0.;self.escape_rest=0.;self.previous_box=None;self.caught=False
        if hasattr(self,'events'):self.events.clear()
    def emit(self,kind,now):
        if now-self.voice_at<8:return
        self.voice_at=now;self.events.append({'kind':kind,'text':self.deck.next(kind),'stamp':now})
    def tick(self,obs,now,enabled=True):
        mode=self.mode
        if mode not in ('Conversar','Perseguir · juego','Huir · experimental'):return super().tick(obs,now,enabled)
        self.mode='Mirar' if mode in ('Conversar','Huir · experimental') else 'Seguir'
        try:axes=super().tick(obs,now,enabled)
        finally:self.mode=mode
        valid=(enabled and obs is not None and self.last_seen==obs.stamp and 0<=now-obs.stamp<.2 and obs.confidence>=.75)
        if mode=='Conversar':return axes
        if not valid:
            self.close_since=None;self.escape_until=0.;self.previous_box=None
            return self.neutral('Juego en pausa · objetivo no confirmado')
        ratio=obs.box[3]/obs.height/max(.1,self.target_height)
        if mode=='Perseguir · juego':
            if ratio<.75:self.caught=False;self.close_since=None
            if self.arrived and abs(self.error_xy[0])<.12:
                if self.close_since is None:self.close_since=now
                if now-self.close_since>=.4 and not self.caught:
                    self.caught=True;self.emit('caught',now)
            else:self.close_since=None
            if not self.arrived and not self.caught and ratio<.8:self.emit('chase',now)
            return axes
        # Escape uses short observed retreats; never runs off-screen on a guessed route.
        box=obs.box;motion=False
        if self.previous_box:
            old=self.previous_box
            motion=(abs((box[0]+box[2]/2)-(old[0]+old[2]/2))/obs.width>.003 or box[3]>old[3]*1.005)
        self.previous_box=box
        if motion and ratio>.55 and now>=self.escape_rest:
            self.escape_until=now+.30;self.escape_rest=now+.75;self.emit('escape',now)
        if now<self.escape_until:
            yaw=math.copysign(self.camera_floor,-self.error_xy[0]) if abs(self.error_xy[0])>.08 else 0.
            self.axes=(-min(.55,self.speed),yaw,0.);self.state='Huida · evasión breve observada';self.jump=False
        else:self.axes=(0.,axes[1],axes[2]);self.state='Huida · observando al perseguidor'
        return self.axes
