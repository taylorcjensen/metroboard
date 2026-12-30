"""Opt-in NYC pulse timing from adjacent TripUpdate/VehiclePosition pairs."""
from array import array

from . import gtfs


class _Prediction(gtfs._Reader):
    # Keep only the preceding update, not a table of trips or stops. Decode
    # arrival events on demand once the vehicle tells us which stop to use.
    def __init__(self, batch):
        super().__init__(None)
        self.batch = batch
        batch.eta = array('I')  # absolute Unix seconds per packed entry; 0 unknown
        self.identity = None

    def arrival(self, sequence, platform):
        self.pos = 0
        start = end = 0
        while self.pos < self.size:
            if self.next(self.size) == 26:  # FeedEntity.trip_update
                start, end = self.start, self.pos
        self.pos = start
        while self.pos < end:
            if self.next(end) != 18:
                continue
            limit = self.pos
            self.pos = self.start
            arrival = stop = relationship = seq = 0
            while self.pos < limit:
                key = self.next(limit)
                if key == 8:
                    seq = self.value
                    if seq != sequence:
                        self.pos = limit
                        break
                elif key == 18:
                    arrival = self.event(self.pos)
                elif key == 34:
                    stop = self.string()
                elif key == 40:
                    relationship = self.value
            if seq == sequence:
                if stop == platform and not relationship and arrival <= 0xffffffff:
                    return arrival
                break
        return 0

    def emit(self, route, stop, status, trip, date, timestamp, sequence, first):
        batch = self.batch
        before = len(batch.entries)
        batch.emit(route, stop, status, trip, date, timestamp, sequence, first)
        if len(batch.entries) != before:
            eta = 0
            if sequence and date and self.identity == (route, trip, date):
                eta = self.arrival(sequence, stop)
            batch.eta.append(eta)


class Decoder(gtfs.Decoder):
    def __init__(self, batch, record=None):
        self.prediction = _Prediction(batch)
        super().__init__(self.prediction.emit, record)

    def _complete(self):
        key, size = self.key, self.size
        super()._complete()
        if key == 18:
            p = self.prediction
            p.identity = None
            if self.previous:
                p.identity = self.previous[0]
                p.size = size
                p.view[:size] = self.reader.view[:size]


def speeds(board, unix, out):
    """After Board.refresh, use the nearest visible approach on shared LEDs."""
    for i in range(len(out)):
        out[i] = 128
    for name in board.active:
        batch = board.feeds[name]
        eta = getattr(batch, 'eta', None)
        if eta is None:
            continue
        for row, key, _, moving in batch.rows(board.control.values):
            due = eta[row]
            if moving and due >= batch.stamp:
                seconds = due - unix
                if 0 <= seconds < 120:
                    led = batch.atlas.led(key >> 1)
                    out[led] = max(out[led], 255 - seconds * 127 // 120)
