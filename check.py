"""Only Python 3.11+. Test stdio with synthetic input, never open the game."""
from pathlib import Path
import json, subprocess, sys
root=Path(__file__).resolve().parent

def request(i,method,**params):
    return dict(jsonrpc='2.0',id=i,method=method,params=params)

def run(*args):
    items=[request(1,'initialize',protocolVersion='2025-03-26'),
           request(2,'tools/list'),
           request(3,'tools/call',name='sna_bridge_probe',arguments={}),
           request(4,'tools/call',name='sna_bridge_move',arguments={}),
           request(5,'tools/call',name='sna_bridge_recall',arguments={})]
    proc=subprocess.run([sys.executable,'-B',str(root/'bridge.py'),*args],
        input=''.join(json.dumps(row)+'\n' for row in items),timeout=25,
        capture_output=True,encoding='utf8',check=True)
    init,tools,probe,move,recall=map(json.loads,proc.stdout.splitlines())
    names={row['name'] for row in tools['result']['tools']}
    assert init['result']['protocolVersion']=='2025-03-26'
    assert json.loads(probe['result']['content'][0]['text'])['synthetic'] is True
    assert 'error' in move and 'error' in recall
    if not args:
        assert names=={'sna_bridge_status','sna_bridge_probe'}
    else:
        assert {'sna_bridge_view','sna_bridge_companion','sna_bridge_move'} <= names
    print('MCP OK',len(names),'tools. Synthetic probe only.')

if __name__=='__main__':
    for file in root.rglob('*.py'):
        if not set(file.relative_to(root).parts).intersection({'.venv','venv','data','external_packages'}):
            compile(file.read_bytes(),str(file),'exec')
    run()
    run('--live')

