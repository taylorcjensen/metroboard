"""Exercise service selection through both projections and the panel output."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from metro import lights, spotlight
from metro.core import Board, ROUTES
from metro.panel import INDICATORS, PIXELS, Panel
from test_c3 import kernels


def board_with(rows):
    names = tuple('%03d' % i for i in range(PIXELS))
    atlas = SimpleNamespace(
        rows=b''.join(name.encode() + i.to_bytes(2, 'little') for i, name in enumerate(names)),
        find=lambda stop: int(stop[:3]), parent=names.__getitem__, led=int,
        xy=bytes(PIXELS * 2), size=PIXELS, paths=[], network=None)
    board = Board(atlas)
    batch = board.stage()
    for led, route, direction, status in rows:
        batch.emit(route, names[led] + direction, status, '', '', 99, 2, 0)
    board.commit('irt', batch, 100, 100)
    return board


def select(board, focus):
    board.control.change("spotlight", focus)


class Spotlight(TestCase):
    def test_exact_service_and_restore(self):
        rows = [(i, route, 'N', 1) for i, route in enumerate(ROUTES)]
        rows.append((PIXELS - 1, '3', 'S', 1))
        for kernel in (None, kernels()):
            with patch.object(lights, '_c3', kernel):
                board = board_with(rows)
                board.control.change('route', '2')
                board.control.change('direction', 'Northbound')
                board.control.change('brightness', 255)
                board.control.change('color', 'Warm white')
                board.draw(0, 100)
                normal = bytes(board.draw(1200, 100))
                self.assertEqual(normal[:9], bytes(3) + bytes(lights._WARM) + bytes(3))
                t = 1200
                previous = normal
                for focus in ROUTES:
                    select(board, focus)
                    self.assertEqual(board.draw(t, 100), previous)
                    t += 1200
                    previous = bytes(board.draw(t, 100))
                    for i, route in enumerate(ROUTES):
                        rgb = lights._COLORS[lights.PALETTE[route]] if route == focus else spotlight.DIM_WARM
                        self.assertEqual(previous[i*3:i*3+3], bytes(rgb), (focus, route))
                    self.assertEqual(previous[-3:], bytes(3))
                select(board, 'Off')
                self.assertEqual(board.draw(t, 100), previous)
                self.assertEqual(board.draw(t + 1200, 100), normal)

    def test_shared_turns_motion_and_panel(self):
        rows = [(0, '3', 'N', 1), (0, '1', 'N', 2), (1, '2', 'N', 2), (2, '3', 'N', 1)]
        rows.extend((i, 'A', 'S', 1) for i in range(3, PIXELS))
        for motion in ('Solid', 'Pulse'):
            reference = []
            for kernel in (None, kernels()):
                with patch.object(lights, '_c3', kernel):
                    board = board_with(rows)
                    board.control.change('motion', motion)
                    select(board, '3')
                    strip = SimpleNamespace(buf=bytearray((PIXELS + INDICATORS) * 3), write=lambda: None)
                    panel = Panel(strip, [None] * 5)
                    samples = []
                    times = ((4200, 7200, 8200, 10700, 15200) if motion == 'Pulse'
                             else (2500, 3600, 4000, 5000, 6800))
                    for t in (0, 1200, *times):
                        frame = board.draw(t, 100)
                        panel.show(frame, board.control.values, t)
                        pwm = bytes(strip.buf[:PIXELS*3])
                        self.assertLessEqual(max(pwm[::3]), 56)
                        self.assertLessEqual(max(pwm[1::3]), 61)
                        self.assertLessEqual(max(pwm[2::3]), 59)
                        samples.append(pwm)
                    if kernel:
                        self.assertEqual(samples, reference)
                    reference = samples
                    _, peak, solo_dip, blend, other, shared_dip, repeat = samples
                    # Strip bytes are GRB. Spotlight retains its dim warm background.
                    green, red, blue = peak[-3:]
                    self.assertGreater(red, green)
                    self.assertGreater(green, blue)
                    self.assertGreater(blue, 0)
                    self.assertGreater(peak[1], red)
                    self.assertEqual(peak[:3], peak[6:9])
                    self.assertEqual(repeat[:3], peak[:3])
                    self.assertEqual(other[:3], peak[-3:])
                    self.assertTrue(red < blend[1] < peak[1])
                    self.assertEqual(solo_dip[4] < peak[4], motion == 'Pulse')
                    self.assertEqual(shared_dip[1] < other[1], motion == 'Pulse')
                    board.control.change('brightness', 1)
                    panel.show(board.draw(t + 100, 100), board.control.values, t + 100)
                    self.assertFalse(any(strip.buf))  # no artificial minimum
