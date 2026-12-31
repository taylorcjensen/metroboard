"""Create a private NYC LittleFS image. Does not open the board or flash anything."""

import argparse
from getpass import getpass
from hashlib import sha256
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile

from tools.local_atlas import DEFAULT, ROOT, load

MODULES = ("__init__", "arrival", "art", "atlas", "broker", "city", "core", "degrees", "disruptions",
           "fetch", "gtfs", "heatmap", "journey", "leave", "lights", "panel", "portable", "quiet",
           "runtime", "spotlight", "wave")
NATIVE = ("c3", "c3_gtfs")
# Amazon Root CA 1. Verify the chain, date and hostname on each TLS connection.
CA = "8ecde6884f3d87b1125ba31ac3fcb13d7016de7f57cc904fe1cb97c6ae98196e"
GEOMETRY = dict(block_size=4096, block_count=512, read_size=32, prog_size=32,
                cache_size=128, disk_version=0x00020001)


def root_der():
    for cert in ssl.create_default_context().get_ca_certs(binary_form=True):
        if sha256(cert).hexdigest() == CA:
            return cert
    raise SystemExit("Amazon Root CA 1 is missing from the local trust store")


def compile_files(cross):
    version = subprocess.check_output([cross, "--version"], stderr=subprocess.STDOUT)
    if not version.startswith(b"MicroPython v1.25.0 "):
        raise SystemExit("Use mpy-cross from MicroPython v1.25.0")
    files = {"main.py": (ROOT / "device/standalone.py").read_bytes(),
             "boot.py": b"# NYC display. Boot logic is in main.py.\n"}
    with tempfile.TemporaryDirectory() as tmp:
        for module in MODULES + NATIVE:
            source = "metro/" + module + ".py"
            dest = Path(tmp) / (module + ".mpy")
            target = ["-march=rv32imc"] if module in NATIVE else []
            subprocess.run([cross, *target, "-O3", "-msmall-int-bits=31", "-s", source,
                            "-o", dest, ROOT / source], check=True)
            module_data = dest.read_bytes()
            header = b"M\x06\x2f\x1f" if target else b"M\x06\x00\x1f"
            if module_data[:4] != header:
                raise SystemExit("Wrong MicroPython version or architecture: " + module)
            files["metro/" + dest.name] = module_data
    return files


def provision(home):
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("Provision from an interactive local terminal only")
    ssid = getpass("Wi-Fi SSID (hidden): ")
    password = getpass("Wi-Fi password (hidden): ")
    if not (1 <= len(ssid.encode()) <= 32 and 8 <= len(password.encode()) <= 63):
        raise SystemExit("Use a 1–32 byte SSID and an 8–63 byte WPA passphrase")
    cfg = dict(home=home, ssid=ssid, password=password)
    host = input("Trusted LAN MQTT host (blank to disable): ").strip()
    if host:
        print("MQTT 3.1.1, plaintext LAN only. Use a dedicated account.")
        port = int(input("Port [1883]: ") or 1883)
        name = input("Unique device ID [metroboard_nyc]: ").strip() or "metroboard_nyc"
        if (not 1 <= port <= 65535 or len(host) > 253 or len(name) > 48 or
                not name.isascii() or not all(c.isalnum() or c in "-_" for c in name)):
            raise SystemExit("Invalid MQTT host, port or ID")
        mqtt = dict(host=host, port=port, id=name)
        user = getpass("MQTT username (hidden; blank for anonymous): ")
        if user:
            mqtt.update(username=user, password=getpass("MQTT password (hidden): "))
        cfg["mqtt"] = mqtt
    return json.dumps(cfg).encode()


def origin_options(panel):
    # Keep one quoted option per line so MQTT discovery can stream from flash.
    stops = [s for led in panel["leds"] for s in led["stops"]]
    labels = ["Random"] + [
        "%s %s (%s)" % (s["id"], s["name"], s["routes"])
        for s in sorted(stops, key=lambda s: (s["name"], s["id"]))]
    return json.dumps(labels, indent=0, ensure_ascii=False).encode()


def image(files):
    from littlefs import LittleFS, UserContext
    fs = LittleFS(**GEOMETRY)
    fs.mkdir("metro")
    for key, value in files.items():
        with fs.open(key, "wb") as f:
            f.write(value)
    fs.unmount()
    data = bytes(fs.context.buffer)
    # Use a separate context and never silently format on failure here.
    check = LittleFS(context=UserContext(buffer=bytearray(data)), mount=False, **GEOMETRY)
    check.mount()
    for key, value in files.items():
        with check.open(key, "rb") as f:
            if f.read() != value:
                raise RuntimeError("verification failed: " + key)
    check.unmount()
    return data


def main(args):
    os.umask(0o077)
    atlas, blob, panel = load(args.atlas)
    if atlas.find(args.home) < 0 or len(args.home) != 3:
        raise SystemExit("Use a three-character parent stop ID from station-leds.csv")
    if args.origin != "Random" and (len(args.origin) != 3 or atlas.find(args.origin) < 0):
        raise SystemExit("Use a parent stop ID or Random for --origin")
    files = compile_files(args.mpy_cross)
    files["origins.json"] = origin_options(panel)
    files["nyc.json"] = json.dumps({"origin": args.origin}).encode()
    files["stations.dat"] = bytes(blob)
    files["mta.der"] = root_der()
    if args.provision:
        files["local.json"] = provision(args.home)
        # Never stage secrets in a checkout, even in ignored artifacts.
        base = Path.home() / ("Library/Application Support" if sys.platform == "darwin"
                              else ".local/share") / "Metroboard/Images.noindex"
        if base.resolve().is_relative_to(ROOT):
            raise SystemExit("Private image directory must be outside this repository")
    else:
        base = ROOT / "artifacts/standalone"
    result = image(files)
    base.mkdir(parents=True, exist_ok=True)
    dest = Path(tempfile.mkdtemp(prefix="nyc-", dir=base))
    target = dest / "vfs.bin"
    target.write_bytes(result)
    digest = sha256(result).hexdigest()
    if sha256(target.read_bytes()).hexdigest() != digest:
        raise SystemExit("Image readback failed")
    (dest / "SHA256SUMS").write_text(digest + "  vfs.bin\n")
    print("PRIVATE credentialed image" if args.provision else "Offline bench image (no credentials)")
    print(target)
    print(len(result), "bytes;", len(files), "files;", digest)
    print("Application filesystem only. Nothing flashed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mpy-cross", default="mpy-cross")
    parser.add_argument("--atlas", type=Path, default=DEFAULT)
    parser.add_argument("--provision", action="store_true", help="prompt for private device settings")
    parser.add_argument("--home", default="225", help="home stop for a provisioned device")
    parser.add_argument("--origin", default="301", help="startup parent stop ID or Random")
    main(parser.parse_args())
