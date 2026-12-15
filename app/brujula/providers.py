"""Explicit provider contracts; a /models list alone is not a capability API."""
import base64, io, json, re, wave
from dataclasses import dataclass, asdict
from urllib.parse import urlsplit, quote
import requests
from . import credentials
from . import openclaw_connection

ENDPOINTS={'OpenAI':'https://api.openai.com/v1','Gemini':'https://generativelanguage.googleapis.com/v1beta',
           'Grok':'https://api.x.ai/v1','Compatible':'http://localhost:11434/v1','Codex':'codex://app-server'}
GOOGLE_VOICES='Zephyr Puck Charon Kore Fenrir Leda Orus Aoede Callirrhoe Autonoe Enceladus Iapetus Umbriel Algieba Despina Erinome Algenib Rasalgethi Laomedeia Achernar Alnilam Schedar Gacrux Pulcherrima Achird Zubenelgenubi Vindemiatrix Sadachbia Sadaltager Sulafat'.split()
OPENAI_VOICES='alloy ash ballad coral echo fable nova onyx sage shimmer verse marin cedar'.split()
LIVE_VOICES='alloy ash ballad coral echo sage shimmer verse marin cedar'.split()

@dataclass
class Config:
    provider:str='Gemini'
    endpoint:str=ENDPOINTS['Gemini']
    model:str='gemini-2.5-flash'
    voice_provider:str='Gemini'
    voice_model:str='gemini-2.5-flash-preview-tts'
    voice:str='Leda'
    reasoning:str='auto'
    live_model:str=''
    live_voice:str='Leda'
    live_reasoning:str='auto'
    input_device:str=''
    output_device:str=''
    speak:bool=False
    turn_silence:float=.85
    mic_threshold:float=.012
    interrupt_on_voice:bool=True
    auto_start:bool=True
    audio_mode:str='turns'
    auto_gfn_audio:bool=False
    def public(self): return asdict(self)

def validate_endpoint(provider, endpoint):
    if provider=='Codex':
        if endpoint!=ENDPOINTS['Codex']:raise ValueError('Codex solo admite su App Server local validado')
        return endpoint
    parsed=urlsplit(endpoint)
    if parsed.username or parsed.password or parsed.query or parsed.fragment: raise ValueError('URL sin credenciales, parámetros ni fragmentos')
    if parsed.scheme not in ('http','https') or not parsed.hostname: raise ValueError('URL de proveedor inválida')
    if provider!='Compatible' and endpoint.rstrip('/')!=ENDPOINTS[provider]: raise ValueError('Usa la URL oficial de este proveedor')
    if parsed.scheme!='https' and parsed.hostname not in ('localhost','127.0.0.1','::1'): raise ValueError('HTTP solo se admite en loopback local')
    return endpoint.rstrip('/')

def reasoning_options(provider, model):
    m=model.lower()
    if provider=='Codex' and m in ('gpt-6.1-sol','gpt-6-astra'):return ['auto','low','high']
    if provider=='Gemini':
        # Exact model + low validated through protected model.run (2026-10-14).
        if m=='gemini-3.8-flash':return ['auto','low']
        if m.startswith('gemini-2.5-flash') and not any(x in m for x in ('tts','native','live')):return ['auto','none','low','medium','high']
        if m.startswith(('gemini-3-flash','gemini-3.1-flash')): return ['auto','minimal','low','medium','high']
        if m.startswith(('gemini-3-pro','gemini-3.1-pro')): return ['auto','low','high']
    if provider=='OpenAI':
        if m.startswith(('gpt-5.1','gpt-5.2','gpt-5.4','gpt-5.5')) and not any(x in m for x in ('chat','pro','codex')):return ['auto','none','low','medium','high']
        if m in ('gpt-5','gpt-5-mini','gpt-5-nano'):return ['auto','minimal','low','medium','high']
    if provider=='Grok':
        if m in ('grok-4.6','grok-4.7'):return ['auto','low','medium','high','xhigh']
        if m=='grok-4.5':return ['auto','low','medium','high']
        if m.startswith('grok-voice'):return ['auto','none','high']
    return ['auto']

def live_capable(provider, model):
    if provider=='OpenAI':return model.startswith('gpt-realtime')
    if provider=='Grok':return model.startswith('grok-voice')
    if provider=='Gemini':return 'live' in model or 'native-audio' in model
    return False

