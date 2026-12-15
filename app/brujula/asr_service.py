"""Bounded persistent local ASR. Private pipes, restart on failure, no recordings."""
import atexit, base64, json, queue, subprocess, threading
from pathlib import Path

class LocalASR:
    def __init__(self):
        self.lock=threading.RLock();self.process=None;self.lines=None
    def _read(self,process,lines):
        try:
            for line in process.stdout:lines.put(line)
        finally:lines.put(None)
    def _response(self,timeout):
        try:
            line=self.lines.get(timeout=timeout)
            if line is None:raise ValueError()
            return json.loads(line)
        except (queue.Empty,ValueError):raise RuntimeError('El transcriptor local no respondió') from None
    def warm(self,python):
        with self.lock:
            if self.process and self.process.poll() is None:return
            self.close()
            self.process=subprocess.Popen([python,'-u',str(Path(__file__).with_name('asr_worker.py'))],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.lines=queue.Queue()
            threading.Thread(target=self._read,args=(self.process,self.lines),daemon=True).start()
            try:
                if not self._response(90).get('ready'):raise RuntimeError('No se pudo cargar Whisper')
            except Exception:self.close();raise
    def transcribe(self,python,pcm,rate):
        with self.lock:
            if rate!=16000 or not pcm or len(pcm)>800000 or len(pcm)%2:raise ValueError('Audio fuera de límites')
            try:
                self.warm(python)
                self.process.stdin.write(json.dumps({'pcm':base64.b64encode(pcm).decode('ascii'),'rate':rate})+'\n')
                self.process.stdin.flush();result=self._response(90)
                if not isinstance(result.get('text'),str):raise RuntimeError('Transcripción no completada')
                return result['text'].strip()
            except Exception:self.close();raise
    def close(self):
        with self.lock:
            process=self.process;self.process=None
            if process:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=3)
                    except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
                for pipe in (process.stdin,process.stdout):
                    if pipe:
                        try:pipe.close()
                        except OSError:pass

service=LocalASR()
atexit.register(service.close)
