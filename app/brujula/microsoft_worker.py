"""Isolated, pinned upstream edge-tts worker. Writes compressed frames, never speaks locally."""
import asyncio,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'microsoft_runtime'))
import edge_tts

async def main():
    if '--voices' in sys.argv:
        rows=await edge_tts.list_voices()
        rows=[dict(id=v['ShortName'],locale=v['Locale'],name=v['FriendlyName'],gender=v['Gender'])
              for v in rows if v['Gender']=='Female' and v['Locale'].startswith('es-')]
        sys.stdout.buffer.write(json.dumps(rows,ensure_ascii=False).encode('utf8'));return
    request=json.loads(sys.stdin.buffer.read().decode('utf8'))
    talk=edge_tts.Communicate(request['text'],request['voice'],rate='+8%',pitch='+8Hz',connect_timeout=7,receive_timeout=12)
    async for chunk in talk.stream():
        if chunk['type']=='audio':sys.stdout.buffer.write(chunk['data']);sys.stdout.buffer.flush()

if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:
        # Provider URLs, authorization material and raw response bodies never enter cabin logs.
        sys.stderr.write('Microsoft voice unavailable: '+type(exc).__name__+'\n');sys.exit(1)
