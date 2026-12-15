"""Durable memory of ANONYMOUS avatar appearances met in Steam-local sessions (26821).

An appearance profile, never a person: no name, no account, no identity, no authority. It never
mixes with the reviewed Companion gallery (assets/companion-priority) nor with user-labelled profiles
(ProfileStore). It never grants motion, never seeds the tracker, never changes the walking
distance calibration and never overrides manual/priority/profile ownership.

Recording (independent evidence only)
  * an EPISODE starts only at an independent anonymous acquisition (four fresh confirmations of
    an isolated stranger, engine 'anonymous_acquired'). Priority, manual, profile, session-matcher
    and resemblance-recovered ('anonymous_recovered') tracks never record;
  * a SAMPLE is taken only when the detector corroborated the tracker with the immutable lock
    (tracking_continuity: 'Seguimiento corroborado'), the person is the only detection, the box is a
    full body (h/w >= 1.6: torso-only rejected), not cut by a frame edge, confident (>= .75), agrees
    with the IMMUTABLE first reference of the lock (colour >= .72, layout >= .60: the occluder or a
    crossing person cannot teach a new appearance), at least .9 s after the previous sample and from
    a different image (exact digest);
  * an episode is COMMITTED after >= 4 samples spanning >= 3 s in one world/capture context.
    A world/source/owner change or a priority take-over ends or discards it.
Reuse (observation only)
  * `recognize` compares ONE current-detector box with stored samples (never the background, never a
    stale box) and abstains with competitors (another current person close in likeness, or two
    profiles close to each other). A recognised re-encounter is reported, counted as metadata and
    NEVER added to that profile's samples: a resemblance can never teach the memory (no recursion).
Promotion
  * every profile stays 'candidata'. A durable 'confirmada' level would need evidence we do not have
    (independent proof that two encounters are the same avatar without using resemblance), so it is
    NOT enabled; `promotion` says why.
"""
import hashlib
import json
import math
import os
import time
import uuid
from pathlib import Path
import numpy as np
from .anonymous import appearance, body_parts, likeness, part_likeness, people, crossing
from .targeting import iou

SCHEMA = 1
MAX_PROFILES = 64
MAX_SAMPLES = 6
SAMPLE_GAP_S = .9
COMMIT_SAMPLES = 4
COMMIT_SPAN_S = 3.
MIN_CONFIDENCE = .75
MIN_ASPECT = 1.6               # full body; a torso-only/upper-body box is squatter
EDGE_PX = 3                    # a box touching the frame edge is a truncated view
REF_COLOR = .72                # agreement with the lock's immutable reference (same as view learning)
REF_PARTS = .60
MATCH_COLOR = .72              # recognition of a stored appearance
MATCH_PARTS = .60
MARGIN = .10                   # competitor / second-profile margin (same as anonymous recovery)
NOT_PROMOTED = ('sin habilitar: no hay evidencia independiente de que dos encuentros sean el mismo avatar '
                'sin usar el propio parecido; el reencuentro se anota pero no promueve')


def _iso(t=None):
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(time.time() if t is None else t))


def _vec(v):
    return [round(float(x), 5) for x in v]


def _digest(frame, box):
    x, y, w, h = map(int, box[:4])
    crop = np.ascontiguousarray(frame[max(0, y):y + h, max(0, x):x + w])
    return hashlib.blake2b(crop.tobytes(), digest_size=12).hexdigest()


def full_body_view(box, shape):
    """Geometry of a recordable view: whole body, inside the frame."""
    x, y, w, h = box[:4]; H, W = shape[:2]
    if not all(math.isfinite(v) for v in (x, y, w, h)) or w <= 0 or h <= 0:
        return False, 'caja inválida'
    if h / w < MIN_ASPECT:
        return False, 'vista parcial (torso o recorte)'
    if x < EDGE_PX or y < EDGE_PX or x + w > W - EDGE_PX or y + h > H - EDGE_PX:
        return False, 'cortada por el borde'
    return True, 'ok'


