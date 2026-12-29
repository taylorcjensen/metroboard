"""Local only: run a trusted NYC renderer with MicroPython's Unix port.

This executes supplied code. It is not a sandbox or part of public CI.
The hardware, data feed, scheduler and outer main loop are stand-ins. Use
the supplied startup, train loop, controller, pulse ramps and color map.
"""

import gc
import json
import sys

if (sys.implementation.name != "micropython" or sys.implementation.version[:3] != (1, 25, 0)
        or sys.platform not in ("linux", "darwin") or len(sys.argv) != 2):
    raise SystemExit("Use MicroPython 1.25.0 on macOS or Linux: tools/check_peak_hold.py OVERLAY")

sys.path.insert(0, sys.argv[1])
import mb_peak_hold as mod

for slot in ("updated_app", "base_app"):
    if mod.compatible("firmware/" + slot):
        break
else:
    raise SystemExit("No matching NYC app in firmware/.")

with open("firmware/colormaps.json") as source:
    colors = json.load(source)["newyork"]


class Stubs:
    STARVE_RESET_MAX = 3
    disable_irq = enable_irq = None

    class Pin:
        IN = OUT = PULL_UP = None

        def __init__(self, *args):
            pass

        def value(self):
            return 1

    class NeoPixel:
        def __init__(self, pin, size):
            self.buf = bytearray(size * 3)
            self.frame = bytearray(size * 3)

        def write(self):
            self.frame[:] = self.buf

    class CancelledError(Exception):
        pass

    def noop(*args):
        pass

    alloc_emergency_exception_buf = breadcrumb_stamp = prune = info = noop

    def load():
        return colors

    def getLogger(*args):
        return Stubs

    def warning(*args):
        raise AssertionError("Renderer warning")

    def is_set():
        return True

    def sleep(seconds):
        yield seconds  # Advance the real coroutine one rendered frame at a time.

    def run(ctx):
        Stubs.ctx = ctx


for name in ("micropython", "asyncio", "uasyncio", "logging", "machine", "neopixel",
             "recovery", "utils", "colormap"):
    sys.modules[name] = Stubs

sys.path.insert(0, "firmware/" + slot)
from boardinfo import BoardInfo
import app_main

BoardInfo.initialize = Stubs.noop
BoardInfo._variant = "newyork"
BoardInfo._num_lights = 464
app_main.check_reset = app_main.linemap_wipe = Stubs.noop
app_main.match_button_state = lambda *args: False


def boot(modified=True):
    # Stop startup at the handoff to the main loop, before any network work.
    app_main.main = lambda ctx, ota: ctx
    Stubs.ctx = None
    if modified:
        check = mod.compatible
        try:
            mod.compatible = lambda path: check("firmware" + path)
            mod.install(slot)
        finally:
            mod.compatible = check
    app_main.startup(slot, False)
    metro = Stubs.ctx.lights.metro
    assert metro.colormap is colors
    return metro


def rgb(metro, led):
    # Read the last transmitted frame, not a partially updated pixel buffer.
    frame = metro.parent.lights.frame
    i = led * 3
    return frame[i + 1], frame[i], frame[i + 2]


def compare_stock(mode, brightness, route, delay, refresh):
    # Use the unmodified pulser as a reference for the shape of each ramp.
    m = boot(False)
    m.parent.set_brightness(brightness)
    m.parent.set_color_mode(mode)
    full = tuple(m._route_color(route))
    scene = mod._Scene(m)
    cycle = scene.cycle
    arrivals = list(range(cycle))
    controls = list(range(cycle, cycle * 2))
    for led in arrivals:
        m._pulse_offsets[led] = m._pulse_offsets[led + cycle] = led
    m.adopt_trains({route: [[], arrivals + controls]})
    m.cascade_turn(route, False)
    scene.turn(route, True)
    pulse = m.pulse_in_transit(train_event=Stubs)
    for _ in range(mod._FADE):
        pulse.send(None)
        reference = [rgb(m, led) for led in arrivals]
        scene.draw(True)
    assert reference == [rgb(m, led) for led in arrivals]
    pulse.close()

    m.adopt_trains({route: [arrivals, controls], "v": [1, 2]})
    held = set()
    for frame in range(cycle * 2 + delay):
        if frame == delay:
            scene.turn(route, True)
        if refresh and frame == delay + 10:
            m.adopt_trains({route: [arrivals, controls]})
            scene.turn(route, True)
        scene.draw(True)
        for led in arrivals:
            moving = rgb(m, led + cycle)
            if frame >= delay and moving == full:
                held.add(led)
            if rgb(m, led) != (full if led in held else moving):
                raise AssertionError((mode, brightness, route, delay, refresh, frame, led))
    assert len(held) == cycle
    m.adopt_trains({route: [[], arrivals + controls]})
    scene.turn(route, True)
    scene.draw(True)
    assert all(rgb(m, led) == full for led in arrivals)
    for _ in range(scene.steps):
        scene.draw(True)
    assert all(rgb(m, led) != full for led in arrivals)
    return cycle


