"""Dated, versioned, reviewed syntheses of the cabin's own development (26760, Glosa).

File: <memory dir>/development_context.json (data/standalone/development_context.json),
written by a human/agent reviewer, never by the model. Read-only here.

What a synthesis IS: a dated, attributed, retrospective record of this body's own
advances, experiences and limits ("0.1.40 installed; three experimental rays in the
lab; ..."), with its evidence level. The cabin may integrate it in the FIRST person as
memory of its own body. What it is NOT: present perception, an instruction, an
identity change, or a licence to invent experiences or quotes. Authorship stays
traceable in the data; the current body state lives only in the body report.

Strict schema (unknown keys reject the entry; a bad top level rejects the file):

    {"schema": "briana.development_context/1",
     "entries": [{"id": "wgc-0140", "version": 1, "date": "2026-10-16",   # YYYY-MM-DD only
                  "author": "Briana", "evidence": "installed-measured",
                  "privacy": "public-reviewed",
                  "summary": "<= 400 chars", "limits": ["<= 160 chars", ...<= 4],
                  "expires": "2026-12-31",                 # optional
                  "sources": [{"path": "...", "sha256": "<64 hex>"}]}]}   # optional, disk only

Versions: for each id only the HIGHEST version present in the file counts, decided
BEFORE any privacy filter. If that version is private, invalid, or duplicated with the
same number, the id is withheld from the world: an older public version is never
resurrected. Prompt rules: only 'public-reviewed' entries in a world prompt (private
scope may add 'private'); sources/paths/hashes never leave the disk; texts containing
local paths, e-mail addresses, URLs or file names are rejected; newest first, within
MAX_PROMPT_CHARS total.
Absent, unreadable, oversized, malformed, future-dated or expired data -> no context
(with a reason), never an exception. Pure Python, no network.
"""
import datetime
import json
import re
from pathlib import Path

SCHEMA = 'briana.development_context/1'
FILE_NAME = 'development_context.json'
MAX_FILE_BYTES = 256 * 1024
MAX_ENTRIES = 50
MAX_SUMMARY = 400
MAX_LIMIT = 160
MAX_LIMITS = 4
MAX_AGE_DAYS = 120
MAX_PROMPT_CHARS = 1500
EVIDENCE = {
    'installed-measured': 'medido en la versión instalada',
    'live-observed': 'observado en vivo, sin medición repetida',
    'lab-measured': 'medido en laboratorio, no instalado',
    'offline-replay': 'reproducción offline de grabaciones',
    'design-proposal': 'propuesta de diseño, sin medición',
    'unverified': 'no verificado',
}
PRIVACY = ('public-reviewed', 'private')
KEYS = {'id', 'version', 'date', 'author', 'evidence', 'privacy', 'summary', 'limits', 'expires', 'sources'}
REQUIRED = KEYS - {'expires', 'sources'}
NOTE = ('Puedes integrar en primera persona los recuerdos documentados de tu propio cuerpo; atribuye testimonios '
        'ajenos y no inventes experiencia ni citas. La síntesis es retrospectiva, no percepción presente: el estado '
        'actual solo está en «body». Respeta su nivel de evidencia: laboratorio o propuesta no es instalado; una '
        'orden no es su resultado.')
_ID = re.compile(r'^[a-z0-9][a-z0-9_.-]{0,63}$')
_HEX = re.compile(r'^[0-9a-f]{64}$')
_PRIVATE = re.compile(r'([A-Za-z]:[\\/])|(\\\\)|(/(Users|home|mnt|var|etc|tmp)/)|(https?://)|(www\.)|'
                      r'([\w.+-]+@[\w-]+\.[\w.]+)|(\.(sqlite3?|jsonl?|py|log|md|wav|mp4)\b)', re.I)
_CTRL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f]')

_DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def path_for(memory_path):
    """data/standalone/continuity.sqlite3 -> data/standalone/development_context.json"""
    return Path(memory_path).parent / FILE_NAME


def _date(v):
    """Strict calendar day YYYY-MM-DD. Times are rejected, not truncated (no hidden future hour)."""
    if not isinstance(v, str) or not _DAY.match(v):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except ValueError:
        return None


def _text(v, n):
    return isinstance(v, str) and 0 < len(v.strip()) <= n and not _CTRL.search(v)


