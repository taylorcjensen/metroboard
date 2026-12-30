"""Synthetic leave-by schedules plus an opt-in comparison with NYC recordings."""
import asyncio
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from metro import broker, fetch, lights, runtime
from metro.atlas import Atlas
from metro.core import Board, FEEDS, NORMAL, ROUTES
from metro.leave import target
from test_arrival import NOW, prediction, train, update
from test_broker import frame
from test_c3 import kernels
from test_gtfs import HEADER, TRIP, message, number
from test_standalone import row
from tools.build_standalone import origin_options
from tools.local_atlas import load
from tools.network import compile_network


def board():
    rail = ["S%02d" % i for i in range(1, 22)]
    keys = ["111", "112", "225", "301"] + rail
    # Unrelated lights interleaved with the synthetic railway. Never use
    # hardware LED offsets or treat all S-prefixed stops as the railway.
    keys.append("S95")
    data = struct.pack("<4sHHH", b"NYC2", 50, len(keys), 1) + bytes(100)
    data += b"".join(struct.pack("<3sH", key.encode(), 49 - i * 2 if i < 25 else 0)
                     for i, key in enumerate(keys))
    data += struct.pack("<3H", 2, 0, 1)
    lines = [("3", ["301", "225", "111", "112"], 1), ("SI", rail, 1),
             ("FS", ["S95", "112"], 1)]
    b = Board(Atlas(io.BytesIO(data + compile_network(keys, lines, {}, ()))))
    b.control.change("effect", NORMAL)
    b.control.change("brightness", 255)
    b.control.change("leave_by", True)
    return b


def schedule(due, route=b"3", platform=b"225S", relation=0, status=0,
             terminal=False, deleted=False):
    desc = message(5, route) + message(1, b"run") + number(4, relation)
    stop = (message(4, platform) + message(2, number(2, due - 15))
            + message(3, number(2, due)) + number(5, status))
    stops = message(2, stop)
    if not terminal:
        stops += message(2, message(4, b"111S") + message(3, number(2, due + 60)))
    # Deliberately put the descriptor last. No vehicle report is necessary.
    return message(2, message(3, stops + message(1, desc)) + number(2, int(deleted)))


def decode(b, data, arrival=False, watch=None):
    stage = b.stage()
    d = fetch._decoder(stage, bytearray(4096), arrival, watch or b.control.watch)
    for off in range(0, len(data), 11):
        d.feed(data[off:off+11])
    d.finish()
    return stage


def dots(b, ms=0, now=NOW):
    rgb = b.draw(ms, now)
    return {minute: tuple(rgb[3*i:3*i+3]) for minute, i in enumerate(b.control.rail, 1)
            if any(rgb[3*i:3*i+3])}


