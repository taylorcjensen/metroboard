"""Leave-by predictions for one exact NYC platform. No second poller."""

from array import array

from .lights import PALETTE, _COLORS, _WARM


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
    """Staged alongside a complete vehicle snapshot, not tied to its vehicle rows."""
    def __init__(self, watch):
        self.watch = watch
        self.platform = watch[2].encode()
        self.times = array("I")

    def _time(self, r, end):
        r.pos = r.start
        stop = None
        due = 0
        while r.pos < end:
            key = r.next(end)
            if key == 26:
                due = r.event(r.pos)
            elif key == 34:
                stop = r.string()
            elif key == 40 and r.value not in (0, 3):  # skipped, no data or unknown
                return 0
        return due if stop == self.watch[2] and 0 < due <= 0xffffffff else 0

    def observe(self, r, size, trip):
        # The normal decoder already checked deletion and parsed the trip ID.
        # Reuse its window before the next entity overwrites it. A byte search
        # only rules out misses; actual field boundaries decide the match.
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
                    due = self._time(r, limit)
                    r.pos = limit
        if onward:
            if len(self.times) >= 256:
                raise ValueError("departure limit")
            self.times.append(due)


class Countdown:
    """A bit per physical minute, refreshed on clock ticks and feed/control changes."""
    def __init__(self, rail):
        self.rail = rail

    def update(self, control, part, now):
        self.mask = 0
        self.urgent = False
        self.times = None
        departures = getattr(part, "departures", None)
        # A GET started before the user changed station, train or direction
        # can still refresh the map, but cannot drive the new countdown.
        if departures is None or departures.watch != control.watch:
            return
        self.times = departures.times
        self.cutoff = now + control.values["walk_seconds"]
        for remaining in self.remaining():
            # Minute 1 is the southernmost LED. Include "leave now".
            index = (max(1, remaining) - 1) // 60
            self.mask |= 1 << index
            if remaining <= 30:
                self.urgent = True

    def remaining(self):
        for due in self.times:
            seconds = due - self.cutoff
            if 0 <= seconds <= len(self.rail) * 60:
                yield seconds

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
