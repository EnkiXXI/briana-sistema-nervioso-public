"""Shared normalization for short spoken safety commands (0.1.9).

Exact whole-utterance phrases only: a narrative that merely contains «para»
is not an order. Punctuation, accents and casing produced by Whisper
(«Briana, para.», «¡Briana, detente!») are ignored. No device or network I/O.
"""
import re
import unicodedata

# General body stop: pauses the whole session (same set as 0.1.8).
STOP = frozenset({'para', 'alto', 'detente', 'briana para', 'briana detente', 'briana alto',
                  'briana detente por favor', 'para por favor', 'alto por favor'})
# Flight-specific phrases (0.1.8 wing_flight.voice_stop) also stop the body.
FLIGHT_STOP = frozenset({'briana para', 'briana detente', 'briana deja de subir', 'deten el ascenso',
                         'para el vuelo', 'briana para el vuelo', 'briana detente por favor'})


def normalize(text):
    text = ''.join(c for c in unicodedata.normalize('NFD', str(text).casefold())
                   if unicodedata.category(c) != 'Mn')
    return ' '.join(re.findall(r'[a-z]+', text))


def is_flight_stop(text):
    return normalize(text) in FLIGHT_STOP


def is_stop(text):
    """Any accepted stop phrase, general or flight-specific."""
    clean = normalize(text)
    return clean in STOP or clean in FLIGHT_STOP
