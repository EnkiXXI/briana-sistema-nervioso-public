"""Protected local provider runtime; leased model is reused, TTS has its own pipe."""
import atexit,json,os,queue,shutil,subprocess,threading
from pathlib import Path
from .asr_service import LocalASR

class Inference(LocalASR):
    def warm(self):
        with self.lock:
            if self.process and self.process.poll() is None:return
            self.close();node=shutil.which('node')
            dist=Path(os.environ.get('APPDATA',''))/'npm/node_modules/openclaw/dist'
            if not node or not dist.is_dir():raise RuntimeError('OpenClaw no disponible')
            self.process=subprocess.Popen([node,str(Path(__file__).with_name('inference_worker.mjs')),str(dist)],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',
                env=dict(os.environ,OPENCLAW_NO_RESPAWN='1'),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.lines=queue.Queue();threading.Thread(target=self._read,args=(self.process,self.lines),daemon=True).start()
            try:
                if not self._response(90).get('ready'):raise RuntimeError('Puente persistente incompatible con esta versión de OpenClaw')
            except Exception:self.close();raise
    def invoke(self,args,timeout):
        with self.lock:
            try:
                self.warm();self.process.stdin.write(json.dumps(args)+'\n');self.process.stdin.flush()
                return self._response(timeout)
            except Exception:self.close();raise

service=Inference()
voice_service=Inference()
atexit.register(service.close)
atexit.register(voice_service.close)
