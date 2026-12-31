"""Shared clock, controls and transaction boundary for complete MTA snapshots."""

import asyncio

from . import lights, spotlight
from .gtfs import MAX_VEHICLES, ROUTES
from .lights import Renderer, DURATIONS
from .wave import Wave, WAVE, RANDOM

FEEDS = ("irt", "ace", "bdfm", "g", "jz", "nqrw", "l", "si")
_CODES = bytes(2 * lights.PALETTE[route] for route in ROUTES)
NORMAL = "Normal (Trains)"
ALL = "All trains"
CITY = ("Subway Symphony", "Northern Lights", "Breathing City")
OPTIONS = {
    "color": ("Line colors", "Warm white"),
    "direction": ("Both", "Northbound", "Southbound"),
    "route": (ALL,) + ROUTES,
    "motion": ("Pulse", "Organic", "Arrival", "Quiet", "Solid"),
    "spotlight": ("Off",) + ROUTES,
    "disruptions": ("Off", "On"),
    "degrees": ("Home", "List", "Random"),
    "journey": ("Random", "List"),
    "effect": (NORMAL, "Home", "Express", "Ripple", "Constellation", "Breathe",
               "Rainbow", "Comets", "Aurora", "Six Degrees", "Heatmap", "Journey") + CITY + (WAVE,),
    "cadence": ("Fast", "Standard", "Slow"),
}
TICK_MASK = (1 << 29) - 1
MAX_WALK = 99 * 60 + 59


def _rail(atlas):
    # Parent IDs in the NYC atlas are sorted south to north on SI. Use the
    # service table (not every S-prefixed stop) and calibrated LED indices.
    if not atlas.network:
        return None
    from array import array
    rail = array("H", (atlas.led(i) for i, hue in enumerate(atlas.network.primary)
                       if hue == lights.PALETTE["SI"]))
    if len(rail) == 21 and len(set(rail)) == len(rail):
        return rail
    return None


