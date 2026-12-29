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


class Output(unittest.TestCase):
    def test_idf_pressure_and_fragmentation(self):
        from metro.runtime import _room_for_rmt

        def room(free, largest):
            esp = SimpleNamespace(HEAP_DATA=4, idf_heap_info=lambda cap: [
                (10000, 5000, 2000, 0), (20000, free, largest, 0)])
            return _room_for_rmt(esp)

        self.assertFalse(room(4000, 4000))
        self.assertFalse(room(10000, 2000))
        self.assertTrue(room(10000, 5600))

    def test_first_pixel_follows_white_and_blackout(self):
        strip = SimpleNamespace(buf=bytearray((PIXELS + INDICATORS) * 3), write=lambda: None)
        p = Panel(strip, [None] * 5)
        cfg = dict(power=True, brightness=180, color="Line colors", motion="Pulse",
                   home=0, effect="Normal (Trains)")
        with patch.object(lights, "_c3", kernels()):
            r = lights.Renderer(bytes(PIXELS * 2), [])
            r.update([(0, "6", False)])
            for t in (0, 400):
                p.show(r.draw(t, cfg, t), cfg, t)
            self.assertGreater(strip.buf[0], strip.buf[1])
            cfg["color"] = "Warm white"
            for t in (500, 900):
                p.show(r.draw(t, cfg, t), cfg, t)
            self.assertGreater(strip.buf[1], strip.buf[0])
            cfg["power"] = False
            p.show(r.blank(), cfg, 1000)
            self.assertEqual(strip.buf[:3], bytes(3))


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