class ProviderError(RuntimeError): pass

class Client:
    def __init__(self, provider, endpoint=None, key_loader=None, transport=None):
        self.provider=provider;self.endpoint=validate_endpoint(provider,endpoint or ENDPOINTS[provider])
        self.key_loader=key_loader or credentials.load;self.http=transport or requests.Session()
        self.allow_openclaw=transport is None
    def via_openclaw(self):
        if self.provider=='Codex':return False
        profile = openclaw_connection.profile(self.provider) if self.allow_openclaw else None
        return bool(profile and (profile.get('prefer_protected') is True
                    or not self.key_loader(self.provider,self.endpoint)))
    def ensure_auth(self):
        if self.provider=='Codex':
            from .codex_text import executable,validate_guide
            executable();validate_guide();return
        if not self.via_openclaw():self.key()
    def has_direct_auth(self):
        """Live cannot use the one-shot bridge; expose presence, never the value."""
        return self.provider!='Codex' and bool(self.key_loader(self.provider,self.endpoint))
    def bridge(self,method,*args):
        try:return getattr(openclaw_connection,method)(*args)
        except openclaw_connection.ConnectionError as exc:raise ProviderError(str(exc)) from None
    def key(self):
        if self.provider=='Codex':raise ProviderError('Codex usa autenticación del cliente oficial, no claves HTTP en la cabina')
        value=self.key_loader(self.provider,self.endpoint)
        if not value and self.via_openclaw():raise ProviderError('Gemini conectado por OpenClaw: usa voz por turnos. Live requiere credencial directa en Windows.')
        if not value and self.provider!='Compatible':raise ProviderError('Añade la credencial en la ventana local de Brújula')
        return value
    def request(self, method, path, **kwargs):
        key=self.key();headers={}
        if key:headers['x-goog-api-key' if self.provider=='Gemini' else 'Authorization']=key if self.provider=='Gemini' else 'Bearer '+key
        try:
            response=self.http.request(method,self.endpoint+path,headers=headers,timeout=(8,55),allow_redirects=False,**kwargs)
        except requests.RequestException:raise ProviderError('No se pudo conectar con el proveedor; revisa conexión y configuración') from None
        if not 200<=response.status_code<300:
            # Never include raw server bodies, URLs or authorization data in logs/UI.
            raise ProviderError('Proveedor devolvió HTTP '+str(response.status_code)+'; revisa acceso, modelo y cuota')
        return response
    def models(self):
        if self.provider=='Codex':
            from .codex_text import MODELS
            return list(MODELS)
        if self.via_openclaw():return list(openclaw_connection.profile(self.provider).get('models',[]))
        result=[];page=''
        for _ in range(10):
            data=self.request('GET','/models'+('?pageToken='+quote(page,safe='') if page else '')).json()
            if self.provider=='Gemini':
                result.extend(m['name'].removeprefix('models/') for m in data.get('models',[]))
                page=data.get('nextPageToken','')
                if not page:break
            else:result.extend(m['id'] for m in data.get('data',[]));break
        return sorted(set(result))
    def voices(self,live=False):
        if self.provider=='Gemini':return GOOGLE_VOICES,'Catálogo documentado; disponibilidad depende del modelo'
        if self.provider=='OpenAI':return (LIVE_VOICES if live else OPENAI_VOICES),'Catálogo documentado; disponibilidad depende del modelo'
        if self.provider=='Grok':
            data=self.request('GET','/tts/voices').json()
            rows=data.get('voices',data.get('data',[])) if isinstance(data,dict) else data
            return [v.get('voice_id',v.get('id','')) for v in rows if isinstance(v,dict)],'Consultado al proveedor'
        return [],'Voz no anunciada; configura un proveedor de voz por separado'
    def text(self, model, system, messages, reasoning='auto', image=None):
        if not model or len(model)>180:raise ProviderError('Selecciona un modelo de texto')
        if reasoning not in reasoning_options(self.provider,model): raise ProviderError('Nivel de razonamiento no documentado para este modelo')
        if self.provider=='Codex':
            if image:raise ProviderError('El adaptador Codex solo admite texto')
            from .codex_text import complete
            return complete(model,system,messages,'low' if reasoning=='auto' else reasoning)
        if self.via_openclaw():
            if image:raise ProviderError('Esta conexión protegida solo transporta texto; usa briana_view desde MCP para ver la escena')
            return self.bridge('text',model,system,messages,reasoning)
        if self.provider=='Gemini':
            content=[{'role':'model' if m['role']=='assistant' else 'user','parts':[{'text':m['content']}]} for m in messages]
            if image:content[-1]['parts'].append({'inlineData':{'mimeType':'image/jpeg','data':image}})
            config={'maxOutputTokens':2048}
            if reasoning!='auto':
                config['thinkingConfig']=({'thinkingBudget':{'none':0,'low':512,'medium':2048,'high':8192}[reasoning]}
                    if model.startswith('gemini-2.5') else {'thinkingLevel':reasoning.upper()})
            data=self.request('POST','/models/'+quote(model,safe='')+':generateContent',json={
                'systemInstruction':{'parts':[{'text':system}]},'contents':content,'generationConfig':config}).json()
            parts=(data.get('candidates') or [{}])[0].get('content',{}).get('parts',[])
            text=''.join(p.get('text','') for p in parts if not p.get('thought'))
        else:
            payload={'model':model,'messages':[{'role':'system','content':system}]+messages}
            if image:
                payload['messages'][-1]=dict(messages[-1],content=[{'type':'text','text':messages[-1]['content']},
                    {'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+image}}])
            if reasoning!='auto':payload['reasoning_effort']=reasoning
            data=self.request('POST','/chat/completions',json=payload).json()
            text=(data.get('choices') or [{}])[0].get('message',{}).get('content','')
        if not isinstance(text,str) or not text.strip():raise ProviderError('El modelo no devolvió texto utilizable')
        return text.strip()
    def transcribe(self, pcm, rate=16000):
        if self.provider in ('Grok','Compatible','Codex'):
            try:return openclaw_connection.transcribe(pcm,rate)
            except openclaw_connection.ConnectionError as exc:raise ProviderError(str(exc)) from None
        if self.via_openclaw():return self.bridge('transcribe',pcm,rate)
        wav=io.BytesIO()
        with wave.open(wav,'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(rate);f.writeframes(pcm)
        if self.provider=='Gemini':
            data=self.request('POST','/models/gemini-2.5-flash:generateContent',json={'contents':[{'parts':[
                {'text':'Transcribe literalmente el audio en su idioma. Solo la transcripción, sin responder.'},
                {'inlineData':{'mimeType':'audio/wav','data':base64.b64encode(wav.getvalue()).decode()}}]}]}).json()
            return ''.join(p.get('text','') for p in (data.get('candidates') or [{}])[0].get('content',{}).get('parts',[]))
        if self.provider!='OpenAI':raise ProviderError('Para micrófono encadenado usa OpenAI o Gemini; Grok dispone de Live')
        return self.request('POST','/audio/transcriptions',data={'model':'gpt-4o-mini-transcribe'},
            files={'file':('turn.wav',wav.getvalue(),'audio/wav')}).json().get('text','')
    def speech(self, model, voice, text):
        if self.via_openclaw():return self.bridge('speech',model,voice,text)
        if self.provider=='Gemini':
            data=self.request('POST','/models/'+quote(model,safe='')+':generateContent',json={
              'contents':[{'parts':[{'text':'Habla como Briana: español latinoamericano, ágil, segura, con ironía cálida. Di exactamente:\n'+text}]}],
              'generationConfig':{'responseModalities':['AUDIO'],'speechConfig':{'voiceConfig':{'prebuiltVoiceConfig':{'voiceName':voice}}}}}).json()
            parts=(data.get('candidates') or [{}])[0].get('content',{}).get('parts',[])
            audio=next((p['inlineData'] for p in parts if 'inlineData' in p),None)
            if not audio:raise ProviderError('El modelo no devolvió audio')
            match=re.search(r'rate=(\d+)',audio.get('mimeType',''))
            return base64.b64decode(audio['data']),int(match.group(1)) if match else 24000
        if self.provider=='OpenAI':
            return self.request('POST','/audio/speech',json={'model':model,'voice':voice,'input':text,
                'response_format':'pcm'}).content,24000
        if self.provider=='Grok':
            return self.request('POST','/tts',json={'text':text,'voice_id':voice,'language':'es',
                'output_format':{'codec':'pcm','sample_rate':24000}}).content,24000
        raise ProviderError('Este adaptador no anuncia síntesis de voz')