class LeaveBy(unittest.TestCase):
    def test_platform_updates_even_with_no_vehicle(self):
        b = board()
        due = NOW + 600
        data = (HEADER + schedule(due) + schedule(due, platform=b"225N")
                + schedule(due, platform=b"111S") + schedule(due, route=b"2")
                + schedule(due, relation=3) + schedule(due, relation=7)
                + schedule(due, status=1) + schedule(due, status=2)
                + schedule(due, terminal=True) + schedule(due, deleted=True))
        part = decode(b, data)
        self.assertEqual(list(part.departures.times), [due])
        self.assertEqual(part.count, 0)
        b.commit("irt", part, NOW, NOW)
        self.assertEqual(set(dots(b)), {5})
        with self.assertRaises(ValueError):
            decode(b, data[:-1])
        self.assertIs(b.feeds["irt"], part)

    def test_dot_positions_flash_quiet_color_and_expiry(self):
        for kernel in (None, kernels()):
            with patch.object(lights, "_c3", kernel):
                b = board()
                c = b.control
                c.change("walk_seconds", 257)
                c.change("route", "A")
                c.change("direction", "Northbound")
                due = NOW + 257
                times = (180, 480, 481, 485, 1260, 1261, -1)
                b.commit("irt", decode(b, HEADER + b"".join(schedule(due + s) for s in times)), NOW, NOW)
                red = lights._COLORS[lights.PALETTE["3"]]
                self.assertEqual(dots(b), {3: red, 8: red, 9: red, 21: red})
                self.assertEqual(set(dots(b, 0, NOW + 60)), {2, 7, 8, 20, 21})
                self.assertEqual(dots(b, 0, NOW + 61), {})
                c.change("walk_seconds", 406)
                self.assertIn(1, dots(b, 250))  # 31 seconds left
                self.assertNotIn(1, dots(b, 250, NOW + 1))
                self.assertEqual(dots(b, 500, NOW + 1)[1], red)
                self.assertIn(6, dots(b, 750, NOW + 1))  # later trains stay steady
                c.change("color", "Warm white")
                c.change("motion", "Quiet")
                self.assertEqual(dots(b, 1750, NOW + 1)[1], lights._WARM)
                self.assertIn(1, dots(b, 2250, NOW + 31))
                self.assertNotIn(1, dots(b, 3000, NOW + 32))
                c.change("power", False)
                self.assertFalse(any(b.draw(3100, NOW + 32)))

    def test_arrival_predictions_and_in_flight_edits(self):
        b = board()
        c = b.control
        c.change("leave_route", "6X")
        data = HEADER + update(prediction() + prediction(4, b"225S", 50)
                               + prediction(5, b"112S", 55), TRIP) + train()
        part = decode(b, data, arrival=True)
        self.assertEqual(list(part.eta), [NOW + 40])
        self.assertEqual(list(part.departures.times), [NOW + 55])  # departure, not arrival
        c.change("leave_station", "111")
        c.change("leave_direction", "Northbound")
        c.change("walk_seconds", 0)
        b.commit("irt", part, NOW, NOW)
        self.assertEqual(dots(b), {})
        self.assertIsNone(b.renderer.countdown.times)
        b.commit("irt", decode(b, data, arrival=True), NOW, NOW)
        self.assertEqual(set(dots(b)), {1})

    def test_overrides_alerts_only_in_trains_and_restores_sir(self):
        b = board()
        c = b.control
        c.change("disruptions", "On")
        b.alerts = bytearray(b.atlas.size)
        b.alerts[c.rail[1]] = 1
        b.alert_stamp = NOW
        stage = b.stage()
        row(stage, "SI", "S01N", 1)
        b.commit("si", stage, NOW, NOW)
        dots(b)
        self.assertEqual(dots(b, 400), {})  # no selected feed, but rail is reserved
        c.change("effect", "Heatmap")
        self.assertEqual(set(dots(b, 500)), {1})
        c.change("effect", NORMAL)
        self.assertEqual(dots(b, 600), {})
        c.change("leave_by", False)
        self.assertEqual(set(dots(b, 700)), {1, 2})
        self.assertIsNone(c.watch)

    def test_settings_and_all_service_feeds(self):
        c = board().control
        before = c.saved()
        for key, value in (("leave_by", 1), ("my_train", "ON"), ("leave_station", "Random"), ("leave_station", "111N"),
                           ("leave_station", "BAD"), ("leave_direction", "Both"), ("leave_route", "All trains"),
                           ("walk_seconds", -1), ("walk_seconds", True), ("walk_seconds", 6000)):
            self.assertFalse(c.change(key, value))
        self.assertEqual(c.saved(), before)
        for route in ROUTES:
            self.assertTrue(c.change("leave_route", route))
            self.assertIn(c.watch[0], FEEDS)
        self.assertEqual(c.watch, ("si", "SI", "225S"))
        c.change("walk_seconds", 123)
        c.change("my_train", True)
        c.change("leave_by", False)
        other = board().control
        other.change("leave_by", False)
        with patch.object(runtime, "_read", return_value=c.saved()):
            runtime.restore(other, {})
        self.assertEqual(other.saved(), c.saved())
        self.assertEqual(other.watch, c.watch)

    @unittest.skipUnless(os.getenv("NYC_ATLAS") and os.getenv("GTFS_CAPTURES"), "private NYC data")
    def test_recorded_departures_against_protobuf(self):
        from google.transit import gtfs_realtime_pb2 as pb
        atlas, _, panel = load(os.environ["NYC_ATLAS"])
        b = Board(atlas)
        si = [p for p in panel["leds"] if any(s["borough"] == "Staten Island" for s in p["stops"])]
        self.assertEqual(list(b.control.rail), [p["led"] for p in sorted(si, key=lambda p: -p["xy"][1])])
        for name in FEEDS:
            data = (Path(os.environ["GTFS_CAPTURES"]) / (name + ".pb")).read_bytes()
            f = pb.FeedMessage.FromString(data)
            expected = {}
            for e in f.entity:
                t = e.trip_update
                if e.is_deleted or t.trip.schedule_relationship in (3, 7):
                    continue
                for s in t.stop_time_update[:-1]:
                    if s.departure.time and s.schedule_relationship == 0:
                        key = t.trip.route_id, s.stop_id
                        expected.setdefault(key, []).append(s.departure.time)
            route, stop = max(expected, key=lambda k: len(expected[k]))
            watch = target(dict(leave_route=route, leave_station=stop[:3], leave_direction=stop[3]))
            self.assertEqual(watch[0], name)
            part = decode(b, data, watch=watch)
            self.assertEqual(list(part.departures.times), expected[route, stop])


