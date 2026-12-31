"""C3 projection of consecutive NYC v2 TripUpdate / VehiclePosition pairs.

This is an optional fast path, not a second general protobuf decoder. Check
the exact wire layout before using any fixed offsets. A mismatch leaves the
whole pair for Decoder, including any update needed to decide a departure.
All offsets are relative to one bounded scratch buffer. Never point at a
socket buffer, and never write through a pointer into the input.
"""
import micropython

from .gtfs import Decoder, MAX_RECORD, MAX_VEHICLES, ROUTES

# Two bytes per service in the same order as Batch.emit.
_CODES = b"".join((s + "\x00" if len(s) == 1 else s).encode() for s in ROUTES)
if len(_CODES) != 2 * len(ROUTES):
    raise ValueError("unsupported service codes")


@micropython.viper
def _route(buf, start: int, end: int) -> int:
    """Accept only the usual NYC TripDescriptor. Return the packed route bits."""
    data = ptr8(buf)
    p = start
    # trip_id, start_time, start_date. Restrict the fast path to ASCII.
    for i in range(3):
        if p + 2 > end or data[p] != 10 + i * 8:
            return -1
        n = data[p+1]
        p += 2
        if n == 0 or n >= 128 or p + n > end:
            return -1
        for j in range(n):
            if data[p+j] >= 128:
                return -1
        p += n
    if p + 3 > end or data[p] != 42:
        return -1
    a = data[p+2]
    b = 0
    if data[p+1] == 2 and p + 4 <= end and data[p+3] != 0:
        b = data[p+3]
        p += 4
    elif data[p+1] == 1:
        p += 3
    else:
        return -1
    # Single-byte direction_id and a length-delimited NYCT extension.
    if p + 5 > end or data[p] != 48 or data[p+1] >= 128:
        return -1
    if data[p+2] != 202 or data[p+3] != 62 or data[p+4] >= 128 or p + 5 + data[p+4] != end:
        return -1
    codes = ptr8(_CODES)
    count = int(len(_CODES))
    j = 0
    while j + 1 < count:
        if codes[j] == a and codes[j+1] == b:
            return j << 1
        j += 2
    return -1


@micropython.viper
def _future(buf, p: int, end: int, stamp: int) -> int:
    """First StopTimeUpdate: sequence 1, arrival, departure, stop, extension."""
    data = ptr8(buf)
    if p + 2 > end or data[p] != 18 or data[p+1] >= 128:
        return -1
    limit = p + 2 + data[p+1]
    p += 2
    if limit > end or p + 18 > limit or data[p] != 8 or data[p+1] != 1:
        return -1
    # Both events contain only a five-byte time. Constrain arithmetic to
    # positive signed RV32 values. Other encodings use Python's large ints.
    p += 2
    due = 0
    for i in range(2):
        if data[p] != 18 + i * 8 or data[p+1] != 6 or data[p+2] != 16:
            return -1
        p += 3
        if (data[p] & data[p+1] & data[p+2] & data[p+3] & 128) == 0:
            return -1
        if data[p+4] == 0 or data[p+4] > 7:
            return -1
        due = (data[p] & 127) | ((data[p+1] & 127) << 7) | ((data[p+2] & 127) << 14)
        due |= ((data[p+3] & 127) << 21) | (data[p+4] << 28)
        p += 5
    if p + 9 > limit or data[p] != 34 or data[p+1] != 4:
        return -1
    p += 6
    if data[p] != 202 or data[p+1] != 62 or data[p+2] >= 128 or p + 3 + data[p+2] != limit:
        return -1
    # As in _Reader.update, later stop history is opaque.
    if due > stamp:
        return 1
    return 0


@micropython.viper
def _platform(buf, p: int, end: int, rows) -> int:
    """Check the rest of VehiclePosition. Pack station index and direction."""
    data = ptr8(buf)
    if p + 18 > end or data[p] != 24 or data[p+1] >= 128 or data[p+2] != 32:
        return -1
    if data[p+3] > 2 or data[p+4] != 40:
        return -1
    if (data[p+5] & data[p+6] & data[p+7] & data[p+8] & 128) == 0 or data[p+9] >= 128:
        return -1
    if data[p+10] != 58 or data[p+11] != 4 or data[p+16] != 66:
        return -1
    if data[p+17] >= 128 or p + 18 + data[p+17] != end:
        return -1
    p += 12
    if data[p+3] != 78 and data[p+3] != 83:
        return -1
    # Same search as Atlas.find, without allocating substrings per train.
    station = (data[p] << 16) | (data[p+1] << 8) | data[p+2]
    table = ptr8(rows)
    lo = 0
    hi = int(len(rows)) // 5
    while lo < hi:
        mid = (lo + hi) >> 1
        j = mid * 5
        value = (table[j] << 16) | (table[j+1] << 8) | table[j+2]
        if value == station:
            if data[p+3] == 83:  # S
                return (mid << 1) | 1
            return mid << 1
        if value < station:
            lo = mid + 1
        else:
            hi = mid
    return -1


