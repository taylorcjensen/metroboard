import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from tools.prepare_firmware import InputError, inspect, prepare


class FirmwareTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "firmware"
        self.archive = Path(tmp.name) / "sample.zip"
        self.files = {
            "boot.py": b"raise AssertionError",
            "main.py": b"raise AssertionError",
            "base_app/app_main.py": b"raise AssertionError",
            "base_app/version.json": b'{"version":"0.0.1"}',
            "updated_app/app_main.mpy": b"synthetic bytecode",
            "updated_app/version.json": b'{"version":"0.0.2"}',
        }

    def prepare(self):
        with ZipFile(self.archive, "w") as z:
            for path, data in self.files.items():
                z.writestr(path, data)
        return prepare(self.archive, self.root)

    def test_source_and_bytecode(self):
        self.files["updated_app/lighting.mpy"] = b"synthetic module"
        self.files["linemaps.json"] = b"{}"
        expected = ["base_app: 0.0.1 (app_main.py)", "updated_app: 0.0.2 (app_main.mpy)"]
        self.assertEqual(self.prepare(), expected)
        self.assertEqual(inspect(self.root), expected)
        for name, data in self.files.items():
            self.assertEqual((self.root / name).read_bytes(), data)

    def test_only_selected_files_stay_in_the_workspace(self):
        allowed = set(self.files)
        for name in ("config.json", "device_secret.json", "updated_app/state.json",
                     "base_app/../../outside.py", r"base_app/..\outside.py", "unknown.py"):
            self.files[name] = b"private"
        self.prepare()
        copied = {p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(copied, allowed)
        self.assertFalse((self.root / "outside.py").exists())

    def test_no_overwrite(self):
        self.root.mkdir()
        existing = self.root / "main.py"
        existing.write_bytes(b"keep")
        with self.assertRaises(InputError):
            self.prepare()
        self.assertEqual(existing.read_bytes(), b"keep")

    def test_invalid_metadata_is_not_copied_or_reported(self):
        self.files["updated_app/version.json"] = b'{"version":"private"}'
        with self.assertRaises(InputError) as error:
            self.prepare()
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(list(self.root.iterdir()), [])
