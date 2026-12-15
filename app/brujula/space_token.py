"""Explicit coordinate-space token (world/instance + local body) from the VRChat local log of
ONE verified process. Integration candidate, passive; never an input to any order.

Binding proof (all required, re-checked periodically; otherwise the token is UNKNOWN):
  1. process identity = (pid, create_time, exe) given by the caller from the already
     verified Steam/VRChat session; psutil must report the same pid, the same creation time
     (|delta| <= .01 s) and the same executable, now;
  2. the process's OWN open file handles contain exactly ONE output_log_*.txt in the log
     directory (direct evidence that this process writes that file);
  3. corroboration: the file was created after the process started and within 120 s of
     it, and its whole-second name timestamp interval is within 2 s of that creation time.
  No fallback by "newest file" or timestamps alone: without (2) the token is unknown.

Read scope: the file is read incrementally, but ONLY lines matching these patterns are
interpreted, and only as the WHOLE event of a line carrying the client prefix
  "<yyyy.mm.dd hh:mm:ss> <Debug|Log|Warning|Error> - [Behaviour] " (text embedded elsewhere is ignored):
  [Behaviour] Joining wrld_...            -> instance id (join sequence +1)
  [Behaviour] Entering Room: ...          -> room entered
  [Behaviour] OnLeftRoom                  -> world unknown until a new enter + join
The real client order (checked on the local 2026-10-16 log, kinds only) is
  Destination set -> OnLeftRoom -> Entering Room -> Joining wrld_ -> Joining or Creating
  Room -> PlayerAPI is local -> Switching <local> to avatar
so the world is usable once BOTH 'Entering Room' and 'Joining wrld_' were seen since the
last OnLeftRoom (either order).
  [Behaviour] Initialized PlayerAPI "X" is local   -> local player (kept only as a salted hash)
  [Behaviour] Switching X to avatar Y     -> body change ONLY when X is the local player
Instance strings, world names, avatar names and display names are never stored or
exported: tokens are salted SHA-256 digests with a fresh random salt per binding, so they
are not linkable across runs and a previous session can never be reused.

Continuity resets (token changes or becomes unknown): every join, room exit, local avatar
switch, new process, lost or changed handle, truncation (file shrank), rotation (another
file), missing proof. A respawn without a world change writes none of these lines and does
NOT change the token (Pose continuity handles the jump). The capture generation is NOT used.
"""
import datetime
import hashlib
import os
import re
from pathlib import Path

PROOF_RECHECK_S = 5.
CREATED_WITHIN_S = 120.
NAME_SLACK_S = 2.
_TS = re.compile(r'output_log_(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-(\d\d)\.txt$')
# Anchored to the client's own line prefix: '<yyyy.mm.dd hh:mm:ss> <Severity> - [Behaviour] <event>'.
# The same words inside another subsystem's message, an Udon/world log, a chat text or a continuation
# line (no timestamp) are NOT interpreted. Anything unrecognised leaves the token as it is or unknown.
_PREFIX = r'\d{4}\.\d\d\.\d\d \d\d:\d\d:\d\d (?:Debug|Log|Warning|Error) +- +\[Behaviour\] '
_JOIN = re.compile(_PREFIX + r'Joining (wrld_[^\s]+)\s*$')
_ENTER = re.compile(_PREFIX + r'Entering Room: ')
_LEFT = re.compile(_PREFIX + r'OnLeftRoom\s*$')
_LOCAL = re.compile(_PREFIX + r'Initialized PlayerAPI "(.*)" is local\s*$')
_SWITCH = re.compile(_PREFIX + r'Switching (.*) to avatar (.*)$')
# 26803: written once at login WITHOUT the [Behaviour] tag (checked on the local log, redacted shape only).
_AUTH = re.compile(r'\d{4}\.\d\d\.\d\d \d\d:\d\d:\d\d (?:Debug|Log|Warning|Error) +- +User Authenticated: (.*) \((usr_[0-9A-Fa-f-]+)\)\s*$')


def account_digest(kind, value):
    # Deterministic digest for the cabina's EXPECTED-account check (configured in the session
    # manifest). Never stored or reported in clear; the random-salted tokens stay unlinkable.
    return hashlib.sha256(b'briana-account/1\0' + kind.encode() + b'\0' + value.encode('utf-8', 'replace')).hexdigest()

def _event_time(line):
    try:return datetime.datetime.strptime(line[:19], '%Y.%m.%d %H:%M:%S').timestamp()
    except (ValueError, OverflowError):return None


