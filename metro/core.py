"""Shared clock, controls and transaction boundary for complete MTA snapshots."""

import asyncio

from . import lights, spotlight
from .lights import Renderer, DURATIONS
from .wave import Wave, WAVE, RANDOM

MAX_VEHICLES = 2048
FEEDS = ("irt", "ace", "bdfm", "g", "jz", "nqrw", "l", "si")
ROUTES = ("1", "2", "3", "4", "5", "6", "6X", "7", "7X", "A", "B", "C", "D",
          "E", "F", "FX", "G", "H", "J", "L", "M", "N", "Q", "R", "W", "Z",
          "FS", "GS", "SI")
_CODES = bytes(2 * lights.PALETTE[route] for route in ROUTES)
NORMAL = "Normal (Trains)"
ALL = "All trains"
OPTIONS = {
    "color": ("Line colors", "Warm white"),
    "direction": ("Both", "Northbound", "Southbound"),
    "route": (ALL,) + ROUTES,
    "motion": ("Pulse", "Solid"),
    "effect": (NORMAL, "Home", "Express", "Ripple", "Constellation", "Breathe",
               "Rainbow", "Comets", "Aurora", WAVE),
    "cadence": ("Fast", "Standard", "Slow"),
}
TICK_MASK = (1 << 29) - 1


class Control:
    def __init__(self, atlas):
        self.atlas = atlas
        self.options = OPTIONS
        self.revision = 0
        self.start = None
        self.awake = asyncio.Event()
        self.awake.set()
        self.wave = None
        self.resume = NORMAL
        # Demonstration origin on the 3, not an inferred home address.
        i = max(0, atlas.find("225"))
        self._home = atlas.parent(i)
        self.values = {"power": True, "brightness": 180, "home": atlas.led(i)}
        for field in OPTIONS:
            self.values[field] = OPTIONS[field][0]
        if atlas.network:
            self.values["origin"] = "301" if atlas.find("301") >= 0 else atlas.parent(0)
            self.values["effect"] = WAVE

    def home_name(self):
        return self._home

    def change(self, field, value):
        if field == "power":
            if type(value) is not bool:
                return False
            if self.values["power"] != value:
                if value:
                    self.awake.set()
                    if self.atlas.network:
                        current = self.values["effect"]
                        if current != WAVE:
                            self.resume = NORMAL if current in DURATIONS else current
                        self.values["effect"] = WAVE
                        self.start = None
                else:
                    self.awake.clear()
                    if self.values["effect"] == WAVE:
                        self.values["effect"] = self.resume
                        self.start = None
        elif field == "origin":
            if not self.atlas.network or type(value) is not str:
                return False
            if value != RANDOM and (len(value) != 3 or self.atlas.find(value) < 0):
                return False
            if self.values["effect"] == WAVE:
                self.start = None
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
            if value == WAVE and not self.atlas.network:
                return False
            self.resume = NORMAL
            self.start = None
        self.values[field] = value
        self.revision += 1
        return True

    def _launch(self):
        origin = self.values["origin"]
        if origin == RANDOM:
            import os
            raw = os.urandom(2)
            i = (raw[0] * 256 + raw[1]) % self.atlas.count
            if self.wave and self.atlas.parent(i) == self.wave.origin:
                i = (i + 1) % self.atlas.count
            origin = self.atlas.parent(i)
        # Keep only the last small LED schedule. Repeated wakes from a fixed
        # station do not need another network traversal.
        if not self.wave or self.wave.origin != origin:
            self.wave = Wave(self.atlas, origin)

    def advance(self, ms, waiting=False):
        effect = self.values["effect"]
        if self.start is None:
            if effect == WAVE:
                self._launch()
            self.start = ms
            self._hold = 0
            self._wait = waiting and effect == WAVE and self.resume == NORMAL
        elapsed = (ms - self.start) & TICK_MASK
        if effect == WAVE:
            # Hold the completed map, not a blank train display, during a
            # cold fetch. Never restart the hold during the dissolve.
            if not waiting:
                self._wait = False
            if self._wait and elapsed >= self.wave.full:
                self._hold = min(15000, elapsed - self.wave.full + 1)
            elapsed -= self._hold
        duration = self.wave.duration if effect == WAVE else DURATIONS.get(effect)
        if duration and elapsed >= duration:
            self.change("effect", self.resume if effect == WAVE else NORMAL)
            self.start = ms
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
        self.projected = 0
        self.unknown = self.future = self.count = 0
        self.stamp = 0

    def emit(self, route, stop, status, trip, date, timestamp, sequence, first):
        self.count += 1
        if self.count > MAX_VEHICLES:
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
        route = ALL if spotlight.selected(settings) else settings["route"]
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
        self.live = False
        self.receiving = False
        self.release_tls = False
        self.idle_link = None
        self.last_sweep = None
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
            renderer = self.renderer
            cfg = self.control.values
            focus = spotlight.selected(cfg)
            if renderer.masks is None:
                renderer.update(self._indications(), focus)
            else:
                # No per-vehicle tuples or Python object lookups on the C3.
                codes = _CODES
                if focus:
                    route = -1
                    codes = spotlight.codes(ROUTES, codes, focus, lights.DIM_TURN)
                else:
                    route = OPTIONS["route"].index(cfg["route"]) - 1
                direction = OPTIONS["direction"].index(cfg["direction"]) - 1
                lights._c3.clear(renderer.wanted)
                for name in active:
                    lights._c3.project(renderer.wanted, self.feeds[name], codes, route, direction)
                renderer.style = None
            self._selection = self.control.revision
        self._second = unix
        self.dirty = False

    def draw(self, ms, unix, floor=0):
        control = self.control
        if not control.values["power"]:
            return self.renderer.blank()
        self.refresh(unix)
        elapsed = control.advance(ms, self.live and not self.active)
        return self.renderer.draw(ms & TICK_MASK, control.values, elapsed, floor,
                                  control.wave, control.resume)
