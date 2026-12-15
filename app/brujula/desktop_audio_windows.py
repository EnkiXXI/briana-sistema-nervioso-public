"""Read Windows routes, and optionally restart only a missing fixed GFN helper."""
import ast
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import time

from .desktop_audio import assess
from .gfn_audio_windows import AUDIO_ROOT, BRIDGE, METRICS, GFN, can_render

PYTHON = AUDIO_ROOT / 'SocialStream-TTS/runtime/Scripts/python.exe'


def helper_endpoint():
    tree = ast.parse(BRIDGE.read_text(encoding='utf8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'ENDPOINT' for t in node.targets):
            return ast.literal_eval(node.value).lower()
    raise RuntimeError('Helper endpoint not found')


def snapshot(cabina=False):
    sys.path.insert(0, str(AUDIO_ROOT / 'libs'))
    sys.path.insert(0, str(AUDIO_ROOT))
    import comtypes
    import psutil
    from audio_control import VM, AudioUtilities, AudioSession, IAudioSessionControl2
    comtypes.CoInitialize()
    vm = None
    try:
        vm = VM()
        target = helper_endpoint()
        rows = []
        for d in AudioUtilities.GetAllDevices(device_state=1):
            flow = AudioUtilities.GetEndpointDataFlow(d.id, 1)
            se = d.AudioSessionManager.GetSessionEnumerator()
            for i in range(se.GetCount()):
                s = AudioSession(se.GetSession(i).QueryInterface(IAudioSessionControl2))
                if s.State != 1 or not s.ProcessId:
                    continue
                try:
                    p = psutil.Process(s.ProcessId)
                    try:muted=bool(s.SimpleAudioVolume.GetMute())
                    except Exception:muted=False
                    rows.append(dict(pid=p.pid, exe=p.exe(), name=p.name(), endpoint=d.id.lower(), device=d.FriendlyName, flow=flow, muted=muted))
                except psutil.Error:
                    continue
        gfns = [r for r in rows if r['exe'].casefold() == str(GFN).casefold() and r['flow'] == 0]
        desktop = [r for r in rows if r['name'].casefold() == 'chatgpt.exe' and r['flow'] == 1]
        blockers = []
        if not gfns:
            blockers.append('GFN no tiene reproducción activa')
        elif any(r['endpoint'] != target or 'VAIO3' not in r['device'] for r in gfns):
            blockers.append('GFN no reproduce exclusivamente en VAIO3')
        expected = {'vban.Enable': 1, 'vban.InStream[0].On': 1, 'vban.InStream[0].Route': 2,
                    'Strip[2].B2': 1, 'Strip[2].Mute': 0, 'Strip[2].A1': 0, 'Strip[2].A2': 0,
                    'Strip[2].A3': 0, 'Strip[1].B2': 0, 'Bus[4].Mute': 0}
        mismatches = [k for k, v in expected.items() if vm.get(k) != v]
        if vm.string('vban.InStream[0].Name') != 'GFN_Briana' or vm.string('vban.InStream[0].IP') != '127.0.0.1':
            mismatches.append('VBAN stream')
        if mismatches:
            blockers.append('Revisar mezcla sin alterarla: ' + ', '.join(mismatches))
        if not cabina and desktop and any('Voicemeeter Out B2' not in r['device'] for r in desktop):
            blockers.append('La voz desktop capta otra entrada además de B2')
        helpers = []
        for p in psutil.process_iter(['name', 'cmdline', 'create_time']):
            try:
                if not (p.info['name'] or '').lower().startswith('python'):
                    continue
                if any(str(BRIDGE).replace('\\', '/').casefold() == str(a).replace('\\', '/').casefold() for a in p.info['cmdline'] or []):
                    # --probe is metrics-only; never mistake it for the sender.
                    if '--probe' not in p.info['cmdline']:
                        helpers.append((p.pid, p.info['create_time']))
            except psutil.Error:
                continue
        # WASAPI loopback registers the verified helper on the render endpoint
        # even though it only captures it. Do not mistake it for another player.
        if foreign_renderers(rows, target, {p[0] for p in helpers}):
            blockers.append('VAIO3 contiene otra aplicación; no se inicia captura mezclada')
        try:
            metrics = json.loads(METRICS.read_text(encoding='utf8'))
            stamp = dt.datetime.fromisoformat(metrics['updated']).timestamp()
            fresh = (metrics.get('mode') == 'bridge' and metrics.get('status') == 'running'
                     and metrics.get('endpoint', '').lower() == target and 0 <= time.time()-stamp < 8
                     and any(pid == metrics.get('pid') and created <= stamp for pid, created in helpers))
        except (OSError, ValueError, KeyError, TypeError):
            metrics, fresh = {}, False
        return dict(blockers=blockers, bridge_pids=[p[0] for p in helpers],
                    bridge_instances=helpers, heartbeat_fresh=fresh,
                    desktop_capturing_b2=any('Voicemeeter Out B2' in r['device'] for r in desktop),
                    desktop_capture=[{'pid':r['pid'], 'device':r['device']} for r in desktop],
                    gfn_playback=[{'pid':r['pid'], 'device':r['device']} for r in gfns],
                    packets=metrics.get('sent_packets', 0), signal_peak=metrics.get('last_interval_peak'),
                    last_signal_at=metrics.get('last_signal_at'), mix_changed=False)
    finally:
        if vm:
            vm.close()
        comtypes.CoUninitialize()


def foreign_renderers(rows, target, helper_pids):
    return [r for r in rows if can_render(r) and r['flow'] == 0 and r['endpoint'] == target
            and r['exe'].casefold() != str(GFN).casefold() and r['pid'] not in helper_pids]


def start_helper():
    if not PYTHON.is_file() or not BRIDGE.is_file():
        raise RuntimeError('Existing GFN helper unavailable')
    folder = Path(__file__).resolve().parents[1] / 'data/conversation/desktop-audio'
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    # Fixed argv, no shell; helper's named mutex prevents cross-process duplicates.
    with (folder / (stamp+'.out.log')).open('wb') as out, (folder / (stamp+'.err.log')).open('wb') as err:
        subprocess.Popen([str(PYTHON), '-B', str(BRIDGE), '--metrics', str(METRICS)],
                         stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)


def check(repair=False, inspect=snapshot, start=start_helper):
    result = assess(inspect())
    if repair and result['can_start']:
        start()
        result.update(state='starting', detail='Reactivando puente GFN · vuelve a comprobar en unos segundos', started=True)
    return result


def stop_stalled(instances):
    """Explicit repair only: revalidate exact fixed helper and process birth time."""
    import psutil
    checked=[]
    for pid,created in instances:
        try:
            p=psutil.Process(pid)
            args=p.cmdline()
            exact=any(str(BRIDGE).replace('\\','/').casefold()==str(a).replace('\\','/').casefold() for a in args)
            if p.create_time()!=created or not p.name().lower().startswith('python') or not exact or '--probe' in args:
                raise RuntimeError('La identidad del puente cambió; no se reinició')
            checked.append(p)
        except psutil.NoSuchProcess:pass
    # Terminate the stuck sender only, never any process tree or GFN itself.
    for p in checked:
        try:p.terminate()
        except psutil.NoSuchProcess:pass
    _,alive=psutil.wait_procs(checked,timeout=3)
    if alive:raise RuntimeError('El puente anterior no terminó; no se creó otro')


def restore_bridge(inspect=None,start=start_helper,stop=stop_stalled,wait=time.sleep):
    inspect=inspect or (lambda:snapshot(cabina=True))
    state=inspect()
    def blocked(s):return {'state':'blocked','detail':'; '.join(s['blockers']),'heard':False}
    if state.get('blockers'):return blocked(state)
    if state.get('heartbeat_fresh'):
        return {'state':'ready','detail':'Puente GFN activo','heard':False,'restarted':False}
    if state.get('bridge_pids'):
        # Give a starting/temporarily busy sender time before an explicit restart.
        original=state.get('bridge_instances',[])
        wait(1)
        state=inspect()
        if state.get('blockers'):return blocked(state)
        if state.get('heartbeat_fresh'):
            return {'state':'ready','detail':'Puente GFN activo','heard':False,'restarted':False}
        if not original or state.get('bridge_instances')!=original:
            return {'state':'partial','detail':'El puente está cambiando; vuelve a pulsar en unos segundos','heard':False}
        stop(original)
    start()
    for _ in range(8):
        wait(.5);state=inspect()
        if state.get('blockers'):return blocked(state)
        if state.get('heartbeat_fresh'):
            return {'state':'ready','detail':'Puente GFN recuperado y verificado','heard':False,'restarted':True}
    return {'state':'partial','detail':'El puente no confirmó actividad; vuelve a pulsar Restaurar audio','heard':False}


if __name__ == '__main__':
    try:
        print(json.dumps(check('--ensure' in sys.argv), ensure_ascii=True))
    except Exception as exc:
        print(json.dumps({'state':'error', 'detail':'Inspección Windows fallida: '+type(exc).__name__, 'heard':False, 'mix_changed':False}))
