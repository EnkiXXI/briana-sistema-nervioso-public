"""Desktop voice transport supervision, independent of API microphone and TTS.

Inspection runs outside Qt and COM's GUI apartment. The only repair allowed is
starting the existing, single-instance GFN -> localhost VBAN helper. No mixer,
device defaults, app routes, voice providers or movement are changed.
"""
import json
from pathlib import Path
import subprocess
import sys
import threading
import time


def assess(snapshot):
    """Pure decision: transport readiness is never evidence of understood speech."""
    result = dict(snapshot, heard=False, can_start=False)
    if snapshot.get('blockers'):
        result.update(state='blocked', detail='; '.join(snapshot['blockers']))
    elif not snapshot.get('bridge_pids'):
        result.update(state='missing', detail='Puente GFN detenido', can_start=True)
    elif not snapshot.get('heartbeat_fresh'):
        result.update(state='stalled', detail='Puente presente sin latido fresco; no se crea otro emisor')
    elif not snapshot.get('desktop_capturing_b2'):
        result.update(state='awaiting_desktop', detail='Puente activo; selecciona Voicemeeter Out B2 en la voz de Codex')
    else:
        result.update(state='ready', detail='Puente GFN activo · Codex capta B2')
    return result


def probe_process(repair):
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, '-B', '-m', 'brujula.desktop_audio_windows',
         '--ensure' if repair else '--check'], cwd=root,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf8',
        timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if completed.returncode:
        raise RuntimeError('No se pudo inspeccionar el audio de escritorio')
    return json.loads(completed.stdout)


class DesktopAudioMonitor:
    def __init__(self, probe=probe_process, interval=8., retry=30.):
        self.probe, self.interval, self.retry = probe, interval, retry
        self.active = False
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.pending = None
        self.next_check = self.next_repair = 0.
        self.result = {'state': 'idle', 'detail': 'Escucha GFN desktop sin comprobar', 'heard': False}
        self.thread = threading.Thread(target=self._run, daemon=True, name='desktop-audio-monitor')
        self.thread.start()

    def set_active(self, enabled):
        with self.lock:
            changed = self.active != bool(enabled)
            self.active = bool(enabled)
            if changed:
                self.next_check = 0.
        if changed:
            self.wake.set()

    def request(self, repair=False):
        with self.lock:
            # Explicit checks are read-only, even when auto-recovery is enabled.
            self.pending = bool(repair)
        self.wake.set()

    def snapshot(self):
        with self.lock:
            result = dict(self.result, monitoring=self.active)
        result['age_s'] = round(max(0, time.time()-result['checked_at']), 1) if 'checked_at' in result else None
        return result

    def _run(self):
        while not self.stop.is_set():
            self.wake.wait(.5)
            self.wake.clear()
            with self.lock:
                now = time.monotonic()
                if self.stop.is_set():
                    break
                if self.pending is None and (not self.active or now < self.next_check):
                    continue
                requested, self.pending = self.pending, None
                repair = (self.active if requested is None else requested) and now >= self.next_repair
                self.next_check = now + self.interval
                if repair:
                    self.next_repair = now + self.retry
            try:
                result = self.probe(repair)
            except Exception:
                result = {'state': 'error', 'detail': 'No se pudo comprobar el puente; no se cambiaron rutas', 'heard': False}
            with self.lock:
                self.result = dict(result, checked_at=time.time(), heard=False)

    def close(self):
        self.stop.set()
        self.wake.set()
        # The shared helper stays alive: Codex/OBS may still be using it.
