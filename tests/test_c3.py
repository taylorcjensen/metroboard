"""Compare Viper loop semantics with the portable renderer before flashing."""
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from metro import lights
from metro.core import Board, OPTIONS, ROUTES, TICK_MASK
from metro.panel import Panel, PIXELS, INDICATORS


def same(x):
    return x


def kernels():
    # On the host, use checked Python buffer indices instead of native pointers.
    with patch.dict(sys.modules, micropython=SimpleNamespace(viper=same)):
        module = runpy.run_path(str(Path(lights.__file__).with_name("c3.py")),
                               init_globals={"ptr8": same, "ptr16": same, "ptr32": same})
    return SimpleNamespace(**module)


class Output(unittest.TestCase):
    def test_idf_pressure_and_fragmentation(self):
        from metro.runtime import _room_for_rmt

        def room(free, largest, receiving=False):
            esp = SimpleNamespace(HEAP_DATA=4, idf_heap_info=lambda cap: [
                (10000, 5000, 2000, 0), (20000, free, largest, 0)])
            return _room_for_rmt(esp, receiving)

        self.assertFalse(room(4000, 4000))
        self.assertFalse(room(10000, 2000))
        self.assertTrue(room(10000, 5600))
        self.assertFalse(room(9000, 5600, True))
        self.assertTrue(room(15000, 5600, True))

    def test_skip_equal_pwm_but_refresh_status_preview_and_wake(self):
        class Strip(SimpleNamespace):
            def __setitem__(self, led, rgb):
                self.buf[led * 3:led * 3 + 3] = bytes((rgb[1], rgb[0], rgb[2]))

        strip = Strip(buf=bytearray((PIXELS + INDICATORS) * 3), write=Mock())
        p = Panel(strip, [None] * 5)
        cfg = dict(power=True, brightness=180, color="Line colors", motion="Pulse",
                   cadence="Fast", direction="Both")
        frame = bytearray(PIXELS * 3)
        with patch.object(lights, "_c3", kernels()):
            self.assertTrue(p.show(frame, cfg, TICK_MASK - 100))
            frame[0] = 1  # RGB changed but still below a hardware PWM count
            self.assertFalse(p.show(frame, cfg, 10))
            strip.write.assert_called_once()
            self.assertTrue(p.show(frame, cfg, 900))  # periodic refresh
            frame[-1] = 255
            self.assertTrue(p.show(frame, cfg, 950))
            self.assertTrue(p.show(frame, cfg, 960, 1))
            self.assertTrue(any(strip.buf[len(frame):]))
            self.assertTrue(p.show(frame, cfg, 970))
            self.assertFalse(any(strip.buf[len(frame):]))
            p.preview = 1000
            self.assertTrue(p.show(frame, cfg, 5999))
            self.assertTrue(any(strip.buf[len(frame):]))
            self.assertTrue(p.show(frame, cfg, 6000))
            self.assertFalse(any(strip.buf[len(frame):]))
            cfg["power"] = False
            self.assertTrue(p.show(frame, cfg, 6010))
            self.assertFalse(p.show(frame, cfg, 6020))
            cfg["power"] = True
            self.assertTrue(p.show(bytes(len(frame)), cfg, 6030))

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
    def test_projection_matches_visible_rows(self):
        # Two parents share a dot. Include the last LED, all services, a
        # future trip, an empty feed, and both directions on the same LED.
        parents = ("111", "112", "225")
        leds = (0, 0, PIXELS - 1)
        atlas = SimpleNamespace(
            rows=b"".join(name.encode() + led.to_bytes(2, "little")
                          for name, led in zip(parents, leds)),
            find=lambda stop: parents.index(stop[:3]), parent=parents.__getitem__,
            led=leds.__getitem__, xy=bytes(PIXELS * 2), size=PIXELS, paths=[], network=None)
        with patch.object(lights, "_c3", kernels()):
            b = Board(atlas)
            b.commit("si", b.stage(), 100, 100)
            for name, direction, status in (("irt", "N", 1), ("ace", "S", 0)):
                batch = b.stage()
                for i, route in enumerate(ROUTES):
                    batch.emit(route, parents[i % 3] + direction, status, "", "", 99, 2, 0)
                batch.emit("D", "225N", 2, "", "", 99, 1, 105)
                b.commit(name, batch, 100, 100)
            for route in OPTIONS["route"]:
                b.control.change("route", route)
                for direction in OPTIONS["direction"]:
                    b.control.change("direction", direction)
                    b.refresh(100)
                    expected = lights.Renderer(atlas.xy, [])
                    expected.update(b._indications())
                    self.assertEqual(expected.wanted, b.renderer.wanted, (route, direction))
            b.refresh(161)
            self.assertFalse(any(b.renderer.wanted))

    def test_maximum_cycle_and_retarget(self):
        fast = kernels()
        settings = dict(power=True, motion="Pulse", color="Line colors", brightness=255,
                        home=0, effect="Normal (Trains)")
        plain = lights.Renderer(bytes(2), [])
        with patch.object(lights, "_c3", fast):
            native = lights.Renderer(bytes(2), [])
        now = 0
        for state in ([(0, route, motion) for route in ROUTES for motion in (0, 1)],
                      [(0, "A", 0), (0, "A", 1), (0, "D", 1)],
                      [(0, "A", 1), (0, "D", 0), (0, "D", 1)], []):
            plain.update(state)
            native.update(state)
            # Visit the last turn of the longest possible Pulse cycle.
            start = now
            cycle = 22 * 7000
            for t in (0, 100, 300, 1300, 2700, 3100, 300 + cycle - 5, 300 + cycle):
                now = start + t
                expected = plain.draw(now, settings, now)
                with patch.object(lights, "_c3", fast):
                    self.assertEqual(expected, native.draw(now, settings, now))
                self.assertEqual(plain.phase, native.phase)
                self.assertEqual(plain.fade, native.fade)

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
