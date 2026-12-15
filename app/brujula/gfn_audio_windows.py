"""Windows adapter for gfn_audio. COM objects belong to the capture thread.

Reuses the installed, proven WASAPI decoder; no VBAN sender is started here.
No default device, mixer, microphone route, volume, or VRChat-local mutation.
"""
import ctypes as ct
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid

AUDIO_ROOT=Path(__file__).resolve().parents[1]/'external_audio'
BASE=AUDIO_ROOT
BRIDGE=BASE/'gfn_vban_bridge.py'
METRICS=BASE/'metrics.json'

from .game_target import GAME_PATH, GAME_LABEL
GFN = GAME_PATH  # exact active deployment target; never both games at once

def can_render(session):
    # An explicitly muted audio session cannot contribute to the endpoint mix.
    # Never infer this from a zero peak (the application may speak next).
    return not session.get('muted',False)


def endpoint_id(value):
    if not isinstance(value, str):
        return None
    found = re.search(r'\{0\.0\.[01]\.00000000\}\.\{[a-fA-F0-9-]+\}', value)
    return found.group(0).lower() if found else None


def clock_present(name, outputs):
    # Voicemeeter sometimes persists a truncated WDM device name.
    return isinstance(name, str) and len(name) > 8 and any(
        d['name'].casefold().startswith(name.casefold()) for d in outputs)


class Loopback:
    def __init__(self, module, endpoint, rate):
        self.m, self.rate = module, rate
        self.enumerator = self.device = self.client = self.capture = self.mix = None
        self.running = False
        self.closed = False
        self.pending = bytearray()
        try:
            self.enumerator = module.comtypes.CoCreateInstance(module.CLSID_MMDeviceEnumerator,
                interface=module.IMMDeviceEnumerator, clsctx=module.comtypes.CLSCTX_ALL)
            self.device = self.enumerator.GetDevice(endpoint)
            self.client = self.device.Activate(module.IAudioClient._iid_, module.comtypes.CLSCTX_ALL,
                None).QueryInterface(module.IAudioClient)
            self.mix = self.client.GetMixFormat()
            self.fmt = module.describe_format(self.mix)
            from .audio_io import StreamResampler
            self.resampler = StreamResampler(self.fmt['sample_rate'], self.rate)
            self.client.Initialize(0, 0x00020000, 1000000, 0, self.mix, None)
            self.capture = self.client.GetService(module.IAudioCaptureClient._iid_).QueryInterface(module.IAudioCaptureClient)
            self.client.Start()
            self.running = True
        except Exception:
            self.close()
            raise

    def read(self):
        import numpy as np
        from .audio_io import AudioDiscontinuity
        # Bound work even on a busy endpoint. Downmix both L/R, then stream 20ms.
        for _ in range(16):
            if not self.capture.GetNextPacketSize():
                break
            data, frames, flags, _, _ = self.capture.GetBuffer()
            try:
                raw = b'' if flags & 2 else ct.string_at(data, frames * self.fmt['block_align'])
            finally:
                self.capture.ReleaseBuffer(frames)
            if flags & 1:
                self.pending.clear()
                self.resampler.reset()
                raise AudioDiscontinuity('WASAPI discontinuity')
            stereo = self.m.decode_stereo(raw, frames, self.fmt, bool(flags & 2))
            mono = np.rint(np.clip(stereo.mean(axis=1), -1, 32767/32768)*32768).astype('<i2').tobytes()
            self.pending.extend(self.resampler.feed(mono))
        size = self.rate // 50 * 2
        if len(self.pending) > size * 25:
            self.pending.clear()
            self.resampler.reset()
            raise AudioDiscontinuity('WASAPI backlog discarded')
        if len(self.pending) < size:
            return None
        data = bytes(self.pending[:size])
        del self.pending[:size]
        return data

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.running:
                self.client.Stop()
        finally:
            if self.mix is not None:
                ole = ct.OleDLL('ole32')
                ole.CoTaskMemFree.argtypes = [ct.c_void_p]
                ole.CoTaskMemFree(ct.cast(self.mix, ct.c_void_p))
            self.mix = self.capture = self.client = self.device = self.enumerator = None
            self.pending.clear()


