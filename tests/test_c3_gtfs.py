"""Compare native layout checks (with checked Python indexing) and Decoder."""
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from metro import fetch
from metro.core import Batch, MAX_VEHICLES, ROUTES
from metro.gtfs import Decoder, MAX_RECORD
from test_gtfs import HEADER, TRIP, message, number, update, vehicle
from test_standalone import atlas


def identity(x):
    return x


# MicroPython's Viper casts use the same byte indices as these checked buffers.
with patch.dict(sys.modules, micropython=SimpleNamespace(viper=identity)):
    Projector = runpy.run_module("metro.c3_gtfs", init_globals={"ptr8": identity, "ptr16": lambda b: memoryview(b).cast("H")})["Projector"]


def trip(route=b"3", direction=1):
    return (message(1, b"abc") + message(2, b"05:10:00") + message(3, b"20231114")
            + message(5, route) + number(6, direction) + message(1001, b"NY"))


def first(due=1700000000):
    return (number(1, 1) + message(2, number(2, 1699999999)) + message(3, number(2, due))
            + message(4, b"111N") + message(1001, b""))


def report(desc, sequence=1, status=2, stop=b"111N", extra=b""):
    body = (message(1, desc) + number(3, sequence) + number(4, status)
            + number(5, 1699999999) + message(7, stop) + message(8, b"id"))
    return message(2, message(1, b"v") + extra + message(4, body))


def schedule(desc, origin=None, padding=0):
    body = message(1, desc) + message(2, first() if origin is None else origin)
    if padding:
        body += message(2, b"z" * padding)
    return message(2, message(1, b"u") + message(3, body))


A = trip()
B = trip(b"6X")
PAIR = schedule(A) + report(A)
FUTURE = schedule(B, first(1700000001)) + report(B, stop=b"112S")
ALERT = message(2, message(1, b"a") + message(5, b"!" * 156))


def parse(panel, chunks, fast, record=None):
    stage = Batch(panel)
    decoder = Projector(stage, record) if fast else Decoder(stage.emit, record)
    for part in chunks:
        decoder.feed(part)
    stage.seal(decoder.finish())
    return stage


