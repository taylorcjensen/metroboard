import io
import os
import struct
import unittest
from unittest.mock import patch

from metro.atlas import Atlas
from metro.journey import Journey, _START, _WALK
from metro.lights import PALETTE, _COLORS
from metro.wave import HOP
from tools.local_atlas import load
from tools.network import compile_network


def small(links=()):
    # 101 and 103 share a bulb; the two red branches share a stop and hue.
    keys = ['101', '102', '103', '104', '105']
    lines = [('1', ['101', '102'], 1), ('1', ['102', '103'], 1),
             ('A', ['104', '105'], 1), ('G', ['105', '101'], 1)]
    data = struct.pack('<4sHHH', b'NYC2', 4, 5, 1) + bytes(8)
    data += b''.join(struct.pack('<3sH', key.encode(), i)
                     for key, i in zip(keys, (0, 1, 0, 2, 3)))
    data += struct.pack('<5H', 4, 0, 1, 2, 3)
    return Atlas(io.BytesIO(data + compile_network(keys, lines, dict(links), ())))


class Trips(unittest.TestCase):
    def test_no_splicing_or_implicit_reverse(self):
        atlas = small({('104', '102'): 300})
        for pair in [('101', '103'), ('101', '104'), ('102', '101'),
                     ('101', '101'), ('101N', '102'), ('101', 'XXX')]:
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                Journey(atlas, (pair,), False)

    def test_transfer_and_full_frame_animation(self):
        atlas = small({('102', '102'): 400, ('103', '104'): 1350})
        j = Journey(atlas, (('101', '105'),), False)
        frame = bytearray([255] * 12)
        j.draw(frame, 0)
        self.assertEqual(frame, bytes(_COLORS[PALETTE['1']]) + bytes(9))
        j.draw(frame, _START + HOP)
        self.assertEqual(frame[3:6], b'\xff' * 3)
        j.draw(frame, _START + HOP + 200)
        self.assertTrue(0 < frame[3] < 255)
        j.draw(frame, _START + 2 * HOP + 400 + 675)
        self.assertTrue(frame[0] and frame[6] and not frame[9])
        self.assertEqual(frame[6], frame[7])
        j.draw(frame, _START + 3 * HOP + 400 + 1350)
        self.assertEqual(frame[9:], bytes(_COLORS[PALETTE['A']]))
        j.draw(frame, j.duration)
        self.assertFalse(any(frame[3:]))

    def test_list_wrap_and_random_continuity(self):
        pairs = (('101', '102'), ('104', '105'))
        atlas = small({('102', '102'): 400, ('103', '104'): 300,
                       ('105', '105'): 200, ('101', '101'): 200})
        j = Journey(atlas, pairs, False)
        frame = bytearray(12)
        t = 0
        for pair in pairs * 2:
            self.assertEqual((j.origin, j.destination), pair)
            t += j.duration
            j.draw(frame, t)
        with patch('metro.journey._pick', side_effect=[0, 3, 2, 1, 0]):
            j = Journey(atlas, (), True)
            t = 0
            for stop in ('105', '103', '102'):
                self.assertEqual(j.destination, stop)
                t += j.duration
                j.draw(frame, t)
                self.assertEqual(j.origin, stop)
                self.assertNotEqual(j.destination, stop)

    def test_random_uses_reachable_destination_from_seed(self):
        j = Journey(small(), (('104', '102'),), True)
        self.assertEqual((j.origin, j.destination), ('104', '105'))

    @unittest.skipUnless(os.getenv('NYC_ATLAS'), 'optional private NYC calibration')
    def test_real_routes_from_every_origin(self):
        atlas, _, _ = load(os.environ['NYC_ATLAS'])
        net = atlas.network
        walks = set(zip(net.walks[::3], net.walks[1::3], net.walks[2::3]))
        patterns = []
        i = 0
        while i < len(net.rides):
            end = i + 2 + net.rides[i]
            patterns.append((net.rides[i + 1], tuple(net.rides[i + 2:end])))
            i = end
        for start in range(atlas.count):
            end = (start + 211) % atlas.count
            j = Journey(atlas, ((atlas.parent(start), atlas.parent(end)),), False)
            path = j._path
            stops = path[::3][::-1]
            times = path[2::3][::-1]
            self.assertEqual((stops[0], stops[-1]), (start, end))
            leg = 0
            for k, hue in enumerate(path[1::3][::-1][:-1]):
                a, b = stops[k:k + 2]
                delta = times[k + 1] - times[k]
                if hue == _WALK:
                    self.assertIn((a, b, delta), walks)
                    leg = k + 1
                else:
                    self.assertEqual(delta, HOP)
                    if k == leg:
                        options = [(p, i) for color, p in patterns if color == hue
                                   for i, s in enumerate(p) if s == a]
                        line = hue
                    self.assertEqual(hue, line)
                    options = [(p, i + 1) for p, i in options
                               if i + 1 < len(p) and p[i + 1] == b]
                    self.assertTrue(options)
