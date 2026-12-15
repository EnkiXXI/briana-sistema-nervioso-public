"""Local speech evidence for barge-in; not identity, consent, ASR or a stop gate.

Uses the existing Silero v6 weights shipped with faster-whisper (MIT).
No recording/network/GPU. One recurrent state per microphone session.
"""
from pathlib import Path
import numpy as np


class SpeechGate:
    def __init__(self, model_path=None):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = opts.intra_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.log_severity_level = 4
        path = model_path or Path(__file__).resolve().parents[1] / 'assets/silero_vad_v6.onnx'
        self.session = ort.InferenceSession(str(path), sess_options=opts, providers=['CPUExecutionProvider'])
        self.reset()

    def reset(self):
        self.buffer = bytearray()
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros(64, dtype=np.float32)
        self.probability = self.speech_seconds = self.quiet_seconds = 0.0

    def feed(self, pcm):
        self.buffer.extend(pcm)
        while len(self.buffer) >= 1024:
            chunk = np.frombuffer(bytes(self.buffer[:1024]), dtype='<i2').astype(np.float32) / 32768
            del self.buffer[:1024]
            block = np.concatenate((self.context, chunk))[None, :]
            out, self.h, self.c = self.session.run(None, {'input': block, 'h': self.h, 'c': self.c})
            self.context = chunk[-64:].copy()
            self.probability = float(np.asarray(out).ravel()[-1])
            if self.probability >= .6:
                self.speech_seconds += .032
                self.quiet_seconds = 0.0
            else:
                self.quiet_seconds += .032
                if self.quiet_seconds >= .096:
                    self.speech_seconds = 0.0
        return self.speech_seconds >= .32 and self.quiet_seconds < .096


def permits_barge_in(gate):
    """Missing/failing classifier must not fall back to cancelling on noise."""
    return gate is not None and gate.speech_seconds >= .32 and gate.quiet_seconds < .096
