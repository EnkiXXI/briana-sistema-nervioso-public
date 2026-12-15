"""Persistent, selective body evidence and a common bounded packet for the dialogue. 26859.

What is stored (nothing else):
  * ascent results the controller ALREADY verified or refuted itself
    (visual_ascent.last_verification and ScenicRoam episode['verification']),
    keyed by the producer's own request_id inside a per-process boot namespace;
  * moving-order transitions of the motion owner, keyed by their recorded wall
    stamp (set once when the transition was appended), with NO result.

Rules (26859 rounds 2 and 3, after Briana's adversarial review):
  * identity never comes from now-age: jitter in age_s or a new summary never
    creates a second record; no stable id -> not consolidated;
  * dates are validated at capture: a summary in the future, older than
    SUMMARY_TTL, or an event without a valid age is not captured at all;
  * a negative result needs the controller's own measurement ('sin ganancia
    medida', complete driver receipt, finite measured gain BELOW the threshold);
    missing, stale, broken or inconsistent evidence is 'indeterminado', never failure;
  * temporal succession is not cause: orders carry no outcome, ascents are not
    linked to the orders around them;
  * no world provenance is invented: the events carry no world token of their
    own, so every record's world is unknown. The current snapshot's world is
    never attached to a past event (round 3: this replaced 'misma instancia');
  * the channel decides eligibility, and only an event captured within
    CHANNEL_FRESH_S of happening inherits the capture channel; an older one
    (backlog) gets 'desconocido' (eligible only for private prompts);
  * the ORIGINAL provenance (channel, date, boot) of a stored record is never
    changed: a later recapture can only turn its result into 'contradictorio';
  * only closed enums and fixed templates leave this module; no free text;
    nothing here is read by any motor/control module;
  * storage runs on a worker thread with a bounded queue: callers never wait on
    SQLite; failures and losses are reported, never shown as "zero records".
"""
import hashlib
import json
import math
import queue
import re
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import closing
from pathlib import Path

SCHEMA = 'agency_evidence/1'
BOOT_ID = uuid.uuid4().hex          # namespace of this process: session tokens restart with it
MAX_CACHE = 400
MAX_ROWS = 5000
MAX_QUEUE = 64
MAX_PACKET_CHARS = 2400
MAX_ASCENTS_LISTED = 6
MAX_ORDER_OWNERS = 6
ORDER_WINDOW_S = 24 * 3600
FUTURE_TOLERANCE = .05
SUMMARY_TTL = 3.                    # same limit as body_report: an older summary is not a capture source
CHANNEL_FRESH_S = 5.                # older events (backlog) do not inherit the capture channel
GAIN_THRESHOLD_U = 1.               # body_report's success threshold for a verified ascent
CLOSE_DRAIN_S = 2.
CHANNELS = ('world', 'private_pc')
ORIGINS = ('seguimiento', 'exploración')
RESULTS = ('ascenso_verificado', 'ascenso_no_verificado_medido', 'indeterminado', 'orden_sin_resultado_medido')
OWNERS = ('piloto', 'busqueda_automatica', 'reflejo_tacto', 'giro_tacto', 'maniobra', 'chat_mirada',
          'manual_mcp', 'exploracion_aerea', 'ascenso_visual', 'alas', 'agarre')
ORDER_CLASSES = ('pilot', 'search', 'reflex', 'touch_turn', 'maneuver', 'chat_look', 'manual_mcp')
MOTIVOS = ('ganancia_medida_en_pose_nueva', 'verificación_incompleta', 'recibo_incompleto',
           'pose_nueva_sin_ganancia_suficiente', 'medición_inconsistente', 'continuidad_pose_rota',
           'sin_medición_suficiente', 'contradictorio') + ORDER_CLASSES
VERTICAL = ('ascending', 'descending', 'stable_y', 'variable')
_REQUEST_ID = re.compile(r'^[A-Za-z0-9._-]{4,100}$')
_KEY_PART = re.compile(r'^[a-z_]{1,30}')
READING = ('registros observacionales del propio sistema, no frecuencias calibradas ni histórico exhaustivo; '
           'la sucesión temporal no implica causa; indeterminado no es fracaso; una orden registrada no prueba '
           'movimiento ni llegada')
COVERAGE = ('muestra en memoria: hasta %d registros más recientes; la base conserva hasta %d; n cuenta solo esa '
            'muestra filtrada por canal' % (MAX_CACHE, MAX_ROWS))
WORLD_NOTE = 'desconocido para todos los registros: los eventos no llevan token de mundo propio'


def _num(v):
    return v if type(v) in (int, float) and math.isfinite(v) else None


