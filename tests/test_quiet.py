import unittest
from array import array

from metro.lights import Renderer, _WARM, _WHITE_BIT
from metro.quiet import Quiet


class QuietTest(unittest.TestCase):
    def setUp(self):
        self.r = Renderer(bytes(4), [])
        self.q = Quiet(self.r)
        self.settings = dict(color='Line colors', spotlight='Off', motion='Quiet')

    def draw(self, dt):
        self.q.draw(self.r, self.settings, dt)
        self.assertEqual(self.r.train, self.r.frame)
        return bytes(self.r.frame)

    def test_position_crossfade_eases_and_ignores_motion(self):
        self.r.update([(0, '1', True)])
        self.assertEqual(self.draw(9999), bytes(6))
        red = self.draw(1200)[:3]
        self.assertEqual(red, bytes((255, 8, 4)))
        self.r.update([(1, '1', True)])
        self.assertEqual(self.draw(9999), red + bytes(3))
        early = self.draw(300)
        self.assertTrue(0 < early[3] < 60)
        self.r.update([(1, '2', False)])
        mid = self.draw(300)
        self.assertTrue(125 <= mid[3] <= 130)
        self.assertEqual(mid[0] + mid[3], 255)
        self.assertEqual(self.draw(600), bytes(3) + red)
        self.r.update([(1, '1', True)])
        for dt in (1200, 1200, 800, 99999):
            self.assertEqual(self.draw(dt), bytes(3) + red)

    def test_shared_hues_are_steady_and_white_retargets_in_place(self):
        self.r.update([(0, 'A', True), (0, '1', True), (0, 'E', False)])
        self.draw(0)
        mixed = self.draw(1200)
        self.assertEqual(mixed[:3], bytes((127, 35, 129)))
        self.r.update([(0, '2', False), (0, 'A', False)])
        for dt in (1300, 1500, 2800, 5000):
            self.assertEqual(self.draw(dt), mixed)
        self.settings['color'] = 'Warm white'
        self.assertEqual(self.draw(50), mixed)
        partial = self.draw(600)
        self.assertNotEqual(partial, mixed)
        self.r.update([])
        self.assertEqual(self.draw(800), partial)
        self.assertEqual(self.draw(2000), bytes(6))
        self.r.update([(0, 'G', True)])
        self.draw(0)
        self.assertEqual(self.draw(1200)[:3], bytes(_WARM))
        self.assertEqual(self.draw(1200)[:3], bytes(_WARM))

    def test_spotlight_overrides_white_and_owns_shared_pixel(self):
        self.settings.update(color='Warm white', spotlight='A')
        self.r.update([(0, 'A', True)])
        self.r.wanted[0] |= _WHITE_BIT
        self.r.wanted[1] = _WHITE_BIT << 1
        self.draw(0)
        expected = bytes((0, 62, 255, 104, 64, 32))
        self.assertEqual(self.draw(1200), expected)
        self.assertEqual(self.draw(3000), expected)

    def test_exit_and_reenter_during_fade(self):
        self.r.update([(0, '1', True)])
        self.draw(0)
        self.draw(1200)
        self.r.update([])
        self.draw(0)
        partial = self.draw(600)
        self.q.exit(self.r)
        self.settings['motion'] = 'Solid'
        self.r._trains(5, self.settings)
        self.assertEqual(self.r.train, partial)
        self.r._trains(400, self.settings)
        self.assertEqual(self.r.train, bytes(6))
        self.r.update([(1, 'A', False)])
        self.r._trains(5, self.settings)
        self.r._trains(400, self.settings)
        self.settings['motion'] = 'Quiet'
        self.q = Quiet(self.r)
        self.assertEqual(self.draw(0), bytes((0, 0, 0, 0, 62, 255)))
        self.r.masks = array('I', (1, 2))
        self.q.exit(self.r)
        self.assertEqual(list(self.r.masks), [0, 0])
