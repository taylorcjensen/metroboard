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

    def test_final_master_for_all_channel_and_slider_values(self):
        # Full density must not change the gain. Check GRB against an
        # independent floating-point reference, including non-preset settings.
        frame = bytes(v for k in range(PIXELS) for v in (k % 256, 255 - k % 256, k * 17 % 256))
        for kernel in (None, kernels()):
            strip = SimpleNamespace(buf=bytearray((PIXELS + INDICATORS) * 3), write=lambda: None)
            p = Panel(strip, [None] * 5)
            with patch.object(lights, "_c3", kernel):
                for value in range(256):
                    p.show(frame, {"power": True, "brightness": value}, value)
                    for src, dest, limit in ((0, 1, 61), (1, 0, 56), (2, 2, 59)):
                        expected = bytes(round(channel / 255 * (value / 255) * limit)
                                         for channel in frame[src::3])
                        self.assertEqual(strip.buf[dest:len(frame):3], expected, (value, src))

    def test_pulse_and_nyc_high_colors_at_the_strip(self):
        # One moving red train and stationary examples of each factory hue.
        routes = ("3", "4", "7", "A", "D", "G", "J", "L", "N", "SI")
        high = ((61, 0, 0), (0, 56, 0), (13, 0, 48), (0, 0, 59), (54, 7, 0),
                (30, 31, 0), (18, 3, 0), (30, 21, 10), (46, 15, 0), (10, 22, 30))
        for kernel in (None, kernels()):
            strip = SimpleNamespace(buf=bytearray((PIXELS + INDICATORS) * 3), write=lambda: None)
            p = Panel(strip, [None] * 5)
            cfg = dict(power=True, brightness=255, color="Line colors", motion="Pulse",
                       home=0, effect="Normal (Trains)")
            with patch.object(lights, "_c3", kernel):
                r = lights.Renderer(bytes(PIXELS * 2), [])
                r.update([(0, "3", True)] + [(i, route, False) for i, route in enumerate(routes, 1)])
                def output(t):
                    frame = r.draw(t, cfg, t)
                    p.show(frame, cfg, t)
                    self.assertEqual(frame[1:3], bytes(2))
                    self.assertEqual(strip.buf[1], round(frame[0] * cfg["brightness"] * 61 / 255**2))
                    return strip.buf[1]
                output(0)
                self.assertEqual(output(1200), 61)
                self.assertEqual(strip.buf[3:3+3*len(high)], bytes(v for red, green, blue in high
                                                                  for v in (green, red, blue)))
                descent = [output(t) for t in range(1200, 4201, 10)]
                self.assertEqual(descent, sorted(descent, reverse=True))
                self.assertEqual(set(descent), set(range(62)))
                # Even after PWM rounding, leave both endpoints within 100 ms.
                self.assertLess(descent[10], 61)
                self.assertGreater(descent[-11], 0)
                self.assertEqual(strip.buf[3:6], bytes((0, 61, 0)))
                cfg["brightness"] = 128
                self.assertEqual(output(4200), 0)
                self.assertGreater(output(4300), 0)
                self.assertLess(output(7100), 31)
                self.assertEqual(output(7200), 31)

    def test_first_pixel_follows_white_and_blackout(self):
        strip = SimpleNamespace(buf=bytearray((PIXELS + INDICATORS) * 3), write=lambda: None)
        p = Panel(strip, [None] * 5)
        cfg = dict(power=True, brightness=180, color="Line colors", motion="Pulse",
                   home=0, effect="Normal (Trains)")
        with patch.object(lights, "_c3", kernels()):
            r = lights.Renderer(bytes(PIXELS * 2), [])
            r.update([(0, "6", False)])
            for t in (0, 1200):
                p.show(r.draw(t, cfg, t), cfg, t)
            self.assertGreater(strip.buf[0], strip.buf[1])
            cfg["color"] = "Warm white"
            for t in (1300, 2500):
                p.show(r.draw(t, cfg, t), cfg, t)
            self.assertGreater(strip.buf[1], strip.buf[0])
            cfg["power"] = False
            p.show(r.blank(), cfg, 2600)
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

    def test_paired_hues_blend_only_to_a_different_color(self):
        cfg = dict(power=True, motion="Pulse", color="Line colors", brightness=255,
                   home=0, effect="Normal (Trains)")
        red, blue = bytes((255, 0, 0)), bytes((0, 0, 255))
        for kernel in (None, kernels()):
            with patch.object(lights, "_c3", kernel):
                r = lights.Renderer(bytes(2), [])
                r.update([(0, "3", False), (0, "2", True), (0, "A", True), (0, "C", False)])
                def pixel(t):
                    return bytes(r.draw(t, cfg, t))
                pixel(0)
                self.assertEqual(pixel(2200), red)
                self.assertEqual(pixel(5200), bytes(3))
                self.assertEqual(pixel(8200), red)
                self.assertTrue(all(0 < c < 255 for c in pixel(9200)[::2]))
                self.assertEqual(pixel(10200), blue)
                self.assertEqual(pixel(14200), bytes(3))
                self.assertEqual(pixel(17200), blue)
                self.assertTrue(all(0 < c < 255 for c in pixel(18200)[::2]))
                self.assertEqual(pixel(19200), red)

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
            # All 11 paired hues: hold, pulse and blend before wrapping.
            start = now
            cycle = 11 * 9000
            for t in (0, 100, 1200, 1300, 2700, 3100, 1200 + cycle - 5, 1200 + cycle):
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
                        p.show(r.draw(now, config, now), config, now)
                self.assertEqual(plain.frame, native.frame)
                self.assertEqual(plain.phase, native.phase)
                self.assertEqual(plain.dipping, native.dipping)
                self.assertEqual(panels[0].strip.buf, panels[1].strip.buf)
