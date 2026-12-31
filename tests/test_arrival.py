import unittest
from unittest.mock import patch

from metro import arrival, fetch, gtfs
from metro.core import Board
from test_gtfs import HEADER, TRIP, message, number, vehicle
from test_standalone import atlas

NOW = 1700000000


def prediction(seq=3, stop=b'111N', due=40, extra=b''):
    event = b'' if due is None else message(2, number(2, NOW + due))
    return message(2, message(4, stop) + event + number(1, seq)
                   + message(3, number(2, NOW + 55)) + extra)


def update(stops, trip=TRIP):
    return message(2, message(3, stops + message(1, trip)))


def train(seq=3, stop=b'111N', status=2):
    return vehicle(number(3, seq) + number(4, status) + number(5, NOW - 10),
                   stop=message(7, stop))


class ArrivalTests(unittest.TestCase):
    def setUp(self):
        self.board = Board(atlas(), inspect=True)
        self.out = bytearray(self.board.atlas.size)

    def publish(self, data):
        batch = self.board.stage()
        decoder = arrival.Decoder(batch, bytearray(gtfs.MAX_RECORD))
        data = HEADER + data
        for i in range(0, len(data), 7):
            decoder.feed(data[i:i + 7])
        self.board.commit('irt', batch, decoder.finish(), NOW)
        return batch

    def speed(self, elapsed=0):
        self.board.refresh(NOW + elapsed)
        arrival.speeds(self.board, NOW + elapsed, self.out)
        return self.out[0]

    def test_history_partial_and_inspection(self):
        history = prediction(1, due=-90) + prediction(2, due=-30)
        batch = self.publish(update(history + prediction()) + train()
                             + train(stop=b'999S') + update(prediction(due=20)) + train())
        self.assertEqual(list(batch.eta), [NOW + 40, NOW + 20])
        self.assertEqual(batch.details, [('T', '20231114', NOW - 10, 3)] * 2)
        self.assertEqual(batch.unknown, 1)
        self.assertLess(self.speed(), self.speed(10))
        self.assertEqual(self.speed(20), 255)
        self.assertEqual(self.speed(41), 128)

    def test_reuse_window_and_preserve_overlapping_pair(self):
        # Put the prediction near the front of a long update, where the
        # following vehicle would overwrite it in a shared record buffer.
        for pad in (0, 2300, 3850):
            first = update(prediction() + message(20, bytes(pad)))
            second = train() if pad < 3850 else message(2, message(21, bytes(650)) + train()[2:])
            with self.subTest(padding=pad):
                batch = self.publish(first + second + train())
                self.assertEqual(list(batch.eta), [NOW + 40, 0])

    def test_compact_pulses_match_inspection_and_keep_late_headers(self):
        for due in (None, -5, 0, 40, 119, 120, 179, 180, 254, 255, 330):
            data = update(prediction(due=due)) + train()
            self.publish(data)
            expected = [self.speed(age) for age in (-30, 0, 10, 30, 59, 60)]
            for payload in (HEADER + data, data + HEADER):
                with self.subTest(due=due, header_first=payload.startswith(HEADER)):
                    b = Board(atlas())
                    part = b.stage()
                    dec = arrival.Decoder(part, compact=True)
                    dec.feed(payload)
                    b.commit('irt', part, dec.finish(), NOW)
                    self.assertEqual(isinstance(part.eta, bytearray), payload.startswith(HEADER))
                    actual = []
                    for age in (-30, 0, 10, 30, 59, 60):
                        b.refresh(NOW + age)
                        arrival.speeds(b, NOW + age, self.out)
                        actual.append(self.out[0])
                    self.assertEqual(actual, expected)

    @patch.object(fetch.sys, 'platform', 'esp32')
    def test_portable_feed_path_keeps_compact_predictions_unless_inspecting(self):
        for inspect in (False, True):
            batch = Board(atlas(), inspect=inspect).stage()
            decoder = fetch._decoder(batch, bytearray(gtfs.MAX_RECORD), arrival=True)
            decoder.feed(HEADER + update(prediction()) + train())
            self.assertEqual(decoder.finish(), NOW)
            self.assertEqual(isinstance(batch.eta, bytearray), not inspect)
            self.assertEqual(list(batch.eta), [NOW + 40 if inspect else 40])

    def test_compact_scheduled_origins_use_feed_time(self):
        from test_c3_gtfs import PAIR, FUTURE
        b = Board(atlas())
        part = b.stage()
        dec = arrival.Decoder(part, compact=True)
        dec.feed(HEADER + PAIR + FUTURE)
        self.assertFalse(part.pending)
        with self.assertRaises(ValueError):
            part.seal(NOW + 1)  # The early origin decisions depend on the feed clock.
        b.commit('irt', part, dec.finish(), NOW)
        self.assertEqual(part.future, 1)
        self.assertNotEqual(part.entries[2], 255)
        self.assertEqual(part.entries[5], 255)

    def test_no_guessing(self):
        good = update(prediction())
        cases = [train(), good + train(0), good + train(4), good + train(stop=b'111S'),
                 good + message(2, b'') + train(), update(prediction(due=None)) + train(),
                 update(prediction(extra=number(5, 1))) + train()]
        for desc in (TRIP.replace(b'T', b'Z'), TRIP.replace(b'6X', b'FX'),
                     TRIP.replace(b'14', b'15')):
            cases.append(update(prediction(), desc) + train())
        batch = self.publish(b''.join(cases))
        self.assertEqual(list(batch.eta), [0] * len(cases))
        self.assertEqual(self.speed(), 128)

    def test_filters_seal_expiry_and_plain_batch(self):
        batch = self.publish(update(prediction(1, due=0)) + train(1)
                             + update(prediction(due=0)) + train(status=1)
                             + update(prediction(stop=b'112S')) + train(stop=b'112S', status=0))
        self.assertEqual(batch.future, 1)  # origin departure is still in the future
        self.assertTrue(128 < self.speed() < 255)
        self.board.control.change('direction', 'Northbound')
        self.assertEqual(self.speed(), 128)
        self.board.control.change('direction', 'Both')
        self.board.control.change('route', '6')
        self.assertEqual(self.speed(), 128)
        self.board.control.change('route', '6X')
        self.publish(update(prediction(due=80)) + train())
        self.assertGreater(self.speed(60), 128)
        self.assertEqual(self.speed(61), 128)
        plain = self.board.stage()
        plain.emit('6X', '111N', 2, 'T', '20231114', NOW, 3, 0)
        self.board.commit('irt', plain, NOW, NOW)
        self.assertEqual(self.speed(), 128)

    def test_truncated_feed_stays_staged(self):
        old = self.publish(update(prediction()) + train())
        decoder = arrival.Decoder(self.board.stage())
        decoder.feed(HEADER + update(prediction()) + train() + b'\x12')
        with self.assertRaises(ValueError):
            decoder.finish()
        self.assertIs(self.board.feeds['irt'], old)