@micropython.viper
def _scan(d, pos: int, size: int) -> int:
    """Return the safe byte boundary; complement it to request fallback."""
    buf = d.reader.buf
    data = ptr8(buf)
    rows = d.batch.atlas.rows
    out = ptr8(d.packed)
    capacity = int(len(d.packed))
    positions = ptr16(d.positions)
    # Keep the boxed Unix time. Reboxing an RV32 int per trip allocates.
    stamp = d.timestamp
    safe = pos
    written = withheld = 0
    previous = previous_len = route = future = 0
    incomplete = 0
    while pos + 2 <= size:
        # A FeedEntity with a one- or two-byte length. A partial entity
        # stays buffered; an unfamiliar complete one goes to Decoder.
        if data[pos] != 18:
            break
        p = pos + 2
        length = data[pos+1]
        if length >= 128:
            if p == size:
                incomplete = 1
                break
            if data[p] >= 128:
                break
            length = (length & 127) | (data[p] << 7)
            p += 1
        end = p + length
        if end > size:
            incomplete = 1
            break
        # Exactly an id followed by one message. A deleted entity, extra
        # field or alternate order must not be mistaken for a normal pair.
        if p + 2 > end or data[p] != 10 or data[p+1] >= 128:
            break
        p += 2 + data[p+1]
        if p + 2 > end:
            break
        kind = data[p]
        length = data[p+1]
        p += 2
        if length >= 128:
            if p == end or data[p] >= 128:
                break
            length = (length & 127) | (data[p] << 7)
            p += 1
        if p + length != end:
            break
        if kind == 42:  # Alert: opaque, and breaks adjacency.
            previous = 0
            safe = pos = end
            continue
        if length < 2 or data[p] != 10 or data[p+1] >= 128:
            break
        trip_len = data[p+1]
        trip = p + 2
        p = trip + trip_len
        if p > end:
            break
        if kind == 26:
            route = int(_route(buf, trip, p))
            if route < 0:
                break
            future = int(_future(buf, p, end, stamp))
            if future < 0:
                break
            # Do not consume this update until we know the next entity.
            # A second update supersedes the first, as in Decoder._complete.
            safe = pos
            previous = trip
            previous_len = trip_len
        elif kind == 34:
            if not previous or trip_len != previous_len or written + 3 > capacity:
                break
            j = 0
            while j < trip_len and data[previous+j] == data[trip+j]:
                j += 1
            if j != trip_len:
                break  # Let Decoder compare the actual route/id/date tuple.
            key = int(_platform(buf, p, end, rows))
            if key < 0:
                break
            status = data[p+3]
            flags = route | status
            if future and data[p+1] == 1 and status == 2:
                flags = 255
                withheld += 1
            # _route validated the paired descriptor before the exact byte
            # comparison. Keep its offset only until this window is drained.
            positions[written // 3] = trip
            out[written] = key & 255
            out[written+1] = key >> 8
            out[written+2] = flags
            written += 3
            safe = end
            previous = 0
        else:
            break
        pos = end
    d.written = written
    d.withheld = withheld
    if pos + 2 <= size and not incomplete:
        return -safe - 1
    return safe


class Projector(Decoder):
    """Use the same 4096-byte window for native pairs and portable fallback."""
    def __init__(self, batch, buf=None):
        super().__init__(batch.emit, buf, batch)
        # Bound the output per window, not per feed. A full buffer also
        # triggers fallback before the next uncommitted pair.
        self.packed = bytearray(192)
        self.positions = bytearray(2 * (len(self.packed) // 3))
        self.held = 0
        self.portable = batch.details is not None

    def _consume(self, n):
        b = self.reader.buf
        start = 0
        if not self.timestamp:
            if n < 3:
                return 0
            if b[0] != 10:
                return -1
            start = 2 + b[1]
            if b[1] >= 128:
                if b[2] >= 128:
                    return -1
                start = 3 + (b[1] & 127) + (b[2] << 7)
            if start > n:
                return 0
            # Use the portable header checks, including FULL_DATASET.
            super().feed(self.reader.view[:start])
            if self.error:
                return n
            if self.timestamp > 0x7fffffff:
                return -start - 1
        result = _scan(self, start, n)
        if self.written:
            batch = self.batch
            batch.projected += self.written // 3
            if batch.projected > MAX_VEHICLES:
                raise ValueError("vehicle limit")
            if batch.tags is not None:
                for i in range(self.written // 3):
                    if batch.compact and self.packed[3*i+2] == 255:
                        continue
                    pos = self.positions[2*i] | (self.positions[2*i+1] << 8)
                    # trip_id, start_time, start_date are length-delimited.
                    end = pos + 2 + b[pos+1]
                    day = end + 2 + b[end+1]
                    batch.tag(self.packed[3*i+2], self.packed[3*i], b[pos+2:end],
                              b[day+2:day+2+b[day+1]])
                    if batch.compact:
                        batch.entries.extend(self.packed[3*i:3*i+3])
            if not batch.compact:
                batch.entries.extend(self.packed[:self.written])
            batch.count = batch.projected
            batch.future += self.withheld
        return result

    def _drain(self, n, final=False):
        view = self.reader.view
        result = self._consume(n)
        self.held = 0
        if result == n:
            return
        if result < 0 or final or (not result and n == MAX_RECORD):
            # Restart at the first uncommitted field, not at the last
            # packet boundary. Decoder can span a full-sized entity plus
            # its envelope and handles all remaining bytes of this feed.
            self.portable = True
            start = -result - 1 if result < 0 else result
            super().feed(view[start:n])
        else:
            self.held = n - result
            if result:
                view[:self.held] = view[result:n]

    def feed(self, data):
        while not self.error:
            if self.portable:
                return super().feed(data)
            # Coalesce short TLS reads without allocating a view per fragment.
            n = self.held + len(data)
            if n <= MAX_RECORD:
                self.reader.view[self.held:n] = data
                self.held = n
                return
            take = MAX_RECORD - self.held
            if take:
                data = memoryview(data)
                self.reader.view[self.held:] = data[:take]
                data = data[take:]
            self._drain(MAX_RECORD)

    def finish(self):
        if self.held and not self.error:
            self._drain(self.held, True)
        return super().finish()