class WindowsRouteInspector:
    def __init__(self, input_key, rate, capture_only=False, monitor_only=False):
        sys.path.insert(0, str(AUDIO_ROOT / 'libs'))
        sys.path.insert(0, str(AUDIO_ROOT))
        import comtypes
        import psutil
        comtypes.CoInitialize()
        self.com, self.psutil = comtypes, psutil
        self.vm = self.policy = None
        self.input_key, self.rate = input_key, rate
        self.root = Path(__file__).resolve().parents[1] / 'data/conversation/audio-route'
        self.root.mkdir(parents=True, exist_ok=True)
        self.last_repair = {}
        try:
            from audio_control import VM
            from app_routes import AppPolicy
            if not capture_only:
                self.policy = AppPolicy()
                try:
                    self.vm = VM()
                except Exception:
                    pass  # Direct capture also works without a running mixer.
            from pycaw.pycaw import AudioUtilities
            from pycaw.api.audiopolicy import IAudioSessionControl2
            from pycaw.utils import AudioSession
            self.utilities, self.session_type, self.session_iid = AudioUtilities, AudioSession, IAudioSessionControl2
            if not monitor_only:
                spec = importlib.util.spec_from_file_location('brujula_existing_wasapi', BRIDGE)
                self.decoder = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(self.decoder)
        except Exception:
            self.close()
            raise

    def valid(self, pid, created=None):
        try:
            p = self.psutil.Process(pid)
            from .game_target import MODE
            if MODE=='vrchat-local':
                from .window_target import selected
                row=selected()
                if not row or row['pid']!=pid or row['birth']!=p.create_time():return False
            return p.exe().casefold() == str(GFN).casefold() and (created is None or p.create_time() == created)
        except self.psutil.Error:
            return False

    def helper(self, pid):
        try:
            p = self.psutil.Process(pid)
            return any(str(BRIDGE).casefold().replace('\\', '/') == a.casefold().replace('\\', '/')
                       for a in p.cmdline())
        except self.psutil.Error:
            return False

    def inventory(self):
        outputs, sessions = [], []
        for d in self.utilities.GetAllDevices(device_state=1):
            if self.utilities.GetEndpointDataFlow(d.id, 1) != 0:
                continue
            outputs.append({'id': d.id.lower(), 'name': d.FriendlyName})
            se = d.AudioSessionManager.GetSessionEnumerator()
            for i in range(se.GetCount()):
                s = self.session_type(se.GetSession(i).QueryInterface(self.session_iid))
                if s.State != 1:
                    continue
                peak = 0.
                if self.valid(s.ProcessId):
                    try:
                        from pycaw.api.endpointvolume import IAudioMeterInformation
                        peak = float(s._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
                    except Exception:
                        pass  # Absence of a meter is never treated as silence.
                try:muted=bool(s.SimpleAudioVolume.GetMute())
                except Exception:muted=False
                sessions.append({'pid': s.ProcessId, 'endpoint': d.id.lower(), 'peak': peak,'muted':muted})
        return outputs, sessions

    def route(self, pid, target):
        """Repair playback preferences for this validated GFN process only."""
        from .game_target import MODE
        if MODE=='vrchat-local':raise RuntimeError('No se cambian rutas compartidas por ejecutable en modo local')
        if not self.valid(pid) or time.monotonic()-self.last_repair.get(pid, -100) < 15:
            return
        created = self.psutil.Process(pid).create_time()
        before = [self.policy.get(pid, 0, r) for r in range(3)]
        if any(not isinstance(x, str) for x in before):
            return
        if all(endpoint_id(x) == target for x in before):
            return
        capture = [self.policy.get(pid, 1, r) for r in range(3)]
        record = {'time': time.time(), 'pid': pid, 'created': created,
                  'playback_before': before, 'target': target, 'applied': False}
        path = self.root / ('route-' + uuid.uuid4().hex + '.json')
        path.write_text(json.dumps(record), encoding='utf8')
        self.last_repair[pid] = time.monotonic()
        changed = []
        try:
            for r, old in enumerate(before):
                if not self.valid(pid, created) or self.policy.get(pid, 0, r) != old:
                    raise RuntimeError('GFN route changed concurrently')
                if endpoint_id(old) != target:
                    changed.append(r)
                    self.policy.set(pid, 0, r, target)
            if not self.valid(pid, created) or any(endpoint_id(self.policy.get(pid, 0, r)) != target for r in range(3)):
                raise RuntimeError('GFN playback preference verification failed')
            if [self.policy.get(pid, 1, r) for r in range(3)] != capture:
                raise RuntimeError('GFN capture changed concurrently')
            record['applied'] = True
        except Exception:
            for r in changed:
                if self.valid(pid, created) and endpoint_id(self.policy.get(pid, 0, r)) == target:
                    self.policy.set(pid, 0, r, endpoint_id(before[r]) or '')
            raise
        finally:
            path.write_text(json.dumps(record), encoding='utf8')

    def snapshot(self):
        from .game_target import MODE
        if MODE=='vrchat-local':
            # Only LocalBackend can capture local clients. Never fall through to
            # the legacy VAIO3 mixer/rerouter when two same-exe clients exist.
            return dict(target=None,foreign=False,gfn_active=False,on_target=False,mix_ready=False)
        outputs, sessions = self.inventory()
        targets = [d['id'] for d in outputs if 'vaio3' in d['name'].lower() and 'input' in d['name'].lower()]
        target = targets[0] if len(targets) == 1 else None
        gfn = [s for s in sessions if self.valid(s['pid'])]
        foreign = bool(target and any(can_render(s) and s['endpoint'] == target and s['pid'] not in (0, os.getpid())
                        and not self.valid(s['pid']) and not self.helper(s['pid']) for s in sessions))
        if target and not foreign:
            for pid in {s['pid'] for s in gfn if s['endpoint'] != target}:
                self.route(pid, target)
        # Real sessions, not just saved preferences, decide whether capture is safe.
        on_target = bool(gfn) and all(s['endpoint'] == target for s in gfn)
        mix_ready = False
        if self.vm and 'voicemeeter out b2' in self.input_key.lower():
            try:
                self.vm.d.VBVMR_IsParametersDirty()
                clock = self.vm.string('Bus[0].device.name')
                metrics = json.loads(METRICS.read_text(encoding='utf8'))
                bridge_ok = time.time()-METRICS.stat().st_mtime < 7 and metrics.get('status') == 'running' and self.helper(metrics.get('pid', -1))
                mix_ready = (clock_present(clock, outputs) and bridge_ok
                    and self.vm.get('Strip[1].B2') == 0 and self.vm.get('Strip[2].B2') == 1
                    and self.vm.get('Strip[2].Mute') == 0 and self.vm.get('Bus[4].Mute') == 0)
            except Exception:
                pass
        from .audio_profiles import load as audio_profile
        from .game_target import MODE
        selected=audio_profile()
        if selected and selected['mode']==MODE:mix_ready=False  # Explicit profiles use isolated direct loopback, never the old headset-dependent bridge.
        state = dict(target=target, foreign=foreign, gfn_active=bool(gfn), on_target=on_target,
                     mix_ready=mix_ready, input_key=self.input_key, gfn_sessions=gfn, time=time.time(),
                     source_peak=max((s['peak'] for s in gfn), default=0.))
        temp = self.root / 'latest.tmp'
        temp.write_text(json.dumps(state), encoding='utf8')
        temp.replace(self.root / 'latest.json')
        return state

    def open(self, mode, key):
        if mode == 'mix':
            from .audio_io import Microphone
            return Microphone(key, self.rate).start()
        if mode == 'direct':
            return Loopback(self.decoder, key, self.rate)
        raise ValueError('Unknown GFN capture route')

    def close(self):
        if self.policy:
            self.policy.close()
            self.policy = None
        if self.vm:
            self.vm.close()
            self.vm = None
        self.com.CoUninitialize()


class Backend:
    """Slow device/session enumeration never blocks the 20ms capture stream."""
    def __init__(self, input_key, rate):
        self.capture = WindowsRouteInspector(input_key, rate, capture_only=True)
        self.stop = threading.Event()
        self.latest = None
        self.stamp = 0.
        def monitor():
            inspector = None
            try:
                inspector = WindowsRouteInspector(input_key, rate, monitor_only=True)
                while not self.stop.is_set():
                    try:
                        value = inspector.snapshot()
                    except Exception:
                        value = {'target': None}
                    self.latest, self.stamp = value, time.monotonic()
                    self.stop.wait(1.5)
            finally:
                if inspector:
                    inspector.close()
        self.thread = threading.Thread(target=monitor, daemon=True, name='GFN-audio-inventory')
        self.thread.start()

    def snapshot(self):
        if self.latest is None or time.monotonic()-self.stamp > 5 or not self.thread.is_alive():
            raise RuntimeError('GFN audio inventory unavailable or stale')
        return dict(self.latest)

    def open(self, mode, key):
        return self.capture.open(mode, key)

    def close(self):
        self.stop.set()
        self.thread.join()
        self.capture.close()
