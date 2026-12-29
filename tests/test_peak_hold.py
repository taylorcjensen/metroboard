import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from device import peak_hold
from tools import build_peak_hold as builder
from tools.prepare_firmware import InputError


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
