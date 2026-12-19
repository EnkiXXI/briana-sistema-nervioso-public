"""Pure roster state for desktop VRChat. Never starts audio, movement or a log reader."""
import re

MARK = '[Behaviour] '
JOIN = re.compile(r'OnPlayer(Joined|Left) (.+?) \((usr_[a-f0-9-]+)\)$')
LOCAL = re.compile(r'Initialized PlayerAPI "([^"]+)" is local$')


class Duo:
    """Provide two known IDs from private configuration, not from display names alone."""
    def __init__(self, who, peer, allowed):
        if who == peer or len(allowed) != 2 or set(allowed.values()) != {who, peer}:
            raise ValueError("two distinct participants required")
        self.who, self.peer = who, peer
        self.allowed = dict(allowed)
        self.reset(None)

    def reset(self, room):
        self.room = room
        self.local = False
        self.present = {}
        self.pending_leave = False
        self.since = None

    def line(self, line):
        if not line.startswith(MARK):
            return
        msg = line[len(MARK):].strip()
        if msg.startswith(('OnLeftRoom', 'Destination set:', 'OnDisconnected', 'showing disconnect reason')):
            self.reset(None)
        elif msg.startswith('Joining wrld_'):
            self.reset(msg.split(' ', 1)[1])
        elif self.room:
            if msg.startswith('Initialized PlayerAPI') and 'is local' in msg:
                local = LOCAL.fullmatch(msg)
                if not local or local[1] != self.who:
                    self.reset(None)
                else:
                    self.local = True
            elif msg == 'OnPlayerLeftRoom':
                # An intermediate event, before the departing player's ID is known.
                self.since = None
                self.pending_leave = True
            elif msg.startswith(('OnPlayerJoined', 'OnPlayerLeft')):
                m = JOIN.fullmatch(msg)
                self.since = None
                if not m:
                    self.reset(None)
                elif m[1] == 'Joined':
                    if m[3] in self.present and self.present[m[3]] != m[2]:
                        self.reset(None)
                    else:
                        self.present[m[3]] = m[2]
                elif self.present.get(m[3]) == m[2]:
                    self.pending_leave = False
                    self.present.pop(m[3])
                else:
                    self.reset(None)

    def matches(self, solo=False):
        return bool(self.room and self.local and not self.pending_leave
                    and self.who in self.present.values()
                    and (self.present == self.allowed or
                         (solo and len(self.present) == 1 and self.present.items() <= self.allowed.items())))

    def ready(self, now):
        if not self.matches():
            self.since = None
            return False
        if self.since is None or now < self.since:
            self.since = now
        return now-self.since >= .45


def room_for_drive(lines, who, peer, allowed, world, pinned=None, solo=False):
    state = Duo(who, peer, allowed)
    for line in lines:
        state.line(line)
    if not state.matches(solo) or not state.room.startswith(world + ':'):
        raise ValueError("unconfirmed world or participants")
    if pinned is not None and pinned != state.room:
        raise ValueError("instance changed")
    return state.room, len(state.present)
