"""NYC train and map lights. All clocks are in milliseconds; output is RGB."""

from array import array

from . import spotlight
from .wave import DISSOLVE, WAVE


DURATIONS = {"Home": 4800, "Express": 5600, "Ripple": 5200}

# One pair of bits per hue: hold, then dip. Keep all masks in small ints.
_GROUPS = ("1 2 3", "4 5 6 6X", "7 7X", "A C E", "B D F FX M", "G",
           "J Z", "L", "N Q R W", "S GS FS H", "SI SIR")
_WARM = (255, 155, 76)
_c3 = None
_COLORS = ((255, 8, 4), (0, 195, 60), (196, 12, 203), (0, 62, 255),
           (255, 62, 0), (125, 230, 12), (150, 48, 9), (154, 180, 194),
           (255, 182, 0), (110, 110, 110), (0, 119, 244), _WARM, spotlight.DIM_WARM)
_RGB = bytes(c for rgb in _COLORS for c in rgb)
PALETTE = {route: i for i, group in enumerate(_GROUPS) for route in group.split()}
# Keep even the gray and brown branches visible on a current-limited panel.
_HEADS = tuple(tuple(v * 255 // max(c) for v in c) for c in _COLORS)
DIM_TURN = 2 * (len(_GROUPS) + 1)  # after full warm white
_HOLDS = sum(1 << (2 * i) for i in range(len(_COLORS)))
_WHITE_BIT = 1 << (2 * len(_GROUPS))
_FADE = 300
_ENTER = _FADE + 1
# Base ticks: one hold/pulse followed by a full-brightness blend.
# Pulse advances 2 ticks per 5 ms (6 s solo, 5 s + 2 s shared). Scaling
# time instead of these spans keeps 22 turns in the 16-bit phase clock.
_TURN = 2800
_DIP = 2000
_PERIOD = 2400
_TIMING = (_TURN, _DIP, _PERIOD, _FADE)
_MASK = (1 << 29) - 1

# Smoothstep sampled at both endpoints. Mirror for a soft periodic wave.
_EASE = bytes((i * i * (765 - 2 * i) + 32512) // 65025 for i in range(256))
_WAVE = bytes(_EASE[2 * min(i, 256 - i) - (i == 128)] for i in range(256))


def _put(buf, j, rgb, level):
    buf[j] = rgb[0] * level // 255
    buf[j + 1] = rgb[1] * level // 255
    buf[j + 2] = rgb[2] * level // 255


def _blend(buf, j, a, b, w):
    for k in range(3):
        buf[j + k] = a[k] + ((b[k] - a[k]) * w + 127) // 255


class Renderer:
    def __init__(self, xy, paths):
        self.xy = xy
        self.paths = paths
        n = len(xy) // 2
        self.frame = bytearray(3 * n)
        self.train = bytearray(3 * n)  # full intensity, independent of effect and dimmer
        self.source = bytearray(3 * n)
        self.wanted = array('I', bytearray(4 * n))
        # On the C3 keep packed masks instead of Python per-LED turn lists.
        self.masks = array('I', bytearray(4 * n)) if _c3 else None
        self.turns = None if _c3 else [b''] * n
        self.phase = array('H', bytearray(2 * n))
        self.fade = array('H', bytearray(2 * n))
        self.dipping = bytearray(n)
        self.fraction = bytearray(n)  # fifths of a tick in Pulse, 128ths in Organic/Arrival
        self.speeds = None  # optional Arrival bytearray, one rate per LED
        self.radius = None
        self.center = None
        self.dimmer = bytearray(256)
        self.brightness = None
        self.last = 0
        self.in_effect = False
        self.scene = self.alerts = self.quiet = self.countdown = None
        self.dark = True
        self.style = None

    def update(self, indications, focus=None):
        """Replace the whole snapshot. Input order and multiplicity don't matter."""
        wanted = self.wanted
        for i in range(len(wanted)):
            wanted[i] = 0
        for led, route, moving in indications:
            if 0 <= led < len(wanted):
                hue = PALETTE.get(route)
                bit = 0 if hue is None else 1 << (2 * hue)
                if bit and focus and route != focus:
                    bit = 1 << DIM_TURN
                wanted[led] |= bit << int(moving)
        self.style = None

    def _trains(self, dt, settings):
        if settings["motion"] == "Quiet":
            if self.quiet is None:
                from .quiet import Quiet
                self.quiet = Quiet(self)
            self.quiet.draw(self, settings, dt)
            return
        if self.quiet is not None:
            self.quiet.exit(self)
            self.quiet = None
        white = settings['color'] == 'Warm white' and not spotlight.selected(settings)
        motion = settings['motion']
        solid = motion == 'Solid'
        rate_mode = 3 if motion == 'Pulse' else 1 if motion == 'Organic' else 0
        if motion == 'Arrival' and isinstance(self.speeds, bytearray) and len(self.speeds) == len(self.phase):
            rate_mode = 2
        changed = self.style is None or white != self.style[0] or solid != self.style[1]
        if self.masks is not None:
            if changed:
                _c3.index(self, _HOLDS, _WHITE_BIT if white else 0, int(solid), _ENTER)
                self.style = (white, solid)
            flags = (rate_mode << 1) | int(self.in_effect)
            _c3.trains(self, _RGB, _WAVE, _EASE, _TIMING, dt, flags)
            self.frame[:] = self.train
            return
        from .portable import trains
        trains(self, dt, white, solid, rate_mode, changed)

    def blank(self):
        if not self.dark:
            for j in range(len(self.frame)):
                self.frame[j] = 0
            self.dark = True
        return self.frame

    def _spread(self, wave, t):
        # A bright front leaves a steady, softer route color behind. Dissolve
        # directly into the currently rendered trains/loop, never via black.
        buf = self.frame
        mix = _EASE[min(255, max(0, t - wave.full) * 255 // DISSOLVE)]
        for i, when in enumerate(wave.at):
            j = 3 * i
            age = t - when
            if age < 0:
                buf[j] = buf[j+1] = buf[j+2] = 0
                continue
            rgb = _HEADS[wave.hue[i]]
            if age < 110 and when:
                level = _EASE[age * 255 // 110]
            elif age < 210:
                level = 255
            else:
                level = 146 + (109 * _EASE[max(0, 255 - (age - 210) // 2)] // 255)
            if not mix:
                _put(buf, j, rgb, level)
            else:
                for k in range(3):
                    base = rgb[k] * level // 255
                    buf[j+k] = base + ((buf[j+k] - base) * mix + 127) // 255

    def draw(self, now_ms, settings, effect_ms, floor=0, wave=None, resume=None):
        """Return the same mutable RGB buffer each frame. Caller owns selection."""
        buf = self.frame
        effect = settings['effect']
        if not settings['power']:
            return self.blank()
        self.dark = False
        brightness = settings['brightness']
        spread = effect == WAVE
        age = effect_ms
        if spread and age >= wave.full:
            effect = resume
            effect_ms = age - wave.duration
        # Map the physical slider before pulsing and one-shot fades. Otherwise
        # low settings quantize every channel to zero on a current-limited strip.
        if floor and brightness:
            brightness = floor + (255 - floor) * brightness // 255
        if effect == WAVE:
            self.in_effect = True
        elif effect == 'Normal (Trains)':
            self._trains((now_ms - self.last) & _MASK, settings)
            self.last = now_ms
            self.in_effect = False
            if self.countdown is not None and not spread:
                self.countdown.mark(buf, settings, now_ms)
            if self.alerts is not None:
                from .disruptions import overlay
                overlay(buf, self.alerts, now_ms, settings["motion"] == "Quiet")
            # Reserve the entire rail only in Trains, after alerts and before
            # the global dimmer and current limit. Never modify train history.
            if self.countdown is not None and not spread and settings["leave_by"]:
                self.countdown.draw(buf, settings, now_ms)
        elif self.scene is not None:
            self.in_effect = True
            self.scene.draw(buf, max(0, effect_ms))
        else:
            self.in_effect = True
            duration = DURATIONS.get(effect)
            if duration:
                brightness = brightness * _EASE[min(255, max(0, duration - effect_ms) // 2)] // 255
            from .art import draw
            draw(self, effect, settings['home'], effect_ms)
        if spread:
            self._spread(wave, age)
        if brightness != 255:
            lut = self.dimmer
            if self.brightness != brightness:
                for k in range(256):
                    lut[k] = (k * brightness + 127) // 255
                self.brightness = brightness
            if _c3:
                _c3.dim(buf, lut)
            else:
                for k in range(len(buf)):
                    buf[k] = lut[buf[k]]
        return buf