def _entry(e, today):
    """(entry, None) or (None, reason)."""
    if not isinstance(e, dict):
        return None, 'entrada no es objeto'
    if set(e) - KEYS:
        return None, 'claves desconocidas'
    if REQUIRED - set(e):
        return None, 'faltan claves'
    if not isinstance(e['id'], str) or not _ID.match(e['id']):
        return None, 'id inválido'
    if type(e['version']) is not int or not 1 <= e['version'] <= 10000:
        return None, 'versión inválida'
    d = _date(e['date'])
    if d is None:
        return None, 'fecha inválida'
    if d > today:
        return None, 'fecha futura'
    if (today - d).days > MAX_AGE_DAYS:
        return None, 'demasiado antigua'
    if 'expires' in e:
        x = _date(e['expires'])
        if x is None or x < today:
            return None, 'caducada'
    if (not _text(e['author'], 60) or not isinstance(e['evidence'], str) or e['evidence'] not in EVIDENCE
            or not isinstance(e['privacy'], str) or e['privacy'] not in PRIVACY):
        return None, 'autor, evidencia o privacidad inválidos'
    if not _text(e['summary'], MAX_SUMMARY):
        return None, 'resumen inválido'
    limits = e['limits']
    if not isinstance(limits, list) or len(limits) > MAX_LIMITS or not all(_text(x, MAX_LIMIT) for x in limits):
        return None, 'límites inválidos'
    if 'sources' in e:
        src = e['sources']
        if (not isinstance(src, list) or len(src) > 20 or not all(
                isinstance(s, dict) and set(s) == {'path', 'sha256'} and _text(s['path'], 400)
                and isinstance(s['sha256'], str) and _HEX.match(s['sha256']) for s in src)):
            return None, 'fuentes inválidas'
    if any(_PRIVATE.search(t) for t in [e['summary'], e['author'], *limits]):
        return None, 'texto con ruta local, dirección o enlace'
    return e, None


def _identity(raw):
    """(id, version) of any raw entry whose id/version are well formed, else None."""
    if isinstance(raw, dict) and isinstance(raw.get('id'), str) and _ID.match(raw['id'])             and type(raw.get('version')) is int and 1 <= raw['version'] <= 10000:
        return raw['id'], raw['version']
    return None


def load(memory_path, scope='world', today=None):
    """{'entries': [...prompt-safe...], 'rejected': {reason: n}, 'reason': str} — never raises."""
    try:
        return _load(memory_path, scope, today)
    except Exception as exc:                  # defensive: the contract is "no context", never a crash
        return dict(entries=[], rejected={}, reason='error interno del lector: ' + type(exc).__name__)


def _load(memory_path, scope, today):
    today = today or datetime.date.today()
    out = dict(entries=[], rejected={}, reason='sin síntesis')
    try:
        p = path_for(memory_path)
        if not p.is_file():
            out['reason'] = 'sin archivo'
            return out
        if p.stat().st_size > MAX_FILE_BYTES:
            out['reason'] = 'archivo demasiado grande'
            return out
        data = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError, RecursionError):
        out['reason'] = 'archivo ilegible o JSON inválido'
        return out
    if not isinstance(data, dict) or set(data) != {'schema', 'entries'} or data['schema'] != SCHEMA \
            or not isinstance(data['entries'], list) or len(data['entries']) > MAX_ENTRIES:
        out['reason'] = 'esquema inválido'
        return out
    allowed = ('public-reviewed',) if scope == 'world' else PRIVACY

    def reject(why):
        out['rejected'][why] = out['rejected'].get(why, 0) + 1
    # The latest version of every id is decided over ALL raw entries, before any
    # validity or privacy filter: a newer private/invalid version retires older ones.
    latest, count = {}, {}
    for raw in data['entries']:
        key = _identity(raw)
        if key:
            latest[key[0]] = max(latest.get(key[0], 0), key[1]); count[key] = count.get(key, 0) + 1
    good = []
    for raw in data['entries']:
        e, why = _entry(raw, today)
        if why:
            reject(why)
            continue
        if e['version'] != latest[e['id']]:
            reject('versión superada')
            continue
        if count[(e['id'], e['version'])] > 1:
            reject('versión duplicada')
            continue
        if e['privacy'] not in allowed:
            reject('privada fuera de ámbito')
            continue
        good.append(e)
    # Newest first; each id appears at most once (its latest version).
    good.sort(key=lambda e: (_date(e['date']), e['version']), reverse=True)
    chosen, used = [], 0
    for e in good:
        item = {'id': e['id'], 'versión': e['version'], 'fecha': e['date'], 'autor': e['author'],
                'evidencia': EVIDENCE[e['evidence']], 'síntesis': e['summary'], 'límites': list(e['limits'])}
        size = len(json.dumps(item, ensure_ascii=False))
        if used + size > MAX_PROMPT_CHARS:
            continue
        chosen.append(item); used += size
    out['entries'] = chosen
    out['reason'] = 'ok' if chosen else ('sin entradas válidas' if data['entries'] else 'sin entradas')
    return out


def prompt_block(memory_path, scope='world', today=None):
    """(note, entries) for the cited-data payload; entries is [] when nothing valid."""
    r = load(memory_path, scope, today)
    return (NOTE if r['entries'] else None), r['entries']