def default_probe(pid):
    """(create_time, exe, [open file paths]) of a live process, or None. IN-PROCESS: only for tests and
    tools. psutil's open_files() walks every handle of the system holding the GIL (measured: a 25 ms
    ticker thread stalls for the whole call, 125 ms on a small process, ~555 ms on VRChat)."""
    import psutil
    try:
        p = psutil.Process(pid)
        return p.create_time(), p.exe(), [f.path for f in p.open_files()]
    except Exception:
        return None


_PROBE_CHILD = r'''
import json, sys
import psutil
try:
    p = psutil.Process(int(sys.argv[1]))
    out = [p.create_time(), p.exe(), [f.path for f in p.open_files() if 'output_log_' in f.path]]
except psutil.NoSuchProcess:
    out = None
print(json.dumps(out))
'''


def subprocess_probe(pid, timeout=5.):
    """Same contract as default_probe, but the handle walk runs in a short-lived CHILD process, so the
    engine's capture/control threads keep the GIL. Process gone -> None (token unknown). Any other
    failure (timeout, access denied, broken output) RAISES, so the caller shows it and retries."""
    import json, subprocess, sys
    out = subprocess.run([sys.executable, '-I', '-B', '-c', _PROBE_CHILD, str(int(pid))], capture_output=True,
                         text=True, timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if out.returncode != 0:
        raise RuntimeError('sonda de proceso falló (%d): %s' % (out.returncode, out.stderr.strip()[-160:]))
    got = json.loads(out.stdout.strip() or 'null')
    return None if got is None else (float(got[0]), str(got[1]), [str(f) for f in got[2]])


class SpaceTokenProvider:
    def __init__(self, log_dir, probe=default_probe, clock=None, salt=None):
        import time
        self.log_dir = Path(log_dir); self.probe = probe; self.clock = clock or time.time
        self._fixed_salt = salt
        self.identity = None
        self._reset('sin proceso vinculado', rebind=True)

    # ------------------------------------------------------------------ state
    def _reset(self, reason, rebind=False):
        if rebind:
            self.salt = self._fixed_salt if self._fixed_salt is not None else os.urandom(16)
            self.binding_seq = getattr(self, 'binding_seq', 0) + 1
        self.epoch = getattr(self, 'epoch', 0) + 1          # every reset: tokens can never repeat
        self.path = None; self.offset = 0; self.partial = b''; self.proved_at = None
        self.local_hash = None; self.world = None; self.world_ready = False; self.join_seq = 0; self.entered = False
        self.body = None; self.body_seq = 0; self.reason = reason; self.events = []
        self.pending_bodies = {}
        self.account_id = None; self.account_name = None; self.local_name = None; self.local_avatar = None

    def _h(self, kind, text):
        return hashlib.sha256(self.salt + kind.encode() + b'\0' + text.encode('utf-8', 'replace')).hexdigest()[:16]

    # ------------------------------------------------------------------ binding
    def bind(self, pid, create_time, exe):
        """Bind to a VERIFIED process. Always a fresh salt: tokens never carry over."""
        self.identity = (int(pid), float(create_time), os.path.normcase(str(exe)))
        self._reset('vinculando', rebind=True)
        return self._prove()

    def unbind(self, reason='fuente no vinculada'):
        """Forget the process: token unknown until a new bind()."""
        self.identity = None
        self._reset(reason, rebind=True)

    def _prove(self):
        if self.identity is None:
            self._reset('sin proceso vinculado'); return False
        pid, created, exe = self.identity
        got = self.probe(pid)
        if got is None:
            self._reset('proceso ausente: token desconocido'); self.identity = None; return False
        ct, pexe, files = got
        if abs(ct - created) > .01 or os.path.normcase(str(pexe)) != exe:
            self._reset('otro proceso con ese PID: token desconocido'); self.identity = None; return False
        logs = [Path(f) for f in files if Path(f).parent == self.log_dir and _TS.search(Path(f).name)]
        if len(logs) != 1:
            self._reset('el proceso no muestra exactamente un registro abierto (%d)' % len(logs)); return False
        path = logs[0]
        try:
            st = path.stat()
        except OSError:
            self._reset('registro ilegible'); return False
        m = _TS.search(path.name)
        try:
            named = datetime.datetime(*map(int, m.groups())).timestamp()
        except ValueError:
            self._reset('nombre de registro inválido'); return False
        file_created = getattr(st, 'st_birthtime', st.st_ctime)
        # The filename truncates subsecond precision. Compare its [t,t+1)
        # interval, not an exact instant; retain the independent process-age proof.
        if not (created - 1. <= file_created <= created + CREATED_WITHIN_S) or not (named - NAME_SLACK_S <= file_created < named + 1. + NAME_SLACK_S):
            self._reset('registro no corresponde a este arranque del proceso'); return False
        if self.path is not None and path != self.path:
            self._reset('registro rotado: otra ruta, continuidad reiniciada')
        if st.st_size < self.offset:
            self._reset('registro truncado: continuidad reiniciada')
        self.path = path; self.proved_at = self.clock()
        return True

    # ------------------------------------------------------------------ reading
    def poll(self):
        """Re-check the proof when due, then read appended complete lines. Returns token()."""
        if self.identity is None:
            return self.token()
        if self.proved_at is None or self.clock() - self.proved_at >= PROOF_RECHECK_S or self.path is None:
            if not self._prove():
                return self.token()
        try:
            size = self.path.stat().st_size
            if size < self.offset:
                self._reset('registro truncado: continuidad reiniciada')
                if not self._prove():
                    return self.token()
            with open(self.path, 'rb') as fh:
                fh.seek(self.offset); data = fh.read()
        except OSError:
            self._reset('registro ilegible'); return self.token()
        self.offset += len(data)
        data = self.partial + data
        lines = data.split(b'\n'); self.partial = lines.pop()      # incomplete last line waits
        for raw in lines:
            self._line(raw.decode('utf-8', 'replace').rstrip('\r'))
        return self.token()

    def account(self):
        return dict(id_digest=self.account_id, name_digest=self.account_name, local_name_digest=self.local_name,
                    avatar_digest=self.local_avatar)

    def _line(self, line):
        m = _AUTH.match(line)
        if m:
            self.account_name = account_digest('name', m.group(1)); self.account_id = account_digest('id', m.group(2))
            self.events.append('account'); return
        m = _JOIN.match(line)
        if m:
            self.join_seq += 1; self.world = self._h('world', m.group(1))
            self.world_ready = self.entered; self.local_hash = None; self.body = None; self.local_avatar = None
            self.pending_bodies.clear()
            self.events.append('join'); return
        if _ENTER.match(line):
            self.entered = True; self.world_ready = self.world is not None; self.events.append('enter'); return
        if _LEFT.match(line):
            self.world = None; self.world_ready = False; self.entered = False; self.local_hash = None; self.body = None
            self.local_avatar = None
            self.pending_bodies.clear()
            self.events.append('left'); return
        m = _LOCAL.match(line)
        if m:
            self.local_name = account_digest('name', m.group(1))
        if m and self.world is not None:
            self.local_hash = self._h('player', m.group(1))
            pending = self.pending_bodies.get(self.local_hash)
            # Logs can contain hundreds of same-second shader lines in between.
            # Bound by both event time and live observation time, not line count.
            event_time = _event_time(line)
            if pending is not None and event_time is not None and 0<=event_time-pending[1]<=5 and 0<=self.clock()-pending[2]<=5:
                self.body_seq += 1; self.body = pending[0]; self.local_avatar = pending[3]; self.events.append('avatar')
            self.pending_bodies.clear()
            return
        m = _SWITCH.match(line)
        if m and self.world is not None and self.local_hash is None:
            # Steam may emit avatar-switch immediately BEFORE the local identity.
            # Retain opaque candidates only within this join; none is trusted
            # until the exact local player is independently announced.
            key = self._h('player', m.group(1))
            self.pending_bodies.pop(key, None)
            event_time = _event_time(line)
            if event_time is None:return
            self.pending_bodies[key] = (self._h('avatar', m.group(2)), event_time, self.clock(), account_digest('avatar', m.group(2)))
            while len(self.pending_bodies)>16:
                self.pending_bodies.pop(next(iter(self.pending_bodies)))
            return
        if m and self.local_hash is not None and self._h('player', m.group(1)) == self.local_hash:
            self.body_seq += 1; self.body = self._h('avatar', m.group(2)); self.local_avatar = account_digest('avatar', m.group(2))
            self.events.append('avatar')

    # ------------------------------------------------------------------ output
    def token(self):
        world = ('%d.%d.%d:%s' % (self.binding_seq, self.epoch, self.join_seq, self.world)) if (self.path and self.world and self.world_ready) else None
        body = ('%s|%d:%s' % (world, self.body_seq, self.body)) if (world and self.body) else None
        return world, body

    def status(self):
        w, b = self.token()
        return dict(known=bool(w and b), world_token=w, body_token=b, reason=self.reason if not (w and b) else 'ok',
                    binding='handle abierto del proceso verificado' if self.path else None,
                    log_file=self.path.name if self.path else None, joins=self.join_seq, avatar_changes=self.body_seq,
                    account_seen=bool(self.account_id), local_player_seen=bool(self.local_name),
                    note='tokens opacos con sal aleatoria por vinculación; sin nombres ni IDs; control_use=False')

    def apply(self, telemetry):
        """Push the current token into an integration PoseTelemetry (both or nothing)."""
        w, b = self.poll()
        telemetry.set_space_token(world=w, body=b)
        return w, b
