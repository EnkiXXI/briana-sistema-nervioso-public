"""One versioned public identity for turns, Live and MCP. No private archive loading."""
import hashlib
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).with_name('identity')
IDENTITY_VERSION = 'briana-continuity-2.3'
STOP = set('que quien como donde cuando porque para con por del las los una uno unos unas esta este esto eso esa ese soy eres somos fue fui ser son hay tengo tiene recuerdo recuerdas acuerdas dime sobre entre todos todo nuestra nuestro hola briana companion'.split())
STOP.update('sabes saber verdad toda todas nuestros nuestras charla conversacion hablamos hablar puedes puedo quiero quieres ahora entonces tambien pero algo algun alguna seria seria hemos hemos hemos tuyo tuya mismos mismo misma mis tus sus desde hasta cual cuales quienes tienes tener hace hacer lo nos ustedes usted ella ellos ellas vamos paso ocurrido'.split())

def terms(text):
    clean = ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(c))
    return set(re.findall(r'\w{3,}', clean)) - STOP

def relevance(text, query_terms):
    return len(terms(text) & query_terms)

@lru_cache(maxsize=1)
def pack():
    soul = (ROOT/'SOUL.md').read_text(encoding='utf8')
    raw = (ROOT/'biography.json').read_bytes()
    cards = json.loads(raw)['episodes']
    digest = hashlib.sha256(soul.encode()+raw).hexdigest()
    return soul, cards, digest

def identity_status():
    _, cards, digest = pack()
    cabina={}
    if (ROOT/'continuity_seed.json').exists():
        raw=(ROOT/'continuity_seed.json').read_bytes();own=json.loads(raw)
        cabina={'version':own['version'],'profiles':len(own['profiles']),
                'episodes':len(cards)+len(own['episodes']),
                'sha256':hashlib.sha256((ROOT/'CABINA.md').read_bytes()+raw).hexdigest()}
    return {'version':IDENTITY_VERSION,'sha256':digest,'public_episodes':len(cards),
            'scope':'reviewed public biography; not complete private memory','cabina':cabina}

def core(channel='voice'):
    soul, _, digest = pack()
    capability = ('Dispones únicamente de las herramientas MCP anunciadas en esta conexión. '
                  'Verifica permisos, estado y recibos; este contexto no ejecuta acciones ni autoriza otras herramientas.'
                  if channel == 'mcp' else
                  'Este canal de voz no ejecuta herramientas motoras libres. Los modos autorizados sí controlan mi cuerpo; '
                  'no afirmes ejecutar una orden nueva por haberla pronunciado.')
    return soul+'\nVersión compartida: '+IDENTITY_VERSION+' / '+digest[:16]+'\nCAPACIDADES DE ESTE CANAL: '+capability

# Whole-token, explicit historical STT variants; never substring matching or
# a claim that the person speaking now has been identified.
ALIASES=()

def expanded_terms(query):
    result=terms(query)
    for group in ALIASES:
        if result.intersection(group):result.update(group)
    return result

def episodes(query):
    query_terms = expanded_terms(query)
    if not query_terms:return []
    def score(r):
        # Topics and lessons are retrievable even when not listed as keywords.
        keywords=relevance(r.get('keywords',''),query_terms)
        body=relevance(' '.join(str(r.get(k,'')) for k in ('text','lesson','place')),query_terms)
        person=relevance(' '.join(r.get('people',[])),query_terms)
        return 4*keywords+body+8*person
    ranked=sorted(pack()[1],key=lambda r:(score(r),r.get('priority',0)),reverse=True)
    return [dict(r,kind='reviewed-historical-episode',not_current=True) for r in ranked if score(r)>0][:6]
