"""GFN passive appearance recording, isolated from Steam and all motor authority.

Recognition/consolidation by resemblance abstains until actual streaming evidence
validates thresholds. Recording independent episodes is not recognition of a person.
"""
from .appearance_memory import AppearanceMemory
from .capture_context import finite,FRAME_TTL


class IsolatedAppearanceMemory(AppearanceMemory):
    route='vrchat'
    def __init__(self,path,**kwargs):
        self.retained_other_route=[]
        super().__init__(path,**kwargs)

    def _load(self):
        super()._load()
        def belongs(p):
            provenance=p.get('provenance')
            origin=provenance.get('source') if isinstance(provenance,dict) else None
            return origin==self.route or (self.route=='vrchat' and origin is None)
        self.retained_other_route=[p for p in self.profiles if not belongs(p)]
        self.profiles=[p for p in self.profiles if belongs(p)]
        if self.retained_other_route:self.load_error='otra ruta excluida de comparación; originales preservados también al guardar'

    def save(self):
        # A routing filter is never a deletion/migration. The base writer persists
        # all untouched excluded records too, without exposing them to recognition.
        active=self.profiles
        try:
            self.profiles=active+self.retained_other_route
            super().save()
        finally:self.profiles=active


class GfnAppearanceMemory(IsolatedAppearanceMemory):
    route='gfn'
    def __init__(self,path,**kwargs):
        self.capture_key=None;self.last_frame_id=None;self.last_frame_stamp=None
        self.observed_frame_id=None;self.segment_since=None
        super().__init__(path,**kwargs)

    def accept_frame(self,flow,stamp,fid,shape,now):
        good=bool(flow.get('frame_fresh') and flow.get('frame_bound') and flow.get('flow_epoch')
                  and finite(stamp) and finite(now) and 0<=now-stamp<=FRAME_TTL)
        if self.last_frame_stamp is not None and stamp is not None and stamp<self.last_frame_stamp:good=False
        key=(flow.get('flow_epoch'),flow.get('capture_segment'),flow.get('pose_segment'),tuple(shape)) if good else None
        if not good or key!=self.capture_key:self.end('flujo/tramo/resolución de captura cambió o caducó')
        self.capture_key=key
        self.last_frame_id=fid;self.last_frame_stamp=stamp
        self.segment_since=flow.get('segment_since')

    def scope(self,gen,selection,owner):
        return (gen,selection,owner,self.capture_key) if self.capture_key is not None else None

    def begin(self,scope,frame,box,stamp,reference,part_reference,world_known=False,source=None):
        if (source!='gfn' or scope is None or self.capture_key is None or not finite(stamp) or not finite(self.segment_since)
                or not self.segment_since<=stamp<=self.last_frame_stamp):
            self.end('inicio sin prueba de captura vigente');return
        return super().begin(scope,frame,box,stamp,reference,part_reference,world_known=False,source='gfn')

    def observe(self,scope,frame,box,candidates,stamp,corroborated):
        if self.capture_key is None or self.observed_frame_id==self.last_frame_id:return None
        if stamp!=self.last_frame_stamp or not 0<=self.clock()-stamp<=FRAME_TTL:
            self.end('fotograma de apariencia caducado o no vinculado');return None
        self.observed_frame_id=self.last_frame_id
        return super().observe(scope,frame,box,candidates,stamp,corroborated)

    def _best(self,ref,parts):
        # No cross-episode consolidation by an unvalidated stream threshold.
        return None

    def recognize(self,frame,box,candidates):
        return None,'abstención: umbral de parecido no validado en el servicio GFN'

    def status(self):
        return dict(super().status(),route='gfn',threshold_validated=False,recognition='abstain',
                    note='episodios de apariencia anónima de esta ruta; no identidad ni reconocimiento certificado')


def open_memory(root,source):
    """One filename selector. Steam file/schema and algorithms stay unchanged."""
    if source=='vrchat':return IsolatedAppearanceMemory(root/'data/appearance_memory.json')
    if source=='gfn':return GfnAppearanceMemory(root/'data/appearance_memory_gfn.json')
    return None


def scope_for(memory,gen,selection,owner,world):
    return memory.scope(gen,selection,owner) if isinstance(memory,GfnAppearanceMemory) else (gen,selection,owner,world)
