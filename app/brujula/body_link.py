"""briana-body/2: phase-sampled OSC body packets (Steam) beside the visual HUD (GFN and fallback).

Single source of truth: body_contract.json (copied verbatim from Briana's contract; 65 fields).
Every field arrives as ONE local float written by the avatar's 100 ms sampler:
    value = (phase + .1 + .8 * normalized) / 16,  phase 0..15,  -1 = warm-up (invalid)
the same encoding as SNA_Space_*_Packet. A value therefore changes on every sample, so OSC
(which only sends on change) delivers every sample; a lost UDP message is recovered by the next
phase. Unchanged values are NEVER treated as fresh: freshness is the phase, nothing else.

Policy (Briana 26803 decisions):
  * transport DESIRE = Briana/TransportMode (radial or cabina); HIDING = lease (HudLease Bool that
    alternates + HudHide mask 1 touch, 2 grip, 4 wing); the avatar restores the HUD after 1.5 s.
  * the cabina is the authority for validation; the avatar echo (meta packets) is diagnostic.
  * a group is used from OSC only after SHADOW agreement with complete HUD samples (no human edge
    is required: still states are compared sample by sample), and keeps being checked while the
    HUD is visible. Disagreement keeps the HUD and is reported.
  * lack of OSC never hides anything; losing OSC stops renewing the lease (HUD returns by itself).
  * Pose v2 is not part of this module and stays visual in both modes.
  * this object only lives inside SpatialReceiver (Steam-local process mode): GFN never sends OSC.
"""
import json
import math
import socket
import struct
import threading
from collections import deque
from pathlib import Path

CONTRACT_PATH = Path(__file__).with_name('body_contract.json')
GROUPS = ('touch', 'grip', 'wing')
MASK = {'touch': 1, 'grip': 2, 'wing': 4}
PHASES = 16
ASSEMBLY_S = .5             # an assembly (one phase) is discarded after this window
MAX_SPREAD_S = .15          # all fields of ONE group sample must be received within this spread
GROUP_STALE_S = .35         # >3 sampler periods without a complete sample -> not fresh
CONTINUITY_S = .8           # within this gap a phase must advance 1..7 (as SpatialPackets)
SHADOW_MIN_S = 2.0          # agreement must span at least this long ...
SHADOW_MIN_MATCHES = 15     # ... with at least this many complete-sample comparisons
SHADOW_MAX_MISS_RATIO = .05
SHADOW_TAIL_OK = 5          # the last comparisons before authorising must all agree
DISAGREE_MIN = 10           # comparisons before a disagreement verdict ...
DISAGREE_RATIO = .2         # ... above this miss ratio
DISAGREE_COOLDOWN_S = 5.
VERIFY_MISS_STREAK = 3      # after authorisation, this many consecutive misses revoke it
MATCH_BEFORE_S = .4         # an OSC sample may precede the captured HUD frame by this much ...
MATCH_AFTER_S = .25         # ... or follow it (capture/render latency, sampler period)
GRIP_TOLERANCE = 1 / 15 + 1e-6   # HUD quantises grip analogue values to 0..15
LEASE_PERIOD_S = .2         # 5 Hz; avatar timeout is 1.5 s
DESTINATION_TTL_S = .5      # the engine must re-confirm the destination at least this often
MODE_REQUEST_REPEATS = 3


def decode_value(value):
    """(phase, normalized) or None. -1 (warm-up), out of range or off-band values are invalid."""
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    scaled = float(value) * PHASES
    if not 0 <= scaled < PHASES:
        return None
    phase = math.floor(scaled); fraction = scaled - phase
    if not .1 - 2e-6 <= fraction <= .9 + 2e-6:
        return None
    return phase, max(0., min(1., (fraction - .1) / .8))


def encode_value(phase, normalized):
    """Test/fixture helper: the avatar sampler's encoding."""
    return (phase + .1 + .8 * normalized) / PHASES


def osc_message(address, value):
    """Minimal OSC encoder for the lease (bool / int). Never used outside Steam-local mode."""
    def pad(b):
        return b + b'\0' * (4 - len(b) % 4)
    if isinstance(value, bool):
        return pad(address.encode()) + pad(b',T' if value else b',F')
    if isinstance(value, int):
        return pad(address.encode()) + pad(b',i') + struct.pack('>i', value)
    raise TypeError('solo bool o int')