def _channel(c):
    return c if c in CHANNELS else 'desconocido'


def _enum(v, allowed, default='otro'):
    return v if v in allowed else default


def _iso(t):
    t = _num(t)
    if t is None or t <= 0:
        return None
    try:
        import datetime
        return datetime.datetime.fromtimestamp(t).astimezone().isoformat(timespec='seconds')
    except (OverflowError, OSError, ValueError):
        return None


def _key(*parts):
    return hashlib.sha256('|'.join(str(p) for p in parts).encode('utf8')).hexdigest()[:24]


def classify_ascent(v):
    """(resultado, motivo) of one controller verification dict; None if unusable."""
    if not isinstance(v, dict) or type(v.get('verified')) is not bool:
        return None
    r = v.get('receipt') if isinstance(v.get('receipt'), dict) else {}
    receipt_ok = r.get('state') == 'completed' and r.get('driver_ack') is True and r.get('neutral_confirmed') is True
    gain = _num(v.get('gain_u'))
    if v['verified']:
        if receipt_ok and gain is not None and gain >= GAIN_THRESHOLD_U:
            return 'ascenso_verificado', 'ganancia_medida_en_pose_nueva'
        return 'indeterminado', 'verificación_incompleta'
    reason = v.get('reason')
    if not receipt_ok:
        return 'indeterminado', 'recibo_incompleto'
    if reason == 'sin ganancia medida':
        measured = _num(v.get('measured_gain_u'))
        if measured is None:
            return 'indeterminado', 'sin_medición_suficiente'
        if measured >= GAIN_THRESHOLD_U:
            # "No gain" with a gain at/above threshold is inconsistent, not a negative.
            return 'indeterminado', 'medición_inconsistente'
        return 'ascenso_no_verificado_medido', 'pose_nueva_sin_ganancia_suficiente'
    if reason == 'escala o continuidad de Pose cambiada':
        return 'indeterminado', 'continuidad_pose_rota'
    return 'indeterminado', 'sin_medición_suficiente'


def summary_ok(state, now):
    """Capture source check: finite, positive, not future, not older than SUMMARY_TTL."""
    ts = _num(state.get('timestamp')) if isinstance(state, dict) else None
    return ts is not None and ts > 0 and ts <= now + FUTURE_TOLERANCE and now - ts <= SUMMARY_TTL


def extract(state, channel, boot_id=BOOT_ID, now=None):
    """Pure: candidate records from ONE fresh UI summary, judged at `now` (capture instant)."""
    now = time.time() if now is None else now
    if not summary_ok(state, now):
        return []
    channel = _channel(channel)
    ts = state['timestamp']
    s_age = max(0., now - ts)
    out = []
    ascent = state.get('visual_ascent') if isinstance(state.get('visual_ascent'), dict) else {}
    explore = state.get('air_explore') if isinstance(state.get('air_explore'), dict) else {}
    episode = explore.get('episode') if isinstance(explore.get('episode'), dict) else {}
    for origin, v in (('seguimiento', ascent.get('verification')), ('exploración', episode.get('verification'))):
        if not isinstance(v, dict):
            continue
        rid = v.get('request_id')
        if not isinstance(rid, str) or not _REQUEST_ID.match(rid):
            continue                                   # no stable identity: never consolidated
        age = _num(v.get('age_s'))
        if age is None or age < 0:
            continue                                   # no valid date: never a "recent" record
        c = classify_ascent(v)
        if c is None:
            continue
        total = s_age + age
        out.append(dict(key=_key(boot_id, 'ascenso', origin, rid), tipo='ascenso', origen=origin,
                        resultado=c[0], motivo=c[1], observado_wall=round(ts - age, 1),
                        canal=channel if total <= CHANNEL_FRESH_S else 'desconocido',
                        mundo=None, arranque=boot_id, esquema=SCHEMA))
    for e in list(state.get('owner_history') or [])[-16:]:
        if not isinstance(e, dict) or e.get('moving') is not True:
            continue
        wall = _num(e.get('recorded_wall'))
        if wall is None or wall <= 0 or wall > now + FUTURE_TOLERANCE:
            continue                                   # no stable identity or invalid date
        owner = _enum(e.get('owner'), OWNERS)
        m = _KEY_PART.match(str(e.get('reason_key') or ''))
        cls = _enum(m.group(0) if m else None, ORDER_CLASSES)
        session = e.get('session')
        session = list(session) if isinstance(session, (list, tuple)) else None
        out.append(dict(key=_key(boot_id, 'orden', repr(wall), owner, cls, repr(session)),
                        tipo='orden', origen=owner, resultado='orden_sin_resultado_medido', motivo=cls,
                        observado_wall=round(wall, 1),
                        canal=channel if now - wall <= CHANNEL_FRESH_S else 'desconocido',
                        mundo=None, arranque=boot_id, esquema=SCHEMA))
    return out


