"""Transfer legality, power gating and a local opt-in whole-system check."""
import asyncio
import csv
import heapq
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from metro import broker, fetch
from metro.atlas import Atlas
from metro.core import Board, Control, NORMAL, TICK_MASK
from metro.runtime import _pace_wave
from metro.lights import PALETTE
from metro.panel import PIXELS, INDICATORS, Panel
from metro.wave import HOP, ORIGIN_HOLD, WAVE
from tools.build_standalone import origin_options
from tools.local_atlas import load
from tools.network import compile_network, transfer_rules


def small_data(rules=None):
    # 111 and 112 share a bulb but not a station. The A and 3 share
    # 113. Changing lines there requires an explicit self-transfer.
    keys = ["111", "112", "113", "301"]
    lines = [("3", ["301", "111", "113"], 8),
             ("A", ["113", "112"], 9), ("3", ["111", "113"], 1)]
    edges = {("113", "113"): 405} if rules is None else rules
    data = struct.pack("<4sHHH", b"NYC2", 3, 4, 1) + bytes(6)
    data += b"".join(struct.pack("<3sH", k.encode(), n)
                     for k, n in zip(keys, (1, 1, 2, 0)))
    data += struct.pack("<4H", 3, 0, 1, 2)
    return data + compile_network(keys, lines, edges, ())


def small(rules=None):
    return Atlas(io.BytesIO(small_data(rules)))


