"""Live light scores. Read the projected train masks, never poll a second feed."""

from .lights import _COLORS, _EASE, _HOLDS, _WAVE, _WHITE_BIT, _put

# Actual line colors only. In Spotlight, dim background trains do not play.
_LINES = _WHITE_BIT - 1

# One bar per color family, low bit first. The whole orchestra comes in on
# the downbeat, then sections answer one another on the following beats.
_BARS = (0x11, 0x45, 0x89, 0x23, 0x51, 0x25, 0x91, 0x49, 0x85, 0x29, 0x41)
_BEAT = 625


class City:
    def __init__(self, renderer, effect):
        self.wanted = renderer.wanted
        self.xy = renderer.xy
        self.effect = effect
        self.phase = 0
        self.last = 0
        self.levels = bytearray(len(_BARS))
        self.columns = bytearray(32)
        self.update()

    def update(self):
        # Called only on a new projection, including filters and feed expiry.
        if self.effect == "Subway Symphony":
            return
        if self.effect == "Breathing City":
            active = sum(1 for mask in self.wanted if mask & _LINES)
            self.rate = 6 + min(14, active // 20)
            return
        # Diffuse activity across nearby columns of the physical map. A
        # single train can light a narrow curtain, never the entire sky.
        bins = bytearray(36)
        for i, mask in enumerate(self.wanted):
            if mask & _LINES:
                x = (self.xy[2 * i] >> 3) + 2
                bins[x] = min(32, bins[x] + 1)
        for x in range(32):
            strength = (bins[x] + 3 * bins[x+1] + 5 * bins[x+2] + 3 * bins[x+3] + bins[x+4])
            self.columns[x] = min(255, 48 + 3 * strength) if strength else 0

    def draw(self, frame, ms):
        if self.effect == "Subway Symphony":
            self._symphony(frame, ms)
        elif self.effect == "Northern Lights":
            self._curtains(frame, ms)
        else:
            self._breathe(frame, ms)

    def _symphony(self, frame, ms):
        beat = 1 << ((ms // _BEAT) & 7)
        # Short attack, long release. Keep a low pilot light between notes.
        age = ms % _BEAT
        level = 48 + _EASE[min(age * 3, (_BEAT - age) * 255 // (_BEAT - 85))] * 207 // 255
        levels = self.levels
        for hue, bar in enumerate(_BARS):
            levels[hue] = level if bar & beat else 48
        for i, mask in enumerate(self.wanted):
            j = i * 3
            mask &= _LINES
            if not mask:
                frame[j] = frame[j+1] = frame[j+2] = 0
                continue
            # At shared stations give the loudest section the light.
            best = hue = 0
            while mask:
                if mask & 3 and levels[hue] > best:
                    best, color = levels[hue], hue
                hue += 1
                mask >>= 2
            _put(frame, j, _COLORS[color], best)

    def _curtains(self, frame, ms):
        xy, columns, wave = self.xy, self.columns, _WAVE
        drift, tide, wind = ms // 68, ms // 47, ms // 104
        for i, mask in enumerate(self.wanted):
            j = i * 3
            x, y = xy[2*i], xy[2*i+1]
            power = columns[x >> 3]
            if not power:
                frame[j] = frame[j+1] = frame[j+2] = 0
                continue
            # Long vertical folds with a fine drifting fringe. Mint cores
            # at the trains are independent of the passing violet shadow.
            fold = wave[(2*x + wind) & 255]
            rim = (y + (fold >> 1) - tide) & 255
            fringe = wave[(6*x + (fold >> 2) - drift) & 255]
            mint = (wave[rim] * (128 + (fringe >> 1))) >> 8
            violet = wave[(rim + 66) & 255]
            core = 80 + (fringe >> 2) if mask & _LINES else 0
            frame[j] = (violet * power >> 10) + (core >> 1)
            frame[j+1] = min(255, (mint * power >> 8) + core)
            frame[j+2] = min(255, ((violet + (mint >> 1)) * power >> 9) + core)

    def _breathe(self, frame, ms):
        # Integrate the tempo. A new snapshot changes speed, not phase.
        self.phase = (self.phase + ((ms - self.last) & 65535) * self.rate) & 65535
        self.last = ms
        level = 40 + _WAVE[self.phase >> 8] * 215 // 255
        for i, mask in enumerate(self.wanted):
            j = i * 3
            mask &= _LINES
            if not mask:
                frame[j] = frame[j+1] = frame[j+2] = 0
            else:
                color = (255, 154, 61) if mask & _HOLDS else (45, 165, 255)
                _put(frame, j, color, level)
