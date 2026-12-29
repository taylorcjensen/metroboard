"""Read the owner's private photo calibration; build one shared lookup for both targets."""
import csv
import io
import json
import struct
from pathlib import Path

from metro.atlas import Atlas
from tools.network import network_data

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "artifacts/standalone/atlas"


def _paths(services, lookup):
    # One representative service pattern per route, then fill unserved branches.
    ranked = sorted(services, key=lambda row: -row[2])
    taken, covered, paths = set(), set(), []
    for fill in (False, True):
        for route, stops, _ in ranked:
            path = [lookup[s] for s in stops]
            if (not fill and route in taken) or (fill and covered.issuperset(path)):
                continue
            taken.add(route)
            covered.update(path)
            paths.append(path)
    return paths


def load(folder=DEFAULT):
    folder = Path(folder)
    raw = json.loads((folder / "gtfs-to-led.json").read_text())
    width, height = (raw["reference"][k] for k in ("width", "height"))
    lookup = raw["stop_to_led"]
    keys = sorted(s for s in lookup if len(s) == 3)
    spots = sorted(raw["leds"], key=lambda row: row["led"])
    if [row["led"] for row in spots] != list(range(464)):
        raise ValueError("expected each NYC LED exactly once")
    if len(keys) != 496 or len(lookup) != len(keys) * 3:
        raise ValueError("incomplete NYC stop list")
    services = json.loads((folder / "services.json").read_text())
    paths = _paths(services, lookup)
    out = bytearray(struct.pack("<4sHHH", b"NYC2", len(spots), len(keys), len(paths)))
    for row in spots:
        for pos, total in zip(row["xy_px"], (width, height)):
            out.append(round(pos * 255 / total))
    for key in keys:
        if not (lookup[key] == lookup[key + "N"] == lookup[key + "S"]):
            raise ValueError("split platforms: " + key)
        out.extend(struct.pack("<3sH", key.encode("ascii"), lookup[key]))
    for path in paths:
        out.extend(struct.pack("<H%dH" % len(path), len(path), *path))
    out.extend(network_data(folder, keys, services))
    atlas = Atlas(io.BytesIO(out))
    for stop, led in lookup.items():
        i = atlas.find(stop)
        if i < 0 or atlas.led(i) != led:
            raise ValueError("lookup mismatch: " + stop)
    leds = [{"led": i, "xy": row["xy_px"], "stops": []} for i, row in enumerate(spots)]
    seen = set()
    with (folder / "station-leds.csv").open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key = row["parent_stop_id"]
            if key in seen or int(row["led"]) != lookup[key]:
                raise ValueError("station table mismatch: " + key)
            seen.add(key)
            leds[lookup[key]]["stops"].append(dict(id=key, name=row["stop_name"],
                routes=row["daytime_routes"], borough=row["borough"], line=row["line"]))
    if seen != set(keys) or not all(led["stops"] for led in leds):
        raise ValueError("station name table incomplete")
    return atlas, out, dict(width=width, height=height, leds=leds)