COLS = ('key', 'tipo', 'origen', 'resultado', 'motivo', 'observado_wall', 'canal', 'mundo', 'arranque', 'esquema')


class AgencyStore:
    """SQLite on a worker thread; callers only touch a bounded queue and a cache."""
    _registry = {}
    _registry_lock = threading.Lock()

    @classmethod
    def shared(cls, path):
        path = Path(path).resolve()
        with cls._registry_lock:
            store = cls._registry.get(path)
            if store is None or store.stopped.is_set() or store.closing.is_set():
                store = cls._registry[path] = cls(path)
            store.refs += 1
            return store

    def release(self):
        with AgencyStore._registry_lock:
            self.refs -= 1
            if self.refs > 0:
                return
            if AgencyStore._registry.get(self.path) is self:
                AgencyStore._registry.pop(self.path)
        self.close()

    def __init__(self, path, max_queue=MAX_QUEUE, start=True):
        self.path = Path(path)
        self.queue = queue.Queue(maxsize=max_queue)
        self.lock = threading.Lock()
        self.records = OrderedDict()
        self.seen = OrderedDict()
        self.status = 'cargando'
        self.error = None
        self.dropped = 0          # queue full: not stored now, retried on a later summary
        self.discarded = 0        # reached the worker but could not be persisted
        self.lost_on_close = 0    # still queued when the bounded drain at close ended
        self.refs = 0
        self.stopped = threading.Event()
        self.closing = threading.Event()
        self.thread = None
        if start:
            self.start()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name='agency-evidence')
            self.thread.start()

    def close(self, timeout=CLOSE_DRAIN_S):
        """Bounded drain: pending records are written for up to `timeout` s, the rest is counted as lost."""
        self.closing.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout)
        self.stopped.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(.5)
        with self.lock:
            self.lost_on_close = self.queue.qsize()

    # ---------------------------------------------------------------- callers
    def submit(self, records):
        """Non-blocking. Returns how many records were queued."""
        if self.closing.is_set():
            return 0
        sent = 0
        for r in records:
            mark = (r['resultado'], r['canal'])
            with self.lock:
                if self.seen.get(r['key']) == mark:
                    continue
                self.seen[r['key']] = mark
                self.seen.move_to_end(r['key'])
                while len(self.seen) > 4 * MAX_CACHE:
                    self.seen.popitem(last=False)
            try:
                self.queue.put_nowait(dict(r))
                sent += 1
            except queue.Full:
                with self.lock:
                    self.dropped += 1
                    self.seen.pop(r['key'], None)      # retried on a later summary
        return sent

    def snapshot(self):
        with self.lock:
            return dict(status=self.status, error=self.error, dropped=self.dropped, discarded=self.discarded,
                        lost_on_close=self.lost_on_close, pending=self.queue.qsize(),
                        cache_limit=MAX_CACHE, rows_limit=MAX_ROWS,
                        records=[dict(r) for r in self.records.values()])

    def flush(self, timeout=5.):
        """Test/evaluation helper: wait until queued records are processed."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.queue.unfinished_tasks == 0 and self.status != 'cargando':
                return True
            time.sleep(.01)
        return False

    # ---------------------------------------------------------------- worker
    def _connect(self):
        return closing(sqlite3.connect(str(self.path), timeout=2.))

    def _fail(self, exc):
        with self.lock:
            self.status = 'no_disponible'
            self.error = type(exc).__name__

    def _remember(self, r):
        self.records[r['key']] = r
        self.records.move_to_end(r['key'])
        while len(self.records) > MAX_CACHE:
            self.records.popitem(last=False)

    def _write(self, batch):
        """Insert new keys; on a different result for a stored key only the result changes
        ('contradictorio'): the ORIGINAL row (channel, date, boot, world) is kept and re-cached."""
        cached = []
        with self._connect() as db:
            for r in batch:
                row = db.execute('SELECT %s FROM agency_evidence WHERE key=?' % ','.join(COLS), (r['key'],)).fetchone()
                if row is None:
                    db.execute('INSERT INTO agency_evidence VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                               tuple(r[c] for c in COLS) + (time.time(),))
                    cached.append(dict(r))
                    continue
                old = dict(zip(COLS, row))
                new = dict(old)
                if old['resultado'] != r['resultado'] and old['motivo'] != 'contradictorio':
                    new.update(resultado='indeterminado', motivo='contradictorio')
                if old['canal'] == 'world' and r['canal'] == 'private_pc':
                    # Explicit private recapture can demote. Mere ageing makes a repeated
                    # event's channel unknown; that cannot erase its original provenance.
                    new['canal'] = 'desconocido'
                if new != old:
                    db.execute('UPDATE agency_evidence SET resultado=?, motivo=?, canal=? WHERE key=?',
                               (new['resultado'], new['motivo'], new['canal'], r['key']))
                    cached.append(new)
            db.execute('DELETE FROM agency_evidence WHERE rowid NOT IN '
                       '(SELECT rowid FROM agency_evidence ORDER BY rowid DESC LIMIT ?)', (MAX_ROWS,))
            db.commit()
        return cached

    def _run(self):
        try:
            with self._connect() as db:
                db.execute('CREATE TABLE IF NOT EXISTS agency_evidence(key TEXT PRIMARY KEY, tipo TEXT NOT NULL, '
                           'origen TEXT NOT NULL, resultado TEXT NOT NULL, motivo TEXT NOT NULL, observado_wall REAL, '
                           'canal TEXT NOT NULL, mundo TEXT, arranque TEXT NOT NULL, esquema TEXT NOT NULL, '
                           'guardado_wall REAL NOT NULL)')
                db.commit()
                rows = db.execute('SELECT %s FROM agency_evidence ORDER BY rowid DESC LIMIT ?' % ','.join(COLS),
                                  (MAX_CACHE,)).fetchall()
            with self.lock:
                for row in reversed(rows):
                    r = dict(zip(COLS, row))
                    self._remember(r)
                    self.seen[r['key']] = (r['resultado'], r['canal'])
                self.status = 'disponible'
        except Exception as exc:                       # unreadable/locked/corrupt: unavailable, never zero
            self._fail(exc)
        while not self.stopped.is_set():
            try:
                batch = [self.queue.get(timeout=.2)]
            except queue.Empty:
                if self.closing.is_set():
                    break                              # drained
                continue
            while len(batch) < 32:
                try:
                    batch.append(self.queue.get_nowait())
                except queue.Empty:
                    break
            try:
                if self.status == 'no_disponible':
                    with self.lock:
                        self.discarded += len(batch)
                    continue
                cached = self._write(batch)
                with self.lock:
                    for r in cached:
                        self._remember(r)
            except Exception as exc:
                self._fail(exc)
                with self.lock:
                    self.discarded += len(batch)
            finally:
                for _ in batch:
                    self.queue.task_done()


# -------------------------------------------------------------------- packet
def _present(report):
    owner = (report.get('dueño_de_la_orden') or {}).get('dueño')
    vertical = (report.get('movimiento_vertical_medido') or {}).get('estado')
    return dict(en_directo=report.get('en_directo') is True,
                informe_construido_en=report.get('informe_construido_en') if isinstance(report.get('informe_construido_en'), str) else None,
                resumen_hace_s=_num(report.get('resumen_hace_s')),
                dueño_de_la_orden=(owner if owner in OWNERS or owner == 'neutral' else ('otro' if owner else None)),
                orden_motora=('enviada_recientemente' if report.get('orden_motora_actual') is not None
                              else 'sin_evidencia_de_mando_reciente'),
                movimiento_vertical=_enum(vertical, VERTICAL, 'no_medido'),
                objetivo_visible=report.get('objetivo_visible') is True,
                tacto_vigente=report.get('tacto_vigente') is True,
                detalle='el informe corporal completo de este turno va en su propio bloque')


def _restrictions(report, channel, voice_control):
    consent = report.get('autorizacion_vuelo_automatico') if isinstance(report.get('autorizacion_vuelo_automatico'), dict) else {}
    moving = report.get('movimiento_habilitado')
    return dict(canal=channel,
                movimiento_habilitado=moving if type(moving) is bool else 'desconocido',
                control_corporal_por_voz=voice_control if type(voice_control) is bool else 'desconocido',
                vuelo_automatico_autorizado=consent.get('activa') is True,
                nota='solo lectura: este paquete no concede, pide ni calcula órdenes, permisos ni recomendaciones')


def _when(r, now):
    """Minutes ago, or None for a missing/invalid/future date (never shown as recent)."""
    t = _num(r.get('observado_wall'))
    if t is None or t <= 0 or t > now + FUTURE_TOLERANCE:
        return None
    return round((now - t) / 60., 1)


def _past(snap, channel, boot_id, now):
    status = snap.get('status')
    if status != 'disponible':
        return dict(memoria=_enum(status, ('cargando', 'no_disponible'), 'no_disponible'),
                    nota='memoria de evidencia no disponible ahora: no significa cero experiencias')
    eligible = [r for r in snap.get('records', []) if channel == 'private_pc' or r.get('canal') == 'world']
    ascents = [r for r in eligible if r.get('tipo') == 'ascenso']
    results = [_enum(r.get('resultado'), RESULTS, 'indeterminado') for r in ascents]
    counts = dict(n_registros=len(ascents),
                  verificados=results.count('ascenso_verificado'),
                  no_verificados_medidos=results.count('ascenso_no_verificado_medido'),
                  indeterminados=results.count('indeterminado'))
    items = []
    for r in reversed(ascents[-MAX_ASCENTS_LISTED:]):
        ago = _when(r, now)
        items.append(dict(ref=str(r.get('key', ''))[:8], origen=_enum(r.get('origen'), ORIGINS),
                          resultado=_enum(r.get('resultado'), RESULTS, 'indeterminado'),
                          motivo=_enum(r.get('motivo'), MOTIVOS),
                          hace_min=ago, fecha='válida' if ago is not None else 'inválida_o_futura',
                          arranque='actual' if r.get('arranque') == boot_id else 'anterior'))
    orders = {}
    for r in eligible:
        ago = _when(r, now)
        if r.get('tipo') == 'orden' and ago is not None and ago * 60. <= ORDER_WINDOW_S:
            o = _enum(r.get('origen'), OWNERS)
            orders[o] = orders.get(o, 0) + 1
    top = dict(sorted(orders.items(), key=lambda kv: -kv[1])[:MAX_ORDER_OWNERS])
    out = dict(memoria='disponible', alcance=('solo registros capturados en canal world' if channel != 'private_pc'
                                             else 'registros de canal world, privado y desconocido'),
               cobertura=COVERAGE, mundo=WORLD_NOTE,
               ascensos_recuento=counts, ascensos_recientes=items,
               ordenes_de_movimiento_ultimas_24h=dict(por_dueño=top, resultado='sin resultado medido'),
               lectura=READING)
    warnings = []
    if snap.get('dropped'):
        warnings.append('cola_llena_registros_pendientes')
    if snap.get('discarded'):
        warnings.append('registros_no_persistidos')
    if snap.get('lost_on_close'):
        warnings.append('registros_perdidos_al_cerrar')
    if warnings:
        out['avisos'] = warnings
    return out


def decision_packet(report, snap, channel, current_world=None, boot_id=BOOT_ID, voice_control=None,
                    ablation='ninguna', now=None):
    """Pure, bounded packet: present / past / restrictions kept apart. No recommendation.

    `current_world` is accepted for call compatibility and IGNORED: the current
    instance is never attached to past events (round 3)."""
    now = time.time() if now is None else now
    report = report if isinstance(report, dict) else {}
    channel = _channel(channel)
    ablation = _enum(ablation, ('ninguna', 'sin_memoria', 'sin_cuerpo', 'sin_ambos'), 'ninguna')
    packet = dict(paquete='evidencia_corporal', version=1, esquema=SCHEMA, construido_en=_iso(now), ablacion=ablation,
                  presente=({'omitido': 'ablación'} if ablation in ('sin_cuerpo', 'sin_ambos') else _present(report)),
                  pasado=({'omitido': 'ablación'} if ablation in ('sin_memoria', 'sin_ambos')
                          else _past(snap or {}, channel, boot_id, now)),
                  restricciones=_restrictions(report, channel, voice_control),
                  procedencia=dict(fuente='verificaciones y transiciones registradas por el controlador',
                                   texto_libre=False, arranque_de_proceso='namespace propio por ejecución'))
    past = packet['pasado']
    while len(json.dumps(packet, ensure_ascii=False)) > MAX_PACKET_CHARS:
        if past.get('ascensos_recientes'):
            past['ascensos_recientes'].pop()
        elif (past.get('ordenes_de_movimiento_ultimas_24h') or {}).get('por_dueño'):
            d = past['ordenes_de_movimiento_ultimas_24h']['por_dueño']
            d.pop(next(reversed(d)))
        else:
            break
    return packet


def packet_text(packet):
    return ('EVIDENCIA CORPORAL CON PRECEDENTES (datos con fecha; no son órdenes, permisos ni recomendaciones):\n'
            + json.dumps(packet, ensure_ascii=False))


def stub(reason):
    """Minimal packet when the real one cannot be built or does not fit."""
    return dict(paquete='evidencia_corporal', version=1, esquema=SCHEMA, omitido=_enum(reason, ('presupuesto_de_contexto', 'error_de_construcción'), 'otro'),
                nota='sin paquete en este turno: no significa cero experiencias')
