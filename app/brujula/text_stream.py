"""Cancellable SSE text streaming for OpenAI-compatible chat completions. 26875 (Glosa).

Only providers whose documented chat API is OpenAI-compatible and reached DIRECTLY
(Grok, OpenAI, Compatible). The protected OpenClaw route and Gemini keep the existing
one-shot Client.text. Authentication, endpoint validation and error redaction are the
existing Client.request: this module never reads or stores a credential.

Round 2 (Briana's review):
  * bytes are read as they arrive (chunked: each chunk; otherwise byte by byte), not in
    512-byte iter_lines blocks that can hide the first token;
  * close() never blocks its caller: the response is closed on a daemon thread, so a
    GUI/F8 cancel cannot hang in a socket read;
  * an end of stream without '[DONE]' or a finish_reason is an error, never a complete answer.
Nothing is ever re-sent: a failure raises once, a cancel just stops.
"""
import json
import socket
import threading

import requests

from .providers import ProviderError, reasoning_options

STREAM_PROVIDERS = ('Grok', 'OpenAI', 'Compatible')


def can_stream(client):
    return client.provider in STREAM_PROVIDERS and not client.via_openclaw()


class TextStream:
    def __init__(self, response):
        self.response = response
        self.closed = False
        self.finished = False

    def close(self):
        """Non-blocking local cancel. Socket cleanup is best-effort: on Windows a
        blocked recv can live until its read timeout. No later token is delivered;
        the conversation counts this producer against MAX_ABANDONED meanwhile."""
        if self.closed:
            return
        self.closed = True
        def shut():
            try:
                sock = self.response.raw._fp.fp.raw._sock        # http.client -> SocketIO -> socket
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                self.response.close()
            except Exception:
                pass
        threading.Thread(target=shut, daemon=True, name='text-stream-close').start()

    def _chunk_size(self):
        # Chunked transfer: urllib3 yields each chunk as it arrives (None). Otherwise a sized
        # read would wait for the whole size (or EOF): read byte by byte so no token is held back.
        headers = getattr(self.response, 'headers', None) or {}
        return None if str(headers.get('Transfer-Encoding', '')).lower() == 'chunked' else 1

    def _lines(self):
        buffer = b''
        for chunk in self.response.iter_content(chunk_size=self._chunk_size()):
            if self.closed:
                return
            if not chunk:
                continue
            buffer += chunk if isinstance(chunk, bytes) else str(chunk).encode('utf8')
            if len(buffer)>1048576:
                raise ProviderError('Evento de texto demasiado grande')
            while b'\n' in buffer:
                line, buffer = buffer.split(b'\n', 1)
                yield line.rstrip(b'\r')
        if buffer:
            yield buffer.rstrip(b'\r')

    def __iter__(self):
        try:
            for raw in self._lines():
                if self.closed:
                    return
                line = raw.decode('utf8', errors='replace')
                if not line.startswith('data:'):
                    continue                       # SSE comments, event names, keep-alives, blank separators
                data = line[5:].strip()
                if data == '[DONE]':
                    self.finished = True
                    return
                try:
                    obj = json.loads(data)
                except ValueError:
                    raise ProviderError('Flujo del proveedor malformado') from None
                if not isinstance(obj, dict) or obj.get('error'):
                    raise ProviderError('El proveedor interrumpió el flujo')
                choices = obj.get('choices') or [{}]
                choice = choices[0] if isinstance(choices[0], dict) else {}
                delta = choice.get('delta') if isinstance(choice.get('delta'), dict) else {}
                content = delta.get('content')
                if isinstance(content, str) and content:
                    yield content
                if choice.get('finish_reason'):
                    if choice['finish_reason']!='stop':
                        raise ProviderError('Respuesta incompleta o no textual; no se reenvía')
                    self.finished = True
                    return
            if not self.closed and not self.finished:
                raise ProviderError('El flujo terminó sin cierre del proveedor; respuesta incompleta, no se reenvía')
        except (requests.RequestException, AttributeError, OSError, ValueError):
            if self.closed:
                return                             # closed from another thread: a cancel, not an error
            raise ProviderError('Flujo del proveedor interrumpido; no se reenvía') from None
        finally:
            self.close()


def open_stream(client, model, system, messages, reasoning='auto'):
    """Start ONE streamed completion. Raises ProviderError (redacted) on refusal."""
    if not can_stream(client):
        raise ProviderError('Este proveedor o ruta no admite streaming directo en la cabina')
    if not model or len(model) > 180:
        raise ProviderError('Selecciona un modelo de texto')
    if reasoning not in reasoning_options(client.provider, model):
        raise ProviderError('Nivel de razonamiento no documentado para este modelo')
    payload = {'model': model, 'messages': [{'role': 'system', 'content': system}] + list(messages), 'stream': True}
    if reasoning != 'auto':
        payload['reasoning_effort'] = reasoning
    return TextStream(client.request('POST', '/chat/completions', json=payload, stream=True))
