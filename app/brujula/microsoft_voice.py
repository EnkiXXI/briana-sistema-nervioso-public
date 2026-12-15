"""Microsoft Edge cloud TTS, progressive PCM with bounded cancellation. No LLM/auth changes."""
import json, os, queue, re, shutil, subprocess, threading, time, sys
from pathlib import Path

PREFIX='microsoft:'
DEFAULT_VOICE='es-MX-DaliaNeural'
VOICE_RE=re.compile(r'es-[A-Z]{2}-[A-Za-z]+Neural\Z')
FLAGS=getattr(subprocess,'CREATE_NO_WINDOW',0)

def transport():
    dependency=Path(__file__).resolve().parents[1]/'microsoft_runtime/edge_tts'
    if not (dependency/'communicate.py').is_file():
        raise ValueError('Falta el transporte Microsoft aislado; no se cambia de voz automáticamente')
    interpreter=Path(sys.executable)
    if interpreter.name.lower()=='pythonw.exe':interpreter=interpreter.with_name('python.exe')
    return [str(interpreter),'-u',str(Path(__file__).with_name('microsoft_worker.py'))]

def decoder():
    exe=os.environ.get('BRIANA_FFMPEG') or shutil.which('ffmpeg')
    if exe and Path(exe).is_file():return str(exe)
    base=Path(os.environ.get('LOCALAPPDATA',''))/'Programs/Python'
    matches=sorted(base.glob('Python*/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg*.exe'))
    if matches:return str(matches[-1])
    raise ValueError('No se encontró el decodificador de audio existente')

def validate_voice(voice):
    if not isinstance(voice,str) or not VOICE_RE.fullmatch(voice):raise ValueError('Voz Microsoft no admitida')
    return voice

def cache_path():
    return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'Briana/SistemaNervioso/microsoft-voices.json'

def catalog(refresh=False):
    if refresh:
        result=subprocess.run(transport()+['--voices'],capture_output=True,timeout=18,creationflags=FLAGS)
        if result.returncode:raise ValueError('Microsoft no respondió al catálogo; se conserva la lista anterior')
        rows=json.loads(result.stdout)
    else:
        for source in (cache_path(),Path(__file__).with_name('microsoft_voices.json')):
            try:rows=json.loads(source.read_text(encoding='utf8'));break
            except (OSError,ValueError):continue
        else:rows=[dict(id=DEFAULT_VOICE,locale='es-MX',name='Dalia',gender='Female')]
    rows=[dict(id=validate_voice(r['id']),locale=r['locale'],name=r['name'],gender='Female') for r in rows
          if isinstance(r,dict) and r.get('gender')=='Female' and VOICE_RE.fullmatch(r.get('id',''))]
    if not rows:raise ValueError('El catálogo no contiene voces femeninas españolas')
    rows.sort(key=lambda r:(r['id']!=DEFAULT_VOICE,r['locale'],r['id']))
    if refresh:
        target=cache_path();target.parent.mkdir(parents=True,exist_ok=True)
        temp=target.with_suffix('.tmp');temp.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8');os.replace(temp,target)
    return rows

def _stop(process):
    if process is None:return
    if process.poll() is None:
        process.terminate()
        try:process.wait(timeout=1)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=1)
    for stream in (process.stdin,process.stdout,process.stderr):
        if stream:
            try:stream.close()
            except OSError:pass

def stream(text,voice,cancel,submit,timeout=22):
    """Submit s16 mono/24kHz as frames arrive. Never retry or replay partial speech."""
    validate_voice(voice)
    if not isinstance(text,str) or not text.strip() or len(text)>12000:raise ValueError('Texto TTS inválido')
    if cancel():return
    command=transport();ffmpeg=decoder();source=None;decoded=None;stopped=threading.Event();chunks=queue.Queue(maxsize=8)
    started=time.monotonic();first=None;byte_count=0
    try:
        source=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=FLAGS)
        decoded=subprocess.Popen([ffmpeg,'-hide_banner','-loglevel','error','-f','mp3','-probesize','32','-analyzeduration','0',
            '-i','pipe:0','-f','s16le','-acodec','pcm_s16le','-ar','24000','-ac','1','-flush_packets','1','pipe:1'],
            stdin=source.stdout,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0,creationflags=FLAGS)
        source.stdout.close()
        source.stdin.write(json.dumps(dict(text=text,voice=voice),ensure_ascii=True).encode('utf8'));source.stdin.close();source.stdin=None
        def read():
            try:
                while not stopped.is_set():
                    block=decoded.stdout.read(4096)
                    while not stopped.is_set():
                        try:chunks.put(block,timeout=.05);break
                        except queue.Full:continue
                    if not block:break
            except (OSError,ValueError):pass
        reader=threading.Thread(target=read,daemon=True,name='microsoft-pcm');reader.start()
        tail=b''
        while not cancel():
            if time.monotonic()-started>timeout:raise ValueError('Tiempo de espera de voz Microsoft agotado')
            try:block=chunks.get(timeout=.05)
            except queue.Empty:
                if not reader.is_alive():raise ValueError('Se interrumpió el audio Microsoft')
                continue
            if not block:break
            block=tail+block;tail=block[len(block)//2*2:];block=block[:len(block)//2*2]
            if block and not cancel():
                if first is None:first=time.monotonic()-started
                submit(block,24000);byte_count+=len(block)
        if cancel():return {'cancelled':True,'bytes':byte_count}
        if not byte_count or tail or source.wait(timeout=2)!=0 or decoded.wait(timeout=2)!=0:
            raise ValueError('Microsoft no completó el audio; no se repite la frase')
        return dict(first_pcm_s=first,total_s=time.monotonic()-started,bytes=byte_count,voice=voice)
    finally:
        stopped.set();_stop(source);_stop(decoded)