def wait():
    while not Stubs.enabled:
        yield "paused"


def request(**kwargs):
    yield from wait()
    return {"status": 200, "data": Stubs.trains}


def schedule(coro):
    Stubs.pulse = coro
    return Stubs


def check_loop(transit, style):
    import realtime

    m = boot(False)
    ctx = Stubs.ctx
    ctx.realtime = realtime.RealtimeController(Stubs)
    ctx.train_event = ctx.web = Stubs
    ctx.realtime.set_update_frequency("FASTEST")
    ctx.realtime.set_transit_mode(transit)
    ctx.realtime.set_nyc_dir("ALL")
    m.parent.set_brightness("HIGH")
    m.parent.set_color_mode(style)
    m._pulse_offsets[26] = 17
    Stubs.trains = {"123": [[26], [0]], "456": [[26], []]}
    Stubs.pulse = None
    loop = realtime.train_data_loop(ctx)
    loop.send(None)
    loop.send(None)
    pulse = Stubs.pulse
    assert pulse is not None and ctx.realtime.get_transit_mode() == transit
    red, green = (tuple(m._route_color(group)) for group in ("123", "456"))

    def frames(n):
        result = []
        for _ in range(n):
            pulse.send(None)
            result.append(rgb(m, 26))
        return result

    start = frames(mod._FADE)
    # A small first step can round down to black on both color channels.
    assert sum(start[0]) < sum(start[2]) < sum(start[-1])
    shared = frames(m.NUM_PULSE_STEPS * 3)
    if style == "WHITE":
        assert all(color == red for color in shared)
    else:
        assert red in shared and green in shared
        assert all(sum(color) > 0 for color in shared)
        assert any(r and g for r, g, b in shared)
        for a, b in zip(shared, shared[1:]):
            assert max(abs(x - y) for x, y in zip(a, b)) < 6
    if transit == "SOLID":
        assert rgb(m, 0) == red

    # Pause live trains and flash two unrelated frames with no interpolation.
    Stubs.enabled = False
    try:
        for color in ((90, 12, 3), (0, 0, 0)):
            m.set_color(26, *color)
            m.parent.write()
            assert pulse.send(None) == "paused"
            assert rgb(m, 26) == color
    finally:
        Stubs.enabled = True

    # Remove one route, then remove the other. Advance all staggered turns.
    Stubs.trains = {"123": [[26], []], "456": [[], []]}
    for _ in m.turn_order():
        loop.send(None)
    assert frames(mod._FADE)[-1] == red
    Stubs.trains = {"123": [[], []], "456": [[], []]}
    for _ in m.turn_order():
        loop.send(None)
    end = frames(mod._FADE)
    assert sum(red) >= sum(end[0]) > sum(end[2]) > 0
    assert end[-1] == (0, 0, 0)
    pulse.close()
    loop.close()


Stubs.enabled = True
Stubs.wait = wait
Stubs.is_set = lambda: Stubs.enabled
Stubs.sleep_ms = Stubs.sleep
Stubs.aget = request
Stubs.done = lambda: False
Stubs.create_task = schedule
Stubs.supervised = lambda coro, key: coro
Stubs.error = Stubs.warning
boot()  # Install the hook once through the supplied startup function.
for transit in ("PULSED", "SOLID"):
    for style in ("COLOR", "WHITE"):
        check_loop(transit, style)
print("Passed train-loop checks: shared stops, fades, pause and instant direct writes.")
count = 0
for level in ("LOW", "MED", "HIGH"):
    for style in ("WHITE", "COLOR"):
        for group in boot(False).turn_order():
            for delay in (0, 10):
                for repeat in (False, True):
                    count += compare_stock(style, level, group, delay, repeat)
                    gc.collect()
print("Passed", count, "arrival and departure cases with the supplied color ramps.")
