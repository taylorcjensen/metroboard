"""Synthetic boundaries between the decoder, controls, renderer and strip."""
import asyncio
import io
import struct
import unittest

from metro.atlas import Atlas
from metro.core import Board, NORMAL, TICK_MASK
from metro.fetch import response
from metro.gtfs import Decoder
from metro.lights import DURATIONS
from metro.panel import Panel, PIXELS, INDICATORS


def atlas():
    # Different parent stops can share an LED. No private files required.
    points = ((b"111", 0), (b"112", 0), (b"225", 1), (b"XYZ", 2))
    intro = struct.pack("<4sHHH", b"NYC1", PIXELS, len(points), 1)
    rows = b"".join(struct.pack("<3sH", *row) for row in points)
    path = struct.pack("<4H", 3, 0, 1, 2)
    return Atlas(io.BytesIO(intro + bytes(PIXELS * 2) + rows + path))


def row(part, route, stop, status, seq=2, first=0):
    part.emit(route, stop, status, "trip-" + route, "date", 95, seq, first)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.b = Board(atlas())
        self.c = self.b.control

    def test_mixed_turns_across_feeds_then_independent_expiry(self):
        b = self.b
        blue, orange = b.stage(), b.stage()
        row(blue, "A", "111N", 1)
        row(orange, "D", "112S", 2)
        b.commit("ace", blue, 90, 100)
        b.commit("bdfm", orange, 100, 100)
        b.draw(0, 100)
        peak = bytes(b.draw(1200, 100)[:3])
        self.assertGreater(peak[2], peak[0])
        self.assertEqual(b.draw(1600, 100)[:3], peak)
        self.assertEqual(b.draw(6200, 100)[:3], peak)
        warm = bytes(b.draw(8200, 100)[:3])
        self.assertGreater(warm[0], warm[2])
        self.assertLess(b.draw(10700, 100)[0], warm[0])
        with self.assertRaises(ValueError):
            b.commit("ace", b.stage(), 89, 100)
        self.assertIs(b.feeds["ace"], blue)
        b.draw(13200, 150)
        self.assertEqual(b.active, ("ace", "bdfm"))
        b.draw(15200, 151)
        self.assertEqual(b.active, ("bdfm",))
        b.draw(19000, 161)
        self.assertFalse(any(b.draw(20200, 161)))

    def test_route_not_hue_direction_and_scheduled_origins(self):
        b = self.b
        part = b.stage()
        row(part, "1", "225S", 1)
        row(part, "3", "225N", 0)
        row(part, "3", "225S", 2, 1, 101)
        row(part, "3", "111S", 2, 1)
        row(part, "3", "111S", 2, 1, 100)
        row(part, "3", "XXXN", 1)
        row(part, "3", "111X", 1)
        b.commit("irt", part, 100, 100)
        self.assertEqual((part.future, part.unknown), (2, 2))
        self.assertIsNone(part.details)
        self.assertTrue(self.c.change("route", "3"))
        self.assertEqual(list(part.visible(self.c.values)), [(1, "3", True), (0, "3", True)])
        self.c.change("direction", "Southbound")
        self.assertEqual(list(part.visible(self.c.values)), [(0, "3", True)])
        b.commit("irt", b.stage(), 102, 102)
        self.assertFalse(list(b.feeds["irt"].visible(self.c.values)))

    def test_effect_timeout_across_wrap_and_persistence(self):
        c = self.c
        c.change("home", "XYZ")
        c.change("route", "3")
        c.change("brightness", 81)
        prefs = c.saved()
        self.assertNotIn("effect", prefs)
        self.assertEqual(prefs["home"], "XYZ")
        self.assertEqual(c.values["home"], 2)
        for name, duration in DURATIONS.items():
            c.change("effect", name)
            c.advance(TICK_MASK)
            rev = c.revision
            c.advance(duration - 2)
            self.assertEqual(c.values["effect"], name)
            c.advance(duration - 1)
            self.assertGreater(c.revision, rev)
            self.assertEqual(c.values["effect"], NORMAL)
            self.assertEqual(c.saved(), prefs)
        c.change("effect", "Home")
        c.advance(0)
        c.change("effect", "Aurora")
        c.advance(100)
        c.advance(100000)
        self.assertEqual(c.values["effect"], "Aurora")

    def test_invalid_commands_leave_settings_intact(self):
        initial = self.c.values.copy()
        for field, value in (("home", "225N"), ("power", 1), ("home", "abc"),
                             ("brightness", False), ("brightness", 0), ("route", "123"),
                             ("effect", "bad"), ("host", "not a setting")):
            self.assertFalse(self.c.change(field, value))
        self.assertEqual(self.c.values, initial)
        self.assertEqual(self.c.revision, 0)


class Pin:
    def __init__(self):
        self.state = 1

    def value(self):
        return self.state


