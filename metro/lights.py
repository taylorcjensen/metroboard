"""NYC train and map lights. All clocks are in milliseconds; output is RGB."""

from array import array

from . import spotlight
from .wave import DISSOLVE, WAVE


DURATIONS = {"Home": 4800, "Express": 5600, "Ripple": 5200}

# One pair of bits per hue: hold, then dip. Keep all masks in small ints.
_GROUPS = ("1 2 3", "4 5 6 6X", "7 7X", "A C E", "B D F FX M", "G",
           "J Z", "L", "N Q R W", "S GS FS H", "SI SIR")
# Linear 0..255 mixer values. NYC High colors normalized by the channel
# maxima in panel.RGB_MAX. The standalone shuttle group keeps its neutral gray.
_WARM = (188, 68, 4)
_c3 = None
_COLORS = ((255, 0, 0), (0, 255, 0), (54, 0, 207), (0, 0, 255),
           (226, 32, 0), (125, 141, 0), (75, 14, 0), (125, 96, 43),
           (192, 68, 0), (110, 110, 110), (42, 100, 130), _WARM, spotlight.DIM_WARM)
_RGB = bytes(c for rgb in _COLORS for c in rgb)
PALETTE = {route: i for i, group in enumerate(_GROUPS) for route in group.split()}
DIM_TURN = 2 * (len(_GROUPS) + 1)  # after full warm white
_HOLDS = sum(1 << (2 * i) for i in range(len(_COLORS)))
_WHITE_BIT = 1 << (2 * len(_GROUPS))
_FADE = 1200
_ENTER = _FADE + 1
CYCLE = 6000
# A run's peak time is 1-based (0 = no moving clock). These flags are
# outside both the clock and fade ranges. See the matching C3 hot loops.
DEPART = 0x4000
FRESH = 0x8000
_LIVE_OUT = 0x4000
_LIVE_IN = 0x8000
# Base ticks: one hold/pulse followed by a full-brightness blend.
# Pulse advances 2 ticks per 5 ms. A mixed stop/move pair uses one
# turn: _TURN - _PERIOD at peak and a full solo pulse. Append the
# _TURN - _DIP blend only if the next color is different. Scaling
# time instead of these spans keeps 22 turns in the 16-bit phase clock.
_TURN = 2800
_DIP = 2000
_PERIOD = 2400
_TIMING = (_TURN, _DIP, _PERIOD, _FADE)
_MASK = (1 << 29) - 1

# Smoothstep sampled at both endpoints. Mirror for a soft periodic wave.
_EASE = bytes((i * i * (765 - 2 * i) + 32512) // 65025 for i in range(256))
_WAVE = bytes(_EASE[2 * min(i, 256 - i) - (i == 128)] for i in range(256))
# Two parts linear triangle to one part smoothstep. The gentler mid-fade slope
# and quicker turnarounds leave fewer frames rounded to peak or black on the strip.
_PULSE = bytes((4 * min(i, 256 - i) + _WAVE[i]) // 3 for i in range(256))
_TRAIN_CURVES = (_WAVE, _PULSE)


def _put(buf, j, rgb, level):
    buf[j] = (rgb[0] * level + 127) // 255
    buf[j + 1] = (rgb[1] * level + 127) // 255
    buf[j + 2] = (rgb[2] * level + 127) // 255


def _blend(buf, j, a, b, w):
    for k in range(3):
        buf[j + k] = a[k] + ((b[k] - a[k]) * w + 127) // 255


class Renderer:
    def __init__(self, xy, paths):
        self.xy = xy
        self.paths = paths
        self.size = n = len(xy) // 2  # fixed bound for the native pixel loop
        self.frame = bytearray(3 * n)
        self.train = bytearray(3 * n)  # full intensity, independent of effect and dimmer
        self.source = bytearray(3 * n)
        self.wanted = array('I', bytearray(4 * n))
        # On the C3 keep packed masks instead of Python per-LED turn lists.
        self.masks = array('I', bytearray(4 * n)) if _c3 else None
        self.turns = None if _c3 else [b''] * n
        self.phase = array('H', bytearray(2 * n))
        self.fade = array('H', bytearray(2 * n))
        self.dipping = bytearray(n)  # latched at peak: 0 steady, 1 regular dip, 2 Pulse
        self.fraction = bytearray(n)  # fifths of a tick in Pulse, 128ths in Organic/Arrival
        self.speeds = None  # optional Arrival bytearray, one rate per LED
        self.radius = None
        self.center = None
        self.last = self.clock = 0
        self.origins = self.targets = None
        self.in_effect = False
        self.scene = self.alerts = self.quiet = self.countdown = None
        self.dark = True
        self.style = None
        self.pulse = False  # last turn layout, even if a feed invalidated style

    def track(self, enabled):
        # Only the feed projection needs run clocks. Shared turns keep
        # their own timeline; each run's solo clock survives in the feed.
        if not enabled:
            self.origins = self.targets = None
            return
        if self.origins is None:
            self.origins = array('H', bytearray(len(self.phase) * 2))
            self.targets = array('H', self.origins)
        elif self.masks is None:
            for i in range(len(self.targets)):
                self.targets[i] = 0
        self.first = (self.clock + (0 if self.in_effect else _FADE)) % CYCLE + 1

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
        pulse = rate_mode == 3
        changed = (self.style is None or white != self.style[0] or solid != self.style[1]
                   or pulse != self.pulse)
        if self.masks is not None:
            if changed:
                _c3.index(self, _HOLDS, _WHITE_BIT if white else 0, solid, _ENTER, pulse)
                self.style = (white, solid)
            flags = (rate_mode << 1) | int(self.in_effect)
            _c3.trains(self, _RGB, _TRAIN_CURVES, _EASE, _TIMING, dt, flags)
            self.frame[:] = self.train
        else:
            from .portable import trains
            trains(self, dt, white, solid, rate_mode, changed)
        self.pulse = pulse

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
            rgb = _COLORS[wave.hue[i]]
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
                    base = (rgb[k] * level + 127) // 255
                    buf[j+k] = base + ((buf[j+k] - base) * mix + 127) // 255

    def draw(self, now_ms, settings, effect_ms, wave=None, resume=None):
        """Mix RGB at full resolution. The output device applies brightness."""
        buf = self.frame
        effect = settings['effect']
        if not settings['power']:
            return self.blank()
        self.dark = False
        fade = 255
        spread = effect == WAVE
        age = effect_ms
        if spread and age >= wave.full:
            effect = resume
            effect_ms = age - wave.duration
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
            # output scaling. Never modify train history.
            if self.countdown is not None and not spread and settings["leave_by"]:
                self.countdown.draw(buf, settings, now_ms)
        elif self.scene is not None:
            self.in_effect = True
            self.scene.draw(buf, max(0, effect_ms))
        else:
            self.in_effect = True
            duration = DURATIONS.get(effect)
            if duration:
                fade = _EASE[min(255, max(0, duration - effect_ms) // 2)]
            from .art import draw
            draw(self, effect, settings['home'], effect_ms)
        if spread:
            self._spread(wave, age)
        if fade != 255:
            if _c3:
                _c3.fade(buf, fade)
            else:
                for k in range(len(buf)):
                    buf[k] = (buf[k] * fade + 127) // 255
        return buf