class NativeDecoder(unittest.TestCase):
    def setUp(self):
        self.panel = atlas()
        self.scratch = bytearray(MAX_RECORD)

    def compare(self, chunks, expected=None):
        ref = parse(self.panel, chunks, False)
        actual = parse(self.panel, chunks, True, self.scratch)
        self.assertEqual((actual.entries, actual.stamp, actual.count, actual.unknown, actual.future),
                         (ref.entries, ref.stamp, ref.count, ref.unknown, ref.future))
        self.assertEqual(actual.tags, ref.tags)
        if expected is not None:
            self.assertEqual(actual.projected, expected)
        return actual

    def test_selection_and_host_metadata(self):
        with patch.object(fetch, "_projector", Projector):
            self.assertIsInstance(fetch._decoder(Batch(self.panel), self.scratch), Projector)
            stage = Batch(self.panel, inspect=True)
            dec = fetch._decoder(stage, self.scratch)
            self.assertIs(type(dec), Decoder)
            dec.feed(HEADER + PAIR)
            stage.seal(dec.finish())
            self.assertEqual(stage.details, [("abc", "20231114", 1699999999, 1)])
        self.assertIs(type(fetch._decoder(Batch(self.panel), None)), Decoder)

    def test_every_route_motion_and_platform(self):
        data = bytearray(HEADER)
        for service in ROUTES:
            d = trip(service.encode())
            for status in (0, 1, 2):
                for platform in (b"111N", b"112S"):
                    data += schedule(d, first(1700000001)) + report(d, 2, status, platform)
        self.compare([data], len(ROUTES) * 6)

    def test_compact_pulse_skips_only_known_future_rows(self):
        for fast in (False, True):
            part = Batch(self.panel, compact=True)
            d = Projector(part) if fast else Decoder(part.emit, None, part)
            d.feed(HEADER + FUTURE + PAIR + FUTURE + schedule(B) + report(B))
            part.seal(d.finish())
            part.inherit(None)
            ref = parse(self.panel, [HEADER + PAIR + schedule(B) + report(B)], False)
            self.assertEqual((part.future, part.count), (2, 4))
            self.assertEqual(part.entries, ref.entries)
            self.assertEqual(part.tags, ref.tags)
            self.assertEqual(len(part.beats), 2)

    def test_pairing_across_windows(self):
        # Force a split at every byte of a pair at the edge of the native
        # window. The first update in a run of two must not supply the time.
        pair = schedule(A, padding=168) + report(A)
        for offset in range(len(pair) + 1):
            space = MAX_RECORD - len(HEADER) - offset
            pad = message(2, message(1, b"a") + message(5, bytes(space - 9)))
            self.assertEqual(len(pad), space)
            raw = HEADER + pad + pair + schedule(B) + FUTURE + ALERT + PAIR
            part = self.compare([raw[:MAX_RECORD], raw[MAX_RECORD:]], 3)
            self.assertEqual((part.future, part.unknown), (1, 0))

    def test_switch_at_start_of_pending_update(self):
        for tail in (
            report(trip(direction=0)),  # same trip despite different wire bytes
            report(B), report(A, extra=number(2, 1)), report(A, sequence=128),
            report(A, stop=b"BADN"), report(A, stop=b"111X"),
            report(A, extra=number(21, 17)), ALERT + report(A),
            message(2, message(1, b"id") + message(4, message(7, b"111N")
                    + number(3, 1) + message(1, A))),
        ):
            # Canonical prefix is already staged. Do not emit it again.
            data = HEADER + FUTURE * 41 + schedule(A) + tail + PAIR
            self.compare([memoryview(data)[j:j+137] for j in range(0, len(data), 137)], 41)

    def test_fallback_large_records_and_other_layouts(self):
        full = message(2, message(1, bytes(MAX_RECORD - 3)))
        for other in (full, schedule(A, padding=3970) + report(A),
                      schedule(trip(b"X")) + report(trip(b"X")),
                      schedule(A, first(0)) + report(A),
                      schedule(A, first(1 << 32)) + report(A),
                      schedule(A, number(1, 2)) + report(A),
                      update(trip=TRIP) + vehicle(stop=message(7, b"111S")),
                      number(17, 1), report(A)):
            raw = HEADER + PAIR + other + FUTURE
            self.compare([raw[i:i+512] for i in range(0, len(raw), 512)], 1)
        self.compare([number(17, 1) + HEADER + PAIR], 0)
        self.compare([message(1, message(1, b"2.0") + number(3, 1 << 31)) + PAIR], 0)

    def test_no_partial_commit_or_stale_bytes_after_error(self):
        for invalid in (HEADER, b"\x12", b"\x12\x80", b"\0", PAIR[:-1], FUTURE[:-9],
                        message(2, b"\x0a\x01x\x22\x03\x0a\x01\x80"),
                        message(2, bytes(MAX_RECORD + 1))):
            for fast in (True, False):
                with self.assertRaises(ValueError):
                    parse(self.panel, [HEADER + PAIR * 48, invalid], fast, self.scratch)
            self.compare([HEADER, FUTURE], 1)

    def test_limits_apply_across_fallback(self):
        data = HEADER + PAIR * MAX_VEHICLES
        self.compare([data], MAX_VEHICLES)
        for extra in (PAIR, report(A)):
            with self.assertRaisesRegex(ValueError, "vehicle limit"):
                parse(self.panel, [data, extra], True, self.scratch)

    @unittest.skipUnless(os.getenv("NYC_ATLAS") and os.getenv("GTFS_CAPTURES"), "private NYC data")
    def test_saved_projection(self):
        from tools.local_atlas import load
        self.panel = load(Path(os.environ["NYC_ATLAS"]))[0]
        projected = 0
        for path in Path(os.environ["GTFS_CAPTURES"]).glob("*.pb"):
            data = path.read_bytes()
            for width in (127, 512, 2048, 4096):
                chunks = [memoryview(data)[i:i+width] for i in range(0, len(data), width)]
                projected += self.compare(chunks).projected
        self.assertGreater(projected, 0)
