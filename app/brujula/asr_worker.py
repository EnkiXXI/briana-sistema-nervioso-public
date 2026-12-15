"""Private stdin/stdout PCM protocol. One model per process; no audio files."""
import base64, json, sys

def main():
    import numpy as np
    from faster_whisper import WhisperModel
    sys.stdout.reconfigure(encoding='utf8')
    model=WhisperModel('small',device='cpu',compute_type='int8',cpu_threads=4,local_files_only=True)
    print(json.dumps({'ready':True}),flush=True)
    for line in sys.stdin:
        try:
            request=json.loads(line)
            pcm=base64.b64decode(request['pcm'],validate=True)
            if request['rate']!=16000 or len(pcm)>16000*2*25 or len(pcm)%2:raise ValueError()
            audio=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
            segments,_=model.transcribe(audio,language='es',vad_filter=True,beam_size=5)
            print(json.dumps({'text':' '.join(s.text.strip() for s in segments)},ensure_ascii=False),flush=True)
        except Exception:
            print(json.dumps({'error':'transcription_failed'}),flush=True)

if __name__=='__main__':main()
