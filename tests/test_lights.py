import unittest
from array import array

from metro.lights import DURATIONS, Renderer
from tools.simulate import preview


NORMAL = 'Normal (Trains)'
LOOPS = ('Constellation', 'Breathe', 'Rainbow', 'Comets', 'Aurora')


class LightsTest(unittest.TestCase):
    def setUp(self):
        self.settings = dict(power=True, brightness=255, motion='Pulse',
                             color='Line colors', home=0, effect=NORMAL)
        self.renderer = Renderer(bytes((128, 128, 228, 128, 128, 228, 0, 0)),
                                 [array('H', (0, 1)), array('H', (2, 3))])

    def draw(self, t, **settings):
        self.settings.update(settings)
        return preview(self.renderer.draw(t, self.settings, t), self.settings["brightness"])

    def pixel(self, t, **settings):
        return tuple(self.draw(t, **settings)[:3])

    def test_single_finishes_and_restarts_from_peak_across_wrap(self):
        r = self.renderer
        r.update(iter([(0, 'A', True)]))
        self.pixel((1 << 29) - 1200)
        peak = self.pixel(0)
        self.assertEqual(peak[2], 255)
        falling = self.pixel(1600)
        r.update([(0, 'E', False)])
        bottom = self.pixel(3000)
        self.assertLess(bottom[2], falling[2])
        self.assertEqual(bottom, (0, 0, 0))  # finish the full dip even as the train stops
        self.assertEqual(self.pixel(6000), peak)
        self.assertEqual(self.pixel(10500), peak)
        r.update([(0, 'C', True)])
        self.assertEqual(self.pixel(12750), peak)
        self.assertEqual(self.pixel(15750), bottom)
        self.assertEqual(self.pixel(18750), peak)

    def test_shared_turns_merge_duplicates_and_latch_motion(self):
        r = self.renderer
        snapshot = [(0, '1', False), (0, 'A', True), (0, 'C', True)]
        r.update(iter(snapshot))
        self.pixel(0)
        red = self.pixel(1200)
        self.assertEqual(self.pixel(1600), red)
        r.update(reversed(snapshot))
        self.assertEqual(self.pixel(6200), red)  # 5 s steady after the entry fade
        blend = self.pixel(7200)
        blue = self.pixel(8200)  # 2 s to change colors
        self.assertGreater(red[0], blue[0])
        self.assertGreater(blend[0], blue[0])
        self.assertGreater(blend[2], red[2])
        self.pixel(9200)
        r.update([(0, '1', False), (0, 'A', False)])
        self.assertTrue(any(self.pixel(10600)))
        self.assertEqual(self.pixel(10700), (0, 0, 0))
        self.assertTrue(any(self.pixel(10800)))
        self.assertEqual(self.pixel(13200), blue)
        self.assertEqual(self.pixel(15200), red)
        self.assertEqual(self.pixel(24700), blue)
        r.update(snapshot)
        self.assertEqual(self.pixel(24950), blue)
        self.assertLess(self.pixel(38700)[2], blue[2])

    def test_same_hue_holds_for_one_second_then_pulses_for_six_including_white(self):
        for color in ('Line colors', 'Warm white'):
            self.setUp()
            self.renderer.update([(0, '6X', True), (0, '4', False), (0, '5', False)])
            self.pixel(0, color=color)
            high = self.pixel(1200)
            self.assertEqual(high, self.pixel(2200))
            self.assertLess(sum(self.pixel(2300)), sum(high))
            self.assertEqual(self.pixel(5200), (0, 0, 0))
            self.assertLess(sum(self.pixel(8100)), sum(high))
            self.assertEqual(high, self.pixel(8200))
            self.assertEqual(high, self.pixel(9200))
            self.assertEqual(self.pixel(12200), (0, 0, 0))
            self.assertEqual(high, self.pixel(15200))
            self.pixel(15200, motion='Solid')
            self.assertEqual(high, self.pixel(19000))

    def test_fade_retargets_without_flash(self):
        self.renderer.update([(0, '7X', False)])
        self.assertFalse(any(self.draw(0)))
        part = self.pixel(150)
        self.assertGreater(sum(part), 0)
        self.renderer.update([(0, 'FX', False)])
        self.assertEqual(self.pixel(150), part)
        orange = self.pixel(1350)
        self.assertGreater(orange[0], part[0])
        self.renderer.update([])
        self.assertEqual(self.pixel(1360), orange)
        self.assertGreater(sum(self.pixel(1500)), 0)
        self.assertFalse(any(self.draw(2560)))

    def test_route_coverage_and_filter_boundary(self):
        routes = '1 2 3 4 5 6 6X 7 7X A C E B D F FX M G J Z L N Q R W GS FS H SI'.split()
        r = Renderer(bytes(2 * (len(routes) + 1)), [])
        r.update([(i, route, False) for i, route in enumerate(routes)] +
                 [(-1, '1', False), (464, 'G', False), (len(routes), '?', False)])
        r.draw(0, self.settings, 0)
        frame = r.draw(1200, self.settings, 0)
        for i, route in enumerate(routes):
            self.assertTrue(any(frame[i * 3:i * 3 + 3]), route)
        self.assertFalse(any(frame[-3:]))

    def test_radial_geometry_and_simultaneous_launch(self):
        frame = self.draw(0, effect='Home')
        self.assertGreater(frame[0], frame[1])
        self.assertFalse(any(frame[3:]))
        self.assertEqual(self.draw(900)[3:6], frame[:3])
        self.assertEqual(self.draw(0, home=2)[6:9], frame[:3])
        frame = self.draw(1500, effect='Ripple')
        self.assertTrue(any(frame[3:6]))
        self.assertEqual(frame[3:6], frame[6:9])
        frame = self.draw(0, effect='Express')
        self.assertTrue(any(frame[:6]) and any(frame[6:]))

    def test_effects_independent_interruptible_and_dimmed(self):
        self.assertEqual(set(DURATIONS), {'Home', 'Express', 'Ripple'})
        r = self.renderer
        r.update([(0, '1', False)])
        buf = r.draw(0, self.settings, 0)
        train = self.draw(1200)
        for name in (*DURATIONS, *LOOPS):
            with self.subTest(name=name):
                frames = [self.draw(t, effect=name, brightness=255, power=True,
                                    color='Line colors', motion='Pulse')
                          for t in range(0, 3200, 100)]
                self.assertGreater(len(set(frames)), 1)
                lit = max(frames, key=sum)
                t = frames.index(lit) * 100
                self.assertEqual(self.draw(t, color='Warm white', motion='Solid'), lit)
                self.assertEqual(self.draw(t, brightness=100),
                                 bytes((x * 100 + 127) // 255 for x in lit))
                self.assertFalse(any(self.draw(t, power=False)))
                if name in DURATIONS:
                    self.assertFalse(any(self.draw(DURATIONS[name], power=True)))
                self.settings.update(effect=NORMAL, power=True, brightness=255,
                                     color='Line colors', motion='Pulse')
                self.assertIs(r.draw(7000, self.settings, 0), buf)
                self.assertEqual(buf, train)

    def test_return_from_effect_shows_current_snapshot(self):
        self.renderer.update([(0, '1', False)])
        self.draw(0)
        self.draw(1200)
        self.draw(1300, effect='Rainbow')
        self.renderer.update([(1, '2', False)])
        frame = self.draw(1400, effect=NORMAL)
        self.assertFalse(any(frame[:3]))
        self.assertEqual(frame[3], 255)
        self.assertFalse(any(self.draw(1500, power=False)))
        self.assertEqual(self.draw(1600, power=True, brightness=42)[3], 42)

    def test_full_map_large_clocks(self):
        r = Renderer(bytes(i % 256 for i in range(928)), [array('H', range(464))])
        r.update((i, 'SI', True) for i in range(464))
        for name in (NORMAL, *DURATIONS, *LOOPS):
            self.settings.update(effect=name, home=463)
            frame = r.draw((1 << 29) - 1, self.settings, 1234)
            self.assertEqual(len(frame), 1392)
            self.assertIsInstance(frame, bytearray)
            self.assertTrue(any(r.draw(400, self.settings, DURATIONS.get(name, 1 << 29) - 1000)))