class Discovery(unittest.IsolatedAsyncioTestCase):
    async def test_actual_switch_station_select_and_seconds_number(self):
        c = board().control
        labels = [dict(id=k, name="St " + k, routes="3") for k in ("111", "225", "301")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "options.json"
            path.write_bytes(origin_options({"leds": [{"stops": labels}]}))
            with patch.object(broker, "_ORIGINS", str(path)):
                w = Mock(drain=AsyncMock())
                await broker._discover(w, c, "ha", "nyc", "base/", "online")
                topic = broker._string("set")
                for field, payload in (("leave_by", b"OFF"), ("leave_station", b"111 St 111 (3)"),
                                       ("walk_seconds", b"243.0"), ("walk_seconds", b"1.2"),
                                       ("leave_station", b"Random"), ("leave_by", b"1")):
                    broker._command(c, {b"set": field}, topic + payload)
                self.assertIs(c.values["leave_by"], False)
                broker._command(c, {b"set": "my_train"}, topic + b"ON")
                self.assertEqual(c.watch, ("irt", "3", "111S"))
                await broker._sync(w, c, "base/", {})
                broker._command(c, {b"set": "my_train"}, topic + b"OFF")
                self.assertIsNone(c.watch)
                broker._command(c, {b"set": "leave_by"}, topic + b"ON")
                self.assertIs(c.values["leave_by"], True)
        reader = asyncio.StreamReader()
        reader.feed_data(b"".join(call.args[0] for call in w.write.call_args_list))
        reader.feed_eof()
        packets = {}
        while not reader.at_eof():
            header, data = await frame(reader)
            self.assertEqual(header, 0x31)
            end = 2 + int.from_bytes(data[:2], "big")
            packets[data[2:end].decode()] = data[end:].decode()
        switch = json.loads(packets["ha/switch/nyc/leave_by/config"])
        self.assertEqual(switch["command_topic"], "base/set/leave_by")
        self.assertEqual(packets[switch["state_topic"]], "OFF")
        mine = json.loads(packets["ha/switch/nyc/my_train/config"])
        self.assertEqual(mine["command_topic"], "base/set/my_train")
        self.assertEqual(packets[mine["state_topic"]], "ON")
        station = json.loads(packets["ha/select/nyc/leave_station/config"])
        self.assertNotIn("Random", station["options"])
        self.assertEqual(packets[station["state_topic"]], "111 St 111 (3)")
        number = json.loads(packets["ha/number/nyc/walk_seconds/config"])
        self.assertEqual(number["step"], 1)
        self.assertEqual(packets[number["state_topic"]], "243")
