"""Hardware boundary for the production NYC panel; no networking here."""
from . import lights
from .core import OPTIONS, TICK_MASK

PIXELS = 464
PINS = (3, 1, 4, 5, 6)
INDICATORS = 13
# The rear labeling order is not necessarily the selector order.
_KEYS = ("color", "brightness", "motion", "cadence", "direction")
_MODES = (OPTIONS["color"], (64, 128, 255), OPTIONS["motion"],
          OPTIONS["cadence"], ("Northbound", "Southbound", "Both"))
_BASE = (0, 2, 5, 7, 10)

# NYC TX1812, voltage code 35. Independent full-scale RGB outputs, not a
# combined power rating. Keep RGB order until the final strip write.
RGB_MAX = (61, 56, 59)


class Panel:
    def __init__(self, strip, pins):
        if len(strip.buf) != 3 * (PIXELS + INDICATORS) or len(pins) != len(PINS):
            raise ValueError("NYC hardware mismatch")
        self.strip = strip
        self.dark = False
        self.latched = None
        self.status = None
        self.pins = pins
        self.sample = 0
        self.held = 0
        self.changed = 0
        self.preview = None

    def buttons(self, now, control):
        pressed = 0
        for i, pin in enumerate(self.pins):
            if not pin.value():
                pressed |= 1 << i
        if pressed != self.sample:
            self.changed = now
            self.sample = pressed
            return
        if self.held == pressed or (now - self.changed) & TICK_MASK < 45:
            return
        old, self.held = self.held, pressed
        if old or not pressed or pressed & (pressed - 1):
            return  # no repeats, no chords, no action on partial release
        i = 0
        while pressed >> i != 1:
            i += 1
        field, options = _KEYS[i], _MODES[i]
        if not control.values["power"]:
            control.change("power", True)
        else:
            index = _mode(i, control.values[field])
            control.change(field, options[(index + 1) % len(options)])
        self.preview = now

    def show(self, frame, settings, now, status=0):
        if len(frame) != 3 * PIXELS:
            raise ValueError("NYC RGB frame length")
        if not settings["power"]:
            if not self.dark:
                self.preview = None
                for i in range(len(self.strip.buf)):
                    self.strip.buf[i] = 0
                self.strip.write()
                self.dark = True
                self.latched = None
                return True
            return False
        self.dark = False
        native = lights._c3
        # The mixer has already applied motion, color blends and overlays.
        # Round once for brightness and calibration together, never per gain.
        brightness = min(255, max(0, settings["brightness"]))
        buf = self.strip.buf
        if native:
            changed = native.grb(frame, buf, RGB_MAX, brightness)
            # Compare the final PWM, not the original RGB. A latched strip
            # needs no RMT transaction until a visible channel changes.
            # Always refresh rear previews and reassert static frames at 1 s.
            if (not changed and self.preview is None and status == self.status
                    and self.latched is not None and (now - self.latched) & TICK_MASK < 1000):
                return False
        else:
            red = RGB_MAX[0] * brightness
            green = RGB_MAX[1] * brightness
            blue = RGB_MAX[2] * brightness
            for j in range(0, len(frame), 3):
                buf[j] = (frame[j + 1] * green + 32512) // 65025
                buf[j + 1] = (frame[j] * red + 32512) // 65025
                buf[j + 2] = (frame[j + 2] * blue + 32512) // 65025
        for j in range(len(frame), len(buf)):
            buf[j] = 0
        if self.preview is not None and (now - self.preview) & TICK_MASK < 5000:
            for i, field in enumerate(_KEYS):
                choice = _mode(i, settings[field])
                if field == "motion":
                    # Two physical sockets: steady versus animated.
                    choice = int(settings[field] not in ("Solid", "Quiet"))
                self.strip[PIXELS + _BASE[i] + choice] = (8, 5, 2)
        else:
            self.preview = None
            if status:
                # Rear only: blue setup, amber no complete current set.
                self.strip[PIXELS] = (0, 2, 9) if status == 1 else (9, 3, 0)
        self.strip.write()
        self.latched = now
        self.status = status
        return True


def _mode(i, value):
    if i == 1:
        low, medium, high = _MODES[i]
        return 0 if 2 * value <= low + medium else 1 if 2 * value <= medium + high else 2
    return _MODES[i].index(value)
