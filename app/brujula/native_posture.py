"""Reviewed semantic OSC recipes; no arbitrary addresses or sensor writes.

Routes through the SAME process-bound driver. Menu/action codes come from
GoGo 1.8.6 menus; required inputs checked against the currently loaded avatar.
"""
import json,os,re,struct,time
from pathlib import Path

POSES={'stand':255,'sit':253,'sit_side':252,'sit_crossed':251,'sit_knees':249,
       'lie':240,'lie_side':241,'lie_back':242,'lie_front':243,
       'floor':247,'floor_side':246,'floor_relax':245,
       'wave':1,'clap':2,'point':3,'cheer':4,'dance':5,'backflip':6,'sad':7}
CATALOG={k:dict(code=v,family='posture' if v>=210 else 'gesture') for k,v in POSES.items()}
POSES.update({'pose_'+str(code):code for code in range(210,254)})
CATALOG.update({k:dict(code=v,family='GoGo pose; numbered variant, observe result') for k,v in POSES.items() if k.startswith('pose_')})


def recipe(name,variant=None):
    if name=='prepare_flight':
        return [('Briana/WingsMode',3,'Int'),('Go/VRCEmote',123,'Int')]
    if name=='fold_wings':return [('Briana/WingsMode',1,'Int')]
    if name=='spread_wings':return [('Briana/WingsMode',2,'Int')]
    if name=='flap_wings':return [('Briana/WingsMode',3,'Int')]
    if name not in POSES:raise ValueError('Postura desconocida; consulta catalog')
    out=[]
    if variant is not None:
        if type(variant) not in (int,float) or not 0<=variant<=1:raise ValueError('Variante radial fuera de rango')
        out.append(('Go/PoseRadial',float(variant),'Float'))
    return out+[('Go/VRCEmote',POSES[name],'Int')]


def manifest(binding):
    import psutil
    p=psutil.Process(binding['pid']);args=p.cmdline()
    if p.create_time()!=binding['birth']:raise ValueError('El proceso cambió')
    if '-logFile' not in args:raise ValueError('Falta log propio de la instancia')
    path=Path(args[args.index('-logFile')+1])
    if path.stat().st_mtime<binding['birth']:raise ValueError('Log anterior al proceso')
    with path.open('rb') as f:
        f.seek(max(0,path.stat().st_size-2_000_000));text=f.read().decode('utf8',errors='replace')
    auth=re.findall(r'User Authenticated:\s*(.*?)\s*\((usr_[a-f0-9-]+)\)',text)
    if not auth:raise ValueError('Cuenta local no confirmada')
    local,user=auth[-1]
    from .native_voice import load
    if local!=load()['local_name']:raise ValueError('No es mi cuenta local')
    names=re.findall(r'Switching '+re.escape(local)+r' to avatar (.+)',text)
    if not names:raise ValueError('Avatar actual desconocido')
    name=names[-1].strip()
    base=Path(os.environ['LOCALAPPDATA']).parent/'LocalLow/VRChat/VRChat/OSC'/user/'Avatars'
    found=[]
    for path in base.glob('*.json'):
        try:d=json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):continue
        if d.get('name')==name:found.append(d)
    if len(found)!=1:raise ValueError('Contrato OSC del avatar actual ambiguo o ausente')
    return {p['name']:p.get('input') for p in found[0].get('parameters',[])}


def validate_recipe(name,variant,inputs):
    rows=recipe(name,variant)
    for key,value,kind in rows:
        p=inputs.get(key) or {}
        if p.get('address')!='/avatar/parameters/'+key or p.get('type')!=kind:
            raise ValueError('El avatar cargado no confirma el control '+key)
    return rows


def packet(name,value,kind):
    def string(s):
        b=s.encode()+b'\0';return b+b'\0'*((-len(b))%4)
    if kind not in ('Int','Float'):raise ValueError('Tipo de postura no admitido')
    return string('/avatar/parameters/'+name)+string(',i' if kind=='Int' else ',f')+struct.pack('>i' if kind=='Int' else '>f',value)


class PostureRequests:
    def __init__(self):self.rows={};self.pending=None;self.active=None
    def cancel(self,now):
        if self.pending:
            self.rows[self.pending]['state']='cancelled';self.pending=None
    def submit(self,args,now,token):
        key=args['request_id']
        if key in self.rows:
            if self.rows[key]['request']!=args:raise ValueError('ID usado para otra postura')
            return dict(self.rows[key],replayed_receipt=True)
        if self.pending:raise ValueError('Postura pendiente; consulta status')
        recipe(args['pose'],args.get('variant'))
        row=dict(request_id=key,request=dict(args),state='pending',deadline=now+2.,token=token,
            effect_verified=False)
        self.rows[key]=row;self.pending=key
        while len(self.rows)>128:self.rows.pop(next(iter(self.rows)))
        return dict(row)
    def tick(self,e,now,guard,permission,token):
        if not self.pending:return
        row=self.rows[self.pending]
        if not guard or not permission or now>=row['deadline'] or token!=row['token']:
            row['state']='cancelled';self.pending=None;return
        result=e.driver_status.get('posture_receipt') or {}
        if result.get('request_id')==self.pending:
            row.update(result);self.pending=None;return
        if row.get('sent'):return
        if e.pipe:
            e.pipe.send(dict(kind='posture',request_id=self.pending,pose=row['request']['pose'],
                variant=row['request'].get('variant'),stamp=now,until=row['deadline'],
                evidence=e.frame_stamp,ui=e.ui_stamp))
            row['sent']=True;row['state']='sent'
    def status(self):return dict(pending=self.pending,receipts=[dict(r) for r in list(self.rows.values())[-8:]])
