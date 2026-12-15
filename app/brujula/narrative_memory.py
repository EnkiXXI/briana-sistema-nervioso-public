"""Attributed social recall, locally indexed. No agent, network or identity recognition."""
import json,math,re,time,unicodedata
from pathlib import Path
from functools import lru_cache
from .persona import pack,terms,relevance,expanded_terms
from .continuity import _query_excerpt

SEED=Path(__file__).with_name('identity')/'continuity_seed.json'
def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFKD',text.casefold()) if not unicodedata.combining(c))
def contains(text,name):
    return bool(re.search(r'(?<!\w)'+re.escape(normalized(name))+r'(?!\w)',normalized(text)))
@lru_cache(maxsize=1)
def seed():return json.loads(SEED.read_text(encoding='utf8'))

def mentioned(text,possible=False):
    result=[]
    for p in seed()['profiles']:
        aliases=[p['name']]+p['aliases']
        exact=any(contains(text,a) for a in aliases)
        uncertain=possible and any(contains(text,a) for a in p.get('possible_aliases',[]))
        if exact or uncertain:result.append((p,not exact))
    return result

def declarations(text):
    # Only an attributed introduction, never biometric identity or authority.
    # Keep the latest correction; do not attach everything said in a room to it.
    result=[]
    pattern=r'\b(?:(?i:me llamo|mi nombre es)\s+([\wáéíóúñ-]{2,25})|(?i:soy)\s+([A-ZÁÉÍÓÚÑ][\wáéíóúñ-]{1,24}(?:\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ-]{1,24})?))'
    for m in re.finditer(pattern,text):
        if re.search(r'\bno\s*$',text[max(0,m.start()-5):m.start()],re.I):continue
        name=m.group(1) or m.group(2)
        if normalized(name) in ('una','un','yo','briana','cristiano','creyente'):continue
        found=mentioned(name)
        result.append((found[0][0]['id'],found[0][0]['name']) if len(found)==1 else ('declared:'+normalized(name),name))
    return result[-3:]

