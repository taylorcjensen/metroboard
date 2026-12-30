"""Station impacts from MTA's full subway GTFS-RT alerts snapshot.

https://www.mta.info/document/90881 (Mercury extensions). A targeted stop
can be a diversion point, not necessarily closed. Never infer stops from a
route, text, sort order, or the separate station-alternatives list.
"""
from .gtfs import _Reader, _Invalid, _check_key
from .lights import _WAVE

HOST = 'api-endpoint.mta.info'
PATH = '/Dataservice/mtagtfsfeeds/camsys%2Fsubway-alerts'

# MTA normally omits Alert.effect. Fail closed on unfamiliar free text,
# e.g. don't turn a Station Notice about a vending machine into a disruption.
_TYPES = ('delays', 'slow speeds', 'suspended', 'part suspended', 'reroute',
          'stops skipped', 'express to local', 'local to express',
          'reduced service', 'boarding change', 'platform change',
          'station closure', 'station closed', 'substitute buses',
          'service change', 'trains rerouted', 'no service')


# Expected wire types of the fields we project, indexed by nesting depth.
# In particular, malformed periods must not become "always active".
_WIRES = ({1: 2, 2: 2}, {2: 0, 5: 2}, {1: 2, 5: 2, 7: 0, 1001: 2}, {3: 2})


class Decoder:
    """Stream containers; buffer only one header, time range, selector or type.

    Use the train decoder's record window. Evaluate active periods at the
    header timestamp (header must come first); caller checks freshness and
    publishes affected only after transport framing and finish() succeed.
    """
    def __init__(self, atlas, record=None):
        self.atlas = atlas
        self.reader = _Reader(record)
        self.affected = bytearray(atlas.size)
        self.targets = bytearray(atlas.size)
        self.empty = bytes(atlas.size)
        self.error = None
        self.timestamp = 0
        # Absolute end offsets: FeedMessage (HTTP framed), FeedEntity,
        # Alert, MercuryAlert. Only descend into these known containers.
        self.ends = [0, 0, 0, 0]
        self.depth = self.pos = 0
        self.key = self.shift = self.value = 0
        self.remaining = self.used = 0
        self.copy = False

    def _enter(self, size):
        self.depth += 1
        self.ends[self.depth] = self.pos + size
        if self.depth == 1:
            if not self.timestamp:
                raise _Invalid('alerts require header first')
            self.deleted = self.has_alert = False
            self.active = self.effect = self.kind = None
            self.targets[:] = self.empty
        elif self.depth == 2:
            if self.has_alert:
                raise _Invalid('duplicate alert')
            self.has_alert = True

    def _publish_entity(self):
        if self.deleted or not self.has_alert or self.active is False:
            return
        # Standard NO_SERVICE, REDUCED_SERVICE, SIGNIFICANT_DELAYS, DETOUR,
        # MODIFIED_SERVICE and STOP_MOVED. NO_EFFECT explicitly vetoes.
        if self.effect == 10:
            return
        if self.kind is not None:
            if self.kind not in _TYPES:
                return
        elif self.effect not in (1, 2, 3, 4, 6, 9):
            return
        for i, hit in enumerate(self.targets):
            if hit:
                self.affected[i] = 1

    def _leaf(self):
        r, end = self.reader, self.used
        r.pos = 0
        if self.depth == 0:
            if self.timestamp:
                raise _Invalid('duplicate header')
            self.timestamp = r.header(end)
        elif self.depth == 3:
            r.start, r.pos = 0, end
            kind = r.string().strip().lower()
            if kind.startswith('planned - '):
                kind = kind[10:]
            self.kind = kind
        elif self.key == 10:  # Alert.active_period, [start, end)
            start = 0
            until = None
            while r.pos < end:
                key = r.next(end)
                if key == 8:
                    start = r.value
                elif key == 16:
                    until = r.value
                elif key < 24:
                    raise _Invalid('bad alert period')
            now = self.timestamp
            if not self.active:
                self.active = start <= now and (until is None or now < until)
        else:  # Alert.informed_entity: route and stop may BOTH be present
            agency = stop = ''
            while r.pos < end:
                key = r.next(end)
                if key == 10:
                    agency = r.string()
                elif key == 42:
                    stop = r.string()
            if stop and agency in ('', 'MTASBWY'):
                index = self.atlas.find(stop)
                if index >= 0:
                    self.targets[self.atlas.led(index)] = 1

    def _field(self, value):
        d, key = self.depth, self.key
        if key & 7 == 0:
            if d == 1 and key == 16:
                self.deleted = bool(value)
            elif d == 2 and key == 56:
                self.effect = value
            self.key = 0
            return
        if d and value > self.ends[d] - self.pos:
            raise _Invalid('field exceeds alert container')
        if ((d == 0 and key == 18) or (d == 1 and key == 42) or
                (d == 2 and key == 8010)):  # Alert extension 1001
            self._enter(value)
            self.key = 0
            return
        self.copy = ((d == 0 and key == 10) or (d == 2 and key in (10, 42))
                     or (d == 3 and key == 26))
        if self.copy and value > len(self.reader.buf):
            raise _Invalid('oversized alert field')
        self.remaining, self.used = value, 0
        if not value:
            if self.copy:
                self._leaf()
            self.key = 0

    def feed(self, data):
        if self.error:
            return
        try:
            self._feed(memoryview(data))
        except _Invalid as exc:
            self.error = str(exc)

    def _feed(self, data):
        i = 0
        while i < len(data):
            if self.remaining:
                n = min(self.remaining, len(data) - i)
                if self.copy:
                    self.reader.view[self.used:self.used + n] = data[i:i + n]
                    self.used += n
                self.remaining -= n
                self.pos += n
                i += n
                if not self.remaining:
                    if self.copy:
                        self._leaf()
                    self.key = 0
            else:
                b = data[i]
                i += 1
                self.pos += 1
                if self.shift == 63 and b > 1:
                    raise _Invalid('varint overflow')
                self.value |= (b & 127) << self.shift
                if b >= 128:
                    self.shift += 7
                else:
                    value = self.value
                    self.value = self.shift = 0
                    if self.key:
                        self._field(value)
                    else:
                        _check_key(value)
                        self.key = value
                        wire = value & 7
                        if _WIRES[self.depth].get(value >> 3, wire) != wire:
                            raise _Invalid('invalid alert field')
                        if wire in (1, 5):
                            self._field(8 if wire == 1 else 4)
            while self.depth and self.pos == self.ends[self.depth]:
                if self.key or self.shift:
                    raise _Invalid('incomplete alert field')
                self.depth -= 1
                if not self.depth:
                    self._publish_entity()

    def finish(self):
        if self.error:
            raise ValueError(self.error)
        if self.depth or self.key or self.shift or not self.timestamp:
            raise ValueError('incomplete alerts feed')
        return self.timestamp


def overlay(frame, affected, ms, quiet=False):
    """Write full-scale RGB before the panel's global dimmer/current limit."""
    level = 192 if quiet else 128 + (_WAVE[(ms >> 4) & 255] >> 1)
    for i, hit in enumerate(affected):
        if hit:
            j = 3 * i
            frame[j] = level
            frame[j + 1] = level * 96 // 255
            frame[j + 2] = 0
    return frame
