"""Local only: run a trusted NYC renderer with MicroPython's Unix port.

This executes supplied code. It is not a sandbox or part of public CI.
The hardware, data feed, scheduler and main loop are stand-ins. The startup
function, controller, pulse task, route turns and color map are from the board.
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


def compare_stock(modified):
    m = boot(modified)
    m._pulse_offsets[0] = m._pulse_offsets[1] = 17
    m.adopt_trains({"123": [[], [0, 1]]})
    m.cascade_turn("123", False)
    pulse = m.pulse_in_transit(train_event=Stubs)
    pulse.send(None)
    m.adopt_trains({"123": [[0], [1]]})
    pulse.send(None)
    before = rgb(m, 0)
    m.cascade_turn("123", False)
    pulse.send(None)
    full = tuple(m._route_color("123"))
    assert rgb(m, 1) != full
    assert rgb(m, 0) == (rgb(m, 1) if modified else full)
    print("Modified" if modified else "Stock", "before", before, "after", rgb(m, 0))
    pulse.close()


def sweep(mode, brightness, route, turn, refresh):
    m = boot()
    m.parent.set_brightness(brightness)
    m.parent.set_color_mode(mode)
    full = tuple(m._route_color(route))
    cycle = m.NUM_PULSE_STEPS * 2 + m.PULSE_HOLD_FRAMES
    arrivals = list(range(cycle))
    controls = list(range(cycle, cycle * 2))
    # Each arriving LED has a moving twin with exactly the same phase.
    for led in arrivals:
        m._pulse_offsets[led] = m._pulse_offsets[led + cycle] = led
    m.adopt_trains({route: [[], arrivals + controls]})
    m.cascade_turn(route, False)
    pulse = m.pulse_in_transit(train_event=Stubs)
    pulse.send(None)
    m.adopt_trains({route: [arrivals, controls], "v": [1, 2]})
    held = set()
    for frame in range(cycle * 2 + turn):
        if frame == turn:
            m.cascade_turn(route, False)
        if refresh and frame == turn + 10:
            m.adopt_trains({route: [arrivals, controls]})
            m.cascade_turn(route, False)
        pulse.send(None)
        for led in arrivals:
            moving = rgb(m, led + cycle)
            if frame >= turn and moving == full:
                held.add(led)
            expected = full if led in held else moving
            if rgb(m, led) != expected:
                raise AssertionError((mode, brightness, route, turn, refresh, frame, led))
    assert len(held) == cycle and not m._pulse_grace
    pulse.close()
    assert isinstance(m._pulse_grace, dict)
    return cycle


def interrupted_arrival(turned, moving):
    m = boot()
    m._pulse_offsets[0] = m._pulse_offsets[1] = 17
    m.adopt_trains({"123": [[], [0, 1]]})
    m.cascade_turn("123", False)
    pulse = m.pulse_in_transit(train_event=Stubs)
    pulse.send(None)
    # A second snapshot arrives while the route is waiting for its turn.
    for _ in range(2):
        m.adopt_trains({"123": [[0], [1]]})
        pulse.send(None)
        assert rgb(m, 0) == rgb(m, 1)
    if turned:
        m.cascade_turn("123", False)
        pulse.send(None)
        assert rgb(m, 0) == rgb(m, 1)
    m.adopt_trains({"123": [[], [0, 1] if moving else [1]]})
    m.cascade_turn("123", False)
    pulse.send(None)
    assert not m._pulse_grace
    assert rgb(m, 0) == (rgb(m, 1) if moving else (0, 0, 0))
    pulse.close()


def shared_stop(reverse):
    m = boot()
    other = next(r for r in m.turn_order() if m._route_color(r) != m._route_color("123"))
    first, last = (other, "123") if reverse else ("123", other)
    m._pulse_offsets[0] = 17
    m.adopt_trains({"123": [[], [0]], other: [[], [0]]})
    m.cascade_turn(first, False)
    m.cascade_turn(last, False)
    pulse = m.pulse_in_transit(train_event=Stubs)
    pulse.send(None)
    m.adopt_trains({"123": [[0], []], other: [[0], []]})
    m.cascade_turn(first, False)
    cycle = m.NUM_PULSE_STEPS * 2 + m.PULSE_HOLD_FRAMES
    for _ in range(cycle):
        pulse.send(None)
    assert dict(m._pulse_grace.items()) == {0: last}
    m.cascade_turn(last, False)
    for _ in range(cycle):
        pulse.send(None)
    assert not m._pulse_grace and rgb(m, 0) == tuple(m._route_color(last))
    pulse.close()


compare_stock(False)
compare_stock(True)
for flag in (False, True):
    interrupted_arrival(flag, False)
    interrupted_arrival(flag, True)
    shared_stop(flag)
print("Passed interrupted arrivals and shared stops.")
count = 0
for level in ("LOW", "MED", "HIGH"):
    for style in ("WHITE", "COLOR"):
        for group in boot().turn_order():
            for delay in (0, 10):
                for repeat in (False, True):
                    count += sweep(style, level, group, delay, repeat)
                    gc.collect()
print("Passed", count, "arrival checks with the supplied renderer.")