class Launch(unittest.TestCase):
    def test_compact_map_reuses_launch_and_reads_new_routes_and_effects(self):
        rules = {('112', '301'): 200, ('113', '301'): 200, ('113', '113'): 405}
        reference = Board(small(rules))
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'stations.dat'
            file.write_bytes(small_data(rules))
            with file.open('rb') as stream:
                atlas = Atlas(stream)
            control = Control(atlas)
            control._launch()
            first = control.wave
            atlas.compact(file)
            compact = Board(atlas, control=control)
            self.assertIs(compact.control, control)
            self.assertEqual(compact.draw(0, 0), reference.draw(0, 0))
            self.assertIs(control.wave, first)
            for board in (compact, reference):
                self.assertTrue(board.control.change('origin', '112'))
                self.assertTrue(board.control.change('journey', 'List'))
                self.assertTrue(board.control.change('pairs', '301>112'))
            for effect in (WAVE, 'Six Degrees', 'Journey', 'Comets', 'Express', 'Home', 'Ripple', 'Rainbow', 'Aurora'):
                for board in (compact, reference):
                    self.assertTrue(board.control.change('effect', effect))
                for t in (0, 770, 2210):
                    self.assertEqual(compact.draw(t, 0), reference.draw(t, 0), effect)
            self.assertEqual(control.wave.origin, '112')

    def test_compact_table_partial_last_page_and_backward_walk(self):
        from metro.atlas import _Words
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'words'
            file.write_bytes(b'header' + struct.pack('<1027H', *range(1027)) + b'tail')
            table = _Words(file, 6, 1027)
            for i in (0, 510, 511, 512, 513, 1025, 1026, 1024, 1023, 1):
                self.assertEqual(table[i], i)
            for i in (-1, 1027):
                with self.assertRaises(IndexError):
                    table[i]
            file.write_bytes(b'header')
            with self.assertRaises(ValueError):
                table[900]

    def test_transfer_requires_permission_even_at_same_parent(self):
        at, _ = small({}).network.arrivals(3)
        self.assertEqual(at[1], 65535)
        at, _ = small({("112", "111"): 10}).network.arrivals(3)
        self.assertEqual(at[1], 65535)  # no implicit reverse
        at, hue = small().network.arrivals(3)
        self.assertEqual(list(at), [HOP, 3 * HOP + 405, 2 * HOP, 0])
        self.assertEqual(hue[1], PALETTE["A"])
        self.assertEqual(hue[3], PALETTE["3"])
        at, _ = small().network.arrivals(1)
        self.assertEqual(at[0], 65535)  # same LED is not a connection

    def test_wave_takes_local_si_but_trips_can_still_take_express(self):
        keys = ["142", "301", "S19", "S29", "S30", "S31"]
        local = ["S31", "S30", "S29", "S19"]
        services = [("1", keys[:2], 1), ("1", keys[1::-1], 1),
                    ("SI", local, 2), ("SI", local[::-1], 2),
                    ("SI", ["S19", "S31"], 1), ("SI", ["S31", "S19"], 1)]
        data = struct.pack("<4sHHH", b"NYC2", 6, 6, 1) + bytes(12)
        data += b"".join(struct.pack("<3sH", key.encode(), i) for i, key in enumerate(keys))
        data += struct.pack("<7H", 6, 0, 1, 2, 3, 4, 5)
        data += compile_network(keys, services, {}, (("142", "S31"), ("S31", "142")))
        atlas = Atlas(io.BytesIO(data))
        c = Control(atlas)
        for start, path in (("301", local), ("S19", local[::-1])):
            c.change("origin", start)
            c._launch()
            at = [c.wave.at[atlas.led(atlas.find(s))] for s in path]
            first = HOP + 1350 if start == "301" else 0
            self.assertEqual(at[0], first + ORIGIN_HOLD if first else 0)
            self.assertEqual(at[1:], [first + i * HOP + ORIGIN_HOLD for i in range(1, 4)])
            if start == "S19":
                self.assertEqual(c.wave.at[0], at[-1] + 1350)
            times, _ = atlas.network.arrivals(atlas.find(path[0]))
            self.assertEqual(times[atlas.find(path[-1])], HOP)

    def test_transfer_table(self):
        row = dict(from_stop_id="111", to_stop_id="112", transfer_type="2",
                   min_transfer_time="180")
        self.assertEqual(transfer_rules([row]), {("111", "112"): 290})
        row["transfer_type"] = "3"
        self.assertIsNone(transfer_rules([row])[("111", "112")])
        with self.assertRaises(ValueError):
            transfer_rules([dict(row, to_route_id="3")])

    def test_wake_resume_and_override(self):
        board = Board(small())
        c = board.control
        self.assertEqual(c.values["origin"], "301")
        first = bytes(board.draw(0, 0))
        self.assertTrue(first[0] and not any(first[3:]))
        wave = c.wave
        self.assertEqual(wave.at[1], HOP + ORIGIN_HOLD)
        self.assertFalse(any(board.draw(wave.at[1] - 1, 0)[3:]))
        self.assertTrue(all(board.draw(wave.full, 0)[::3]))
        board.draw(wave.duration, 0)
        self.assertEqual(c.values["effect"], NORMAL)
        c.change("effect", "Aurora")
        c.change("power", False)
        self.assertFalse(any(board.draw(0, 0)))
        c.change("power", True)
        self.assertEqual(board.draw(0, 0), first)
        self.assertIs(c.wave, wave)
        board.draw(wave.full + 300, 0)
        board.draw(wave.duration, 0)
        self.assertEqual(c.values["effect"], "Aurora")
        c.change("power", False)
        c.change("power", True)
        c.change("effect", "Home")
        board.draw(1, 0)
        self.assertEqual(c.values["effect"], "Home")
        self.assertFalse(c.change("origin", "111S"))
        self.assertFalse(c.change("origin", "XXX"))
        self.assertTrue(c.change("origin", "Random"))
        self.assertEqual(c.saved()["origin"], "Random")
        self.assertNotIn("effect", c.saved())

    def test_device_wave_never_jumps_a_hop_after_a_stall(self):
        c = Control(small())
        prev = TICK_MASK - 200
        _pace_wave(c, prev, 500, False)  # not yet initialized
        self.assertEqual(c.advance(prev), 0)
        age = 0
        for dt, blocked in ((50, False), (2300, False), (25, True), (300, True), (65, False)):
            _pace_wave(c, prev, dt, blocked)
            prev = (prev + dt) & TICK_MASK
            before, age = age, c.advance(prev)
            self.assertEqual(age - before, 0 if blocked else min(dt, HOP // 2))
        prev = (c.start + c.wave.full) & TICK_MASK
        c.advance(prev)
        _pace_wave(c, prev, 1500, True)
        c.advance((prev + 1500) & TICK_MASK)
        self.assertEqual(c.values["effect"], NORMAL)
        start = c.start
        _pace_wave(c, prev, 1000, False)
        self.assertEqual(c.start, start)

    def test_live_wave_waits_for_first_feed_but_times_out(self):
        b = Board(small())
        b.live = True
        b.draw(0, 100)
        w = b.control.wave
        self.assertTrue(any(b.draw(w.duration, 100)))
        self.assertEqual(b.control.values["effect"], WAVE)
        stage = b.stage()
        stage.emit("3", "301S", 1, "test", "", 100, 2, 0)
        b.commit("irt", stage, 100, 100)
        self.assertTrue(any(b.draw(w.duration + 60, 100)))
        self.assertTrue(any(b.draw(w.duration + 1000, 101)))
        self.assertEqual(b.control.values["effect"], NORMAL)
        b.control.change("power", False)
        b.control.change("power", True)
        b.draw(30000, 200)
        self.assertFalse(any(b.draw(30000 + w.duration + 15000, 225)))
        self.assertEqual(b.control.values["effect"], NORMAL)

    def test_dark_once(self):
        strip = Mock(buf=bytearray([15]) * (3 * (PIXELS + INDICATORS)))
        p = Panel(strip, [None] * 5)
        for t in (0, 100, 300):
            p.show(bytes(PIXELS * 3), {"power": False}, t, status=2)
        strip.write.assert_called_once()
        self.assertFalse(any(strip.buf))


class FeedConnections(unittest.IsolatedAsyncioTestCase):
    # Empty v2 snapshots with a valid timestamp. Reuse requires consuming
    # exactly one response, including the final chunk delimiter.
    body = b"\x0a\x07\x0a\x032.0\x18\x64"
    fixed = b"Content-Length: 9\r\n\r\n" + body
    ok = b"HTTP/1.1 200 OK\r\n"

    def peer(self, data):
        reader = asyncio.StreamReader()
        reader.feed_data(data)
        reader.feed_eof()
        return reader, Mock(drain=AsyncMock(), wait_closed=AsyncMock())

    async def test_one_connection_for_mixed_framing_then_close(self):
        b = Board(small())
        chunked = b"Transfer-Encoding: chunked\r\n\r\n9\r\n" + self.body + b"\r\n0\r\n\r\n"
        peer = self.peer(self.ok + chunked + self.ok + self.fixed)
        with patch.object(fetch, "FEEDS", ("irt", "si")), \
                patch.object(asyncio, "open_connection", AsyncMock(return_value=peer)) as dial, \
                patch.object(asyncio, "sleep", AsyncMock()):
            scratch = fetch.buffers()
            with patch.object(fetch, 'buffers', side_effect=AssertionError('allocated twice')):
                await fetch.poll(b, None, once=True, scratch=scratch)
        self.assertEqual(b.last_sweep, (1, 2))
        self.assertEqual(list(b.feeds), ["irt", "si"])
        self.assertFalse(b.errors)
        dial.assert_awaited_once()
        first, last = peer[1].write.call_args_list
        self.assertIn(b"Connection: keep-alive", first.args[0])
        self.assertIn(b"Connection: close", last.args[0])
        peer[1].wait_closed.assert_awaited_once()

    async def test_keep_alive_between_sweeps_and_retire_on_schedule(self):
        b = Board(small())
        shared = self.peer((self.ok + self.fixed) * 4)
        renewed = self.peer(self.ok + self.fixed)
        reports = []

        async def pause(delay):
            if not delay:  # A cooperative yield while reading the response body.
                return
            reports.append(b.last_sweep)
            if len(reports) == 5:
                raise asyncio.CancelledError()

        with patch.object(fetch, "FEEDS", ("irt", "si")), \
                patch.object(fetch, "_MAX_SWEEPS", 2), \
                patch.object(asyncio, "open_connection", AsyncMock(side_effect=[shared, renewed])), \
                patch.object(asyncio, "sleep", side_effect=pause):
            with self.assertRaises(asyncio.CancelledError):
                await fetch.poll(b, None)
        self.assertEqual(reports, [None, None, (1, 2), (1, 2), (0, 2)])
        self.assertFalse(b.errors)
        self.assertIsNone(b.idle_link)
        for _, writer in (shared, renewed):
            writer.wait_closed.assert_awaited_once()
        requests = shared[1].write.call_args_list
        self.assertEqual(len(requests), 4)
        for req in requests[:-1]:
            self.assertIn(b"Connection: keep-alive", req.args[0])
        self.assertIn(b"Connection: close", requests[-1].args[0])
        renewed[1].write.assert_called_once()

    async def test_native_memory_error_is_distinct_from_network_outage(self):
        from errno import ENOMEM, ETIMEDOUT
        from metro.core import FEEDS
        from metro.runtime import _exhausted

        b = Board(small())
        with patch.object(asyncio, "sleep", AsyncMock()):
            for error, exhausted in ((OSError(ETIMEDOUT), False), (OSError(), False),
                                     (MemoryError(), True), (OSError(ENOMEM), True)):
                with patch.object(asyncio, "open_connection", AsyncMock(side_effect=error)):
                    await fetch.poll(b, None, once=True)
                self.assertEqual(_exhausted(b), exhausted)
        b.control.change("power", False)
        self.assertFalse(_exhausted(b))
        b.control.change("power", True)
        b.active = (FEEDS[-1],)
        self.assertFalse(_exhausted(b))
        b.active = ()
        b.errors[FEEDS[-1]] = "TimeoutError"
        self.assertFalse(_exhausted(b))

    async def test_close_or_incomplete_response_never_reused(self):
        for response, valid in (
            (self.ok + b"Connection: keep-alive, Close\r\n" + self.fixed, True),
            (b"HTTP/1.0 200 OK\r\n" + self.fixed, True),
            (self.ok + self.fixed[:-1], False),
        ):
            b = Board(small())
            first = self.peer(response)
            second = self.peer(self.ok + self.fixed)
            with patch.object(fetch, "FEEDS", ("irt", "si")), \
                    patch.object(asyncio, "open_connection", AsyncMock(side_effect=[first, second])), \
                    patch.object(asyncio, "sleep", AsyncMock()):
                await fetch.poll(b, None, once=True)
            self.assertEqual(b.last_sweep, (2, 2))
            self.assertEqual("irt" in b.feeds, valid)
            self.assertIn("si", b.feeds)
            for _, writer in (first, second):
                writer.write.assert_called_once()
                writer.wait_closed.assert_awaited_once()

    async def test_pressure_during_download_releases_after_complete_body(self):
        b = Board(small())
        reader, writer = self.peer(self.ok + self.fixed)
        original = reader.read

        async def read(size):
            await fetch.release_for_strip(b)
            writer.close.assert_not_called()
            return await original(size)

        reader.read = read
        link = fetch._Link()
        with patch.object(asyncio, "open_connection", AsyncMock(return_value=(reader, writer))):
            await fetch.fetch(b, "irt", None, link=link)
        self.assertIn("irt", b.feeds)
        self.assertIsNone(link.writer)
        writer.wait_closed.assert_awaited_once()

    async def test_release_idle_socket_for_power_or_memory(self):
        for power in (False, True):
            b = Board(small())
            async def pause(delay):
                if delay and b.idle_link is not None:
                    if power:
                        await fetch.release_for_strip(b)
                        # The driver must not wait for the next scheduled GET.
                        peers[0][1].wait_closed.assert_awaited_once()
                    else:
                        b.control.change("power", False)

            peers = [self.peer(self.ok + self.fixed) for _ in range(2)]
            with patch.object(fetch, "FEEDS", ("irt", "si")), \
                    patch.object(asyncio, "open_connection", AsyncMock(side_effect=peers)) as dial, \
                    patch.object(asyncio, "sleep", AsyncMock(side_effect=pause)):
                await fetch.poll(b, None, once=True)
            peers[0][1].wait_closed.assert_awaited_once()
            self.assertIsNone(b.idle_link)
            self.assertEqual(dial.await_count, 2 if power else 1)
            self.assertEqual("si" in b.feeds, power)


class PowerAndDiscovery(unittest.IsolatedAsyncioTestCase):
    async def test_park_without_opening_and_resume(self):
        b = Board(small())
        b.control.change("power", False)
        issued = asyncio.Event()
        async def request(board, name, ctx, host, buffers, link):
            issued.set()
        with patch.object(fetch, "fetch", AsyncMock(side_effect=request)) as operation:
            task = asyncio.create_task(fetch.poll(b, None))
            try:
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                operation.assert_not_called()
                b.control.change("power", True)
                await asyncio.wait_for(issued.wait(), 2)
                operation.assert_awaited_once()
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_interval_counts_transfer_time_only_after_success(self):
        b = Board(small())
        with patch.object(fetch, "FEEDS", ("irt", "l", "si")), \
                patch.object(fetch, "fetch", AsyncMock(side_effect=[1000, 2800, OSError()])) as get, \
                patch.object(fetch.asyncio, "sleep", AsyncMock()) as sleep:
            await fetch.poll(b, None, once=True)
        self.assertEqual([c.args[0] for c in sleep.await_args_list], [0.25, 0.001, 1.25])
        self.assertEqual(b.errors, {"si": "OSError"})
        pools = [call.args[-1] for call in get.await_args_list]
        self.assertTrue(all(pool is pools[0] for pool in pools))
        self.assertEqual([len(part) for part in pools[0]], [4096, 2048])

    async def test_no_get_even_if_power_changes_during_handshake(self):
        b = Board(small())
        w = Mock(wait_closed=AsyncMock())
        async def dial(*args, **kwargs):
            b.control.change("power", False)
            return None, w
        with patch.object(asyncio, "open_connection", AsyncMock(side_effect=dial)) as open_conn:
            await fetch.fetch(b, "irt", None)
            await fetch.fetch(b, "irt", None)
            await fetch.poll(b, None, once=True)
            open_conn.assert_awaited_once()
            w.write.assert_not_called()
            w.wait_closed.assert_awaited_once()
            self.assertFalse(b.feeds)

    async def test_streamed_discovery_and_named_origin(self):
        c = Board(small()).control
        stops = [dict(id=str(n), name="Station " + str(n), routes="A")
                 for n in range(100, 302)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "options.json"
            path.write_bytes(origin_options({"leds": [{"stops": stops}]}))
            with patch.object(broker, "_ORIGINS", str(path)):
                w = Mock(drain=AsyncMock())
                await broker._discover_origins(w, "station", {"name": "Startup station"})
                packet = b"".join(call.args[0] for call in w.write.call_args_list)
                expected = broker._string("station")
                i, size, multiple = 1, 0, 1
                while True:
                    n = packet[i]
                    i += 1
                    size += multiple * (n & 127)
                    multiple *= 128
                    if n < 128:
                        break
                self.assertEqual(size, len(packet) - i)
                self.assertEqual(packet[0], 0x31)
                self.assertTrue(packet[i:].startswith(expected))
                opts = json.loads(packet[i + len(expected):])["options"]
                self.assertIn("Random", opts)
                label = broker._origin_label("112")
                self.assertIn(label, opts)
                topic = broker._string("origin")
                for payload, value in ((label.encode(), "112"), (b"112 wrong", "112"),
                                       (b"Random", "Random"), (b"301", "301")):
                    broker._command(c, {b"origin": "origin"}, topic + payload)
                    self.assertEqual(c.values["origin"], value)


def graph(folder, keys):
    # Independent reference: a vertex per scheduled stop occurrence, plus
    # distinct boarding and alighting vertices for each parent. No compaction.
    n = len(keys)
    index = {k: i for i, k in enumerate(keys)}
    edges = [[] for _ in range(2 * n)]
    for _, stops, _ in json.loads((folder / "services.json").read_text()):
        prev = None
        for stop in stops:
            point = len(edges)
            edges.append([(index[stop], 0)])
            edges[index[stop] + n].append((point, 0))
            if prev is not None:
                edges[prev].append((point, HOP))
            prev = point
    with (folder / "transfers.txt").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row["transfer_type"] == "3":
                continue
            a, b = index[row["from_stop_id"]], index[row["to_stop_id"]]
            delay = 110 + (int(row["min_transfer_time"]) if row["transfer_type"] == "2" else 0)
            edges[a].extend([(b, delay), (b + n, delay)])
    for a in ("142", "R27"):
        for src, dst in ((index[a], index["S31"]), (index["S31"], index[a])):
            edges[src].extend([(dst, 1350), (dst + n, 1350)])
    return edges


def shortest(edges, n, i):
    dist = [float("inf")] * len(edges)
    dist[i] = dist[i + n] = 0
    q = [(0, i), (0, i + n)]
    while q:
        cost, u = heapq.heappop(q)
        if cost != dist[u]:
            continue
        for v, d in edges[u]:
            if dist[v] > cost + d:
                dist[v] = cost + d
                heapq.heappush(q, (dist[v], v))
    return dist[:n]


@unittest.skipUnless(os.getenv("NYC_ATLAS"), "optional private NYC calibration")
class RealMap(unittest.TestCase):
    def test_all_origins_against_expanded_trips(self):
        folder = Path(os.environ["NYC_ATLAS"])
        atlas, _, _ = load(folder)
        board = Board(atlas)
        c = board.control
        keys = [atlas.parent(i) for i in range(atlas.count)]
        edges = graph(folder, keys)
        services = json.loads((folder / "services.json").read_text())
        island = max((path for route, path, _ in services if route == "SI" and path[0] == "S31"),
                     key=len)
        leds = [atlas.led(atlas.find(stop)) for stop in island]
        self.assertEqual(len(set(leds)), 21)
        for i, key in enumerate(keys):
            with self.subTest(origin=key):
                times, _ = atlas.network.arrivals(i)
                self.assertEqual(list(times), shortest(edges, atlas.count, i))
                self.assertNotIn(65535, times)
                self.assertTrue(c.change("origin", key))
                c.change("effect", WAVE)
                frame = board.draw(0, 0)
                self.assertEqual(c.wave.origin, key)
                index = island.index(key) if key in island else 0
                ferry = 0 if key in island else times[atlas.find("S31")]
                for pos, led in enumerate(leds):
                    t = ferry + abs(pos - index) * HOP
                    self.assertEqual(c.wave.at[led], t + ORIGIN_HOLD if t else 0)
                on = [j for j in range(atlas.size) if any(frame[3*j:3*j+3])]
                self.assertEqual(on, [atlas.led(i)])
                if key == "301":
                    self.assertEqual(sorted(range(atlas.size), key=c.wave.at.__getitem__)[:5],
                                     [74, 73, 72, 71, 70])
                frame = board.draw(c.wave.full, 0)
                self.assertTrue(all(any(frame[j:j+3]) for j in range(0, len(frame), 3)))
                board.draw(c.wave.duration, 0)
                self.assertEqual(c.values["effect"], NORMAL)
        c.change("origin", "Random")
        c.change("effect", WAVE)
        board.draw(0, 0)
        pick = c.wave.origin
        c.change("effect", WAVE)
        board.draw(0, 0)
        self.assertNotEqual(c.wave.origin, pick)
