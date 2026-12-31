"""Position changes on a live board, before master brightness and overlays."""
import unittest
from unittest.mock import patch

from metro import lights
from metro.core import Board, TICK_MASK
from test_c3 import kernels
from test_standalone import atlas


def snapshot(board, *reports, feed='irt', day='20261231', stamp=100):
    batch = board.stage(feed)
    for trip, platform, status in reports:
        batch.emit('3', platform, status, trip, day, stamp, 2, 0)
    board.commit(feed, batch, stamp, stamp)
    return batch


class Handoff(unittest.TestCase):
    def test_live_crossfade_matches_an_uninterrupted_run(self):
        # A -> B while a second trip on C keeps running as our reference.
        # Start near the wrapping system clock. Reorder records mid-fade.
        for kernel in (None, kernels()):
            for move in (1200, 3600, 4200, 5173):
                with self.subTest(move=move, native=bool(kernel)), patch.object(lights, '_c3', kernel):
                    b = Board(atlas())
                    start = TICK_MASK - move - 200
                    def draw(ms):
                        return tuple(b.draw((start + ms) & TICK_MASK, 100)[:9:3])
                    ref = ('reference', 'XYZN', 2)
                    new = ('train', '225N', 0)
                    snapshot(b, ('train', '111N', 2), ref)
                    self.assertEqual(draw(0), (0, 0, 0))
                    self.assertEqual(draw(1200), (255, 0, 255))
                    before = draw(move)
                    snapshot(b, ref, new)
                    self.assertEqual(draw(move), before)
                    for dt in (82, 328, 600, 845, 1200, 1323, 3000, 6000):
                        if dt == 600:
                            snapshot(b, new, ref)
                        old, target, expected = draw(move + dt)
                        self.assertAlmostEqual(old + target, expected, delta=1)
                        if dt == 600:
                            self.assertAlmostEqual(old, target, delta=1)
                        if dt >= 1200:
                            self.assertEqual((old, target), (0, expected))
                        for clock in (b.renderer.phase, b.renderer.fraction):
                            self.assertEqual(clock[1], clock[2])

    def test_matching_is_not_by_hue_row_or_station(self):
        for kernel in (None, kernels()):
            with patch.object(lights, '_c3', kernel):
                b = Board(atlas())
                first = ('one', '111N', 2)
                snapshot(b, first)
                b.draw(0, 100)
                b.draw(1200, 100)
                snapshot(b, ('two', '225N', 2), first)
                b.draw(3000, 100)
                before = bytes(b.draw(4200, 100)[:6])
                self.assertEqual(before, bytes((0, 0, 0, 255, 0, 0)))
                # Both LEDs still have a moving red train, but not the same one.
                snapshot(b, ('one', '225N', 2), ('two', '111N', 2))
                self.assertEqual(b.draw(4200, 100)[:6], before)
                b.draw(5400, 100)
                self.assertEqual(b.draw(7200, 100)[:6], before)

    def test_moving_arrival_finishes_then_new_departure_keeps_time(self):
        for kernel in (None, kernels()):
            with patch.object(lights, '_c3', kernel):
                b = Board(atlas())
                snapshot(b, ('one', '111N', 2))
                b.draw(0, 100)
                b.draw(1200, 100)
                snapshot(b, ('one', '225N', 1))
                b.draw(2400, 100)
                self.assertFalse(any(b.draw(4200, 100)))
                self.assertEqual(b.draw(7200, 100)[3], 255)
                self.assertEqual(b.draw(8400, 100)[3], 255)
                snapshot(b, ('one', 'XYZN', 2))
                b.draw(8400, 100)
                b.draw(8400 + 1200, 100)
                before = bytes(b.draw(8400 + 1800, 100))
                snapshot(b, ('one', '111N', 2))
                self.assertEqual(b.draw(8400 + 1800, 100), before)
                self.assertFalse(any(b.draw(8400 + 3000, 100)))

    def test_join_at_peak_skips_the_redundant_fade_and_survives_refresh(self):
        parked = ('stopped', '111N', 1)
        moving = ('moving', '112N', 2)  # same LED
        for kernel in (None, kernels()):
            with patch.object(lights, '_c3', kernel):
                b = Board(atlas())
                snapshot(b, parked)
                b.draw(0, 100)
                self.assertEqual(b.draw(1200, 100)[0], 255)
                snapshot(b, parked, moving)
                start = 5173  # do not charge time before this observation
                def red(dt):
                    return b.draw(start + dt, 100)[0]
                self.assertEqual(red(0), 255)
                self.assertEqual(red(1000), 255)
                self.assertLess(red(1100), 255)
                snapshot(b, moving, parked)
                self.assertEqual(red(4000), 0)
                self.assertEqual(red(7000), 255)
                self.assertEqual(red(8000), 255)
                self.assertEqual(red(11000), 0)

    def test_same_led_departure_matches_solo_from_the_first_frame(self):
        for kernel in (None, kernels()):
            with patch.object(lights, '_c3', kernel):
                b = Board(atlas())
                snapshot(b, ('train', '111N', 1))
                b.draw(0, 100)
                b.draw(1200, 100)
                ref = ('reference', 'XYZN', 2)
                snapshot(b, ('train', '111N', 1), ref)
                b.draw(3000, 100)
                snapshot(b, ('train', '111N', 2), ref)
                for dt in (0, 82, 328, 600, 1200, 3000, 6000):
                    frame = b.draw(4200 + dt, 100)
                    self.assertEqual(frame[0], frame[6], dt)
                    self.assertEqual(b.renderer.fade[0], 0)
                    if dt == 82:
                        self.assertLess(frame[0], 255)

    def test_distinct_runs_reappear_after_sharing_an_led(self):
        for kernel in (None, kernels()):
            with patch.object(lights, '_c3', kernel):
                b = Board(atlas())
                ref = ('reference', 'XYZN', 2)
                resident = ('resident', '225N', 2)
                snapshot(b, resident)
                b.draw(0, 100)
                b.draw(1200, 100)
                snapshot(b, resident, ref, ('train', '111N', 2))
                b.draw(1800, 100)
                b.draw(3000, 100)
                snapshot(b, ('train', '225N', 2), ref, resident)
                self.assertEqual(b.draw(4200, 100)[3], 0)  # resident owns the LED
                snapshot(b, resident, ref, ('train', '111N', 2))
                b.draw(4800, 100)
                for t in (6000, 7200, 8400):
                    frame = b.draw(t, 100)
                    self.assertEqual(frame[0], frame[6])
                    self.assertNotEqual(frame[0], frame[3])

    def test_live_resize_does_not_mutate_or_pad_the_current_snapshot(self):
        b = Board(atlas())
        b.live = True
        train = ('runner', '111N', 2)
        old = snapshot(b, train)
        b.draw(0, 100)
        before = bytes(old.entries)
        rows = [('run' + str(i), '225N', 2) for i in range(150)]
        larger = snapshot(b, *rows, train)
        self.assertEqual(old.entries, before)
        self.assertEqual(len(larger.entries), 3 * len(larger.beats))
        self.assertEqual(larger.beats[-1], old.beats[0])
        smaller = snapshot(b, train)
        self.assertEqual(smaller.entries, before)
        self.assertEqual(smaller.beats, old.beats)
        self.assertFalse(snapshot(b).entries)

    def test_tags_ignore_unaligned_and_ambiguous_matches(self):
        b = Board(atlas())
        probe = b.stage()
        probe.tags.extend(b'xabc' b'dxxx' b'abcd')
        self.assertEqual(probe._unique(b'abcd'), 2)
        self.assertEqual(probe._unique(b'cdxx'), -1)
        rows = [('one' + str(i), '111N', 2) for i in range(140)]
        first = snapshot(b, *rows, rows[0])
        b.draw(0, 100)
        changed = snapshot(b, *reversed(rows), rows[-1])
        self.assertEqual(changed.beats[0], 0)  # duplicate in new snapshot
        self.assertEqual(changed.beats[-1], 0)
        self.assertEqual(changed.beats[-2], 0)  # duplicate in previous snapshot
        self.assertTrue(first.beats[64])
        self.assertEqual(changed.beats[len(rows)-65], first.beats[64])

    def test_retarget_uses_visible_mix_and_does_not_borrow_an_unrelated_clock(self):
        for kernel in (None, kernels()):
            for changes in ({'day': '20270101'}, {'stamp': 161}, {'feed': 'ace'}):
                with self.subTest(changes=changes), patch.object(lights, '_c3', kernel):
                    b = Board(atlas())
                    snapshot(b, ('train', '111N', 2))
                    b.draw(0, 100)
                    b.draw(1200, 100)
                    snapshot(b, ('train', '225N', 2))
                    b.draw(1800, 100)
                    mixed = bytes(b.draw(2400, 100))
                    self.assertGreater(mixed[0], 0)
                    self.assertGreater(mixed[3], 0)
                    snapshot(b, ('train', 'XYZN', 2), **changes)
                    now = changes.get('stamp', 100)
                    self.assertEqual(b.draw(2400, now), mixed)
                    self.assertEqual(b.draw(3600, now)[6], 255)
