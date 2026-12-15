"""Isolated local ASR using the already-installed, already-cached Whisper."""
import json,sys
from faster_whisper import WhisperModel

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    model=WhisperModel('small',device='cpu',compute_type='int8',cpu_threads=4,local_files_only=True)
    segments,_=model.transcribe(sys.argv[1],language='es',vad_filter=True,beam_size=5)
    print(json.dumps({'text':' '.join(s.text.strip() for s in segments)},ensure_ascii=False))
