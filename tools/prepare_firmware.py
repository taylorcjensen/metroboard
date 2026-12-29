"""Copy or inspect local Metroboard application files. Never import board code."""

import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"
SLOTS = ("base_app", "updated_app", "fallback_app")
STARTUP = ("boot.py", "main.py")
MAPS = ("linemaps.json", "colormaps.json", "leakgroups.json")


class InputError(Exception):
    """An input problem that is safe to describe without printing private data."""


def wanted(name):
    if name in STARTUP + MAPS:
        return True
    slot, _, file = name.partition("/")
    return slot in SLOTS and (
        file == "version.json" or re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*\.m?py", file)
    )


def inspect(root):
    if not all((root / name).is_file() for name in STARTUP):
        raise InputError("Expected boot.py and main.py at the filesystem root.")
    lines = []
    for slot in SLOTS:
        folder = root / slot
        if not folder.is_dir():
            continue
        entries = [f for f in ("app_main.py", "app_main.mpy") if (folder / f).is_file()]
        if len(entries) != 1:
            raise InputError(f"Expected one app_main.py or app_main.mpy in {slot}.")
        try:
            version = json.loads((folder / "version.json").read_bytes())["version"]
        except (OSError, ValueError, TypeError, KeyError):
            raise InputError(f"Missing or invalid {slot}/version.json.") from None
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise InputError(f"Unexpected version format in {slot}.")
        lines.append(f"{slot}: {version} ({entries[0]})")
    if not lines:
        raise InputError("No application directory found.")
    return lines


def prepare(archive, root):
    if root.is_symlink() or (root.exists() and any(root.iterdir())):
        raise InputError("Use an empty firmware/ directory. Existing files were not changed.")
    root.mkdir(mode=0o700, exist_ok=True)
    # Stage inside the ignored directory. Never extract the entire private backup.
    with TemporaryDirectory(dir=root) as tmp, ZipFile(archive) as source:
        stage = Path(tmp)
        for member in source.infolist():
            if not wanted(member.filename):
                continue
            dest = stage / member.filename
            dest.parent.mkdir(exist_ok=True)
            with dest.open("xb") as out:
                out.write(source.read(member))
        lines = inspect(stage)
        for path in stage.iterdir():
            path.rename(root / path.name)
        return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path, help="filesystem ZIP; omit to inspect firmware/")
    args = parser.parse_args()
    try:
        lines = prepare(args.archive, FIRMWARE) if args.archive else inspect(FIRMWARE)
    except InputError as exc:
        parser.error(str(exc))
    except (OSError, BadZipFile, RuntimeError):
        parser.error("Cannot read the filesystem ZIP or access firmware/. Check the input and permissions.")
    print(*lines, sep="\n")


if __name__ == "__main__":
    main()
