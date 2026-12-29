"""Let a stopped train finish its current pulse in the stock NYC renderer."""


# Match the NYC 1.0.0 entry point, renderer and callers, not a slot name.
# The update can move from updated_app to base_app after a successful trial.
_FILES = (
    ("version.json", b"ac25a089a89a4833ea776b155c368275a04cea9c6ef93a63de8a444b7bcbfe51"),
    ("app_main.mpy", b"c7cc7c0c1428ed3eb05f643f8c34c5da1d006cda266065b883aec287b17f7612"),
    ("boardinfo.mpy", b"baa62fdf52a876eb1cecf938a64d71097fdec8f8b55dbacde09026acc4948d2a"),
    ("light_utils.mpy", b"9867020025c20af247d1c6ddb8f78617d8c5a02f0f491a2f5556b5335b5fb777"),
    ("realtime.mpy", b"e9ddb1b03249597f1f686d105defd85d6002a8aa2850cf5c35cdff6aa8f3b433"),
    ("buttons.mpy", b"a1f0a4b3626bba5b2cf0fd69588daedaae249b35c3463314ae673d737a9d625b"),
)


def compatible(folder):
    import binascii
    import hashlib
    import os

    try:
        names = os.listdir(folder)
        for name, expected in _FILES:
            if name.endswith(".mpy") and name[:-4] + ".py" in names:
                return False  # A source file could shadow the checked bytecode.
            sha = hashlib.sha256()
            with open(folder + "/" + name, "rb") as source:
                while True:
                    chunk = source.read(512)
                    if not chunk:
                        break
                    sha.update(chunk)
            if binascii.hexlify(sha.digest()) != expected:
                return False
        return True
    except OSError:
        return False


def install(app_dir):
    if app_dir not in ("updated_app", "base_app") or not compatible("/" + app_dir):
        return
    import app_main
    original = app_main.main

    def start(ctx, ota_on_boot=False):
        # The board variant and lights are initialized inside startup().
        try:
            from boardinfo import BoardInfo
            if BoardInfo.get_variant() == "newyork":
                attach(ctx.lights.metro)
        except Exception:
            pass  # A failed attach must not prevent the stock app from starting.
        return original(ctx, ota_on_boot)

    app_main.main = start


def _stopped(trains, route, led):
    # A moving train on any line still owns a shared pixel.
    pair = trains.get(route) if isinstance(trains, dict) else None
    if (not isinstance(pair, list) or len(pair) != 2
            or not isinstance(pair[0], list) or led not in pair[0]):
        return False
    for key, other in trains.items():
        if (key != "v" and isinstance(other, list) and len(other) == 2
                and isinstance(other[1], list) and led in other[1]):
            return False
    return True


class _Grace:
    """View of the renderer's grace map while its pulse task is running.

    The renderer pulses the LEDs in items() using the same phase offsets and
    color tables as moving trains. Normally it pops them at the route's turn.
    Keep them in the map until the first full-color frame instead.
    """

    def __init__(self, metro, event):
        self.metro = metro
        self.event = event
        self.active = metro._pulse_grace
        self.finishing = {}
        self.adopt = metro.adopt_trains
        self.write = metro.parent.write

    def __len__(self):
        return len(self.active)

    def items(self):
        return self.active.items()

    def __setitem__(self, led, route):
        # A later route can take over a shared pixel. Its turn is still due.
        self.finishing.pop(led, None)
        self.active[led] = route

    def pop(self, led, default=None):
        route = self.active.get(led)
        if route is None:
            return default
        self.finishing[led] = route
        return route

    def adopt_trains(self, trains):
        self.adopt(trains)
        # A replacement snapshot can arrive before a peak, even if there
        # are no moving trains left and the renderer won't call clear().
        if not self.active:
            return
        for led in list(self.active):
            if _stopped(trains, self.active[led], led):
                continue
            self.active.pop(led)
            if self.finishing.pop(led, None) is None and self.event.is_set():
                # An arrival withdrawn before its turn never made it into the
                # stopped list. No future turn will clear this orphan pixel.
                if not any(led in pair[0] for pair in self.metro._old.values()):
                    self.metro.set_color(led, 0, 0, 0)

    def clear(self):
        # Called on the first pulse frame after a feed update. A route can
        # take its turn *before* that frame. The stock code then skips grace
        # entirely. Enroll those arrivals here; it enrolls later ones itself.
        m = self.metro
        trains = m.latest_trains
        # adopt_trains already removed stale entries. Keep stops which
        # survived a second snapshot before their first turn or peak.
        for route, moving in m._pulse_prev.items():
            pair = trains.get(route)
            if not pair or m._old.get(route) is not pair or m._route_color(route) is None:
                continue
            for led in moving:
                if 0 <= led < m.count and _stopped(trains, route, led):
                    self.active[led] = route
                    self.finishing[led] = route

    def commit(self):
        self.write()
        if not self.finishing or self.metro._trains_dirty or not self.event.is_set():
            return
        # Inspect the displayed frame, not a timer or an estimated phase.
        # The physical strip stores GRB, while route colors are RGB.
        buf = self.metro.parent.get_buffer()
        done = None
        for led, route in self.finishing.items():
            color = self.metro._route_color(route)
            i = led * 3
            if color is None or (buf[i] == color[1] and buf[i + 1] == color[0]
                                 and buf[i + 2] == color[2]):
                if done is None:
                    done = []
                done.append(led)
        if done:
            for led in done:
                self.finishing.pop(led)
                self.active.pop(led, None)

    def restore(self):
        m = self.metro
        m.parent.write = self.write
        m.adopt_trains = self.adopt
        m._pulse_grace = self.active
        for led in self.finishing:
            self.active.pop(led, None)


def attach(metro):
    original = metro.pulse_in_transit

    async def run(train_event=None):
        # Button previews are separate tasks. Do not change them or solid mode.
        if train_event is None or not isinstance(metro._pulse_grace, dict):
            return await original(train_event=train_event)
        grace = _Grace(metro, train_event)
        try:
            metro._pulse_grace = grace
            metro.adopt_trains = grace.adopt_trains
            metro.parent.write = grace.commit
            return await original(train_event=train_event)
        finally:
            grace.restore()

    metro.pulse_in_transit = run
