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


class GraceTest(unittest.TestCase):
    def setUp(self):
        self.buf = bytearray(6)
        self.parent = SimpleNamespace(write=Mock(), get_buffer=lambda: self.buf)
        self.metro = SimpleNamespace(parent=self.parent, _pulse_grace={}, _trains_dirty=False,
                                     adopt_trains=Mock(), _route_color=lambda route: (11, 7, 3))
        self.event = Mock()
        self.event.is_set.return_value = True
        self.grace = peak_hold._Grace(self.metro, self.event)

    def test_independent_peaks_after_turn(self):
        for led in (0, 1):
            self.grace[led] = "A"
        self.buf[:] = bytes([7, 11, 3, 7, 10, 3])  # GRB; only the first is full.
        self.grace.commit()
        self.assertEqual(len(self.grace), 2)  # No route turn yet.
        for led in (0, 1):
            self.grace.pop(led)
        self.grace.commit()
        self.assertEqual(dict(self.grace.items()), {1: "A"})
        self.buf[4] = 11
        self.event.is_set.return_value = False
        self.grace.commit()
        self.assertTrue(self.grace)
        self.event.is_set.return_value = True
        self.grace.commit()
        self.assertFalse(self.grace)
        self.assertEqual(self.parent.write.call_count, 4)

    def test_early_turn_excludes_a_shared_mover(self):
        pair = [[0, 1], []]
        self.metro.latest_trains = {"A": pair, "B": [[], [1]]}
        self.metro.count = 2
        self.metro._old = {"A": pair}
        self.metro._pulse_prev = {"A": [0, 1]}
        self.grace.clear()
        self.assertEqual(self.grace.finishing, {0: "A"})
        self.grace.adopt_trains({"A": [[], [0]]})
        self.assertFalse(self.grace)
        self.assertFalse(self.grace.finishing)
