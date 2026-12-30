"""Integration across controls, the feed poller and the common frame path."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from metro import broker, fetch, lights, runtime
from metro.core import Board, NORMAL
from metro.degrees import CYCLE
from metro.spotlight import DIM_WARM
from test_arrival import NOW, prediction, train, update
from test_c3 import kernels
from test_disruptions import entity, selector
from test_gtfs import HEADER
from test_standalone import atlas, row
from test_wave import small


class Playback(unittest.TestCase):
    def test_lists_and_saved_spotlight(self):
        c = Board(small()).control
        for key, value in (("stations", " 301, 111 ,112"), ("pairs", "301 > 113, 113>112"),
                           ("spotlight", "3"), ("motion", "Quiet"), ("effect", "Journey")):
            self.assertTrue(c.change(key, value))
        self.assertEqual(c.values["pairs"], "301>113,113>112")
        self.assertEqual(c.values["stations"], "301,111,112")
        before = c.revision
        for key, value in (("stations", "111N"), ("stations", "111,,112"), ("stations", []),
                           ("stations", "111," * 16 + "112"), ("pairs", "111>111"),
                           ("pairs", "111>113>112"), ("pairs", "111>XXX"), ("pairs", "111"),
                           ("spotlight", "All trains"), ("journey", "Home")):
            self.assertFalse(c.change(key, value))
        self.assertEqual(c.revision, before)
        restored = Board(c.atlas).control
        with patch.object(runtime, "_read", return_value=c.saved()):
            runtime.restore(restored, {})
        self.assertEqual(restored.saved(), c.saved())
        self.assertNotEqual(restored.values["effect"], "Journey")

    def test_rotation_change_wake_and_random_continuity(self):
        b = Board(small({("112", "301"): 200, ("113", "301"): 200, ("113", "113"): 405}))
        c, r = b.control, b.renderer
        c.change("stations", "301,112")
        c.change("degrees", "List")
        c.change("effect", "Six Degrees")
        b.draw(0, NOW)
        self.assertEqual(r.scene.origin, "301")
        c.change("brightness", 255)
        b.draw(CYCLE, NOW)
        self.assertEqual(r.scene.origin, "112")
        c.change("stations", "111")
        b.draw(CYCLE + 1, NOW)
        self.assertEqual(r.scene.origin, "111")  # same light, different station
        c.change("journey", "List")
        c.change("pairs", "301>113,113>112")
        c.change("effect", "Journey")
        b.draw(0, NOW)
        self.assertEqual(r.scene.origin, "301")
        b.draw(r.scene.duration, NOW)
        self.assertEqual((r.scene.origin, r.scene.destination), ("113", "112"))
        c.change("journey", "Random")
        c.change("power", False)
        self.assertFalse(any(b.draw(0, NOW)))
        c.change("power", True)
        b.draw(0, NOW)
        with patch("metro.journey._pick", side_effect=[3, 1, 0]):
            b.draw(c.wave.full + 1, NOW)
            trip = r.scene
            self.assertEqual((trip.origin, trip.destination), ("301", "112"))
            b.draw(c.wave.duration, NOW)
            c.change("pairs", "111>113")
            b.draw(c.wave.duration + trip.duration, NOW)
            self.assertIs(r.scene, trip)
            self.assertEqual(trip.origin, "112")
            self.assertNotEqual(trip.origin, trip.destination)

    def test_quiet_spotlight_and_heat_do_not_leak_into_trains(self):
        for kernel in (None, kernels()):
            with patch.object(lights, "_c3", kernel):
                b = Board(atlas())
                c = b.control
                part = b.stage()
                row(part, "A", "111N", 1)
                row(part, "3", "225S", 2)
                b.commit("irt", part, NOW, NOW)
                c.change("route", "A")
                c.change("color", "Warm white")
                c.change("spotlight", "3")
                c.change("brightness", 255)
                c.change("motion", "Quiet")
                b.draw(0, NOW)
                self.assertEqual(b.draw(1200, NOW)[:6], bytes(DIM_WARM + lights._COLORS[0]))
                c.change("spotlight", "Off")
                c.change("motion", "Organic")
                b.draw(1300, NOW)
                self.assertIsNone(b.renderer.quiet)
                trains = bytes(lights._WARM) + bytes(3)
                self.assertEqual(b.draw(1600, NOW)[:6], trains)
                c.change("effect", "Heatmap")
                heat = bytes(b.draw(1700, NOW))
                self.assertTrue(any(heat[3:6]))  # counts both, despite route filter
                c.change("effect", NORMAL)
                self.assertEqual(b.draw(1800, NOW)[:6], trains)
                self.assertIsNone(b.heat.rgb)
                c.change("effect", "Heatmap")
                self.assertEqual(b.draw(1900, NOW), heat)


def response(body):
    return b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body


class ControlsAndFeeds(unittest.IsolatedAsyncioTestCase):
    async def test_combined_arrival_alerts_and_expiration(self):
        b = Board(atlas())
        c = b.control
        c.change("brightness", 255)
        c.change("motion", "Arrival")
        reader = asyncio.StreamReader()
        reader.feed_data(response(HEADER + update(prediction()) + train()))
        reader.feed_data(response(HEADER + entity(selector(b"225"))))
        reader.feed_eof()
        writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
        with patch.object(fetch, "FEEDS", ("irt",)), patch.object(fetch, "unix", return_value=NOW), \
                patch.object(asyncio, "open_connection", AsyncMock(return_value=(reader, writer))) as dial, \
                patch.object(asyncio, "sleep", AsyncMock()):
            await fetch.fetch(b, "alerts", None)
            dial.assert_not_called()
            c.change("disruptions", "On")
            await fetch.poll(b, None, once=True)
        self.assertEqual(b.last_sweep, (1, 2))
        self.assertIn(b"subway-alerts", writer.write.call_args_list[-1].args[0])
        self.assertEqual(list(b.feeds), ["irt"])
        self.assertFalse(b.errors)
        b.draw(0, NOW)
        self.assertGreater(b.renderer.speeds[0], 128)
        c.change("route", "A")  # hidden 6X no longer affects the speed
        b.draw(100, NOW)
        self.assertEqual(b.renderer.speeds[0], 128)
        c.change("motion", "Quiet")
        amber = bytes(b.draw(200, NOW)[3:6])
        self.assertGreater(amber[0], amber[1])
        self.assertGreater(amber[1], 0)
        self.assertEqual(b.draw(800, NOW + 60)[3:6], amber)
        self.assertEqual(b.draw(900, NOW + 61)[3:6], bytes(3))

    async def test_old_alert_snapshot_cannot_replace_last_good(self):
        b = Board(atlas())
        b.control.change("disruptions", "On")
        b.alert_stamp = NOW + 1
        b.alerts = bytearray(b.atlas.size)
        reader = asyncio.StreamReader()
        reader.feed_data(response(HEADER + entity(selector(b"225"))))
        writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
        with patch.object(fetch, "unix", return_value=NOW), \
                patch.object(asyncio, "open_connection", AsyncMock(return_value=(reader, writer))), \
                self.assertRaisesRegex(ValueError, "stale alerts"):
            await fetch.fetch(b, "alerts", None)
        self.assertEqual(b.alert_stamp, NOW + 1)
        self.assertFalse(any(b.alerts))
        writer.wait_closed.assert_awaited_once()

    async def test_mqtt_selects_and_text_lists(self):
        c = Board(small()).control
        with patch.object(broker, "_publish", AsyncMock()) as publish, \
                patch.object(broker, "_discover_origins", AsyncMock()):
            await broker._discover(None, c, "ha", "nyc", "base/", "online")
        items = {call.args[1]: json.loads(call.args[2]) for call in publish.await_args_list}
        for key in ("degrees", "journey", "motion", "spotlight", "disruptions", "effect"):
            self.assertEqual(items["ha/select/nyc/%s/config" % key]["options"], list(c.options[key]))
        for key, value in (("stations", "301,111"), ("pairs", "301>113,113>112")):
            item = items["ha/text/nyc/%s/config" % key]
            topic = item["command_topic"]
            self.assertEqual(item["max"], 127)
            for payload in (value.encode(), b"\xff", b"invalid", b"113>113", b"301," * 32):
                broker._command(c, {topic.encode(): key}, broker._string(topic) + payload)
                self.assertEqual(c.values[key], value)
