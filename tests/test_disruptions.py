"""Synthetic GTFS-RT and Mercury messages; no network or private atlas."""
import asyncio
import unittest

from metro.disruptions import Decoder, overlay
from metro.fetch import response
from metro.gtfs import MAX_RECORD
from test_gtfs import HEADER, message, number, varint
from test_standalone import atlas


def selector(stop, agency=b'MTASBWY'):
    return message(5, message(1, agency) + message(2, b'A') + message(5, stop))


def period(start=None, end=None):
    return message(1, (number(1, start) if start is not None else b'') +
                   (number(2, end) if end is not None else b''))


def entity(fields, kind=b'Planned - Stops Skipped', extra=b''):
    if kind:
        fields += message(1001, message(3, kind) + number(7, 3600))
    return message(2, message(1, b'id') + message(5, fields) + extra)


class AlertsTest(unittest.TestCase):
    def setUp(self):
        self.atlas = atlas()
        self.record = bytearray(MAX_RECORD)

    def decode(self, *chunks):
        decoder = Decoder(self.atlas, self.record)
        for chunk in chunks:
            decoder.feed(chunk)
        self.assertEqual(decoder.finish(), 1700000000)
        return [i for i, hit in enumerate(decoder.affected) if hit]

    def test_every_split(self):
        data = HEADER + entity(selector(b'111N') + selector(b'112S') + selector(b'225')
                               + period(1700000000) + message(10, b'x' * 130))
        for i in range(len(data) + 1):
            self.assertEqual(self.decode(memoryview(data)[:i], data[i:]), [0, 1])

    def test_period_union_half_open_and_no_advance_notice(self):
        data = (entity(period(end=1700000000) + selector(b'111'))
                + entity(selector(b'225') + period(1700000001))
                + entity(period(1700000001) + selector(b'XYZ') + period(end=1700000001)))
        self.assertEqual(self.decode(HEADER + data), [2])

    def test_only_explicit_subway_targets(self):
        route = message(5, message(2, b'A'))
        data = (entity(route, b'Delays') + entity(selector(b'111', b'LI'))
                + entity(selector(b'225X') + selector(b'000'))
                + entity(selector(b'111'), extra=number(2, 1))
                + entity(message(5, message(5, b'XYZ')), b'Boarding Change'))
        self.assertEqual(self.decode(HEADER + data), [2])

    def test_categories_and_standard_effects(self):
        target = selector(b'111')
        for kind in (b'Station Notice', b'Extra Service', b'Unknown', b'No Scheduled Service'):
            self.assertEqual(self.decode(HEADER + entity(target, kind)), [])
        for effect in (1, 2, 3, 4, 6, 9):
            self.assertEqual(self.decode(HEADER + entity(target + number(7, effect), None)), [0])
        for effect in (5, 7, 8, 10, 11):
            self.assertEqual(self.decode(HEADER + entity(target + number(7, effect), None)), [])
        self.assertEqual(self.decode(HEADER + entity(target + number(7, 10))), [])
        self.assertEqual(self.decode(HEADER), [])

    def test_response_large_entity_reused_window(self):
        async def run():
            body = HEADER + entity(message(11, b'x' * 20000) + selector(b'225'), b'Part Suspended')
            reader = asyncio.StreamReader()
            reader.feed_data(b'HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n' % len(body) + body)
            reader.feed_eof()
            decoder = Decoder(self.atlas, self.record)
            self.assertEqual(await response(reader, decoder), 1700000000)
            self.assertEqual(decoder.affected[1], 1)
        asyncio.run(run())

    def test_bad_framing(self):
        item = entity(selector(b'111'))
        for i in range(1, len(item)):
            with self.assertRaises(ValueError):
                self.decode(HEADER + item[:i])
        for bad in (item + HEADER, HEADER * 2, HEADER + b'\x80' * 10,
                    HEADER + message(2, b'\x2a\x01') + item,
                    HEADER + entity(b'\x0a' + varint(3000)),
                    HEADER + entity(number(1, 99) + selector(b'111')),
                    HEADER + entity(message(5, bytes(MAX_RECORD + 1)))):
            with self.assertRaises(ValueError):
                self.decode(bad)

    def test_overlay(self):
        def draw(ms, quiet=False):
            frame = bytearray((1, 2, 3, 0, 0, 255))
            overlay(frame, b'\0\1', ms, quiet)
            self.assertEqual(frame[:3], b'\1\2\3')
            self.assertGreater(frame[3], frame[4])
            self.assertGreater(frame[4], 0)
            self.assertEqual(frame[5], 0)
            return frame
        self.assertNotEqual(draw(0), draw(2048))
        self.assertEqual(draw(0, True), draw(2048, True))
