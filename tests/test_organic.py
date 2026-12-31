import unittest
from unittest.mock import patch

from metro import lights

if __package__:
    from .test_c3 import kernels
else:
    from test_c3 import kernels


class PulseRates(unittest.TestCase):
    def setUp(self):
        self.fast = kernels()
        self.cfg = dict(motion='Organic', color='Line colors')
        self.r = lights.Renderer(bytes(32), [])
        with patch.object(lights, '_c3', self.fast):
            self.native = lights.Renderer(bytes(32), [])
        self.batch = [(i, '1', True) for i in range(16)]
        self.update(self.batch)
        self.step(0)
        self.peak = self.step(lights._FADE)

    def update(self, rows):
        self.r.update(rows)
        self.native.update(rows)

    def step(self, dt, motion=None):
        if motion:
            self.cfg['motion'] = motion
        self.r._trains(dt, self.cfg)
        with patch.object(lights, '_c3', self.fast):
            self.native._trains(dt, self.cfg)
        for attr in ('frame', 'phase', 'fraction', 'dipping', 'fade'):
            self.assertEqual(getattr(self.r, attr), getattr(self.native, attr), attr)
        return bytes(self.r.frame)

    def test_pulse_carries_subticks_across_frames_and_refreshes(self):
        self.step(0, 'Pulse')
        for _ in range(127):
            self.update(self.batch)
            self.step(47)
        self.assertEqual(self.step(31), self.peak)
        self.assertEqual(list(self.r.phase), [0] * 16)  # exactly one 6 s pulse
        self.assertFalse(any(self.r.fraction))
        self.assertEqual(self.step(3000), bytes(len(self.peak)))
        self.assertEqual(self.step(3000), self.peak)

    def test_pulse_early_stop_and_shape_change_finish_the_dip(self):
        self.step(0, 'Pulse')
        falling = self.step(250)
        self.assertLess(falling[0], self.peak[0])
        self.assertEqual(self.step(0, 'Organic'), falling)
        self.assertEqual(self.step(0, 'Pulse'), falling)
        self.update([(i, '1', False) for i in range(16)])
        self.assertEqual(self.step(0), falling)  # no early snap back to peak
        self.assertEqual(self.step(2750), bytes(len(self.peak)))
        self.assertEqual(self.step(3000), self.peak)
        self.assertEqual(self.step(3000), self.peak)

    def test_batch_drifts_despite_refresh_and_frame_jitter(self):
        for dt in (31, 173, 890, 1, 73, 1232):
            self.update(self.batch[::-1])
            frame = self.step(dt)
        self.assertGreater(len(set(frame[::3])), 10)
        self.assertLess(min(frame[::3]), 50)
        self.assertGreater(max(frame[::3]), 245)
        single = lights.Renderer(bytes(32), [])
        single.update(self.batch)
        single._trains(0, self.cfg)
        single._trains(lights._FADE + 2400, self.cfg)
        self.assertEqual(self.r.phase, single.phase)
        self.assertEqual(self.r.fraction, single.fraction)

    def test_arrival_integrates_rate_not_absolute_time(self):
        self.step(750, 'Arrival')  # no speeds yet
        self.assertEqual(list(self.r.phase), [750] * 16)
        rates = bytearray([128, 255, 1, 86] * 4)
        self.native.speeds = self.r.speeds = rates
        for _ in range(128):
            self.step(1)
        self.assertEqual(list(self.r.phase), [750 + rate for rate in rates])
        previous = list(self.r.phase)
        rates.reverse()
        self.step(lights._MASK)
        self.assertEqual(list(self.r.phase), [(p + lights._MASK * rate // 128) % lights._PERIOD
                                              for p, rate in zip(previous, rates)])

    def test_motion_switches_and_stop_resume_without_jump(self):
        frame = self.step(1301)
        for mode in ('Pulse', 'Organic', 'Solid', 'Arrival', 'Organic'):
            self.assertEqual(self.step(0, mode), frame)
        self.update([(i, '1', False) for i in range(16)])
        self.assertEqual(self.step(0), frame)
        self.assertEqual(self.step(lights._PERIOD), self.peak)
        self.assertEqual(self.step(5000), self.peak)
        self.update(self.batch)
        self.assertEqual(self.step(500), self.peak)
        self.assertNotEqual(self.step(1100), self.peak)

    def test_mixed_same_hue_keeps_both_turns_unscaled(self):
        self.native.speeds = self.r.speeds = bytearray([255] * 16)
        self.update([(0, '1', False), (0, '2', True)])
        self.step(0)
        high = self.step(lights._FADE)
        self.assertEqual(self.step(1000), high)
        self.assertEqual(self.step(1800, 'Arrival'), high)
        self.assertLess(self.step(1000)[0], 50)
        self.assertEqual(self.step(1000, 'Organic'), high)
        self.assertEqual(self.step(800), high)
        self.assertEqual(self.r.phase[0], 0)
