import os
from pathlib import Path
import tracemalloc
import unittest

from metro.gtfs import Decoder


def varint(n):
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def number(field, n):
    return varint(field << 3) + varint(n)


def message(field, data):
    return varint(field << 3 | 2) + varint(len(data)) + data


VERSION = message(1, b'2.0')
HEADER = message(1, VERSION + number(3, 1700000000))
TRIP = message(5, b'6X') + message(1, b'T') + message(3, b'20231114')
STOP = message(7, b'123S')
ARR = message(2, number(2, 1700003300))
DEP = message(3, number(2, 1700003600))


def update(stop=ARR + DEP, trip=TRIP):
    payload = message(2, stop) + message(2, DEP) + message(1, trip)
    return message(2, message(1, b'U') + message(3, payload))


def vehicle(extra=b'', trip=TRIP, stop=STOP):
    payload = stop + extra + message(1, trip)
    return message(2, message(1, b'V') + message(4, payload))


def decode(chunks):
    rows = []
    d = Decoder(lambda *row: rows.append(row))
    for chunk in chunks:
        d.feed(chunk)
    return d.finish(), rows


class DecoderTest(unittest.TestCase):
    def test_every_split(self):
        unknown = (number(1100, 300) + b'\x79abcdefgh\x75abcd'
                   + message(19, b'x' * 130) + message(18, b''))
        data = HEADER + unknown + update() + vehicle(
            number(3, 1) + number(5, 1699999999) + number(4, 0) + unknown)
        expected = (1700000000, [('6X', '123S', 0, 'T', '20231114',
                                  1699999999, 1, 1700003600)])
        for i in range(len(data) + 1):
            self.assertEqual(decode([memoryview(data)[:i], bytearray(data[i:])]), expected)

    def test_pairing(self):
        _, rows = decode([HEADER, vehicle(), update(ARR), vehicle(number(4, 1)),
                          vehicle(), update(b''), vehicle(),
                          update(trip=TRIP.replace(b'14', b'15')), vehicle(),
                          update(trip=TRIP.replace(b'6X', b'SI')), vehicle(),
                          update(trip=TRIP.replace(b'T', b'Z')), vehicle(),
                          update(number(1, 3) + DEP), vehicle(),
                          update(), message(2, message(1, b'alert')), vehicle()])
        self.assertEqual(rows[0], ('6X', '123S', 2, 'T', '20231114', 0, 0, 0))
        self.assertEqual(rows[1][2], 1)
        self.assertEqual([r[-1] for r in rows], [0, 1700003300, 0, 0, 0, 0, 0, 0, 0])

    def test_bad_vehicles_skipped(self):
        _, rows = decode([HEADER, vehicle(stop=b''), vehicle(trip=b''),
                          vehicle(number(4, 3)), vehicle(trip=TRIP.replace(b'6X', b'SI'))])
        self.assertEqual([r[0] for r in rows], ['SI'])

    def test_truncated_and_invalid(self):
        vp = vehicle()
        for i in range(1, len(vp)):
            with self.assertRaises(ValueError):
                decode([HEADER, vp[:i]])
        for bad in (b'', vp, HEADER * 2, message(1, VERSION),
                    message(1, VERSION + number(3, 1) + number(2, 1)),
                    HEADER + b'\0', HEADER + b'\x80' * 10, HEADER + b'\x12\x80',
                    HEADER + message(2, b'\x22\x01\x80'),
                    HEADER + message(2, b'\x22\x01'), HEADER + b'\x12' + varint(1000000)):
            with self.assertRaises(ValueError):
                decode([bad])

    def test_nested_varints_respect_submessage_end(self):
        # The following entity is valid; it must not supply a missing byte.
        for invalid in (b'\x08', b'\x80', b'\x0a', b'\x0a\x80', b'\x08' + b'\xff' * 9 + b'\x02'):
            with self.assertRaises(ValueError):
                decode([HEADER + message(2, invalid) + vehicle()])
        extra = message(20, b'x' * 128) + number(22, (1 << 64) - 1)
        self.assertEqual(decode([HEADER + vehicle(extra)]), decode([HEADER + vehicle()]))

    def test_staging_and_callback_failure(self):
        rows = []
        d = Decoder(lambda *row: rows.append(row))
        d.feed(HEADER + vehicle() + b'\x12')
        self.assertEqual(len(rows), 1)
        with self.assertRaises(ValueError):
            d.finish()

        def fail(*row):
            raise ValueError('caller')
        with self.assertRaisesRegex(ValueError, 'caller'):
            Decoder(fail).feed(HEADER + vehicle())

    def test_bounded_heap(self):
        # Allocate input before tracing. Discard output to isolate decoder.
        data = HEADER + (update() + vehicle()) * 2000
        tracemalloc.start()
        try:
            d = Decoder(lambda *row: None)
            d.feed(data)
            self.assertEqual(d.finish(), 1700000000)
            self.assertLess(tracemalloc.get_traced_memory()[1], 24000)
        finally:
            tracemalloc.stop()

    @unittest.skipUnless(os.getenv('GTFS_CAPTURES'), 'optional official decoder comparison')
    def test_captures(self):
        from google.transit import gtfs_realtime_pb2 as pb
        files = list(Path(os.environ['GTFS_CAPTURES']).glob('*.pb'))
        self.assertTrue(files)
        for path in files:
            data = path.read_bytes()
            feed = pb.FeedMessage.FromString(data)
            expected = []
            departures = {}
            for entity in feed.entity:
                if entity.HasField('trip_update'):
                    update = entity.trip_update
                    t = update.trip
                    first = update.stop_time_update[0]
                    departures[t.route_id, t.trip_id, t.start_date] = (
                        first.departure.time or first.arrival.time)
                if entity.HasField('vehicle'):
                    v = entity.vehicle
                    t = v.trip
                    expected.append((t.route_id, v.stop_id, v.current_status, t.trip_id,
                                     t.start_date, v.timestamp, v.current_stop_sequence,
                                     departures[t.route_id, t.trip_id, t.start_date]))
            for step in (1, 127, 1024):
                with self.subTest(path=path, step=step):
                    chunks = (data[i:i + step] for i in range(0, len(data), step))
                    self.assertEqual(decode(chunks), (feed.header.timestamp, expected))
