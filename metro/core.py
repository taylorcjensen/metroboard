"""Shared clock, controls and transaction boundary for complete MTA snapshots."""

from .lights import Renderer, DURATIONS

FEEDS = ("irt", "ace", "bdfm", "g", "jz", "nqrw", "l", "si")
ROUTES = ("1", "2", "3", "4", "5", "6", "6X", "7", "7X", "A", "B", "C", "D",
          "E", "F", "FX", "G", "H", "J", "L", "M", "N", "Q", "R", "W", "Z",
          "FS", "GS", "SI")
NORMAL = "Normal (Trains)"
ALL = "All trains"
OPTIONS = {
    "color": ("Line colors", "Warm white"),
    "direction": ("Both", "Northbound", "Southbound"),
    "route": (ALL,) + ROUTES,
    "motion": ("Pulse", "Solid"),
    "effect": (NORMAL, "Home", "Express", "Ripple", "Constellation", "Breathe",
               "Rainbow", "Comets", "Aurora"),
    "cadence": ("Fast", "Standard", "Slow"),
}
TICK_MASK = (1 << 29) - 1


class Control:
    def __init__(self, atlas):
        self.atlas = atlas
        self.options = OPTIONS
        self.revision = 0
        self.start = None
        # Demonstration origin on the 3, not an inferred home address.
        i = max(0, atlas.find("225"))
        self._home = atlas.parent(i)
        self.values = {"power": True, "brightness": 180, "home": atlas.led(i)}
        for field in OPTIONS:
            self.values[field] = OPTIONS[field][0]

    def home_name(self):
        return self._home

    def change(self, field, value):
        if field == "power":
            if type(value) is not bool:
                return False
        elif field == "brightness":
            if type(value) is not int or not 1 <= value <= 255:
                return False
        elif field == "home":
            if type(value) is not str or len(value) != 3:
                return False
            i = self.atlas.find(value)
            if i < 0:
                return False
            self._home = value
            value = self.atlas.led(i)
        elif type(field) is not str or value not in OPTIONS.get(field, ()):
            return False
        if field == "effect":
            self.start = None
        self.values[field] = value
        self.revision += 1
        return True

    def advance(self, ms):
        if self.start is None:
            self.start = ms
        elapsed = (ms - self.start) & TICK_MASK
        duration = DURATIONS.get(self.values["effect"])
        if duration and elapsed >= duration:
            self.change("effect", NORMAL)
            return 0
        return elapsed

    def saved(self):
        prefs = self.values.copy()
        del prefs["effect"]
        prefs["home"] = self._home
        return prefs


class Batch:
    # Exactly one packed entry per qualifying vehicle, including overlaps.
    # Keep trip metadata for inspection on the host, not in the display heap.
    def __init__(self, atlas, inspect=False):
        self.atlas = atlas
        self.entries = bytearray()
        self.details = [] if inspect else None
        self.pending = []
        self.unknown = self.future = self.count = 0
        self.stamp = 0

    def emit(self, route, stop, status, trip, date, timestamp, sequence, first):
        self.count += 1
        if self.count > 2048:
            raise ValueError("vehicle limit")
        index = self.atlas.find(stop)
        if (index < 0 or len(stop) != 4 or route not in ROUTES
                or status not in (0, 1, 2)):
            self.unknown += 1
            return
        # The v2 feeds contain scheduled trains shown as moving TO the
        # first stop. Wait for the feed's own clock, not the laptop clock.
        if sequence == 1 and status == 2:
            self.pending.append((len(self.entries), first))
        key = (index << 1) | (stop[-1] == "S")
        self.entries.append(key & 255)
        self.entries.append(key >> 8)
        self.entries.append((ROUTES.index(route) << 2) | status)
        if self.details is not None:
            self.details.append((trip, date, timestamp, sequence))

    def seal(self, stamp):
        if not stamp or self.stamp:
            raise ValueError("invalid batch")
        self.stamp = stamp
        for offset, first in self.pending:
            if not first or first > stamp:
                # Unknown origin departure: no evidence a trip has started.
                self.entries[offset + 2] = 255
                self.future += 1
        self.pending = None

    def rows(self, settings):
        b = self.entries
        route = settings["route"]
        direction = settings["direction"]
        for off in range(0, len(b), 3):
            flags = b[off + 2]
            if flags == 255:
                continue
            service = ROUTES[flags >> 2]
            if route != ALL and route != service:
                continue
            key = b[off] | (b[off + 1] << 8)
            if direction != "Both" and (direction == "Southbound") != bool(key & 1):
                continue
            yield off // 3, key, service, (flags & 3) != 1

    def visible(self, settings):
        for _, key, route, moving in self.rows(settings):
            yield self.atlas.led(key >> 1), route, moving


class Board:
    """A complete feed replaces only its own partition. Expiry uses feed time."""
    def __init__(self, atlas, inspect=False):
        self.atlas = atlas
        self.inspect = inspect
        self.control = Control(atlas)
        self.renderer = Renderer(atlas.xy, atlas.paths)
        self.feeds = {}
        self.errors = {}
        self.dirty = True
        self.active = ()
        self._selection = None
        self._second = None

    def stage(self):
        return Batch(self.atlas, self.inspect)

    def commit(self, name, batch, stamp, unix):
        if name not in FEEDS or batch.atlas is not self.atlas:
            raise ValueError("feed mismatch")
        old = self.feeds.get(name)
        if (old and old.stamp > stamp) or stamp > unix + 30:
            raise ValueError("out of order")
        batch.seal(stamp)
        self.feeds[name] = batch
        self.errors.pop(name, None)
        self.dirty = True

    def _indications(self):
        for name in self.active:
            yield from self.feeds[name].visible(self.control.values)

    def refresh(self, unix):
        if not self.dirty and unix == self._second and self._selection == self.control.revision:
            return
        active = tuple(n for n in FEEDS if n in self.feeds
                       and -30 <= unix - self.feeds[n].stamp <= 60)
        if self.dirty or active != self.active or self._selection != self.control.revision:
            self.active = active
            self.renderer.update(self._indications())
            self._selection = self.control.revision
        self._second = unix
        self.dirty = False

    def draw(self, ms, unix, floor=0):
        elapsed = self.control.advance(ms)
        self.refresh(unix)
        return self.renderer.draw(ms & TICK_MASK, self.control.values, elapsed, floor)