class Contract:
    def __init__(self, path=CONTRACT_PATH):
        raw = json.loads(Path(path).read_text(encoding='utf8'))
        self.name = raw['name']; self.control = raw['control']
        self.fields = raw['fields']
        self.by_packet = {f['packet']: f for f in self.fields}
        self.by_id = {f['id']: f for f in self.fields}
        self.group_fields = {g: [f['id'] for f in self.fields if f['group'] == g] for g in GROUPS + ('meta',)}
        self.touch_ids = sorted(self.group_fields['touch'], key=lambda i: int(i[1:]))

    def value(self, field_id, normalized):
        f = self.by_id[field_id]; lo, hi = float(f['min']), float(f['max'])
        v = lo + normalized * (hi - lo)
        return v if f['id'].startswith('G_V') else float(round(v))      # only grip V0..V9 are analogue


class _Field:
    __slots__ = ('phase', 'stamp')

    def __init__(self, phase, stamp):
        self.phase, self.stamp = phase, stamp


class BodyLink:
    def __init__(self, contract=None, mode_ok=lambda: True):
        self.contract = contract or Contract()
        self.mode_ok = mode_ok            # process-level guard: Steam-local only
        self.lock = threading.RLock()
        self.clear('inicio')
        self.lease_value = False; self.last_lease = float('-inf'); self.sent_mask = 0
        self.mode_request = None; self.mode_request_left = 0; self.last_mode_sent = float('-inf')
        self.destination_ok = False; self.destination_stamp = float('-inf'); self.destination_reason = 'sin confirmar'
        self.spatial_fresh = False; self.lease_allowed = False; self.hiding_reason = 'sin evaluar'
        self.events = deque(maxlen=64)
        self.counts = dict(packets=0, rejected=0, warmup=0, unknown=0, lease_sent=0, mode_sent=0, send_errors=0)

    # ------------------------------------------------------------------ ingest (receiver thread)
    def clear(self, reason):
        with self.lock:
            self.fields = {}                       # field id -> _Field (continuity)
            self.assembly = {}                     # phase -> dict(first, values{id: v}, stamps{id: receipt})
            self.latest = {g: None for g in GROUPS + ('meta',)}   # complete samples
            self.history = {g: deque(maxlen=24) for g in GROUPS}
            self.groups = {g: self._fresh_group() for g in GROUPS}
            self.clear_reason = reason

    @staticmethod
    def _fresh_group():
        return dict(state='visual', matches=0, misses=0, unpaired=0, first_match=None, tail=deque(maxlen=SHADOW_TAIL_OK),
                    pending=deque(maxlen=64), last_visual=float('-inf'), used=deque(maxlen=96), repeats=0,
                    streak=0, since=None, reason='sin comparación', cooldown_until=float('-inf'), last_miss=None)

    def ingest(self, name, value, stamp):
        """name = parameter name after /avatar/parameters/. Returns True if accepted."""
        f = self.contract.by_packet.get(name)
        if f is None or not math.isfinite(stamp):
            return False
        with self.lock:
            self.counts['packets'] += 1
            if type(value) in (int, float) and value == -1:
                self.counts['warmup'] += 1; return False
            d = decode_value(value)
            if d is None:
                self.counts['rejected'] += 1; return False
            phase, norm = d; fid = f['id']
            prev = self.fields.get(fid)
            if prev is not None:
                dt = stamp - prev.stamp; adv = (phase - prev.phase) % PHASES
                if dt < 0 or (dt <= CONTINUITY_S and not 0 < adv < 8):
                    self.counts['rejected'] += 1; return False
            self.fields[fid] = _Field(phase, stamp)
            for p in [p for p, a in self.assembly.items() if stamp - a['first'] > ASSEMBLY_S]:
                del self.assembly[p]
            a = self.assembly.setdefault(phase, dict(first=stamp, values={}, stamps={}))
            a['values'][fid] = self.contract.value(fid, norm); a['stamps'][fid] = stamp
            for g in GROUPS + ('meta',):
                ids = self.contract.group_fields[g]
                if fid in ids and all(i in a['values'] for i in ids):
                    stamps = [a['stamps'][i] for i in ids]
                    if max(stamps) - min(stamps) > MAX_SPREAD_S:
                        # A late field must not rejuvenate data received long before: the group
                        # sample is only as fresh as its OLDEST field, and a stretched assembly is rejected.
                        self.counts['stretched'] = self.counts.get('stretched', 0) + 1
                        continue
                    sample = dict(phase=phase, stamp=min(stamps), values={i: a['values'][i] for i in ids})
                    prev_s = self.latest[g]
                    if prev_s is None or (prev_s['phase'], prev_s['stamp']) != (phase, sample['stamp']):
                        self.latest[g] = sample
                        if g in GROUPS:
                            self.history[g].append(sample)
            return True

    # ------------------------------------------------------------------ views
    def fresh(self, group, now):
        s = self.latest.get(group)
        return bool(s and 0 <= now - s['stamp'] <= GROUP_STALE_S)

    def meta(self, now):
        """Avatar echo (diagnostic) + contract marker. None if not fresh/complete."""
        if not self.fresh('meta', now):
            return None
        v = self.latest['meta']['values']
        return dict(contract=int(v['Contract']), mode=int(v['Mode']), lease_alive=bool(v['LeaseAlive']),
                    hide=int(v['Hide']), age_s=round(now - self.latest['meta']['stamp'], 3))

    def contract_ok(self, now):
        m = self.meta(now)
        return bool(m and m['contract'] == int(self.contract.control.get('contract_value', 2)))

    def destination_valid(self, now):
        return bool(self.mode_ok() and self.destination_ok and 0 <= now - self.destination_stamp <= DESTINATION_TTL_S)

    def to_sample(self, group, s, stamp):
        """Consumer sample with the SAME shape as the HUD decoders produce. heartbeat = phase parity,
        so the consumers' own freshness (flips) follows the sampler, never the capture rate."""
        v = s['values']; hb = bool(s['phase'] % 2)
        if group == 'touch':
            from .touch import Sample
            return Sample(stamp, hb, tuple(bool(v[i]) for i in self.contract.touch_ids))
        if group == 'grip':
            from .hand_hold import GripSample
            vals = tuple(round(max(0., min(1., v['G_V%d' % k])) * 15) / 15 for k in range(10))
            return GripSample(stamp, hb, *(bool(v[k]) for k in ('G_Enabled', 'G_Left', 'G_Right', 'G_PosedL', 'G_PosedR',
                                                               'G_Armed', 'G_Prepared', 'G_Grounded')), vals)
        from .wing_flight import WingSample
        armed = bool(v['W_Armed']) and not v['W_Grip'] >= .5          # wing shader suppresses armed while gripping
        return WingSample(stamp, hb, armed, bool(v['W_Prepared']), int(v['W_B0']) + 2 * int(v['W_B1']), bool(v['W_Grounded']))

    # ------------------------------------------------------------------ shadow comparison
    @staticmethod
    def same(group, a, b):
        if a is None or b is None:
            return None
        if group == 'touch':
            return None if len(a.values) != len(b.values) else tuple(a.values) == tuple(b.values)
        if group == 'grip':
            flags = ('enabled', 'left', 'right', 'posed_left', 'posed_right', 'armed', 'prepared', 'grounded')
            return (all(getattr(a, k) == getattr(b, k) for k in flags)
                    and all(abs(x - y) <= GRIP_TOLERANCE for x, y in zip(a.values, b.values)))
        return (a.armed, a.prepared, a.mode, a.grounded) == (b.armed, b.prepared, b.mode, b.grounded)

    def _compare(self, group, visual, now):
        """visual: HUD sample of the captured frame -> (True/False/None, matching OSC samples).
        None = no OSC sample in the window, or not comparable (legacy layout)."""
        t = visual.stamp
        cands = [s for s in self.history[group] if t - MATCH_BEFORE_S <= s['stamp'] <= t + MATCH_AFTER_S]
        verdicts = [self.same(group, visual, self.to_sample(group, s, t)) for s in cands]
        if not cands or all(v is None for v in verdicts):
            return None, [], None
        key = lambda s: (s['phase'], s['stamp'])
        matching = [key(s) for s, v in sorted(zip(cands, verdicts), key=lambda sv: abs(sv[0]['stamp'] - t)) if v]
        nearest = key(min(cands, key=lambda s: abs(s['stamp'] - t)))
        return bool(matching), matching, nearest

    def _event(self, group, state, reason, now):
        g = self.groups[group]
        if g['state'] != state:
            self.events.append(dict(group=group, state=state, previous=g['state'], reason=reason, t=round(now, 3)))
            g['state'] = state; g['since'] = now
        g['reason'] = reason

    def _shadow(self, group, visual, now, mode):
        g = self.groups[group]
        if not self.destination_valid(now):
            if g['state'] != 'visual':
                self.groups[group] = self._fresh_group()
                self.events.append(dict(group=group, state='visual', previous=g['state'], reason='destino no autorizado', t=round(now, 3)))
            return
        if not self.fresh(group, now) or not self.contract_ok(now):
            if g['state'] in ('osc', 'lista', 'sombra'):
                why = 'paquetes OSC sin fase nueva' if not self.fresh(group, now) else 'marcador de contrato ausente'
                self.groups[group] = self._fresh_group(); self.groups[group]['reason'] = why
                self.events.append(dict(group=group, state='visual', previous=g['state'], reason=why, t=round(now, 3)))
            return
        if g['state'] == 'desacuerdo' and now < g['cooldown_until']:
            g['pending'].clear(); return
        # None: HUD hidden or damaged frame. A repeated capture (same WGC/capture stamp) is not a new frame.
        if visual is not None and visual.stamp > (g['pending'][-1].stamp if g['pending'] else g['last_visual']):
            g['pending'].append(visual)
        # DEFERRED comparison: a HUD frame is judged only once the whole OSC window around it
        # (MATCH_BEFORE_S before, MATCH_AFTER_S after) can have arrived; a causal comparison would
        # count every edge as a miss (sampler period + delivery latency).
        if visual is None and not g['pending'] and g['state'] == 'visual' and g['matches'] == 0:
            g['reason'] = 'sin HUD visible para validar: no se oculta un grupo sin validación inicial'
        while g['pending'] and g['pending'][0].stamp <= now - MATCH_AFTER_S:
            self._judge(group, g, g['pending'].popleft(), now)
            if self.groups[group] is not g or g['state'] == 'desacuerdo':
                break

    def _judge(self, group, g, visual, now):
        if visual.stamp <= g['last_visual']:
            return
        g['last_visual'] = visual.stamp
        verdict, matching, nearest = self._compare(group, visual, now)
        if verdict is None:
            g['unpaired'] += 1; return
        # A match consumes the closest MATCHING OSC sample not used yet; a miss is tied to the nearest
        # sample. Each OSC sample yields at most one verdict: many captures of one packet are one
        # comparison, never fifteen, and a 30 fps HUD cannot inflate misses against the 10 Hz sampler.
        if verdict:
            unused = [k for k in matching if k not in g['used']]
            if not unused:
                g['repeats'] += 1; return
            g['used'].append(unused[0])
        else:
            if nearest in g['used']:
                g['repeats'] += 1; return
            g['used'].append(nearest)
        if verdict:
            g['matches'] += 1; g['streak'] = 0; g['tail'].append(True)
            if g['first_match'] is None:
                g['first_match'] = now
        else:
            g['misses'] += 1; g['streak'] += 1; g['tail'].append(False)
            g['last_miss'] = dict(t=round(now, 3), visual=_brief(visual))
        total = g['matches'] + g['misses']
        if g['state'] in ('osc', 'lista'):
            if g['streak'] >= VERIFY_MISS_STREAK:
                g.update(matches=0, misses=0, first_match=None, streak=0, cooldown_until=now + DISAGREE_COOLDOWN_S)
                g['tail'].clear(); g['pending'].clear()
                self._event(group, 'desacuerdo', 'HUD y OSC dejaron de coincidir tras autorizar', now)
            return
        if total >= DISAGREE_MIN and g['misses'] / total > DISAGREE_RATIO:
            g.update(matches=0, misses=0, first_match=None, streak=0, cooldown_until=now + DISAGREE_COOLDOWN_S)
            g['tail'].clear(); g['pending'].clear()
            self._event(group, 'desacuerdo', 'sin concordancia suficiente con el HUD: se conserva el HUD', now)
            return
        if g['state'] in ('visual', 'desacuerdo'):
            self._event(group, 'sombra', 'comparando muestras completas con el HUD', now)
        if (g['first_match'] is not None and now - g['first_match'] >= SHADOW_MIN_S and g['matches'] >= SHADOW_MIN_MATCHES
                and g['misses'] / total <= SHADOW_MAX_MISS_RATIO and len(g['tail']) == SHADOW_TAIL_OK and all(g['tail'])):
            self._event(group, 'lista', 'concordancia suficiente con el HUD', now)

    # ------------------------------------------------------------------ arbiter (capture loop)
    def hiding_allowed(self, now):
        """(bool, reason): may the avatar hide HUD groups now? Desire (Mode 1 echo) + contract +
        explicitly active control (pause revokes) + the 7 ORIGINAL OSC rays fresh and verified.
        Final agreement (Briana 16): without them NO hiding is renewed at all; never degrade to mask 6."""
        m = self.meta(now)
        if not m or m['mode'] != 1:
            return False, 'modo visual deseado' if m else 'sin eco del avatar'
        if not self.contract_ok(now):
            return False, 'marcador de contrato ausente'
        if not (self.lease_allowed and 0 <= now - self.destination_stamp <= DESTINATION_TTL_S):
            return False, 'pausa: sin ocultación (la observación sigue)'
        if not self.spatial_fresh:
            return False, 'rayos OSC no frescos: sin renovación de ocultación, todo visible'
        return True, 'ok'

    def route(self, now, stamp, visual, destination_ok, destination_reason='', lease_allowed=True):
        """Per group: OSC sample if authorised, fresh and hiding allowed; else the HUD sample; else
        None (unknown). Shadow/verification runs ALSO while paused (observation is never blocked).
        visual: dict group -> HUD sample/None."""
        with self.lock:
            self.destination_ok = bool(destination_ok); self.destination_stamp = now
            self.destination_reason = destination_reason or ('ok' if destination_ok else 'sin autorizar')
            self.lease_allowed = bool(lease_allowed)
            m = self.meta(now); mode = m['mode'] if m else None
            hide_ok, hide_why = self.hiding_allowed(now); self.hiding_reason = hide_why
            out = dict(visual)
            for group in GROUPS:
                self._shadow(group, visual.get(group), now, mode)
                g = self.groups[group]
                if g['state'] in ('lista', 'osc'):
                    self._event(group, 'osc' if hide_ok else 'lista',
                                'autorizado; ocultación permitida' if hide_ok else 'validado; HUD visible (%s)' % hide_why, now)
            for group in GROUPS:
                g = self.groups[group]
                usable = self.fresh(group, now) and self.destination_valid(now)
                if g['state'] == 'osc' and usable:
                    out[group] = self.to_sample(group, self.latest[group], stamp)
                elif g['state'] == 'lista' and usable and visual.get(group) is None:
                    # Validated group, visual desired, HUD not back yet (lease expiring): bridge with OSC.
                    out[group] = self.to_sample(group, self.latest[group], stamp)
            return out

    def source(self, group, now):
        g = self.groups[group]
        if g['state'] == 'osc' and self.fresh(group, now) and self.destination_valid(now):
            return 'osc'
        return 'visual'

    # ------------------------------------------------------------------ lease (receiver thread)
    def request_mode(self, value):
        """Cabina-side DESIRE (edge, repeated a few times against UDP loss; never continuous, so the
        radial keeps the last word)."""
        with self.lock:
            self.mode_request = 1 if value else 0; self.mode_request_left = MODE_REQUEST_REPEATS

    def mask(self, now):
        mask = 0
        for group in GROUPS:
            if self.source(group, now) == 'osc':
                mask |= MASK[group]
        return mask

    def outgoing(self, now):
        """Messages due now (list of (address, value)). Nothing unless the destination is authorised."""
        with self.lock:
            if not self.destination_valid(now):
                self.sent_mask = 0; return []
            out = []
            ctl = self.contract.control
            if self.mode_request is not None and self.mode_request_left > 0 and now - self.last_mode_sent >= LEASE_PERIOD_S:
                out.append(('/avatar/parameters/' + ctl['mode'], int(self.mode_request)))
                self.mode_request_left -= 1; self.last_mode_sent = now; self.counts['mode_sent'] += 1
            mask = self.mask(now) if self.hiding_allowed(now)[0] else 0
            if mask and now - self.last_lease >= LEASE_PERIOD_S:
                self.lease_value = not self.lease_value; self.last_lease = now
                out += [('/avatar/parameters/' + ctl['hide'], int(mask)), ('/avatar/parameters/' + ctl['lease'], self.lease_value)]
                self.counts['lease_sent'] += 1
            self.sent_mask = mask
            return out

    def send_due(self, sock, address, now):
        for a, v in self.outgoing(now):
            try:
                sock.sendto(osc_message(a, v), address)
            except OSError:
                self.counts['send_errors'] += 1

    # ------------------------------------------------------------------ status
    def status(self, now):
        with self.lock:
            m = self.meta(now)
            return dict(contract=self.contract.name, destination=dict(ok=self.destination_valid(now), reason=self.destination_reason),
                        meta=m, contract_ok=self.contract_ok(now), lease_mask=self.sent_mask, spatial_fresh=self.spatial_fresh,
                        hiding=dict(allowed=self.hiding_allowed(now)[0], reason=self.hiding_allowed(now)[1]),
                        groups={g: dict(state=self.groups[g]['state'], source=self.source(g, now), reason=self.groups[g]['reason'],
                                        fresh=self.fresh(g, now), matches=self.groups[g]['matches'], misses=self.groups[g]['misses'],
                                        unpaired=self.groups[g]['unpaired'], repeats=self.groups[g]['repeats'],
                                        last_miss=self.groups[g]['last_miss'])
                                for g in GROUPS},
                        hidden_by_avatar=({g: bool(m['mode'] == 1 and m['lease_alive'] and m['hide'] & MASK[g]) for g in GROUPS}
                                          if m else None),
                        counts=dict(self.counts), clear_reason=self.clear_reason,
                        note='eco del avatar solo diagnóstico; la cabina valida; Pose v2 siempre visual')

    def drain_events(self):
        with self.lock:
            out = list(self.events); self.events.clear(); return out


