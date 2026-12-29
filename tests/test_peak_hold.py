import hashlib
import io
import time
from contextlib import redirect_stdout
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from device import peak_hold
from tools import build_peak_hold as builder
from tools.prepare_firmware import InputError
from tools.read_trace import Decoder


class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.slot = self.root / "base_app"
        self.slot.mkdir()
        self.loader = (b"def launch(app_dir):\n"
                       b"    if app_dir:\n"
                       b"        from app_main import startup\n"
                       b"        return startup()")
        (self.root / "main.py").write_bytes(self.loader)
        payload = b"test only"
        (self.slot / "example.mpy").write_bytes(payload)
        for obj, attr, val in (
            (builder, "LOADER_SHA256", hashlib.sha256(self.loader).hexdigest()),
            (peak_hold, "_FILES", (("example.mpy", hashlib.sha256(payload).hexdigest().encode()),)),
        ):
            override = patch.object(obj, attr, val)
            override.start()
            self.addCleanup(override.stop)

    def test_output_and_startup(self):
        out = builder.build(self.root)
        self.assertEqual(out.parent, self.root)
        self.assertEqual({p.name for p in out.iterdir()}, {"main.py", "mb_peak_hold.py"})
        self.assertEqual((self.root / "main.py").read_bytes(), self.loader)
        # Execute only the synthetic loader, never an owner-supplied one.
        launcher = {}
        exec((out / "main.py").read_bytes(), launcher)
        app = SimpleNamespace(startup=lambda: "running")
        mod = Mock()
        mod.install.side_effect = RuntimeError
        with patch.dict("sys.modules", app_main=app, mb_peak_hold=mod):
            self.assertEqual(launcher["launch"]("fallback_app"), "running")
            mod.install.assert_not_called()
            self.assertEqual(launcher["launch"]("base_app"), "running")
            mod.install.assert_called_once_with("base_app")

    def test_trace_is_opt_in(self):
        normal = builder.build(self.root) / "mb_peak_hold.py"
        self.assertEqual(normal.read_bytes(), Path(peak_hold.__file__).read_bytes())
        watched = builder.build(self.root, [1, 1]) / "mb_peak_hold.py"
        compile(watched.read_bytes(), str(watched), "exec")
        with self.assertRaises(InputError):
            builder.build(self.root, [-1])

    def test_reject_unknown_or_shadowed_input(self):
        shadow = self.slot / "example.py"
        shadow.write_bytes(b"")
        with self.assertRaises(InputError):
            builder.build(self.root)
        shadow.unlink()
        (self.slot / "example.mpy").write_bytes(b"changed")
        with self.assertRaises(InputError):
            builder.build(self.root)
        with self.assertRaises(InputError):
            builder.patch(self.loader + b"\n")
        self.assertEqual(list(self.root.glob("peak-hold-*")), [])


