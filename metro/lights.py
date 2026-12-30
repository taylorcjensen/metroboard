"""NYC train and map lights. All clocks are in milliseconds; output is RGB."""

from array import array
from math import sqrt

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
_BITS = {route: 1 << (2 * i) for route, i in PALETTE.items()}
# Keep even the gray and brown branches visible on a current-limited panel.
_HEADS = tuple(tuple(v * 255 // max(c) for v in c) for c in _COLORS)
DIM_TURN = 2 * (len(_GROUPS) + 1)  # after full warm white
_HOLDS = sum(1 << (2 * i) for i in range(len(_COLORS)))
_WHITE_BIT = 1 << (2 * len(_GROUPS))
_FADE = 300
_ENTER = _FADE + 1
# Shared stations: one slow hold/pulse followed by a full-brightness blend.
# Even all 22 line/motion combinations fit the unsigned 16-bit phase clock.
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


def _rainbow():
    # Close the loop through violet, with softened corners around primaries.
    stops = ((255, 0, 8), (255, 60, 0), (255, 186, 0), (24, 240, 0),
             (0, 190, 160), (0, 53, 255), (88, 0, 255), (225, 0, 112))
    result = bytearray(768)
    for i in range(256):
        s = i >> 5
        _blend(result, 3 * i, stops[s], stops[(s + 1) & 7], _EASE[(i & 31) * 8])
    return result


_WHEEL = _rainbow()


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
        self.fraction = bytearray(n)  # single-turn phase remainder in 1/128 ms
        self.speeds = None  # optional Arrival bytearray, one rate per LED
        self.radius = array('H', bytearray(2 * n))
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
                bit = _BITS.get(route, 0)
                if bit and focus and route != focus:
                    bit = 1 << DIM_TURN
                wanted[led] |= bit << int(moving)
        self.style = None

    def _index(self, white, solid):
        # Intern turn lists within this snapshot only. The low bit of each
        # turn is the motion flag; the remaining bits index the palette.
        cache = {0: b''}
        for i, mask in enumerate(self.wanted):
            if solid:
                mask = (mask | (mask >> 1)) & _HOLDS
            if white:
                hold = _WHITE_BIT if mask & _HOLDS else 0
                dip = _WHITE_BIT << 1 if mask & (_HOLDS << 1) else 0
                mask = hold | dip
            new = cache.get(mask)
            if new is None:
                new = bytes(j for j in range(2 * len(_COLORS)) if mask & (1 << j))
                cache[mask] = new
            old = self.turns[i]
            if old == new:
                continue
            self.turns[i] = new
            # Pure motion changes leave the clock and in-flight dip intact.
            if len(old) == len(new) and all((a >> 1) == (b >> 1) for a, b in zip(old, new)):
                continue
            j = 3 * i
            for k in range(j, j + 3):
                self.source[k] = self.train[k]
            self.fade[i] = _ENTER
            self.phase[i] = 0
            self.dipping[i] = 0
        self.style = (white, solid)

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
        rate_mode = 1 if motion == 'Organic' else 0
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
        if changed:
            self._index(white, solid)
        buf, src = self.train, self.source
        fades = self.fade
        for i, turns in enumerate(self.turns):
            fade = fades[i]
            if not fade and not turns:
                continue
            j = i * 3
            # New turns enter at peak; don't charge the previous frame's
            # elapsed time to an update first observed on this frame.
            elapsed = dt
            if fade == _ENTER:
                self.fraction[i] = 0
                fade, elapsed = (0 if self.in_effect else _FADE), 0
            step = max(0, elapsed - fade)
            phase = self.phase[i]
            if not turns:
                buf[j] = buf[j + 1] = buf[j + 2] = 0
            elif len(turns) == 1:
                turn = turns[0]
                if turn & 1:
                    if phase or self.dipping[i]:
                        if rate_mode:
                            # Scatter adjacent LEDs across stable, mostly slow rates.
                            # Reduce long gaps before multiplying (32-bit Viper).
                            rate = self.speeds[i] if rate_mode == 2 else 72 + ((i * 40503 >> 10) & 63)
                            scaled = (step % (_PERIOD * 128)) * rate + self.fraction[i]
                            self.fraction[i] = scaled & 127
                            step = scaled >> 7
                        phase = (phase + step) % _PERIOD
                elif phase <= 200 or phase + step >= _PERIOD:
                    self.fraction[i] = 0
                    phase = 0
                else:
                    phase += step
                self.dipping[i] = turn & 1
                dip = _WAVE[max(0, phase - 200) * 256 // (_PERIOD - 200)]
                _put(buf, j, _COLORS[turn >> 1], 255 - (dip * 7 >> 3))
            else:
                # Sample motion only at a turn boundary, including skipped
                # boundaries. Both ends of every color blend are peaks.
                boundary = phase % _TURN == 0 or phase % _TURN + step >= _TURN
                phase = (phase + step) % (_TURN * len(turns))
                slot, tick = phase // _TURN, phase % _TURN
                turn = turns[slot]
                a = _COLORS[turn >> 1]
                if boundary:
                    self.dipping[i] = turn & 1
                if tick < _DIP:
                    dip = _WAVE[tick * 256 // _DIP] if self.dipping[i] else 0
                    _put(buf, j, a, 255 - (dip * 7 >> 3))
                else:
                    b = _COLORS[turns[(slot + 1) % len(turns)] >> 1]
                    _blend(buf, j, a, b, _EASE[(tick - _DIP) * 255 // (_TURN - _DIP)])
            self.phase[i] = phase
            if fade:
                fade = max(0, fade - elapsed)
                weight = _EASE[fade * 255 // _FADE]
                for k in range(j, j + 3):
                    buf[k] += ((src[k] - buf[k]) * weight + 127) // 255
            self.fade[i] = fade
        self.frame[:] = buf

    def _rings(self, home, t):
        xy, buf = self.xy, self.frame
        if home != self.center:
            self.center = home
            x, y = (128, 128) if home < 0 else (xy[2 * home], xy[2 * home + 1])
            for i in range(len(self.radius)):
                dx, dy = xy[2 * i] - x, xy[2 * i + 1] - y
                self.radius[i] = int(sqrt(dx * dx + dy * dy))
        for i, r in enumerate(self.radius):
            if home >= 0:
                # A bright advancing edge leaves a pool of amber behind.
                age = t - 9 * r
                glow = _EASE[max(0, 255 - abs(age) // 3)]
                pool = max(0, 150 - r) if age >= 0 else 0
                level = max(glow, pool, 255 if i == home else 0)
                _put(buf, i * 3, _WARM, level)
            else:
                # Three separate crests, from deep blue through sea glass.
                age = t - 15 * r
                crest = min(2, max(0, (age + 450) // 900))
                level = _EASE[max(0, 255 - abs(age - crest * 900) * 2 // 3)]
                _put(buf, i * 3, ((12, 83, 255), (0, 237, 227), (171, 224, 255))[crest], level)

    def _race(self, express, t):
        buf = self.frame
        for j in range(len(buf)):
            buf[j] = 0
        for line, path in enumerate(self.paths):
            n = len(path)
            if not n:
                continue
            # Travel beyond the terminus so the tail exits before restarting.
            # Express launches in unison; comets drift at independent speeds.
            period = 2800 if express else 3800 + (line * 431 % 3400)
            clock = t if express else t + (line * 1511 % period)
            reverse = (clock // period + line) & 1
            tail = max(2, n // (6 if express else 3))
            # Let each subsequent head enter from just off the map.
            lead = 0 if express and clock < period else 1
            head = (clock % period) * ((n + tail - 1 + lead) * 256) // period - lead * 256
            if express:
                rgb = _COLORS[line % len(_GROUPS)]
            else:
                rgb = (69, 169, 255) if line & 1 else (149, 80, 255)
            for p in range(max(0, (head >> 8) - tail), min(n, (head >> 8) + 2)):
                d = head - (p << 8)
                level = _EASE[max(0, 255 - (d // tail if d >= 0 else -d))]
                j = path[n - p - 1 if reverse else p] * 3
                core = max(0, 255 - abs(d))
                for k in range(3):
                    buf[j + k] = max(buf[j + k], core, rgb[k] * level // 255)

    def _sky(self, effect, t):
        buf, xy = self.frame, self.xy
        if effect == 'Breathe':
            level = 12 + (_WAVE[t % 6200 * 256 // 6200] * 243 // 255)
            for j in range(0, len(buf), 3):
                _put(buf, j, (255, 99, 45), level)
        elif effect == 'Constellation':
            # Incommensurate periods and hashed offsets: no random state or
            # frame-rate dependence. Square the envelope for a tiny hot core.
            for i in range(len(self.radius)):
                seed = ((i + 19) * 40503) & 65535
                seed ^= (seed * 73) & 65535
                age = (t + seed) % (3200 + seed % 5701)
                flash = _WAVE[age >> 2] if age < 1024 else 0
                _put(buf, 3 * i, _WARM, 2 + flash * flash * 253 // 65025)
        elif effect == 'Rainbow':
            phase = t // 32
            for i in range(len(self.radius)):
                p = ((xy[2 * i] + xy[2 * i + 1] // 2 - phase) & 255) * 3
                j = i * 3
                buf[j], buf[j + 1], buf[j + 2] = _WHEEL[p], _WHEEL[p + 1], _WHEEL[p + 2]
        else:  # Aurora: bend two drifting curtains with a slower crosswind.
            a, b, c = t // 39, t // 57, t // 83
            for i in range(len(self.radius)):
                x, y = xy[2 * i], xy[2 * i + 1]
                wind = _WAVE[(x + y // 2 + c) & 255]
                mint = _WAVE[(y + wind // 2 - a) & 255]
                violet = _WAVE[(x - y + mint // 2 + b) & 255]
                j = i * 3
                buf[j] = violet * violet >> 9
                buf[j + 1] = mint * mint >> 8
                buf[j + 2] = 12 + (mint >> 2) + (violet * 11 >> 4)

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
            if effect == 'Home' or effect == 'Ripple':
                self._rings(settings['home'] if effect == 'Home' else -1, effect_ms)
            elif effect == 'Comets' or effect == 'Express':
                self._race(effect == 'Express', effect_ms)
            else:
                self._sky(effect, effect_ms)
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
