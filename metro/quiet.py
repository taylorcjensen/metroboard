"""Steady station colors with eased, interruptible train movements."""

from .lights import _COLORS, _EASE, _ENTER, _HOLDS, _WARM, _WHITE_BIT
from .spotlight import DIM_WARM as _DIM

_DURATION = 1200
_BLACK = (0, 0, 0)


def _color(mask, white):
    # Count each line hue once, regardless of moving/stopped duplicates.
    # Spotlight's background never washes out a selected train.
    hues = (mask | (mask >> 1)) & (_HOLDS & (_WHITE_BIT - 1))
    if not hues:
        return _DIM if mask else _BLACK
    if white:
        return _WARM
    red = green = blue = count = i = 0
    while hues:
        if hues & 1:
            rgb = _COLORS[i]
            if not count and hues == 1:
                return rgb
            red += rgb[0]
            green += rgb[1]
            blue += rgb[2]
            count += 1
        hues >>= 2
        i += 1
    half = count // 2
    return (red + half) // count, (green + half) // count, (blue + half) // count


class Quiet:
    def __init__(self, renderer):
        self.target = bytearray(renderer.train)
        renderer.style = None
        for i in range(len(renderer.fade)):
            renderer.fade[i] = 0
        self.active = False

    def draw(self, renderer, settings, dt_ms):
        white = settings['color'] == 'Warm white' and settings.get('spotlight', 'Off') == 'Off'
        buf, src, target = renderer.train, renderer.source, self.target
        fades = renderer.fade
        # Renderer.update and the C3 projector both invalidate style.
        changed = renderer.style is None or renderer.style[0] != white
        if changed or self.active:
            active = False
            for i in range(len(fades)):
                j = i * 3
                if changed:
                    rgb = _color(renderer.wanted[i], white)
                    if (target[j] != rgb[0] or target[j + 1] != rgb[1]
                            or target[j + 2] != rgb[2]):
                        for k in range(3):
                            src[j + k] = buf[j + k]
                            target[j + k] = rgb[k]
                        # Never charge time from before this observation.
                        fades[i] = _DURATION
                        if not renderer.in_effect:
                            active = True
                            continue
                if not fades[i]:
                    continue
                left = 0 if renderer.in_effect else max(0, fades[i] - dt_ms)
                fades[i] = left
                if left:
                    active = True
                weight = _EASE[(_DURATION - left) * 255 // _DURATION]
                for k in range(j, j + 3):
                    buf[k] = src[k] + ((target[k] - src[k]) * weight + 127) // 255
            self.active = active
            if changed:
                renderer.style = (white, False)
        renderer.frame[:] = buf

    def exit(self, renderer):
        # Rebuild the regular turn index next frame. Even pixels now empty
        # may still have a visible tail; let the regular fade finish those.
        renderer.style = None
        renderer.source[:] = renderer.train
        for i in range(len(renderer.fade)):
            if renderer.masks is None:
                renderer.turns[i] = b''
            else:
                renderer.masks[i] = 0
            renderer.phase[i] = renderer.dipping[i] = 0
            renderer.fade[i] = _ENTER