class SocialIndex:
    def __init__(self,memory):
        self.memory=memory
        with memory.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS cabina_people_mentions(
              event_id INTEGER NOT NULL, entity TEXT NOT NULL, name TEXT NOT NULL,
              kind TEXT NOT NULL, PRIMARY KEY(event_id,entity,kind));
              CREATE INDEX IF NOT EXISTS cabina_people_lookup ON cabina_people_mentions(entity,event_id);
              CREATE TABLE IF NOT EXISTS cabina_social_index_version(version TEXT PRIMARY KEY, through_id INTEGER);''')
            old=db.execute('SELECT through_id FROM cabina_social_index_version WHERE version=?',('3.0',)).fetchone()
            rows=db.execute("SELECT * FROM events WHERE id>? ORDER BY id",(old[0] if old else 0,)).fetchall()
            for r in rows:self._index(db,dict(r))
    @staticmethod
    def _index(db,row):
        if row['role']=='user' and row['source'] in ('cabina-world','cabina-private_pc'):
            entries=[(p['id'],p['name'],'mentioned') for p,_ in mentioned(row['text'])]
            entries += [(key,name,'declared') for key,name in declarations(row['text'])]
            for key,name,kind in entries:
                db.execute('INSERT OR IGNORE INTO cabina_people_mentions VALUES(?,?,?,?)',(row['id'],key,name,kind))
        db.execute('INSERT INTO cabina_social_index_version VALUES(?,?) ON CONFLICT(version) DO UPDATE SET through_id=max(through_id,excluded.through_id)',('3.0',row['id']))
    def update(self):
        with self.memory.connect() as db:
            old=db.execute('SELECT through_id FROM cabina_social_index_version WHERE version=?',('3.0',)).fetchone()
            for r in db.execute('SELECT * FROM events WHERE id>? ORDER BY id',(old[0] if old else 0,)).fetchall():self._index(db,dict(r))
    def recall(self,sid,query,scope):
        condition="e.source='cabina-world'" if scope=='world' else "e.source IN ('cabina-world','cabina-private_pc')"
        with self.memory.connect() as db:
            anchors=[dict(r) for r in db.execute(f'''SELECT e.id,e.stamp,e.text,e.source,m.name,m.entity
              FROM cabina_people_mentions m JOIN events e ON e.id=m.event_id
              WHERE e.session=? AND m.kind='declared' AND {condition}
              ORDER BY e.id DESC LIMIT 3''',(sid,))]
            # Do not assume an introduction remains the speaker indefinitely.
            anchors=[r for r in anchors if time.time()-r['stamp']<600]
            requested=[p['id'] for p,_ in mentioned(query,possible=False)]
            known=db.execute(f'''SELECT m.entity,m.name,max(e.id) FROM cabina_people_mentions m
              JOIN events e ON e.id=m.event_id WHERE {condition} GROUP BY m.entity,m.name ORDER BY max(e.id) DESC LIMIT 1500''').fetchall()
            for row in known:
                if row['entity'] not in requested and contains(query,row['name']):requested.append(row['entity'])
            if not requested and any(contains(query,x) for x in ('recuerdas','conoces','acuerdas','quién soy')):
                requested=[r['entity'] for r in anchors[:1]]
            claims=[]
            for entity in requested[:2]:
                claims.extend(dict(r) for r in db.execute(f'''SELECT e.id,e.stamp,e.text,e.source,m.name,m.kind
                  FROM cabina_people_mentions m JOIN events e ON e.id=m.event_id
                  WHERE m.entity=? AND {condition} GROUP BY e.id ORDER BY e.id DESC LIMIT 3''',(entity,)))
        return {'introductions':[{**r,'text':r['text'][:420],'identity':'self-reported, unverified'} for r in anchors],
                'person_claims':[{**r,'text':r['text'][:500],'evidence':'original user claim, not verified biography'} for r in claims],
                'entities':requested}

def historical(query,scope='world',entity_ids=()):
    def citation(source):
        # Public voice does not need local filenames (some originals mix public
        # scenes and intimate conversations). Full provenance stays on disk.
        if not isinstance(source,dict):return {'kind':'reviewed historical source'}
        return {'ref':str(source.get('sha256',''))[:16],'span':source.get('span',source.get('lines'))}
    matched=mentioned(query,possible=True)
    for p in seed()['profiles']:
        if p['id'] in entity_ids and all(p['id']!=a['id'] for a,_ in matched):matched.append((p,False))
    profiles=[];linked=set()
    for p,uncertain in matched[:3]:
        if scope=='world' and p['privacy']!='public-reviewed':continue
        linked.update(p['episodes'])
        profiles.append({'name':p['name'],'text':p['text'],'sources':[citation(s) for s in p['sources']],
                         'match':'possible STT alias; do not identify speaker' if uncertain else 'name mentioned, not speaker recognition'})
    qt=expanded_terms(query)
    def score(c):
        return (100 if c['id'] in linked else 0)+4*relevance(c.get('keywords',''),qt)+relevance(c['text'],qt)+c.get('priority',0)*.01
    cards=pack()[1]+seed()['episodes']
    cards=[c for c in cards if (scope!='world' or c.get('privacy')=='public-reviewed') and score(c)>=1]
    cards.sort(key=score,reverse=True)
    selected=[{'id':c['id'],'text':c['text'][:750],'source':citation(c.get('source')),
               'evidence':c.get('evidence'),'not_current':True} for c in cards[:4]]
    return profiles,selected

def current_body(state,contacts=(),now=None):
    now=time.time() if now is None else now
    # 0.1.12: freshness and per-field TTLs come from the single pure report;
    # only the private body catalog is added here.
    from .body_report import body_report
    report=body_report(state,contacts,now)
    fresh=report['en_directo']
    body={'live':fresh,'catalog':seed()['body'],'current_outfit':'unknown','current_wing_finish':'unknown',
          'image_attached':False,'actor_identity':'unknown','report':report}
    if not fresh:return body
    # Every compatible field below is DERIVED from the common report; nothing
    # re-reads the raw state, so no side path can rejuvenate or contradict it.
    gaze=report.get('mirada');owner=report.get('dueño_de_la_orden');ascent=report.get('ascenso_visual')
    body.update(movement_enabled=report['movimiento_habilitado'],motor_state=report['acción_motora'],
        motor_command=report['orden_motora_actual'],spatial=report.get('relación_espacial'),
        contact_zones=report['zonas_activas'],
        contact_signal_fresh=report['tacto_vigente'],
        wings=dict(report['alas'],fresh=True) if 'alas' in report else {'fresh':False},
        grip=dict(report['agarre'],fresh=True) if 'agarre' in report else {'fresh':False},
        recent_contacts=recent_contacts(report),
        # 0.1.9: what the body subsystem knows, each with its evidence. A sent
        # command is never a physical result ('result': 'unknown').
        recent_body_events=report.get('eventos_corporales',[]),
        gaze=({'face':gaze['rostro'],'eyes_visible':gaze['ojos_visibles'],
               'evidence':'centro ocular aproximado de las referencias del avatar de Companion; no es ver a la persona ni su pupila'}
              if gaze else {}),
        visual_ascent={'status':ascent['estado'],'effect_verified':False} if ascent else {},
        # 0.1.11: who owned the last packet sent; an order, never a verified movement.
        motion_owner=({'owner':owner['dueño'],'kind':owner['tipo'],'reason':owner['motivo'],'effect':owner['efecto']}
                      if owner else {}),
        command_episodes=report['episodios_de_mando'],why_order_ceased=report['por_qué_cesó_la_orden'],
        reflex_soft_paused=bool(report.get('reflejos_en_pausa_suave')))
    return body

def recent_contacts(report,limit=8.):
    """Short-window contacts for prompts, taken only from the common report."""
    return [c for c in report.get('contactos_recientes',[]) if c['hace_s']<limit][-3:]

def avatar_signals(engine,now):
    result={}
    for field,attribute in [('wings','wing_flight'),('grip','hand_hold')]:
        control=getattr(engine,attribute,None)
        valid=bool(control and control.fresh(now))
        data={'fresh':valid}
        # 0.1.12: real ages of the HUD sample and of its heartbeat flip, so a
        # later consumer adds the summary age instead of trusting 'fresh'.
        for key,attr in (('age_s','stamp'),('heartbeat_age_s','flip_stamp')):
            stamp=getattr(control,attr,None) if control else None
            if type(stamp) in (int,float) and stamp and math.isfinite(stamp) and stamp<=now:data[key]=round(now-stamp,3)
        if valid:
            s=control.sample
            keys=('mode','armed','prepared','grounded') if field=='wings' else ('enabled','left','right','armed','prepared','grounded')
            data.update({k:getattr(s,k) for k in keys})
            data['evidence']='current avatar HUD; animation/command state, not measured displacement'
        result[field]=data
    return result
