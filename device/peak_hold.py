"""Train-only fades, peak holds and color pulses for NYC 1.0.0."""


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
                import realtime
                attach(realtime)
        except Exception:
            _status("Peak Hold: stock fallback")  # Keep the stock startup.
        return original(ctx, ota_on_boot)

    app_main.main = start


# One bit per route in each half: stopped below, moving above. A group
# can occur in both lists. Keep the packed state within a small ESP32 int.
_SHIFT = 15
_STOPPED = (1 << _SHIFT) - 1
_FADE = 15  # frames; the board's normal pulse clock drives all transitions


def _ease(length):
    # Precompute smoothstep in fixed point. Include both exact endpoints.
    return tuple((i * i * (3 * length - 2 * i) * 256) // (length ** 3)
                 for i in range(length + 1))


class _Scene:
    """Retain just the train pixels, never the strip's extra control LEDs."""

    def __init__(self, metro):
        from array import array

        self.m = metro
        self.routes = tuple(metro.turn_order())
        if not 0 < len(self.routes) <= _SHIFT:
            raise ValueError("Unsupported route map")
        self.hold = metro.PULSE_HOLD_FRAMES
        self.steps = metro.NUM_PULSE_STEPS
        self.cycle = self.steps * 2 + self.hold
        self.fade = _ease(_FADE)
        # Shared LED: one complete dip (or steady hold) followed by a
        # peak-to-peak crossfade. Sample the stock ramp in both directions.
        half = self.steps // 3
        dwell = 2 * half
        self.dip = tuple(3 * (min(i, dwell - i) * self.steps // half)
                         for i in range(dwell))
        self.wave = _ease(self.steps - dwell)
        self.mixed_pulse = False
        self.palette = None
        self.settings = None
        self.snapshot = None
        self.frame = bytearray(metro.count * 3)
        self.start = bytearray(len(self.frame))
        self.age = bytearray(metro.count)
        self.phase = array("H", bytearray(metro.count * 2))
        self.slots = bytearray(metro.count)
        self.dipping = bytearray(metro.count)
        self.shown = array("I", bytearray(metro.count * 4))
        self.wanted = array("I", bytearray(metro.count * 4))

    def _index(self, trains):
        # Combine the *whole* snapshot before applying staggered turns.
        # A handoff between lines must not display an intermediate empty stop.
        wanted = self.wanted
        for led in range(len(wanted)):
            wanted[led] = 0
        for i, route in enumerate(self.routes):
            pair = trains.get(route)
            if not isinstance(pair, list) or len(pair) != 2:
                continue
            for group in (0, 1):
                if not isinstance(pair[group], list):
                    continue
                mask = 1 << (i + group * _SHIFT)
                for led in pair[group]:
                    if isinstance(led, int) and 0 <= led < len(wanted):
                        wanted[led] |= mask
        self.snapshot = trains

    def turn(self, route, pulsed):
        m = self.m
        trains = m.latest_trains
        if not isinstance(trains, dict):
            return
        if trains is not self.snapshot:
            self._index(trains)
        # Preserve the state used by the board's own button previews.
        pair = trains.get(route)
        if isinstance(pair, list) and len(pair) == 2:
            m._old[route] = pair
        else:
            m._old.pop(route, None)
        bit = 1 << self.routes.index(route)
        bit |= bit << _SHIFT
        shown, wanted = self.shown, self.wanted
        for led in range(m.count):
            old, new = shown[led], wanted[led]
            if old == new or not (old | new) & bit:
                continue
            # Changing motion alone keeps the clock. If a route gains
            # or loses a second turn, another color may now occupy this
            # slot even when the total number of turns stays the same.
            before = (old & _STOPPED) | (old >> _SHIFT)
            after = (new & _STOPPED) | (new >> _SHIFT)
            if before != after or (old & (old >> _SHIFT)) != (new & (new >> _SHIFT)):
                self.age[led] = 1
                if not old:
                    self.phase[led] = m._pulse_offsets[led] if pulsed and not new & _STOPPED else 0
            shown[led] = new

    def _colors(self):
        m = self.m
        settings = m.color_setting, m.brightness
        if self.palette is m.colormap and settings == self.settings:
            return
        self.ramps = {}
        self.mixes = {}
        low = (0, 0, 0)
        if m.color_setting == "wht":
            low = m.colormap["wht"]["m" if m.brightness == "l" else "l"]
        for i, route in enumerate(self.routes):
            high = m._route_color(route)
            if high is not None:
                self.ramps[1 << i] = m._bake_route(
                    high, low, self.steps, m.PULSE_GAMMA, 1.0 / m.PULSE_GAMMA)
        self.palette = m.colormap
        self.settings = settings

    def _mix(self, state):
        # Keep route order stable through stop/departure changes. Collapse
        # identical indications, but not a hold and a pulse of the same hue.
        turns = []
        for i in range(len(self.routes)):
            bit = 1 << i
            ramp = self.ramps.get(bit)
            if ramp is None:
                continue
            if state & bit and (ramp, False) not in turns:
                turns.append((ramp, False))
            if state & (bit << _SHIFT) and (ramp, True) not in turns:
                turns.append((ramp, True))
        # Don't accumulate combinations across the lifetime of the device.
        if len(self.mixes) >= 64:
            self.mixes.clear()
        self.mixes[state] = turns
        return turns

    def draw(self, pulsed):
        if not isinstance(self.m.colormap, dict):
            return
        self._colors()
        buf, src = self.frame, self.start
        shown, ages, phases = self.shown, self.age, self.phase
        hold, steps, cycle = self.hold, self.steps, self.cycle
        mixes, slots, dipping = self.mixes, self.slots, self.dipping
        dip, wave = self.dip, self.wave
        blended = False
        for led in range(len(shown)):
            state, age = shown[led], ages[led]
            if not state and not age:
                continue
            turns = mixes.get(state)
            if turns is None:
                turns = self._mix(state)
            count = len(turns)
            if age == 1 or slots[led] != count:
                # Retarget from the last visible frame, even mid-fade. A
                # single pulse and a shared sequence use different clocks.
                j = led * 3
                for k in range(j, j + 3):
                    src[k] = buf[k]
                age = 1
                if count > 1:
                    phases[led] = (self.m._pulse_offsets[led] % count) * steps
                elif slots[led] > 1:
                    phases[led] = 0
                slots[led] = count
            if not count:
                red = green = blue = 0
            elif count == 1:
                # A stop finishes its pulse and parks at phase zero. A
                # departure starts there, not at the current global phase.
                phase = phases[led]
                a, moving = turns[0]
                if not pulsed or not moving:
                    if phase <= hold or phase == cycle - 1:
                        phase = 0
                        phases[led] = 0
                    else:
                        phases[led] = phase + 1
                else:
                    phases[led] = (phase + 1) % cycle
                step = phase - hold if phase > hold else 0
                j = 3 * (cycle - phase if step > steps else step)
                red, green, blue = a[j], a[j + 1], a[j + 2]
                # Quantization can extend the peak past the hold frames.
                if phase and (not pulsed or not moving):
                    if red == a[0] and green == a[1] and blue == a[2]:
                        phases[led] = 0
            else:
                phase = phases[led]
                index, tick = phase // steps, phase % steps
                a, moving = turns[index]
                if tick == 0:
                    # Latch at the peak. A mid-pulse arrival finishes this
                    # dip; a departure never joins halfway through a dip.
                    dipping[led] = pulsed and moving
                if tick < len(dip):
                    j = dip[tick] if dipping[led] else 0
                    red, green, blue = a[j], a[j + 1], a[j + 2]
                    if j == steps * 3 and moving and state & _STOPPED and not self.mixed_pulse:
                        for other, moves in turns:
                            if not moves and other != a:
                                self.mixed_pulse = True
                                break
                else:
                    b = turns[(index + 1) % count][0]
                    w = wave[tick - len(dip)]
                    if state & _STOPPED and 0 < w < 256 and a != b:
                        blended = True
                    red = a[0] + ((b[0] - a[0]) * w + 128 >> 8)
                    green = a[1] + ((b[1] - a[1]) * w + 128 >> 8)
                    blue = a[2] + ((b[2] - a[2]) * w + 128 >> 8)
                # Let the entry fade reach peak before the first turn.
                if not age:
                    phases[led] = (phase + 1) % (steps * count)
            j = led * 3
            if age:
                w = self.fade[age]
                green = src[j] + ((green - src[j]) * w + 128 >> 8)
                red = src[j + 1] + ((red - src[j + 1]) * w + 128 >> 8)
                blue = src[j + 2] + ((blue - src[j + 2]) * w + 128 >> 8)
                ages[led] = 0 if age == _FADE else age + 1
            buf[j], buf[j + 1], buf[j + 2] = green, red, blue
        strip = self.m.parent
        strip.get_buffer()[:len(buf)] = buf
        strip.write()
        return blended


def _status(message):
    # Fixed strings only. No device data or changes to the app's logger.
    try:
        print(message)
    except Exception:
        pass


class _View:
    def __init__(self, source):
        self.source = source

    def __getattr__(self, name):
        return getattr(self.source, name)


class _Trains(_View):
    """Visible only to the original train loop, not to other strip users."""

    def __init__(self, ctx):
        super().__init__(ctx.lights.metro)
        self.mode = ctx.realtime.get_transit_mode
        self.scene = _Scene(self.source)
        self.reported_frame = self.reported_blend = self.reported_mixed = False

    def schedule(self):
        # That loop uses this value solely to schedule/cancel the pulser
        # and set the solid flag. Shared hues and fades need a clock even
        # in Solid. Do not change the real mode or its reported setting.
        return "PULSED" if self.scene else self.mode()

    def cascade_turn(self, route, solid):
        if self.scene:
            try:
                self.scene.turn(route, self.mode() == "PULSED")
                return
            except Exception:
                self.scene = None
        self.source.cascade_turn(route, self.mode() != "PULSED")

    async def pulse_in_transit(self, train_event):
        import asyncio
        import time
        from boardinfo import BoardInfo

        if self.scene:
            interval = max(1, int(BoardInfo.get_pulse_period_ms()) // self.scene.cycle)
        while self.scene:
            if not train_event.is_set():
                await train_event.wait()
                continue
            start = time.ticks_ms()
            try:
                blended = self.scene.draw(self.mode() == "PULSED")
                if not self.reported_frame and any(self.scene.frame):
                    self.reported_frame = True
                    _status("Peak Hold: live frame")
                if not self.reported_blend and blended:
                    self.reported_blend = True
                    _status("Peak Hold: shared stop")
                if not self.reported_mixed and self.scene.mixed_pulse:
                    self.reported_mixed = True
                    _status("Peak Hold: mixed pulse")
            except Exception:
                self.scene = None
                break
            elapsed = time.ticks_diff(time.ticks_ms(), start)
            await asyncio.sleep_ms(max(4, interval - elapsed))
        _status("Peak Hold: stock fallback")
        # On rendering failure, release the extra buffers, relinquish the
        # clock and let the original train loop manage subsequent frames.
        import gc
        gc.collect()
        if not train_event.is_set():
            await train_event.wait()
        solid = self.mode() != "PULSED"
        self.source.clear()
        self.source.reload_trains(solid=solid, write=True)
        if not solid:
            await self.source.pulse_in_transit(train_event=train_event)


class _TrainContext(_View):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.lights = _View(ctx.lights)
        self.lights.metro = _Trains(ctx)
        self.realtime = _View(ctx.realtime)
        self.realtime.get_transit_mode = self.lights.metro.schedule

    # Forward the only fields assigned by the supported train loop.
    @property
    def avg_resp_time_ms(self):
        return self.source.avg_resp_time_ms

    @avg_resp_time_ms.setter
    def avg_resp_time_ms(self, value):
        self.source.avg_resp_time_ms = value

    @property
    def colormap(self):
        return self.source.colormap

    @colormap.setter
    def colormap(self, value):
        self.source.colormap = value


def attach(realtime):
    original = realtime.train_data_loop

    def run(ctx):
        try:
            ctx = _TrainContext(ctx)
        except Exception:
            _status("Peak Hold: stock fallback")  # Keep the original context.
        return original(ctx)

    realtime.train_data_loop = run
