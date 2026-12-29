"""Compare Viper loop semantics with the portable renderer before flashing."""
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from metro import lights
from metro.panel import Panel, PIXELS, INDICATORS


def same(x):
    return x


def kernels():
    # On the host, use checked Python buffer indices instead of native pointers.
    with patch.dict(sys.modules, micropython=SimpleNamespace(viper=same)):
        module = runpy.run_path(str(Path(lights.__file__).with_name("c3.py")),
                               init_globals={"ptr8": same, "ptr16": same})
    return SimpleNamespace(**module)


class FastPath(unittest.TestCase):
    def test_same_frames_including_changes_and_wrap(self):
        fast = kernels()
        config = dict(power=True, motion="Pulse", color="Line colors", brightness=180,
                      home=0, effect="Normal (Trains)")
        xy = bytes(PIXELS * 2)
        plain = lights.Renderer(xy, [])
        with patch.object(lights, "_c3", fast):
            native = lights.Renderer(xy, [])
        panels = [Panel(SimpleNamespace(buf=bytearray((PIXELS + INDICATORS) * 3),
                                       write=lambda: None), [None] * 5) for _ in range(2)]
        routes = tuple(lights.PALETTE)
        now = (1 << 29) - 350
        for n in range(7):
            inputs = [(i, routes[i % len(routes)], (i + n) % 2) for i in range(PIXELS)
                      if (i + n) % 13]
            inputs.extend([(i, "D", False) for i in range(0, PIXELS, 11)])
            inputs.extend([(i, "E", True) for i in range(0, PIXELS, 17)])
            config["color"] = "Warm white" if n == 3 else "Line colors"
            config["motion"] = "Solid" if n == 4 else "Pulse"
            config["brightness"] = (32, 128, 255)[n % 3]
            for r in (plain, native):
                r.update(inputs)
            for dt in (0, 50, 249, 1, 87, 113, 1277, 812, 2562, 1234567):
                now = (now + dt) & lights._MASK
                for r, p, kernel in zip((plain, native), panels, (None, fast)):
                    with patch.object(lights, "_c3", kernel):
                        p.show(r.draw(now, config, now, 32), config, now)
                self.assertEqual(plain.frame, native.frame)
                self.assertEqual(plain.phase, native.phase)
                self.assertEqual(plain.dipping, native.dipping)
                self.assertEqual(panels[0].strip.buf, panels[1].strip.buf)
