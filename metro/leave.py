"""Leave-by predictions for one exact NYC platform. No second poller."""

from array import array

from .lights import PALETTE, _COLORS, _WARM, _WAVE

_ICE = (204, 243, 255)


def target(settings):
    route = settings["leave_route"]
    # The shuttles and express services share feeds, not route IDs.
    for feed, routes in (("irt", ("1", "2", "3", "4", "5", "6", "6X", "7", "7X", "GS")),
                         ("ace", ("A", "C", "E", "H")),
                         ("bdfm", ("B", "D", "F", "FX", "M", "FS")),
                         ("g", ("G",)), ("jz", ("J", "Z")), ("l", ("L",)),
                         ("nqrw", ("N", "Q", "R", "W")), ("si", ("SI",))):
        if route in routes:
            return feed, route, settings["leave_station"] + settings["leave_direction"][0]
    raise ValueError("unknown service")


class Departures:
    """All platform predictions, plus optional links into this same packed batch."""
    def __init__(self, watch):
        self.watch = watch
        self.platform = watch[2].encode()
        self.times = array("I")
        self.positions = {}
        self.sequence = 0

    def _time(self, r, end):
        r.pos = r.start
        stop = None
        due = seq = 0
        while r.pos < end:
            key = r.next(end)
            if key == 8:
                seq = r.value
            elif key == 26:
                due = r.event(r.pos)
            elif key == 34:
                stop = r.string()
            elif key == 40 and r.value not in (0, 3):  # skipped, no data or unknown
                return 0, 0
        if stop == self.watch[2] and 0 < due <= 0xffffffff:
            return due, seq
        return 0, 0

    def observe(self, r, size, trip):
        # The normal decoder already checked deletion and parsed the trip ID.
        # Reuse its window before the next entity overwrites it. A byte search
        # only rules out misses; actual field boundaries decide the match.
        self.sequence = 0
        if trip[0] != self.watch[1] or not trip[1] or r.buf.find(self.platform, 0, size) < 0:
            return
        r.pos = 0
        while r.pos < size:
            if r.next(size) == 26:
                end = r.pos
                r.pos = r.start
                break
        else:
            return
        due = 0
        onward = False
        while r.pos < end:
            key = r.next(end)
            limit = r.pos
            if key == 10:  # TripDescriptor can come after the stop list.
                r.pos = r.start
                while r.pos < limit:
                    if r.next(limit) == 32 and r.value not in (0, 1, 2, 5, 6, 8):
                        return  # canceled, deleted or unknown
            elif key == 18:
                if due:
                    # NYC v2 also reports a departure at the terminus.
                    onward = True
                elif r.buf.find(self.platform, r.start, limit) >= 0:
                    due, seq = self._time(r, limit)
                    r.pos = limit
        if onward:
            if len(self.times) >= 256:
                raise ValueError("departure limit")
            self.times.append(due)
            self.sequence = seq

    def position(self, offset, stop, sequence, timestamp):
        # The decoder has already matched the adjacent route, trip and date.
        # NYC also includes stops the train has passed. Never mark one of those.
        if (0 < sequence <= self.sequence <= 0xffffffff and timestamp
                and stop[-1] == self.watch[2][-1]
                and (sequence < self.sequence or stop == self.watch[2])):
            self.positions[len(self.times) - 1] = (offset, timestamp)


class Countdown:
    """A bit per physical minute, refreshed on clock ticks and feed/control changes."""
    def __init__(self, rail):
        self.rail = rail

    def update(self, control, part, now):
        self.mask = 0
        self.urgent = False
        self.times = self.next_in = self.mine = self.offset = None
        departures = getattr(part, "departures", None)
        # A GET started before the user changed station, train or direction
        # can still refresh the map, but cannot drive the new countdown.
        if departures is None or departures.watch != control.watch:
            return
        self.times = departures.times
        cfg = control.values
        self.cutoff = now + cfg["walk_seconds"]
        # Pick the departure first, independently of vehicle availability and
        # the length of the rail. A later train must never stand in for it.
        pick = None
        for i, due in enumerate(self.times):
            remaining = due - self.cutoff
            if remaining < 0:
                continue
            if self.next_in is None or remaining < self.next_in:
                self.next_in, pick = remaining, i
            elif remaining == self.next_in:
                pick = None  # ambiguous
            if remaining <= len(self.rail) * 60:
                index = (max(1, remaining) - 1) // 60  # include "leave now"
                self.mask |= 1 << index
                if remaining <= 30:
                    self.urgent = True
        if not cfg["my_train"] or pick not in departures.positions:
            return
        offset, seen = departures.positions[pick]
        data = part.entries
        if data[offset + 2] == 255 or not -30 <= now - seen <= 60:
            return  # scheduled origin or expired vehicle in a newer snapshot
        if (cfg["direction"] not in ("Both", cfg["leave_direction"]) or
                (cfg["spotlight"] == "Off" and cfg["route"] not in ("All trains", cfg["leave_route"]))):
            return
        key = data[offset] | (data[offset + 1] << 8)
        led = part.atlas.led(key >> 1)
        # MicroPython does not implement membership tests on array('H').
        if cfg["leave_by"] and any(led == slot for slot in self.rail):
            return
        self.mine, self.offset = led, offset

    def remaining(self):
        for due in self.times:
            seconds = due - self.cutoff
            if 0 <= seconds <= len(self.rail) * 60:
                yield seconds

    def mark(self, frame, settings, ms):
        if self.mine is None:
            return
        j = 3 * self.mine
        if settings["motion"] in ("Quiet", "Solid"):
            frame[j], frame[j + 1], frame[j + 2] = _ICE
            return
        # Two white glints, then reveal the ordinary train and shared turns.
        tick = ms % 2400
        if tick < 1000:
            weight = _WAVE[(tick % 500) * 256 // 500]
            for k in range(3):
                frame[j + k] += ((_ICE[k] - frame[j + k]) * weight + 127) // 255

    def draw(self, frame, settings, ms):
        color = (_WARM if settings["color"] == "Warm white"
                 else _COLORS[PALETTE[settings["leave_route"]]])
        mask = self.mask
        if self.urgent and settings["motion"] != "Quiet" and ms % 500 >= 250:
            mask &= ~1  # strong on/off flash only on the due marker
        for led in self.rail:
            j = 3 * led
            if mask & 1:
                frame[j], frame[j + 1], frame[j + 2] = color
            else:
                frame[j] = frame[j + 1] = frame[j + 2] = 0
            mask >>= 1
