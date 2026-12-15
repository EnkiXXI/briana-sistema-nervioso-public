"""Private JSON pipes to the real agent; no model invocation or credentials here."""
import atexit,json,os,queue,shutil,subprocess,threading,time,uuid
from pathlib import Path

class LinkError(RuntimeError):pass

class SessionLink:
    bridge_script='gateway_bridge.mjs'
    def __init__(self):
        self.process=None;self.ready=threading.Event();self.lock=threading.RLock()
        self.pending={};self.runs={};self.voices={};self.connected=False
    def start(self):
        with self.lock:
            if self.process and self.process.poll() is None and self.connected:return
            self.close();self.ready.clear()
            dist=Path(os.environ['APPDATA'])/'npm/node_modules/openclaw/dist'
            self.process=subprocess.Popen([shutil.which('node'),str(Path(__file__).resolve().parents[1]/self.bridge_script),str(dist)],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            threading.Thread(target=self._read,args=(self.process,),daemon=True).start()
            if not self.ready.wait(40) or not self.connected:raise LinkError('No hay conexión con OpenClaw')
    def _read(self,process):
        try:
            for line in process.stdout:
                try:r=json.loads(line)
                except ValueError:continue
                if 'ready' in r:
                    self.connected=bool(r['ready'])
                    if self.connected or r.get('error')=='SDK_BOOTSTRAP_FAILED':self.ready.set()
                    if not self.connected:
                        for q in list(self.runs.values()):q.put({'state':'disconnected'})
                elif r.get('event')=='voice' and r.get('id') in self.voices:self.voices[r['id']].put(r)
                elif r.get('id') in self.pending:self.pending[r['id']].put(r)
                elif r.get('event')=='chat' and r.get('runId') in self.runs:self.runs[r['runId']].put(r)
        finally:
            if process is self.process:
                self.connected=False;self.ready.set()
                for q in list(self.runs.values()):q.put({'state':'disconnected'})
    def request(self,method,params=None):
        self.start();key=str(uuid.uuid4());q=queue.Queue();self.pending[key]=q
        try:
            with self.lock:
                self.process.stdin.write(json.dumps({'id':key,'method':method,'params':params or {}})+'\n');self.process.stdin.flush()
            r=q.get(timeout=30)
            if not r.get('ok'):raise LinkError('OpenClaw no aceptó la petición; no se reenvió')
            return r.get('result')
        except (queue.Empty,OSError):raise LinkError('Respuesta no confirmada; no se reenvió') from None
        finally:self.pending.pop(key,None)
    def stream(self,session,message,cancel,run_id=None):
        key=run_id or str(uuid.uuid4());q=queue.Queue();self.runs[key]=q
        try:
            result=self.request('chat.send',{'sessionKey':session,'message':message,'idempotencyKey':key,
                'queueMode':'followup','timeoutMs':180000})
            remote=result.get('runId',key)
            if remote!=key:raise LinkError('Identificador de turno inesperado; no se repite')
            deadline=time.monotonic()+190
            while time.monotonic()<deadline:
                if cancel():
                    self.abort(session,key);return
                try:r=q.get(timeout=.1)
                except queue.Empty:continue
                if r['state'] in ('disconnected','error'):raise LinkError('Turno interrumpido; consulta el historial antes de reintentar')
                yield r
                if r['state'] in ('final','aborted') and not r.get('yielded'):return
            self.abort(session,key);raise LinkError('Tiempo de espera agotado; no se reenvió')
        finally:self.runs.pop(key,None)
    def abort(self,session,run):
        try:self.request('chat.abort',{'sessionKey':session,'runId':run,'preserveSideRuns':True})
        except Exception:pass
    def voice_stream(self,text,model,cancel,stream=True):
        if cancel():return
        status=self.request('briana.voice.status')
        if status.get('version',0)<2:raise LinkError('Enlace de voz pendiente de recarga')
        key=str(uuid.uuid4());q=queue.Queue();self.voices[key]=q;terminal=False
        try:
            self.request('briana.voice.start',{'id':key,'text':text,'model':model,'stream':stream})
            deadline=time.monotonic()+50;seq=-1
            while time.monotonic()<deadline:
                if cancel():return
                if not self.connected:raise LinkError('Voz desconectada; no se repite')
                try:r=q.get(timeout=.05)
                except queue.Empty:continue
                if r.get('seq',-1)<=seq:continue
                seq=r['seq']
                if r['state'] in ('done','cancelled'):terminal=True;return
                if r['state']=='error':terminal=True;raise LinkError('Voz: '+r.get('code','ERROR')+' '+str(r.get('httpStatus','')))
                yield r
            raise LinkError('Tiempo de voz agotado')
        finally:
            if not terminal:
                try:self.request('briana.voice.cancel',{'id':key})
                except Exception:pass
            self.voices.pop(key,None)
    def close(self):
        with self.lock:
            p=self.process;self.process=None;self.connected=False
            if p:
                if p.poll() is None:p.terminate()
                for pipe in (p.stdin,p.stdout):
                    try:pipe.close()
                    except Exception:pass

class SentenceStream:
    """Only stable completed sentences; reject revisions to already spoken text."""
    def __init__(self):self.text='';self.offset=0;self.seq=-1
    def feed(self,event):
        import re
        seq=event.get('seq',self.seq+1)
        if seq<=self.seq:return []
        self.seq=seq
        if event['state']=='delta':
            incoming=event.get('deltaText','')
            new=incoming if event.get('replace') else self.text+incoming
        elif event['state']=='final':new=event.get('text') or self.text
        else:return []
        if not new.startswith(self.text[:self.offset]):raise LinkError('La respuesta cambió durante la voz; se detuvo para no mezclar versiones')
        self.text=new
        rest=self.text[self.offset:];out=[]
        # Final-only gateway events also need short phrases, not a full essay
        # sent to TTS. Bound long punctuation-free spans on word boundaries.
        final=event['state']=='final'
        while rest.strip():
            match=re.search(r'[.!?](?:[»”\"\']?)(?=\s|$)',rest)
            end=match.end() if match and (final or match.end()<len(rest)) else None
            if end is None or end>220:
                cut=rest.rfind(' ',0,221)
                if len(rest)>220 and cut>0:end=cut+1
                elif final:end=len(rest)
                elif end is None:break
            chunk=rest[:end].strip()
            if chunk:out.append(chunk)
            self.offset+=end;rest=rest[end:]
        return out
