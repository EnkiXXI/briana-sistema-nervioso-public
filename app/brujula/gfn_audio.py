"""Hot-plug input recovery. Only GFN playback may be rerouted; never defaults/mixer.

The selected B2 input remains the preferred mix when its clock and bridge are
available. Otherwise capture GFN's dedicated VAIO3 render endpoint directly.
Never capture the default desktop output or CABLE (our own voice).
"""
import json
import queue
import threading
import time
from .game_target import GAME_LABEL

AUTO_LABEL = 'Recuperar escucha de GFN al desconectar las gafas'


def select_route(snapshot):
    """Pure decision over a fresh Windows snapshot; silence is not a fault."""
    if not snapshot.get('target'):
        return ('waiting', '', 'Salida aislada VAIO3 ausente o ambigua')
    if snapshot.get('foreign'):
        return ('waiting', '', 'Otra aplicación usa VAIO3; no capturo una mezcla ajena')
    if not snapshot.get('gfn_active'):
        return ('waiting', '', GAME_LABEL+' sin sesión de audio activa')
    if not snapshot.get('on_target'):
        return ('waiting', '', 'Recuperando la salida aislada de '+GAME_LABEL)
    if snapshot.get('mix_ready'):
        return ('mix', snapshot['input_key'], 'Escucha B2 · mezcla disponible')
    return ('direct', snapshot['target'], 'Escucha directa '+GAME_LABEL+' · independiente de Virtual Desktop')


class SignalWatch:
    """Repeated evidence of rendered sound without input; never mere silence."""
    def __init__(self):
        self.misses = 0

    def stalled(self, mixing, source_peak, input_recent):
        if mixing and source_peak > .005 and not input_recent:
            self.misses += 1
        else:
            self.misses = 0
        return self.misses >= 3


class RouteLatch:
    """Abstain immediately on loss; require two fresh polls before (re)opening."""
    def __init__(self):
        self.candidate = None
        self.count = 0
        self.current = ('waiting', '')

    def update(self, route):
        key = route[:2]
        if key[0] == 'waiting':
            self.candidate = None
            self.count = 0
            self.current = key
        elif key != self.current:
            if key != self.candidate:
                self.candidate, self.count = key, 1
            else:
                self.count += 1
            # Stop the previous path immediately: never mix old and new buffers.
            self.current = key if self.count >= 2 else ('waiting', '')
        else:
            self.candidate, self.count = key, 2
        return self.current


