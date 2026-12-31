"""Clock-driven map effects. Load only when selected, not for live trains."""
from array import array
from math import sqrt

from .lights import _COLORS, _EASE, _GROUPS, _WARM, _WAVE, _blend, _put


def _rainbow():
    # Close the loop through violet, with softened corners around primaries.
    stops = ((255, 0, 8), (255, 60, 0), (255, 186, 0), (24, 240, 0),
             (0, 190, 160), (0, 53, 255), (88, 0, 255), (225, 0, 112))
    result = bytearray(768)
    for i in range(256):
        s = i >> 5
        _blend(result, 3 * i, stops[s], stops[(s + 1) & 7], _EASE[(i & 31) * 8])
    return result


_WHEEL = None


def _rings(rdr, home, t):
    xy, buf = rdr.xy, rdr.frame
    if rdr.radius is None:
        rdr.radius = array('H', bytes(2 * len(rdr.phase)))
    if home != rdr.center:
        rdr.center = home
        x, y = (128, 128) if home < 0 else (xy[2 * home], xy[2 * home + 1])
        for i in range(len(rdr.phase)):
            dx, dy = xy[2 * i] - x, xy[2 * i + 1] - y
            rdr.radius[i] = int(sqrt(dx * dx + dy * dy))
    for i, r in enumerate(rdr.radius):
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


def _race(rdr, express, t):
    buf = rdr.frame
    for j in range(len(buf)):
        buf[j] = 0
    if callable(rdr.paths):
        rdr.paths = rdr.paths()
    for line, path in enumerate(rdr.paths):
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


def _sky(rdr, effect, t):
    buf, xy = rdr.frame, rdr.xy
    if effect == 'Breathe':
        level = 12 + (_WAVE[t % 6200 * 256 // 6200] * 243 // 255)
        for j in range(0, len(buf), 3):
            _put(buf, j, (255, 99, 45), level)
    elif effect == 'Constellation':
        # Incommensurate periods and hashed offsets: no random state or
        # frame-rate dependence. Square the envelope for a tiny hot core.
        for i in range(len(rdr.phase)):
            seed = ((i + 19) * 40503) & 65535
            seed ^= (seed * 73) & 65535
            age = (t + seed) % (3200 + seed % 5701)
            flash = _WAVE[age >> 2] if age < 1024 else 0
            _put(buf, 3 * i, _WARM, 2 + flash * flash * 253 // 65025)
    elif effect == 'Rainbow':
        global _WHEEL
        if _WHEEL is None:
            _WHEEL = _rainbow()
        phase = t // 32
        for i in range(len(rdr.phase)):
            p = ((xy[2 * i] + xy[2 * i + 1] // 2 - phase) & 255) * 3
            j = i * 3
            buf[j], buf[j + 1], buf[j + 2] = _WHEEL[p], _WHEEL[p + 1], _WHEEL[p + 2]
    else:  # Aurora: bend two drifting curtains with a slower crosswind.
        a, b, c = t // 39, t // 57, t // 83
        for i in range(len(rdr.phase)):
            x, y = xy[2 * i], xy[2 * i + 1]
            wind = _WAVE[(x + y // 2 + c) & 255]
            mint = _WAVE[(y + wind // 2 - a) & 255]
            violet = _WAVE[(x - y + mint // 2 + b) & 255]
            j = i * 3
            buf[j] = violet * violet >> 9
            buf[j + 1] = mint * mint >> 8
            buf[j + 2] = 12 + (mint >> 2) + (violet * 11 >> 4)


def draw(renderer, effect, home, t):
    if effect == 'Home' or effect == 'Ripple':
        _rings(renderer, home if effect == 'Home' else -1, t)
    elif effect == 'Comets' or effect == 'Express':
        _race(renderer, effect == 'Express', t)
    else:
        _sky(renderer, effect, t)