class AppearanceMemory:
    def __init__(self, path, clock=time.monotonic, session=None):
        self.path = Path(path); self.clock = clock
        self.session = session or uuid.uuid4().hex[:12]
        self.profiles = []; self.load_error = None
        self.episode = None; self.last = dict(state='inactiva', reason='sin episodio')
        self.counts = dict(samples=0, rejected=0, committed=0, reencounters=0, discarded=0, abstained=0)
        self._load()

    # ------------------------------------------------------------------ durable store
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf8'))
            if data.get('schema') != SCHEMA or not isinstance(data.get('profiles'), list):
                raise ValueError('esquema desconocido')
            self.profiles = [p for p in data['profiles'] if p.get('kind') == 'avatar_appearance'
                             and p.get('human_identity') is False and p.get('samples')]
        except FileNotFoundError:
            self.profiles = []
        except Exception as exc:
            # Keep the damaged file as evidence; never silently overwrite it.
            self.load_error = type(exc).__name__ + ': ' + str(exc)[:120]; self.profiles = []
            try:
                self.path.replace(self.path.with_name(self.path.name + '.corrupt-%d' % int(time.time())))
            except OSError:
                pass

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + '.tmp')
        tmp.write_text(json.dumps(dict(schema=SCHEMA, note='apariencias de avatar anónimas; no identidad humana',
                                       profiles=self.profiles), ensure_ascii=False, indent=1), encoding='utf8')
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ episodes
    def begin(self, scope, frame, box, stamp, reference, part_reference, world_known=False, source='vrchat'):
        """Independent anonymous acquisition only. scope = (generation, selection, owner, world)."""
        self.end('nuevo episodio')
        self.episode = dict(id=uuid.uuid4().hex, scope=scope, reference=reference, parts=part_reference,
                            samples=[], digests=set(), last=float('-inf'), recovered=False, committed=None,
                            matched=None, world_known=bool(world_known), source=source, started=_iso())
        self.last = dict(state='episodio', reason='adquisición anónima independiente')

    def mark_recovered(self):
        """Resemblance recovery: later samples would be learnt from a parecido. Stop recording."""
        if self.episode is not None:
            self.episode['recovered'] = True
            self.last = dict(state='episodio', reason='recuperada por parecido: no se registran más muestras')

    def discard(self, reason):
        """Priority/manual/profile take-over: this was not an anonymous stranger. Forget the episode
        and remove the candidate it created (nothing from it may remain as an anonymous memory)."""
        ep = self.episode; self.episode = None
        if ep is None:
            return
        if ep['committed'] is not None:
            self.profiles = [p for p in self.profiles if p['id'] != ep['committed']]
            self.save()
        elif ep['matched'] is not None:
            for p in self.profiles:
                if p['id'] == ep['matched'] and p.get('reencounters', 0) > 0:
                    p['reencounters'] -= 1
            self.save()
        self.counts['discarded'] += 1; self.last = dict(state='descartado', reason=reason)

    def end(self, reason):
        ep = self.episode; self.episode = None
        if ep is not None and ep['committed'] is None and ep['matched'] is None:
            self.last = dict(state='sin guardar', reason=reason + ': muestras insuficientes')

    def tick(self, scope):
        """Called every loop with the current anonymous scope (None if the owner is not anonymous)."""
        if self.episode is not None and scope != self.episode['scope']:
            self.end('fin del episodio (cambio de dueño, fuente o mundo)')

    # ------------------------------------------------------------------ samples
    def sample_ok(self, frame, box, candidates, ep):
        options = people(candidates or (), frame.shape)
        same = [c for c in options if iou(c, box) > .60]
        if len(same) != 1:
            return None, 'sin detección actual única sobre la caja'
        c = same[0]
        if len(options) != 1 or any(o is not c and crossing(o, c) for o in options):
            return None, 'otra persona en escena (cruce u oclusión posible)'
        if c[4] < MIN_CONFIDENCE:
            return None, 'detección poco segura'
        ok, why = full_body_view(c, frame.shape)
        if not ok:
            return None, why
        ref = appearance(frame, c); parts = body_parts(frame, c)
        if ref is None or any(p is None for p in parts):
            return None, 'recorte inválido'
        if likeness(ep['reference'], ref) < REF_COLOR or part_likeness(ep['parts'], parts) < REF_PARTS:
            return None, 'no coincide con la referencia inmutable (posible oclusor)'
        return (c, ref, parts), 'ok'

    def observe(self, scope, frame, box, candidates, stamp, corroborated):
        """One corroborated tracking frame of the current anonymous episode."""
        ep = self.episode
        if ep is None or scope != ep['scope'] or ep['recovered'] or not corroborated or not math.isfinite(stamp):
            return None
        if stamp - ep['last'] < SAMPLE_GAP_S:
            return None
        got, why = self.sample_ok(frame, box, candidates, ep)
        if got is None:
            self.counts['rejected'] += 1; self.last = dict(state='episodio', reason=why); return None
        c, ref, parts = got
        digest = _digest(frame, c)
        if digest in ep['digests']:
            self.counts['rejected'] += 1; self.last = dict(state='episodio', reason='imagen repetida'); return None
        ep['digests'].add(digest); ep['last'] = stamp
        H = frame.shape[0]
        ep['samples'].append(dict(stamp=stamp, t=_iso(), features=_vec(ref), parts=[_vec(p) for p in parts],
                                  height=round(c[3] / H, 4), aspect=round(c[3] / max(1., c[2]), 3),
                                  confidence=round(float(c[4]), 3)))
        self.counts['samples'] += 1
        self.last = dict(state='episodio', reason='muestra %d registrada' % len(ep['samples']))
        return self._maybe_commit(ep, stamp)

    def _maybe_commit(self, ep, stamp):
        rows = ep['samples']
        if len(rows) < COMMIT_SAMPLES or rows[-1]['stamp'] - rows[0]['stamp'] < COMMIT_SPAN_S:
            return None
        if ep['committed'] is not None:
            # Same independent episode: the profile may gain distinct views up to the bound.
            p = next((p for p in self.profiles if p['id'] == ep['committed']), None)
            if p is not None and len(p['samples']) < MAX_SAMPLES:
                p['samples'].append(self._stored(rows[-1])); p['last_seen'] = _iso(); self.save()
            return None
        if ep['matched'] is not None:
            return None
        # Before creating, is this a re-encounter of a stored appearance? (independent episode,
        # decided on the episode's own samples). A match is metadata only, never new samples.
        hit = self._best(rows[0]['features'], rows[0]['parts'])
        if hit is not None:
            p, _ = hit
            p['reencounters'] = p.get('reencounters', 0) + 1; p['last_seen'] = _iso()
            ep['matched'] = p['id']; self.counts['reencounters'] += 1; self.save()
            self.last = dict(state='reencuentro', reason='apariencia ya guardada; no se aprende del parecido',
                             profile=p['id'], label=p['label'])
            return dict(kind='reencounter', profile=p['id'], label=p['label'])
        n = 1 + max([int(p['label'].rsplit(' ', 1)[-1]) for p in self.profiles
                     if p['label'].rsplit(' ', 1)[-1].isdigit()] or [0])
        p = dict(id=uuid.uuid4().hex, label='Apariencia anónima %d' % n, kind='avatar_appearance',
                 human_identity=False, name=None, status='candidata', promotion=dict(enabled=False, reason=NOT_PROMOTED),
                 created=_iso(), last_seen=_iso(), encounters=1, reencounters=0,
                 provenance=dict(origin='anonymous_acquired', episode=ep['id'], session=self.session,
                                 source=ep['source'], world_known=ep['world_known'], started=ep['started']),
                 samples=[self._stored(r) for r in rows[:MAX_SAMPLES]])
        self.profiles.append(p)
        if len(self.profiles) > MAX_PROFILES:
            self.profiles.sort(key=lambda q: q['last_seen']); self.profiles = self.profiles[-MAX_PROFILES:]
        ep['committed'] = p['id']; self.counts['committed'] += 1; self.save()
        self.last = dict(state='guardada', reason='episodio estable y aislado', profile=p['id'], label=p['label'])
        return dict(kind='committed', profile=p['id'], label=p['label'])

    @staticmethod
    def _stored(r):
        return {k: r[k] for k in ('t', 'features', 'parts', 'height', 'aspect', 'confidence')}

    # ------------------------------------------------------------------ recognition (observation only)
    def _score(self, p, ref, parts):
        best = (0., 0.)
        for s in p['samples']:
            f = np.asarray(s['features'], np.float32); sp = tuple(np.asarray(x, np.float32) for x in s['parts'])
            score = (likeness(f, np.asarray(ref, np.float32)), part_likeness(sp, tuple(np.asarray(x, np.float32) for x in parts)))
            if min(score) > min(best):
                best = score
        return best

    def _best(self, ref, parts):
        ranked = []
        for p in self.profiles:
            color, layout = self._score(p, ref, parts)
            if color >= MATCH_COLOR and layout >= MATCH_PARTS:
                ranked.append((.6 * color + .4 * layout, p))
        ranked.sort(key=lambda t: t[0], reverse=True)
        if not ranked or (len(ranked) > 1 and ranked[0][0] - ranked[1][0] < MARGIN):
            return None
        return ranked[0][1], ranked[0][0]

    def recognize(self, frame, box, candidates):
        """Does this CURRENT detector box look like a stored appearance? Abstains with competitors."""
        options = people(candidates or (), frame.shape)
        same = [c for c in options if iou(c, box) > .60]
        if len(same) != 1:
            return None, 'sin detección actual única'
        c = same[0]
        if any(o is not c and crossing(o, c) for o in options):
            self.counts['abstained'] += 1; return None, 'cruce: abstención'
        ref = appearance(frame, c); parts = body_parts(frame, c)
        if ref is None or any(p is None for p in parts):
            return None, 'recorte inválido'
        hit = self._best(ref, parts)
        if hit is None:
            return None, 'sin apariencia guardada inequívoca'
        p, score = hit
        # A second current person who also resembles that appearance: abstain.
        for o in options:
            if o is c:
                continue
            oref = appearance(frame, o); oparts = body_parts(frame, o)
            if oref is None or any(x is None for x in oparts):
                continue
            ocolor, olayout = self._score(p, oref, oparts)
            if ocolor >= MATCH_COLOR - MARGIN and olayout >= MATCH_PARTS - MARGIN:
                self.counts['abstained'] += 1; return None, 'competidor parecido: abstención'
        return dict(profile=p['id'], label=p['label'], score=round(score, 3), status=p['status'],
                    human_identity=False), 'apariencia vista antes (solo observación)'

    def status(self):
        ep = self.episode
        return dict(profiles=len(self.profiles), candidates=sum(p['status'] == 'candidata' for p in self.profiles),
                    episode=None if ep is None else dict(samples=len(ep['samples']), recovered=ep['recovered'],
                                                         committed=ep['committed'] is not None, matched=ep['matched'] is not None),
                    last=dict(self.last), counts=dict(self.counts), load_error=self.load_error,
                    note='apariencias anónimas; no identidad, no nombre, no autoridad, no movimiento')