class Control:
    def __init__(self, atlas):
        self.atlas = atlas
        self.options = OPTIONS
        if not atlas.network:
            self.options = OPTIONS.copy()
            del self.options["degrees"], self.options["journey"]
            self.options["effect"] = tuple(e for e in OPTIONS["effect"]
                                           if e not in (WAVE, "Six Degrees", "Journey"))
        self.rail = _rail(atlas)
        self.watch = None
        if self.rail:
            self.options = OPTIONS.copy()
            self.options["leave_route"] = ROUTES
            self.options["leave_direction"] = OPTIONS["direction"][1:]
        self.revision = 0
        self.start = None
        self.awake = asyncio.Event()
        self.awake.set()
        self.wave = None
        self.restart = 0
        self.resume = NORMAL
        # Demonstration origin on the 3, not an inferred home address.
        i = max(0, atlas.find("225"))
        self._home = atlas.parent(i)
        self.values = {"power": True, "brightness": 180, "home": atlas.led(i)}
        for field in self.options:
            self.values[field] = self.options[field][0]
        if self.rail:
            self.values.update(leave_by=False, my_train=False, leave_station=self._home, leave_route="3",
                               leave_direction="Southbound", walk_seconds=5 * 60)
        if atlas.network:
            self.values["origin"] = "301" if atlas.find("301") >= 0 else atlas.parent(0)
            self.values["effect"] = WAVE
            a, b = atlas.parent(0), atlas.parent(atlas.count - 1)
            self.values["stations"] = self._list("301,225,A15,631,S09", False) or a
            self.values["pairs"] = self._list("301>127,127>R27,R27>S31,S31>S09", True) or a + ">" + b

    def home_name(self):
        return self._home

    def _list(self, text, pairs):
        # Bounded, canonical strings for flash, MQTT Text and the web UI.
        if not self.atlas.network or type(text) is not str or not 1 <= len(text) <= 127:
            return None
        items = text.upper().split(",")
        if len(items) > 16:
            return None
        for i, item in enumerate(items):
            codes = item.split(">")
            if len(codes) != (2 if pairs else 1):
                return None
            for j, code in enumerate(codes):
                code = code.strip()
                if len(code) != 3 or self.atlas.find(code) < 0:
                    return None
                codes[j] = code
            if pairs and codes[0] == codes[1]:
                return None
            items[i] = ">".join(codes)
        return ",".join(items)

    def change(self, field, value):
        if type(field) is not str:
            return False
        if field in ("stations", "pairs"):
            value = self._list(value, field == "pairs")
            if value is None:
                return False
        elif field in ("leave_by", "my_train"):
            if not self.rail or type(value) is not bool:
                return False
        elif field == "walk_seconds":
            if not self.rail or type(value) is not int or not 0 <= value <= MAX_WALK:
                return False
        elif field == "leave_station":
            if not self.rail or type(value) is not str or len(value) != 3 or self.atlas.find(value) < 0:
                return False
        elif field == "power":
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
        elif value not in self.options.get(field, ()):
            return False
        if field == "effect":
            self.resume = NORMAL
        elif field == "route":
            # An explicit service filter replaces the highlighted view.
            self.values["spotlight"] = "Off"
        effect = self.values["effect"]
        # Editing a saved list must not interrupt random playback.
        restart = field == "effect"
        if effect == "Six Degrees":
            mode = self.values["degrees"]
            restart |= (field == "degrees" or (field == "stations" and mode == "List")
                        or (field == "home" and mode == "Home"))
        elif effect == "Journey":
            restart |= field == "journey" or (field == "pairs" and self.values["journey"] == "List")
        if restart:
            self.restart += 1
            self.start = None
        self.values[field] = value
        if field in ("leave_by", "my_train", "leave_station", "leave_route", "leave_direction"):
            if self.values["leave_by"] or self.values["my_train"]:
                from .leave import target
                self.watch = target(self.values)
            else:
                self.watch = None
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
            # A wake dissolve already drew the destination scene. Do not
            # choose a second random origin when the wave disappears.
            self.values["effect"] = self.resume if effect == WAVE else NORMAL
            self.resume = NORMAL
            self.revision += 1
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
        self.header = self.stamp = 0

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
        flags = (ROUTES.index(route) << 2) | status
        if sequence == 1 and status == 2:
            if not self.header:
                self.pending.append((len(self.entries), first))
            elif not first or first > self.header:
                # Avoid a pending tuple and boxed timestamp for every
                # scheduled train when the feed clock is already known.
                flags = 255
                self.future += 1
        key = (index << 1) | (stop[-1] == "S")
        self.entries.append(key & 255)
        self.entries.append(key >> 8)
        self.entries.append(flags)
        if self.details is not None:
            self.details.append((trip, date, timestamp, sequence))
        return len(self.entries) - 3  # offset for an optional platform prediction

    def seal(self, stamp):
        if not stamp or self.stamp or (self.header and stamp != self.header):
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
    def __init__(self, atlas, inspect=False, control=None):
        self.atlas = atlas
        self.inspect = inspect
        self.control = control if control is not None else Control(atlas)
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
        self.heat = self.scene_key = self.alerts = None
        self.alert_stamp = 0
        self._speed_time = self._speed_revision = None

    def stage(self):
        return Batch(self.atlas, self.inspect)

    def commit(self, name, batch, stamp, unix):
        if name not in FEEDS or batch.atlas is not self.atlas:
            raise ValueError("feed mismatch")
        old = self.feeds.get(name)
        if (old and old.stamp > stamp) or stamp > unix + 30:
            raise ValueError("out of order")
        batch.seal(stamp)
        if self.heat is None:
            from .heatmap import Heatmap
            self.heat = Heatmap(self.atlas)
        self.heat.observe(name, batch, unix)
        self._speed_time = None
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
            if self.scene_key and self.scene_key[0] in CITY:
                renderer.scene.update()
            self._selection = self.control.revision
        watch = self.control.watch
        if watch is None:
            self.renderer.countdown = None
        else:
            if self.renderer.countdown is None:
                from .leave import Countdown
                self.renderer.countdown = Countdown(self.control.rail)
            part = self.feeds[watch[0]] if watch[0] in active else None
            self.renderer.countdown.update(self.control, part, unix)
        self._second = unix
        self.dirty = False

    def current_alerts(self, now):
        if self.control.values["disruptions"] == "On" and -30 <= now - self.alert_stamp <= 60:
            return self.alerts
        return None

    def _scene(self, effect):
        c = self.control
        if self.heat is not None and self.renderer.scene is self.heat and effect != "Heatmap":
            self.heat.release()
        self.renderer.scene = None
        cfg = c.values
        if effect == "Six Degrees":
            from .degrees import Degrees
            origins = (c.home_name(),) if cfg["degrees"] == "Home" else tuple(cfg["stations"].split(","))
            self.renderer.scene = Degrees(self.atlas, origins, cfg["degrees"] == RANDOM)
        elif effect == "Journey":
            from .journey import Journey
            randomize = cfg["journey"] == RANDOM
            pairs = () if randomize else tuple(tuple(s.split(">")) for s in cfg["pairs"].split(","))
            self.renderer.scene = Journey(self.atlas, pairs, randomize)
        elif effect == "Heatmap":
            if self.heat is None:
                from .heatmap import Heatmap
                self.heat = Heatmap(self.atlas)
            self.renderer.scene = self.heat
        elif effect in CITY:
            from .city import City
            self.renderer.scene = City(self.renderer, effect)
        self.scene_key = (effect, c.restart)

    def draw(self, ms, unix):
        """Return the mixed frame before the display's brightness control."""
        control = self.control
        if not control.values["power"]:
            return self.renderer.blank()
        self.refresh(unix)
        elapsed = control.advance(ms, self.live and not self.active)
        cfg = control.values
        effect = cfg["effect"]
        if effect == WAVE and elapsed >= control.wave.full:
            effect = control.resume
        if not self.scene_key or self.scene_key[0] != effect or self.scene_key[1] != control.restart:
            self._scene(effect)
        r = self.renderer
        if effect == NORMAL and cfg["motion"] == "Arrival":
            if r.speeds is None:
                r.speeds = bytearray(self.atlas.size)
                self._speed_time = None
            if self._speed_time != unix or self._speed_revision != control.revision:
                from .arrival import speeds
                speeds(self, unix, r.speeds)
                self._speed_time, self._speed_revision = unix, control.revision
        else:
            r.speeds = None
        r.alerts = self.current_alerts(unix) if effect == NORMAL else None
        return self.renderer.draw(ms & TICK_MASK, control.values, elapsed,
                                  control.wave, control.resume)
