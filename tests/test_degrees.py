import io
import struct
import unittest
from unittest.mock import patch

from metro.atlas import Atlas
from metro.degrees import COLORS, CYCLE, Degrees
from tools.network import compile_network

WHITE = (255, 255, 255)
OFF = (0, 0, 0)


def network(self_transfer=True, direct=False):
    # 101 and 103 share a bulb. The two 1 patterns only meet at 102.
    keys = ['101', '102', '103', '104', '142', 'R27', 'S30', 'S31']
    lines = [('1', ['101', '102'], 1), ('1', ['102', '142'], 1),
             ('R', ['103', '104', 'R27'], 1), ('SI', ['S31', 'S30'], 1)]
    if direct:
        lines.append(('A', ['101', '103', '104', 'R27', '142'], 1))
    links = {('102', '102'): 110} if self_transfer else {}
    data = struct.pack('<4sHHH', b'NYC2', 7, 8, 1) + bytes(14)
    data += b''.join(struct.pack('<3sH', k.encode(), led)
                     for k, led in zip(keys, (0, 1, 0, 2, 3, 4, 5, 6)))
    data += struct.pack('<3H', 2, 0, 1)
    return Atlas(io.BytesIO(data + compile_network(keys, lines, links)))


def pixels(anim, ms):
    frame = bytearray([99]) * (3 * anim.atlas.size)
    anim.draw(frame, ms)
    return list(struct.iter_unpack('3B', frame))


class Transfers(unittest.TestCase):
    def test_self_transfer_and_ferry(self):
        a = Degrees(network(), ('101',), False)
        self.assertEqual(pixels(a, 0), [WHITE] + [OFF] * 6)
        self.assertEqual(pixels(a, 1500), [WHITE, COLORS[0]] + [OFF] * 5)
        final = [WHITE, COLORS[0], OFF, COLORS[1], COLORS[3], COLORS[2], COLORS[2]]
        self.assertEqual(pixels(a, CYCLE - 1), final)
        self.assertEqual(pixels(a, 2 * CYCLE), final)

    def test_longer_direct_ride_beats_shorter_connection(self):
        a = Degrees(network(direct=True), ('101',), False)
        self.assertEqual(pixels(a, CYCLE), [WHITE] + [COLORS[0]] * 4 + [COLORS[1]] * 2)

    def test_no_implicit_reboarding_or_shared_bulb_connection(self):
        a = Degrees(network(False), ('101',), False)
        self.assertEqual(pixels(a, CYCLE), [WHITE, COLORS[0]] + [OFF] * 5)

    def test_order_direction_and_skipped_cycles(self):
        a = Degrees(network(), ('101', 'S30', 'R27'), False)
        self.assertEqual(a.origin, '101')
        self.assertEqual(pixels(a, 2 * CYCLE - 1), [OFF] * 5 + [WHITE, OFF])
        self.assertEqual(a.origin, 'S30')
        self.assertEqual(pixels(a, 5 * CYCLE), [OFF] * 4 + [WHITE, OFF, OFF])
        self.assertEqual(a.origin, 'R27')
        self.assertEqual(pixels(a, 6 * CYCLE)[0], WHITE)
        self.assertEqual(a.origin, '101')

    def test_random_uses_all_parents_without_repeats(self):
        with patch('metro.degrees.os.urandom', return_value=b'\0\2'):
            a = Degrees(network(), ('101',), True)
            self.assertEqual(a.origin, '103')
            pixels(a, CYCLE - 1)
            self.assertEqual(a.origin, '103')
            pixels(a, CYCLE)
            self.assertEqual(a.origin, '104')
