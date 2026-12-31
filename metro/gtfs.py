"""Streaming NYC GTFS-RT v2 projection, not a general protobuf validator.

One scratch buffer per feed, never a feed-sized allocation. A larger header
or entity than the buffer fails the snapshot rather than silently losing
trains. Unknown fields (except obsolete groups) and unneeded submessages
are opaque. As with any protobuf stream, loss exactly between fields can
look like a complete message; also verify transport framing before commit.
"""


MAX_RECORD = 4096
MAX_VEHICLES = 2048
ROUTES = ("1", "2", "3", "4", "5", "6", "6X", "7", "7X", "A", "B", "C", "D",
          "E", "F", "FX", "G", "H", "J", "L", "M", "N", "Q", "R", "W", "Z",
          "FS", "GS", "SI")


class _Invalid(ValueError):
    pass


def _check_key(key):
    if key < 8 or key > 0xffffffff or key & 7 not in (0, 1, 2, 5):
        raise _Invalid('bad protobuf key')


class _Reader:
    # Cursor over one header/entity. next() consumes a whole field. For a
    # nested message, rewind to start and use the previous pos as its limit.
    def __init__(self, buf):
        self.buf = buf if buf is not None else bytearray(MAX_RECORD)
        if len(self.buf) != MAX_RECORD:
            raise ValueError('wrong record buffer size')
        self.view = memoryview(self.buf)
        self.pos = 0

    def varint(self, pos, end):
        # Multi-byte path. Keep the cursor local until the final byte.
        buf = self.buf
        value = shift = 0
        while pos < end:
            b = buf[pos]
            pos += 1
            if shift == 63 and b > 1:
                raise _Invalid('varint overflow')
            value |= (b & 127) << shift
            if b < 128:
                self.pos = pos
                return value
            shift += 7
        raise _Invalid('short varint')

    def next(self, end):
        # Callers loop while pos < end. Most tags and lengths in a train
        # report fit in one byte: avoid two method calls per field on C3.
        buf, pos = self.buf, self.pos
        key = buf[pos]
        if key < 128:
            pos += 1
        else:
            key = self.varint(pos, end)
            pos = self.pos
        _check_key(key)
        wire = key & 7
        if wire == 0 or wire == 2:
            if pos >= end:
                raise _Invalid('short varint')
            value = buf[pos]
            if value < 128:
                pos += 1
            else:
                value = self.varint(pos, end)
                pos = self.pos
            if wire == 0:
                self.value = value
            else:
                self.start = pos
                pos += value
        else:
            pos += 8 if wire == 1 else 4
        if pos > end:
            raise _Invalid('field exceeds message')
        self.pos = pos
        return key

    def string(self):
        if self.pos - self.start > 128:
            raise _Invalid('oversized identifier')
        try:
            # Decode through the existing view, without a bytearray copy.
            # Arrival's prediction cursor already carries a slice in buf.
            source = getattr(self, 'view', self.buf)
            return str(source[self.start:self.pos], 'utf-8')
        except ValueError:
            raise _Invalid('invalid string')

    def header(self, end):
        version = ''
        timestamp = 0
        while self.pos < end:
            key = self.next(end)
            if key == 10:
                version = self.string()
            elif key == 16:
                if self.value != 0:
                    raise _Invalid('not FULL_DATASET')
            elif key == 24:
                timestamp = self.value
            elif key < 32:
                raise _Invalid('bad header field')
        if version != '2.0' or not timestamp:
            raise _Invalid('invalid v2 header')
        return timestamp

    def trip(self, end):
        self.pos = self.start
        route = trip = date = ''
        while self.pos < end:
            key = self.next(end)
            if key == 10:
                trip = self.string()
            elif key == 26:
                date = self.string()
            elif key == 42:
                route = self.string()
        return route, trip, date

    def event(self, end):
        self.pos = self.start
        time = 0
        while self.pos < end:
            if self.next(end) == 16:
                time = self.value
        return time if time < 0x8000000000000000 else 0

    def first_stop(self, end):
        self.pos = self.start
        arrival = departure = sequence = 0
        while self.pos < end:
            key = self.next(end)
            if key == 8:
                sequence = self.value
            elif key == 18:
                arrival = self.event(self.pos)
            elif key == 26:
                departure = self.event(self.pos)
        # NYC v2 includes past stops. Don't mistake a partial update
        # explicitly starting later in the trip for the origin.
        if sequence > 1:
            return 0
        return departure or arrival

    def update(self, end):
        self.pos = self.start
        trip = first = None
        while self.pos < end:
            key = self.next(end)
            if key == 10:
                trip = self.trip(self.pos)
            elif key == 18 and first is None:
                first = self.first_stop(self.pos)
            # The rest of this length-delimited TripUpdate is opaque once
            # we have both fields. Skip the often very long stop history.
            if trip and first is not None:
                self.pos = end
                break
        # A partial update may predict a later stop without an origin.
        if trip:
            return trip, first or 0

    def vehicle(self, end):
        self.pos = self.start
        trip = None
        stop = ''
        status = 2  # GTFS default IN_TRANSIT_TO
        sequence = timestamp = 0
        while self.pos < end:
            key = self.next(end)
            if key == 10:
                trip = self.trip(self.pos)
            elif key == 24:
                sequence = self.value
            elif key == 32:
                status = self.value
            elif key == 40:
                timestamp = self.value
            elif key == 58:
                stop = self.string()
        if (trip and trip[0] and trip[1] and stop and status <= 2
                and sequence <= 0xffffffff):
            return trip, stop, status, timestamp, sequence

    def entity(self, end):
        update = vehicle = None
        deleted = False
        while self.pos < end:
            key = self.next(end)
            if key == 16:
                deleted = bool(self.value)
            elif key == 26:
                update = self.update(self.pos)
            elif key == 34:
                vehicle = self.vehicle(self.pos)
        if deleted:
            return None, None
        return update, vehicle