class SceneTest(unittest.TestCase):
    def setUp(self):
        self.buf = bytearray(9)
        self.buf[6:] = b"aux"
        self.strip = SimpleNamespace(write=Mock(), get_buffer=lambda: self.buf)
        self.colors = {"A": [120, 0, 0], "B": [0, 100, 0], "C": [0, 0, 80]}
        self.metro = SimpleNamespace(
            count=2, parent=self.strip, _old={}, latest_trains={}, _pulse_offsets=[10, 0],
            turn_order=lambda: list(self.colors), colormap={}, color_setting="color", brightness="h",
            PULSE_HOLD_FRAMES=3, NUM_PULSE_STEPS=20, PULSE_GAMMA=1.0, _route_color=self.colors.get,
            _bake_route=lambda high, low, n, *_: bytearray(
                value * (n - i) // n for i in range(n + 1) for value in high
            ),
        )
        self.scene = peak_hold._Scene(self.metro)

    def update(self, trains, route="A", pulsed=True):
        self.metro.latest_trains = trains
        self.scene.turn(route, pulsed)

    def frames(self, n, pulsed=True):
        result = []
        for _ in range(n):
            self.scene.draw(pulsed)
            result.append((self.buf[1], self.buf[0], self.buf[2]))
        self.assertEqual(self.buf[6:], b"aux")
        return result

    def test_trace_tracks_input_and_written_pixels_not_predictions(self):
        # Use only the project's own files, never local firmware.
        trace = Path(peak_hold.__file__).with_name("train_trace.py")
        module = {}
        exec(Path(peak_hold.__file__).read_bytes() + b"\n" + trace.read_bytes(), module)
        scene, trains = module["_with_trace"](module["_Scene"], module["_Trains"], (1,))
        module["_Scene"] = scene
        self.colors = {"ACE": [0, 0, 80], "BDFM": [120, 20, 0]}
        self.metro._route_color = self.colors.get
        self.metro.adopt_trains = lambda data: setattr(self.metro, "latest_trains", data)
        ctx = SimpleNamespace(lights=SimpleNamespace(metro=self.metro),
                              realtime=SimpleNamespace(get_transit_mode=lambda: "PULSED"))
        data = {"ACE": [[0, 0, 1], []], "BDFM": [[], [0]], "v": "private"}
        written = []
        self.strip.write.side_effect = lambda: written.append(bytes(self.buf))
        text = io.StringIO()
        with patch.object(time, "ticks_ms", return_value=1, create=True), \
                patch.object(time, "ticks_diff", return_value=0, create=True), redirect_stdout(text):
            loop = trains(ctx)
            loop.adopt_trains(data)
            loop.cascade_turn("ACE", False)
            for _ in range(80):
                loop.scene.draw(True)
            loop.adopt_trains({"ACE": [[0], []]})
            for _ in range(6):
                loop.scene.draw(True)  # Awaiting the next cascade turn.
            loop.cascade_turn("BDFM", False)
            for _ in range(24):
                loop.scene.draw(True)
        self.assertNotIn("private", text.getvalue())
        decoder = Decoder()
        events = [e for line in text.getvalue().splitlines() if (e := decoder.feed(line.encode()))]
        self.assertNotIn("fault", [e["event"] for e in events])
        inputs = [e for e in events if e["event"] == "input"]
        self.assertEqual(inputs[0]["leds"][0], ["ACE:stopped", "BDFM:moving"])
        self.assertEqual(inputs[0]["shared"], 1)
        samples = [e for e in events if e["event"] == "sample"]
        self.assertTrue(any(e["led"] == 1 for e in samples))
        for e in samples:
            j = e["led"] * 3
            g, r, b = written[e["frame"] - 1][j:j + 3]
            self.assertEqual(e["rgb"], bytes((r, g, b)).hex())
        shared = [e for e in samples if e["led"] == 0 and e["seq"] == 1]
        self.assertTrue({"000050", "781400", "000000"} <= {e["rgb"] for e in shared})
        self.assertTrue(all(e["expected"] == e["shown"] for e in shared))
        solo = [e for e in samples if e["led"] == 0 and e["seq"] == 2]
        self.assertNotEqual(solo[0]["expected"], solo[0]["shown"])
        self.assertEqual(solo[-1]["expected"], solo[-1]["shown"])
        self.assertEqual(solo[-1]["rgb"], "000050")
        with patch.object(loop.scene.probe, "written", side_effect=MemoryError), \
                patch("builtins.print") as status:
            loop.scene.draw(True)
            status.assert_called_once_with("PH1 X 3")
            self.assertIsNone(loop.scene.probe)
            loop.scene.draw(True)

    def test_partial_input_is_not_an_empty_station(self):
        decoder = Decoder()
        for line in (b"private app data", b"PH1 I 4 123 10", b"PH1 D 4 1 private 002"):
            self.assertIsNone(decoder.feed(line))
        self.assertEqual(decoder.feed(b"PH1 E 4 1 0")["event"], "incomplete")
        self.assertIsNone(decoder.feed(b"PH1 V 4 124 11 1 0 1 2 36 030405")["expected"])

    def test_fades_and_mid_fade_retarget(self):
        self.update({"A": [[-1, 0, 0, 2], []]})
        first = self.frames(8)
        self.assertTrue(0 < first[0][0] < first[-1][0] < 120)
        self.update({"B": [[0], []]})  # A-to-B handoff at A's turn.
        mix = self.frames(peak_hold._FADE)
        self.assertLess(abs(first[-1][0] - mix[0][0]), 4)
        self.assertTrue(all(r + g > 0 for r, g, _ in mix))
        self.assertEqual(mix[-1], (0, 100, 0))
        self.update({}, "B")
        end = self.frames(peak_hold._FADE)
        self.assertTrue(0 < end[0][1] < 100)
        self.assertEqual(end[-1], (0, 0, 0))

    def test_hold_and_restart_at_peak(self):
        self.update({"A": [[], [0]]})
        self.frames(peak_hold._FADE)
        self.update({"A": [[0], []]})
        arrival = self.frames(self.scene.cycle)
        self.assertLess(arrival[0][0], 120)
        self.assertEqual(arrival[-1], (120, 0, 0))
        self.assertEqual(self.frames(6), [arrival[-1]] * 6)
        self.update({"A": [[], [0]]})
        departure = self.frames(self.scene.cycle)
        self.assertEqual(departure[0], arrival[-1])
        self.assertIn((0, 0, 0), departure)

    def test_interrupted_stop_resumes_in_phase(self):
        self.update({"A": [[], [0]]})
        self.frames(peak_hold._FADE)
        self.update({"A": [[0], []]})
        self.frames(2)
        phase = self.scene.phase[0]
        self.update({"A": [[], [0]]})
        self.frames(1)
        self.assertGreater(phase, 0)
        self.assertEqual(self.scene.phase[0], phase + 1)

    def test_shared_stop_cycles_all_hues_despite_refreshes(self):
        self.update({"A": [[0], []], "B": [[0], []], "C": [[0], []]})
        self.frames(peak_hold._FADE)
        frames = []
        for route in self.colors:
            self.update(dict(self.metro.latest_trains), route)
            frames.extend(self.frames(self.scene.steps))
        for color in self.colors.values():
            self.assertIn(tuple(color), frames)
        self.assertTrue(all(sum(frame) >= 80 for frame in frames))

    def assert_turn(self, frames, route, moving, following):
        full = tuple(self.colors[route])
        end = len(self.scene.dip)
        self.assertEqual(len(frames), self.scene.steps)
        self.assertEqual(frames[0], full)
        self.assertEqual(frames[end], full)
        if moving:
            middle = end // 2
            self.assertEqual(frames[middle], (0, 0, 0))
            self.assertEqual(frames[:middle], frames[end:middle:-1])
            self.assertGreater(sum(frames[1]), sum(frames[middle]))
            self.assertLess(sum(frames[1]), sum(full))
            for color in frames[:end]:
                self.assertTrue(all(not value or channel for value, channel in zip(color, full)))
        else:
            self.assertEqual(frames[:end], [full] * end)
        # Between peaks the channel ratios must sum to one (plus rounding).
        target = self.colors[following]
        for color in frames[end:]:
            total = sum(c / (a or b) for c, a, b in zip(color, full, target) if a or b)
            self.assertAlmostEqual(total, 1, delta=0.015)
        self.assertNotEqual(frames[-1], full)

    def test_each_color_owns_its_pulse(self):
        self.metro._pulse_offsets[0] = 0
        for moving in ("", "A", "B", "AB"):
            for pulsed in (True, False):
                with self.subTest(moving=moving, pulsed=pulsed):
                    self.scene = peak_hold._Scene(self.metro)
                    trains = {r: [[], [0]] if r in moving else [[0], []] for r in "AB"}
                    self.update(trains, pulsed=pulsed)
                    self.frames(peak_hold._FADE, pulsed)
                    for route, following in (("A", "B"), ("B", "A")):
                        frames = self.frames(4, pulsed)
                        self.update(dict(trains), following, pulsed)
                        frames.extend(self.frames(self.scene.steps - 4, pulsed))
                        self.assert_turn(frames, route, pulsed and route in moving, following)
                    self.assertEqual(self.scene.mixed_pulse, pulsed and len(moving) == 1)

    def test_shared_mid_dip_swap_finishes_then_holds(self):
        self.metro._pulse_offsets[0] = 0
        self.update({"A": [[], [0]], "B": [[0], []]})
        self.frames(peak_hold._FADE)
        first = self.frames(4)
        self.update({"A": [[0], []], "B": [[], [0]]})
        first.extend(self.frames(self.scene.steps - 4))
        self.assert_turn(first, "A", True, "B")
        self.assert_turn(self.frames(self.scene.steps), "B", True, "A")
        self.assert_turn(self.frames(self.scene.steps), "A", False, "B")

    def test_shared_to_single_retargets_the_last_frame(self):
        self.update({"A": [[0], []], "B": [[], [0]]})
        self.frames(peak_hold._FADE + self.scene.steps)
        last = self.frames(4)[-1]
        self.update({"A": [[0], []]})
        fade = self.frames(peak_hold._FADE)
        self.assertLess(max(abs(a - b) for a, b in zip(last, fade[0])), 4)
        self.assertEqual(fade[-1], tuple(self.colors["A"]))

    def test_second_turn_changes_color_without_a_snap(self):
        self.metro._pulse_offsets[0] = 0
        self.update({"A": [[0], [0]], "B": [[0], []]})
        last = self.frames(peak_hold._FADE + self.scene.steps + 1)[-1]
        self.assertEqual(last, tuple(self.colors["A"]))
        self.update({"A": [[0], []], "B": [[0], [0]]})
        fade = self.frames(peak_hold._FADE)
        self.assertLess(max(abs(a - b) for a, b in zip(last, fade[0])), 4)
        self.assert_turn(self.frames(self.scene.steps), "A", False, "B")
        self.assertEqual(self.frames(self.scene.steps), [tuple(self.colors["B"])] * self.scene.steps)
        self.assert_turn(self.frames(self.scene.steps), "B", True, "A")

    def test_same_hue_can_hold_and_pulse(self):
        self.update({"A": [[0], [0]]})
        self.frames(peak_hold._FADE)
        self.assertEqual(self.frames(self.scene.steps), [(120, 0, 0)] * self.scene.steps)
        self.assertIn((0, 0, 0), self.frames(self.scene.steps))
        self.assertFalse(self.scene.mixed_pulse)
        self.update({"A": [[0], []]})
        self.assertEqual(self.frames(peak_hold._FADE)[-1], (120, 0, 0))

    def test_solid_mode_and_direct_writes(self):
        self.update({"A": [[], [0]]}, pulsed=False)
        self.frames(peak_hold._FADE, False)
        self.assertEqual(self.frames(10, False), [(120, 0, 0)] * 10)
        self.buf[:3] = b"pop"
        self.strip.write()
        self.assertEqual(self.buf[:3], b"pop")

    def test_unsupported_context_falls_back(self):
        task = Mock(return_value="stock")
        realtime = SimpleNamespace(train_data_loop=task)
        peak_hold.attach(realtime)
        ctx = object()
        self.assertEqual(realtime.train_data_loop(ctx), "stock")
        task.assert_called_once_with(ctx)
