import unittest

from device import calibrate as cal


class OpticalTest(unittest.TestCase):
    def test_sequence(self):
        frames = []
        tags = []
        dwell = []

        class Strip(list):
            def fill(self, color):
                self[:] = [color] * len(self)

            def write(self):
                frames.append(self[:])

        cal.play(Strip([None] * (464 + 13)), dwell.append, tags.append)
        self.assertEqual(tags, ["START", "DARK", "RED", "GREEN", *range(28), "END", "CLEAR"])
        self.assertEqual(dwell, [2000, 1200, 1100, 1100] + [850] * 28 + [2000, 1000])
        for frame in frames:
            self.assertEqual(frame[464:], [cal.DARK] * 13)
        for k, color in zip([0, 1, 2, 3, -2, -1],
                            [cal.BLUE, cal.DARK, cal.RED, cal.GREEN, cal.BLUE, cal.DARK]):
            self.assertEqual(frames[k][:464], [color] * 464)

        codes = []
        for i in range(464):
            code = 0
            for bit in range(14):
                a, b = frames[4 + 2 * bit][i], frames[5 + 2 * bit][i]
                self.assertEqual({a, b}, {cal.RED, cal.GREEN})
                code |= (a == cal.GREEN) << bit
            self.assertEqual(code, cal.word(i))
            self.assertTrue(all((code ^ c).bit_count() >= 4 for c in codes))
            codes.append(code)