class Decoder:
    """Feed byte chunks, then call finish() before publishing staged data.

    emit(route, stop, status, trip, start_date, timestamp, sequence, first)
    runs synchronously. Missing date is '', missing numbers are 0 (status
    defaults to 2). Only the immediately preceding entity can supply first,
    and only for an exact route/trip/date match. Reordered or absent updates
    leave first unknown; no lookahead or unbounded trip table.
    """
    def __init__(self, emit, buf=None, batch=None):
        self.emit = emit
        self.batch = batch
        self.reader = _Reader(buf)
        self.timestamp = 0
        self.previous = None
        self.departures = None
        self.error = None
        self.key = self.shift = self.value = 0
        self.size = self.used = 0

    def feed(self, chunk):
        if self.error:
            return
        try:
            self._feed(memoryview(chunk))
        except _Invalid as exc:
            self.error = str(exc)

    def _feed(self, data):
        i = 0
        while i < len(data):
            if self.size:
                n = min(self.size - self.used, len(data) - i)
                if self.key in (10, 18):
                    self.reader.view[self.used:self.used + n] = data[i:i + n]
                i += n
                self.used += n
                if self.used == self.size:
                    self._complete()
                continue

            # Top-level key, length or scalar can span chunks too.
            b = data[i]
            i += 1
            if self.shift == 63 and b > 1:
                raise _Invalid('varint overflow')
            self.value |= (b & 127) << self.shift
            if b >= 128:
                self.shift += 7
                continue
            value = self.value
            self.value = self.shift = 0
            if not self.key:
                _check_key(value)
                self.key = value
                wire = value & 7
                if value < 24 and wire != 2:
                    raise _Invalid('invalid feed field')
                if wire in (1, 5):
                    self.size = 8 if wire == 1 else 4
            elif self.key & 7 == 0:
                self.key = 0
            else:
                if self.key in (10, 18):
                    self._reserve(value)
                self.size = value
                if not value:
                    self._complete()

    def _reserve(self, size):
        if size > len(self.reader.buf):
            raise _Invalid('oversized feed record')

    def _complete(self):
        key, size = self.key, self.size
        self.used = self.size = self.key = 0
        r = self.reader
        r.pos = 0
        if key == 10:
            if self.timestamp:
                raise _Invalid('duplicate header')
            self.timestamp = r.header(size)
            if self.batch is not None:
                self.batch.header = self.timestamp
        elif key == 18:
            previous = self.previous
            self.previous, vehicle = r.entity(size)
            if vehicle:
                trip, stop, status, timestamp, sequence = vehicle
                paired = previous and previous[0] == trip
                offset = self.emit(trip[0], stop, status, trip[1], trip[2], timestamp,
                                   sequence, previous[1] if paired else 0)
                if self.departures is not None and paired and trip[2] and offset is not None:
                    self.departures.position(offset, stop, sequence, timestamp)
            if self.departures is not None and self.previous:
                self.departures.observe(r, size, self.previous[0])

    def finish(self):
        if self.error:
            raise ValueError(self.error)
        if self.key or self.shift or not self.timestamp:
            raise ValueError('incomplete GTFS feed')
        return self.timestamp