class Strip:
    def __init__(self):
        self.buf = bytearray(3 * (PIXELS + INDICATORS))

    def __setitem__(self, i, rgb):
        self.buf[i*3:i*3+3] = bytes((rgb[1], rgb[0], rgb[2]))

    def write(self):
        pass


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.panel = Panel(Strip(), [Pin() for _ in range(5)])
        self.b = Board(atlas())

    def test_button_debounce_holds_wake_and_chords(self):
        c, p = self.b.control, self.panel
        p.pins[0].state = 0
        for ms in (TICK_MASK - 15, 0, 12):
            p.buttons(ms, c)
        self.assertEqual(c.revision, 0)
        for ms in (50, 600, 900):
            p.buttons(ms, c)
        self.assertEqual(c.values["color"], "Warm white")
        self.assertEqual(c.revision, 1)
        p.pins[1].state = 0
        for ms in (950, 1010):
            p.buttons(ms, c)
        p.pins[0].state = p.pins[1].state = 1
        for ms in (1080, 1160):
            p.buttons(ms, c)
        self.assertEqual(c.revision, 1)
        c.change("power", False)
        p.pins[1].state = 0
        for ms in (1200, 1300):
            p.buttons(ms, c)
        self.assertTrue(c.values["power"])
        self.assertEqual(c.values["brightness"], 180)

    def test_rear_presets_share_slider_and_show_nearest_indicator(self):
        c, p = self.b.control, self.panel
        c.change("brightness", 180)  # between presets, closest to Medium
        frame = bytes([255]) * (3 * PIXELS)
        pin = p.pins[1]
        for n, (level, grb, socket) in enumerate(((255, (56, 61, 59), 2),
                                                  (64, (14, 15, 15), 0),
                                                  (128, (28, 31, 30), 1))):
            now = n * 500
            pin.state = 0
            p.buttons(now, c)
            p.buttons(now + 50, c)
            self.assertEqual(c.values["brightness"], level)
            p.show(frame, c.values, now + 60)
            self.assertEqual(p.strip.buf[:len(frame)], bytes(grb) * PIXELS)
            start = len(frame) + 3 * 2
            self.assertEqual(p.strip.buf[start:start+9:3], bytes(5 if i == socket else 0
                                                                  for i in range(3)))
            pin.state = 1
            p.buttons(now + 100, c)
            p.buttons(now + 150, c)

    def test_front_brightness_does_not_affect_status_or_blackout(self):
        c, p = self.b.control, self.panel
        frame = bytes([255]) * (3 * PIXELS)
        c.change("brightness", 1)
        p.show(frame, c.values, 0, 1)
        self.assertFalse(any(p.strip.buf[:len(frame)]))
        self.assertEqual(p.strip.buf[len(frame) + 2], 9)
        c.change("power", False)
        p.show(frame, c.values, 400, 2)
        self.assertFalse(any(p.strip.buf))


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def parse(self, raw):
        reader = asyncio.StreamReader()
        reader.feed_data(b"HTTP/1.1 200 OK\r\n" + raw)
        reader.feed_eof()
        return await response(reader, Decoder(self.fail))

    async def test_reused_storage_after_a_partial_feed(self):
        class Stream(asyncio.StreamReader):
            blocked = True

            async def readinto(self, view):
                if self.blocked:
                    self.blocked = False
                    return None
                data = await self.read(min(3, len(view)))
                view[:len(data)] = data
                return len(data)

        record = bytearray(4096)
        scratch = memoryview(bytearray(2048))

        async def parse(raw):
            reader = Stream()
            reader.feed_data(b"HTTP/1.1 200 OK\r\n" + raw)
            reader.feed_eof()
            decoder = Decoder(self.fail, record)
            self.assertIs(decoder.reader.buf, record)
            return await response(reader, decoder, scratch)

        data = b"\x0a\x07\x0a\x032.0\x18\x64"
        fixed = b"Content-Length: 9\r\n\r\n"
        with self.assertRaisesRegex(ValueError, "truncated"):
            await parse(fixed + data[:-1])
        chunked = b"Transfer-Encoding: chunked\r\n\r\n"
        self.assertEqual(await parse(chunked + b"4\r\n" + data[:4]
                                     + b"\r\n5\r\n" + data[4:] + b"\r\n0\r\n\r\n"), 100)
        self.assertEqual(await parse(fixed + data[:-1] + b"\x65"), 101)

    async def test_length_or_chunked_only(self):
        header = b"\x0a\x07\x0a\x032.0\x18\x64"
        length = b"Content-Length: %d\r\n" % len(header)
        chunks = b"Transfer-Encoding: chunked\r\n"
        chunk = b"%x\r\n%s\r\n" % (len(header), header)
        self.assertEqual(await self.parse(length + b"\r\n" + header), 100)
        self.assertEqual(await self.parse(chunks + b"\r\n" + chunk + b"0\r\n\r\n"), 100)
        for data in (length + b"\r\n" + header[:-1], length + length + b"\r\n",
                     chunks + b"\r\n" + chunk, length + chunks + b"\r\n" + header,
                     length + b"Content-Encoding: gzip\r\n\r\n" + header):
            with self.assertRaises(ValueError):
                await self.parse(data)
