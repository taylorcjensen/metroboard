import unittest

from metro.core import Batch
from metro.heatmap import Heatmap
from test_standalone import atlas, row


class HeatmapTests(unittest.TestCase):
    def setUp(self):
        self.atlas = atlas()
        self.heat = Heatmap(self.atlas)
        self.frame = bytearray(3 * self.atlas.size)

    def sample(self, name, stamp, stop='111N', age=0):
        batch = Batch(self.atlas)
        if stop:
            row(batch, 'A', stop, 1)
        batch.seal(stamp)
        self.heat.observe(name, batch, stamp + age)

    def test_packed_vehicles_overlaps_and_withheld(self):
        batch = Batch(self.atlas)
        row(batch, 'A', '111N', 0)
        row(batch, 'C', '112S', 1)
        row(batch, 'E', '225S', 2)
        row(batch, 'A', 'XYZS', 2, 1, 101)
        row(batch, 'A', 'XYZN', 2, 1)
        self.heat.observe('ace', batch, 100)
        self.assertFalse(any(self.heat.seconds))
        batch.seal(100)
        self.heat.observe('ace', batch, 100)
        self.assertEqual(list(self.heat.seconds[:3]), [30, 15, 0])

    def test_equal_exposure_despite_cadence_and_frames(self):
        for stamp in range(100, 181, 10):
            self.sample('ace', stamp)
            if stamp in (100, 140, 180):
                self.sample('irt', stamp, '225S')
            for ms in range(100):
                self.heat.draw(self.frame, ms)
        self.assertEqual(list(self.heat.seconds[:2]), [95, 95])

    def test_watermarks_freshness_empty_and_outage(self):
        self.sample('ace', 100, age=60)
        for stamp, age in ((100, 0), (90, 20), (120, 61), (150, -31)):
            self.sample('ace', stamp, '225S', age)
        self.sample('ace', 130, None)
        self.sample('ace', 140, '225S', -30)
        self.sample('ace', 500, 'XYZN')
        self.assertEqual(list(self.heat.seconds[:3]), [15, 10, 15])

    def test_utc_reset_even_on_empty_feed_and_no_late_rollback(self):
        self.sample('ace', 86395)
        self.heat.draw(self.frame, 0)
        self.assertTrue(any(self.frame))
        self.sample('irt', 86400, None)
        self.sample('ace', 86399, age=5)
        self.heat.draw(self.frame, 1000)
        self.assertFalse(any(self.frame))
        self.sample('ace', 86405, '225S')
        self.assertEqual(list(self.heat.seconds[:2]), [0, 15])

    def test_sparse_colors_fade_and_independence_from_frame(self):
        self.sample('ace', 100)
        self.heat.draw(self.frame, 0)
        cold = self.frame[:3]
        self.assertGreater(cold[2], cold[0])
        self.assertFalse(any(self.frame[3:]))
        self.frame[:] = bytes(len(self.frame))  # external dimming
        self.sample('ace', 160)
        self.sample('irt', 160, '225N')
        self.sample('g', 160, 'XYZN')
        self.heat.draw(self.frame, 30)
        self.assertGreater(self.frame[0], cold[0])
        self.assertLessEqual(self.frame[0] - cold[0], 10)
        self.heat.draw(self.frame, 1000)
        self.assertEqual(self.frame[:3], bytes((255, 222, 98)))
        self.assertGreater(self.frame[5], self.frame[3])
        self.assertFalse(any(self.frame[9:]))
