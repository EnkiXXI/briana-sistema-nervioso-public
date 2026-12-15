"""Turn-selected configuration, separate from sensors/history; no devices or endpoints."""
import re
from . import VERSION
from .language_profiles import PROFILES
from .providers import GOOGLE_VOICES, OPENAI_VOICES

MODELS={(provider,model) for _,provider,model,_ in PROFILES.values()}
EFFORTS={'auto','low','medium','high','xhigh','none','minimal'}
MICROSOFT=re.compile(r'es-[A-Z]{2}-[A-Za-z]{1,40}Neural\Z')
NOTE=('Selección local capturada para este turno, no percepción sensorial ni recuerdo. '
      'La versión corresponde al código cargado. Modelo de conversación y voz son independientes; '
      'una voz seleccionada o habilitada no prueba reproducción ni que alguien la oyera. '
      'No concede movimiento, identidad de hablantes ni permisos.')

def snapshot(config=None):
    out={'esquema':'sistema_del_turno/1','versión':VERSION,'procedencia':'configuración local del turno',
         'selección_disponible':config is not None,'nota':NOTE}
    if config is None:return out
    provider=getattr(config,'provider',None);model=getattr(config,'model',None)
    vp=getattr(config,'voice_provider',None);voice=getattr(config,'voice',None)
    provider=provider if provider in {'Codex','Gemini','Grok','OpenAI','Compatible'} else 'no validado'
    model=model if (provider,model) in MODELS else 'no validado'
    vp=vp if vp in {'Microsoft','Gemini','Grok','OpenAI'} else 'no validado'
    valid_voice=(isinstance(voice,str) and (
        (vp=='Microsoft' and MICROSOFT.fullmatch(voice)) or
        (vp=='Gemini' and voice in GOOGLE_VOICES) or
        (vp=='Grok' and voice in {'ara','eve','rex','sal','leo'}) or
        (vp=='OpenAI' and voice in OPENAI_VOICES)))
    out['conversación']={'proveedor':provider,'modelo':model,
                        'razonamiento':getattr(config,'reasoning',None) if getattr(config,'reasoning',None) in EFFORTS else 'no validado'}
    out['voz']={'proveedor':vp,'id':voice if valid_voice else 'no validado',
                'habilitada_en_configuración':getattr(config,'speak',None) is True}
    return out