class AdaptiveMicrophone:
    """Single-owner capture worker. Its close joins before another mic may start."""
    POLL_SECONDS = 2.
    def __init__(self, key, rate=16000, status=None, backend_factory=None):
        self.key, self.rate = key, rate
        self.status = status or (lambda state: None)
        self.backend_factory = backend_factory
        self.queue = queue.Queue(maxsize=25)
        self.stop = threading.Event()
        self.thread = None
        self.gap = threading.Event()
        self.last_received = time.monotonic()
        self.state = {'mode': 'starting', 'heard': False}
        self.blocks = 0
        self.last_signal = None
        self.input_gaps = 0

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name='GFN-audio-route')
        self.thread.start()
        return self

    def _clear(self):
        while True:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                break
        self.gap.set()

    def _report(self, mode, detail):
        state = {'mode': mode, 'detail': detail, 'time': time.time(), 'heard': False,
                 'pcm_blocks': self.blocks, 'last_signal_at': self.last_signal,
                 'input_gaps': self.input_gaps}
        self.state = state
        self.status(dict(state))

    def _run(self):
        from .field_recording import FieldAudioTap
        recording=FieldAudioTap(self.rate)
        backend = stream = None
        latch = RouteLatch()
        active = ('waiting', '')
        next_poll = 0.
        retry_after = 0.
        mix_block_until = 0.
        signal_watch = SignalWatch()
        try:
            if self.backend_factory is None:
                from .gfn_audio_windows import Backend
                self.backend_factory = Backend
            backend = self.backend_factory(self.key, self.rate)
            while not self.stop.is_set():
                now = time.monotonic()
                if now >= next_poll:
                    next_poll = now + self.POLL_SECONDS
                    try:
                        snapshot = backend.snapshot()
                        if signal_watch.stalled(active[0] == 'mix', snapshot.get('source_peak', 0.),
                                self.last_signal is not None and time.time()-self.last_signal < 4.):
                            mix_block_until = now + 60.
                        if now < mix_block_until:
                            snapshot['mix_ready'] = False
                        desired = select_route(snapshot)
                        chosen = latch.update(desired)
                    except Exception as exc:
                        chosen = latch.update(('waiting', '', ''))
                        desired = ('waiting', '', 'Revisando ruta GFN: ' + type(exc).__name__)
                    if chosen != active:
                        if stream is not None:
                            stream.close()
                            stream = None
                        self._clear()
                        active = chosen
                    self._report(active[0], desired[2] if active[0] == desired[0] else 'Confirmando nueva ruta GFN')
                if self.stop.is_set():
                    break
                if stream is None and active[0] != 'waiting' and now >= retry_after:
                    try:
                        stream = backend.open(*active)
                    except Exception as exc:
                        retry_after = now + 3.
                        if active[0] == 'mix':
                            mix_block_until = now + 30.
                            next_poll = 0.
                        self._report('recovering', 'Reabriendo entrada GFN: ' + type(exc).__name__)
                pcm = None
                if stream is not None:
                    try:
                        pcm = stream.read()
                    except Exception as exc:
                        from .audio_io import AudioDiscontinuity
                        if isinstance(exc, AudioDiscontinuity):
                            self.input_gaps += 1
                            self._clear()
                            continue
                        stream.close()
                        stream = None
                        retry_after = now + 3.
                        if active[0] == 'mix':
                            mix_block_until = now + 30.
                            next_poll = 0.
                        self._clear()
                        self._report('recovering', 'Entrada GFN interrumpida: ' + type(exc).__name__)
                recording.feed(pcm,active[0])
                if pcm:
                    import numpy as np
                    self.blocks += 1
                    if np.max(np.abs(np.frombuffer(pcm, dtype='<i2').astype(np.int32))) > 100:
                        self.last_signal = time.time()
                    try:
                        self.queue.put_nowait(pcm)
                    except queue.Full:
                        self.input_gaps += 1
                        self._clear()
                # A living waiting worker is not a dead microphone. No old PCM
                # replay, no provider reconnect storm while an endpoint is absent.
                self.last_received = time.monotonic()
                self.stop.wait(.01)
        except Exception as exc:
            self._report('error', 'Recuperación GFN no disponible: ' + type(exc).__name__)
        finally:
            recording.close()
            if stream is not None:
                stream.close()
            if backend is not None:
                backend.close()
            self._clear()
            self._report('stopped', 'Recuperador GFN detenido')

    def read(self, timeout=.15):
        from .audio_io import AudioDiscontinuity
        if self.gap.is_set():
            self.gap.clear()
            raise AudioDiscontinuity('Cambio de ruta GFN; frase incompleta descartada')
        try:
            return self.queue.get(timeout=timeout)
        except queue.Empty:
            if self.thread and not self.thread.is_alive() and not self.stop.is_set():
                raise RuntimeError('El recuperador de audio GFN se detuvo')
            return None

    def close(self):
        self.stop.set()
        if self.thread and self.thread is not threading.current_thread():
            # Keep ownership until all COM/capture resources have closed.
            self.thread.join()
        self._clear()


def microphone(config, rate=16000, manual_factory=None, status=None):
    from .game_target import MODE
    from .local_audio import INPUT_KEY
    if MODE=='vrchat-local' and (getattr(config,'auto_gfn_audio',False) or config.input_device==INPUT_KEY):
        from .local_audio_backend import Backend
        return AdaptiveMicrophone(config.input_device,rate,status,backend_factory=Backend)
    if getattr(config, 'auto_gfn_audio', False):
        return AdaptiveMicrophone(config.input_device, rate, status)
    if manual_factory is None:
        from .audio_io import Microphone
        manual_factory = Microphone
    return manual_factory(config.input_device, rate)
