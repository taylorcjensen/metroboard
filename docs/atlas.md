# Station calibration and replay

[Maintainer guide](README.md) · [Simulator](../STANDALONE.md#try-the-simulator) · [Image builder](device.md#build-an-application-filesystem)

The **atlas** connects three different things: the order of LEDs on the wire, the points on a photo and the MTA stops on the printed map. Optical calibration supplies the first relationship. It cannot identify the station name, service or legal transfers. If the existing atlas fits the board, use it. You do not need to interrupt the board to edit the renderer.

## Required inputs

The repository does not contain a board photo, MTA snapshots, vendor firmware or a station map. The standalone build does not read `firmware/`. Keep these local inputs together under the ignored `artifacts/standalone/atlas/` directory, or supply their directory with `--atlas`:

| File | Required contents |
| --- | --- |
| `gtfs-to-led.json` | `reference.width`, `reference.height`, `leds` with `led` and `xy_px` pairs, and `stop_to_led` indexed by parent and platform ID |
| `station-leds.csv` | `led,parent_stop_id,stop_name,daytime_routes,borough,line` with one row per parent stop |
| `services.json` | Array of `[route_id, ordered_parent_stop_ids, frequency]` rows. Include each directed trip pattern, not just a list of stops on each line. |
| `transfers.txt` | Parent-stop transfer rules from the matching [MTA subway GTFS schedule](https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip). Use the original CSV header. |
| `board-photo.png` | Simulator only. The coordinate system must match the reference image. |

The loader checks 464 LEDs, 496 parent stops and both platforms for each parent. It checks each lookup against the compact `stations.dat` file. A fresh clone can run the synthetic tests without these files, but it cannot simulate this board or build an image without the calibration.

Keep IDs as strings. Do not strip leading zeros, change case or substitute a station name. The `N` and `S` keys refer to the same physical LED as the parent. For example, `A15N` and `A15S` both refer to `A15`. Different parents may also share an LED. Do **not** collapse their keys into a single station.

### Validate a local directory

Use Python 3.13 on a little-endian host. Run this from the repository root. Change only `NYC_ATLAS` to check a new directory.

```sh
NYC_ATLAS=artifacts/standalone/atlas python3 - <<'PY'
import os
from tools.local_atlas import load
atlas, data, panel = load(os.environ["NYC_ATLAS"])
print("format", bytes(data[:4]), "LEDs", atlas.size, "parents", atlas.count)
for key in ("A15", "A15N", "A15S", "G22", "719", "S09"):
    index = atlas.find(key)
    if index < 0:
        raise SystemExit("missing " + key)
    print(key, "parent", atlas.parent(index), "LED", atlas.led(index))
PY
```

Expect `NYC2`, 464 LEDs and 496 parents. The A15 entries must agree. `G22` and `719` share an LED but retain different parents. This checks the input tables, not the alignment of the photo. For alignment, inspect the simulator at the corners, shared stops and the ends of branches.

| Error | First check |
| --- | --- |
| `expected each NYC LED exactly once` | Sort the zero-based `led` values. Find gaps or duplicates. |
| `incomplete NYC stop list` or `split platforms` | Check the parent and both platform keys against the same schedule. |
| `station table mismatch` or `station name table incomplete` | Compare the CSV with `stop_to_led`. Check that every dot has at least one parent. |
| `bad network`, `bad ride stop` or `bad transfer` | Check service patterns, direction, palette coverage and parent indices. Do not invent a ride to fill a missing dot. |
| Markers are offset only in the browser | Check the image crop and dimensions against `reference` and `xy_px`. Do not change the strip indices to fix a photo. |

## Reconstruct a missing calibration

Use this procedure only for an identified, compatible NYC board with independent recovery access. It is **not** an ordinary simulator step.

1. Preserve the original input files and their checksums outside the new work directory. For a new physical capture, confirm permission to interrupt the application and drive the entire panel. Check [power and USB safety](device.md#before-a-hardware-change).
2. Secure the camera and frame the entire faceplate, including the last Staten Island stops. Start recording before the blue marker. Keep exposure, focus and position stable. Avoid reflections and clipped red and green channels.
3. Read [`tools/calibrate.py`](../tools/calibrate.py) before connecting. It uses `pyserial` and the MicroPython raw REPL at 115200. Its USB vendor/product check does **not** identify a unique board. Close other serial clients. If the application does not give an interrupt prompt, stop. Do not assume that another port or a flash operation is the fix.
4. Only for an authorized capture, replace `PORT` with the confirmed port and run `python3 -m tools.calibrate --nyc-port PORT`. The tool sends [`device/calibrate.py`](../device/calibrate.py) to RAM. It does not install a file. The sequence resets the board when it finishes. If interrupted, a power cycle may be necessary.
5. Confirm the `CAL1` markers in order: `START`, `DARK`, `RED`, `GREEN`, patterns `0` through `27`, `END`, `CLEAR`, `DONE`. Capture a second independent pass for comparison. A serial sequence without camera frames cannot recover LED positions.
6. For each light, sample the center of each stable frame. Compare green minus red in each pattern with the inverse pattern that follows it. Match the 14 bits to `device.calibrate.word(led)` for indices 0 through 463. Check for duplicate codes, missing centers and disagreement between passes. Record inferred positions separately. Do not treat a filled table as proof that every light was observed.
7. Match the indexed faceplate to the [MTA stations table](https://data.ny.gov/resource/39hk-dx4f.csv) and the matching GTFS `stops.txt`. Assign every parent once. Preserve multiple parents at shared LEDs. Register the centers to the reference photo, with the origin at top left, x to the right and y down.
8. Group the static trip stop sequences by trip, ordered by stop sequence. Map each platform to its parent. Count identical ordered patterns per route for `services.json`. Preserve direction and branches. Use `transfers.txt` from the same schedule.
9. Validate the directory before replacing any existing input. Run the [routing checks](README.md#run-the-tests) and compare the new simulator map with the indexed faceplate.

The tracked capture tool emits patterns. It does **not** process video, assign labels or fetch data. The photo, optical analysis scripts and source data for a particular board are private inputs, not a portable installer. Keep new calibration work separate from the last known-good set.

## Routing is not LED adjacency

- [`tools/local_atlas.py`](../tools/local_atlas.py) builds the compact `NYC2` file in memory. It stores scaled coordinates, sorted three-byte parent keys and little-endian LED indices, art paths, primary hues, directed rides and walks. [`metro/atlas.py`](../metro/atlas.py) reads it back and validates the ranges. On the C3, `compact` reads windows from flash instead of holding every route in memory.
- [`tools/network.py`](../tools/network.py) removes redundant contiguous patterns on the same route. It does not concatenate branches. It rejects duplicate transfer rules and route- or trip-specific overrides. Type 3 prohibits a connection. The ferry links join `142` and `R27` to `S31` in both directions, subject to explicit rules.
- [`metro/wave.py`](../metro/wave.py) can ride forward on a pattern. Boarding a different pattern requires a permitted link, not merely reaching another stop on the same LED. The wave keeps only the through local Staten Island patterns. Journey and Six Degrees can use express patterns. The wave times are visual delays, not trip durations.
- After changing the network, check an island origin, a mainland origin, both parents of a shared LED and each branch. Use the private every-origin test in [`test_wave.py`](../tests/test_wave.py). Confirm the simulator and the intended image use the same atlas. A code-only field update can preserve an older embedded map.

## Replay a capture

For replay, put `irt.pb`, `ace.pb`, `bdfm.pb`, `g.pb`, `jz.pb`, `nqrw.pb`, `l.pb` and `si.pb` in the replay directory. Use uncompressed v2 response bodies from one sweep.

```sh
python3 -m tools.simulate --replay artifacts/standalone/probe --once
python3 -m tools.simulate --replay artifacts/standalone/probe
```

The first command prints the feed summary and exits. Check all eight feed IDs, ages, errors and unplaced counts. The second runs the local UI. Feed time is frozen; animation time still advances. A mixed-age capture can already contain stale feeds relative to its newest header. Replay does not include the alerts feed. It also cannot reproduce a transition between two successive snapshots by itself. Use [the handoff tests](rendering.md#check-a-change) for that.
