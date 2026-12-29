"""Build a private two-file overlay. Do not execute or replace the board files."""

import ast
import hashlib
import sys
from pathlib import Path
from tempfile import mkdtemp

from device import peak_hold
from tools.prepare_firmware import FIRMWARE, InputError

LOADER_SHA256 = "e0034e361f0bc94aaac30e1c44d9f0cf9fd2f3465532ca2457b9c859aa159031"
HOOK = """        if app_dir in ("updated_app", "base_app"):
            try:
                import mb_peak_hold
                mb_peak_hold.install(app_dir)
            except Exception:
                pass
"""


def patch(loader):
    if hashlib.sha256(loader).hexdigest() != LOADER_SHA256:
        raise InputError("Unknown main.py. Start with the original NYC loader.")
    imports = [node for node in ast.walk(ast.parse(loader))
               if isinstance(node, ast.ImportFrom) and node.module == "app_main"]
    if len(imports) != 1 or imports[0].col_offset != 8:
        raise InputError("No unique startup hook in main.py.")
    lines = loader.splitlines(keepends=True)
    lines.insert(imports[0].end_lineno, HOOK.encode())
    result = b"".join(lines)
    ast.parse(result)
    return result


def build(root):
    if root.is_symlink():
        raise InputError("Use a local firmware/ directory, not a symlink.")
    loader = patch((root / "main.py").read_bytes())
    if not any(peak_hold.compatible(str(root / slot)) for slot in ("updated_app", "base_app")):
        raise InputError("No supported NYC 1.0.0 application in updated_app/ or base_app/.")
    module = Path(peak_hold.__file__).read_bytes()
    # Keep every build separate from the originals and previous builds.
    out = Path(mkdtemp(prefix="peak-hold-", dir=root))
    (out / "mb_peak_hold.py").write_bytes(module)
    (out / "main.py").write_bytes(loader)
    return out


def main():
    try:
        out = build(FIRMWARE)
    except InputError as exc:
        sys.exit(str(exc))
    except OSError:
        sys.exit("Cannot read or write firmware/. Check the files and permissions.")
    print(f"Private overlay: {out}\nNo device accessed. Do not share the generated main.py.")


if __name__ == "__main__":
    main()
