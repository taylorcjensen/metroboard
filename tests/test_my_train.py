"""Match a catchable prediction to one reported vehicle, not its line color."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from metro import lights
from metro.core import Board, FEEDS, NORMAL
from metro.leave import _ICE
from test_arrival import NOW, update
from test_c3 import kernels
from test_gtfs import HEADER, message, number, vehicle
from test_leave import board, decode, dots
from test_standalone import row
from tools.local_atlas import load


def report(seconds, stop=b"111S", seq=2, trip=b"T", date=b"20231114",
           change=b"", seen=NOW, gap=b""):
    desc = message(5, b"3") + message(1, trip) + message(3, date)
    boarding = number(1, 3) + message(4, b"225S") + message(3, number(2, NOW + seconds))
    onward = number(1, 4) + message(4, b"112S")
    data = update(message(2, boarding) + message(2, onward), desc)
    if not stop:
        return data
    return data + gap + vehicle(number(3, seq) + number(5, seen),
                                change or desc, message(7, stop))


def pixel(b, station, ms=250, now=NOW):
    led = b.atlas.led(b.atlas.find(station))
    return tuple(b.draw(ms, now)[3*led:3*led+3])


class MyTrain(unittest.TestCase):
    def test_walk_cutoff_shared_light_and_independent_switches(self):
        for native in (None, kernels()):
            with patch.object(lights, "_c3", native):
                b = board()
                c = b.control
                self.assertFalse(c.values["my_train"])
                c.change("leave_by", False)
                c.change("my_train", True)
                si = b.stage()
                row(si, "SI", "S01N", 1)
                b.commit("si", si, NOW, NOW)
                later = report(355, b"301S", trip=b"U")
                part = decode(b, HEADER + later + report(310), arrival=True)
                row(part, "2", "111N", 1)
                b.commit("irt", part, NOW, NOW)
                self.assertEqual(pixel(b, "111"), _ICE)
                self.assertNotEqual(pixel(b, "301"), _ICE)
                self.assertEqual(pixel(b, "111", 750), _ICE)
                self.assertNotEqual(pixel(b, "111", 1500), _ICE)
                self.assertEqual(pixel(b, "S01", 1500), lights._COLORS[lights.PALETTE["SI"]])
                c.change("leave_by", True)
                self.assertEqual(set(dots(b)), {1})  # two distinct trips, one minute
                self.assertEqual(pixel(b, "111", now=NOW + 10), _ICE)
                self.assertEqual(pixel(b, "301", now=NOW + 11), _ICE)
                c.change("walk_seconds", 311)
                for mode in ("Solid", "Quiet"):
                    c.change("motion", mode)
                    self.assertEqual(pixel(b, "301", 1730), _ICE)
                c.change("my_train", False)
                self.assertNotEqual(pixel(b, "301", 1730), _ICE)
                self.assertTrue(c.watch)
                self.assertEqual(set(dots(b)), {1})

    def test_no_substitution_for_unplaced_earliest_departure(self):
        b = board()
        b.control.change("my_train", True)
        desc = message(5, b"3") + message(1, b"T") + message(3, b"20231114")
        for bad in (dict(stop=None), dict(stop=b"111N"), dict(stop=b"999S"),
                    dict(date=b""), dict(change=desc.replace(b"T", b"U")),
                    dict(change=desc.replace(b"14", b"15")), dict(seq=0), dict(seq=4),
                    dict(seq=3), dict(seq=1), dict(seen=NOW-61), dict(seen=NOW+31),
                    dict(gap=message(2, b""))):
            with self.subTest(bad=bad):
                part = decode(b, HEADER + report(310, **bad) + report(480, b"301S", trip=b"U"))
                b.commit("irt", part, NOW, NOW)
                self.assertEqual(set(dots(b)), {1, 3})
                self.assertIsNone(b.renderer.countdown.mine)
        b.commit("irt", decode(b, HEADER + report(310) + report(310, trip=b"U")), NOW, NOW)
        b.draw(250, NOW)
        self.assertIsNone(b.renderer.countdown.mine)

    def test_retarget_expiry_and_overlay_priority(self):
        b = board()
        c = b.control
        c.change("my_train", True)
        part = decode(b, HEADER + report(600, b"225S", 3, seen=NOW-50))
        b.commit("irt", part, NOW, NOW)
        self.assertEqual(pixel(b, "225"), _ICE)
        self.assertNotEqual(pixel(b, "225", now=NOW+11), _ICE)
        for key, val in (("direction", "Northbound"), ("direction", "Both"), ("route", "1"),
                         ("spotlight", "3"), ("effect", "Breathe"), ("effect", NORMAL)):
            c.change(key, val)
            self.assertEqual(pixel(b, "225") == _ICE, val in ("Both", "3", NORMAL))
        b.alerts = bytearray(b.atlas.size)
        b.alerts[b.renderer.countdown.mine] = 1
        b.alert_stamp = NOW
        c.change("disruptions", "On")
        self.assertEqual(pixel(b, "225")[2], 0)
        c.change("leave_station", "111")
        b.draw(250, NOW)
        self.assertIsNone(b.renderer.countdown.mine)

    @unittest.skipUnless(os.getenv("NYC_ATLAS") and os.getenv("GTFS_CAPTURES"), "private NYC data")
    def test_recorded_positions_against_protobuf(self):
        from google.transit import gtfs_realtime_pb2 as pb
        atlas, _, _ = load(os.environ["NYC_ATLAS"])
        checked = []
        for name in FEEDS:
            b = Board(atlas, inspect=True)
            c = b.control
            c.change("effect", NORMAL)
            c.change("my_train", True)
            data = (Path(os.environ["GTFS_CAPTURES"]) / (name + ".pb")).read_bytes()
            f = pb.FeedMessage.FromString(data)
            now = f.header.timestamp
            # Pick a real approaching trip. Set the walking allowance to
            # reach its platform exactly at the advertised departure.
            for i, e in enumerate(f.entity):
                v = e.vehicle
                if v.current_stop_sequence <= 1 or not -30 <= now - v.timestamp <= 60:
                    continue
                u = f.entity[i-1].trip_update
                if u.trip != v.trip:
                    continue
                s = next((s for s in u.stop_time_update[:-1]
                          if s.stop_sequence > v.current_stop_sequence
                          and 0 <= s.departure.time - now <= 5999 and not s.schedule_relationship), None)
                if not s:
                    continue
                c.change("leave_station", s.stop_id[:3])
                c.change("leave_direction", "Northbound" if s.stop_id[-1] == "N" else "Southbound")
                c.change("leave_route", u.trip.route_id)
                c.change("walk_seconds", s.departure.time - now)
                part = decode(b, data)
                b.commit(name, part, now, now)
                b.draw(250, now)
                target = b.renderer.countdown
                self.assertEqual(target.next_in, 0)
                self.assertEqual(target.mine, atlas.led(atlas.find(v.stop_id)))
                self.assertEqual(part.details[target.offset // 3][:2], (v.trip.trip_id, v.trip.start_date))
                checked.append(name)
                break
        self.assertTrue(checked)