def _brief(sample):
    if sample is None:
        return None
    d = {k: getattr(sample, k) for k in getattr(sample, '__dataclass_fields__', {}) if k not in ('stamp', 'heartbeat')}
    if 'values' in d:
        d['values'] = [round(x, 3) if isinstance(x, float) else x for x in d['values']]
    return d


STATE_TEXT = {'visual': 'HUD', 'sombra': 'comparando', 'lista': 'validado (HUD deseado)', 'osc': 'OSC', 'desacuerdo': 'HUD · sin concordancia'}
GROUP_TEXT = {'touch': 'tacto', 'grip': 'agarre', 'wing': 'alas'}


def summary(status):
    """One line for the cabina UI. status = Engine.body_status()."""
    if not status or not status.get('available'):
        return 'Transporte corporal: HUD visual' + (' · ' + status['reason'] if status and status.get('reason') else '')
    dest = status.get('destination') or {}
    if not dest.get('ok'):
        return 'Transporte corporal: HUD visual · destino OSC no autorizado (%s)' % dest.get('reason', '?')
    m = status.get('meta')
    head = ('deseo OSC' if m and m.get('mode') == 1 else 'deseo visual' if m else 'sin eco del avatar')
    groups = ' · '.join('%s %s' % (GROUP_TEXT[g], STATE_TEXT.get(v['state'], v['state'])) for g, v in status['groups'].items())
    return 'Transporte corporal: %s · %s · ocultación %d · Pose v2 siempre visual' % (head, groups, status.get('lease_mask', 0))


def sync_desire(checkbox, status):
    """Show the avatar's OBSERVED desire (radial or cabina) on the cabina checkbox WITHOUT emitting
    toggled (so the echo is never re-sent as a new request). Unknown echo: leave it as it is."""
    m = (status or {}).get('meta') or {}
    if m.get('mode') not in (0, 1) or checkbox.isChecked() == (m['mode'] == 1):
        return False
    checkbox.blockSignals(True)
    try:
        checkbox.setChecked(m['mode'] == 1)
    finally:
        checkbox.blockSignals(False)
    return True
