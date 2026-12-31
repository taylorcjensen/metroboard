# Metroboard maintainer guide

[Project overview](../README.md) · [Standalone display guide](../STANDALONE.md) · [Peak Hold](peak-hold.md)

**Start with the symptom, not the hardware.** For a report about one moving dot, reproduce it with a fixed input and a clock first. For a board that stopped responding, start with [diagnostics](diagnostics.md). A new image is not a diagnostic tool.

On the commissioning workstation, also read `artifacts/standalone/MAINTENANCE.md` if present. It is an ignored, private companion with the actual bench commands, device records, automation context and recovery history. It is not part of a clone. Do not infer the installed version from Git.

## Find the change

Paths are relative to the repository root. Unqualified module names in this table are in [`metro/`](../metro/). Test names are in [`tests/`](../tests/).

| Change or symptom | Read first | Focused checks |
| --- | --- | --- |
| Missing train, wrong stop, stale map or extra requests | [Feed path](architecture.md), `fetch.py`, `gtfs.py`, `c3_gtfs.py`, `core.py` | `test_gtfs.py`, `test_c3_gtfs.py`, `test_standalone.py` |
| Pulse, shared turns, station fades or brightness | [Renderer](rendering.md), `metro/lights.py`, `portable.py`, `c3.py`, `panel.py` | `test_lights.py`, `test_handoff.py`, `test_c3.py` |
| Organic, Arrival, Quiet or Spotlight | [Motion](../STANDALONE.md#motion), `metro/arrival.py`, `quiet.py`, `spotlight.py`, train loops | `test_organic.py`, `test_arrival.py`, `test_quiet.py`, `test_spotlight.py` |
| Wrong station, wave or map route | [Atlas](atlas.md), `tools/local_atlas.py`, `tools/network.py`, `metro/atlas.py`, `metro/wave.py` | `test_calibrate.py`, `test_wave.py`, `test_degrees.py`, `test_journey.py` |
| Alerts, Leave by or My Train | [Prediction and overlay rules](architecture.md#selection-scenes-and-overlays), `metro/disruptions.py`, `metro/leave.py` | `test_disruptions.py`, `test_leave.py`, `test_my_train.py` |
| Effect, saved list or scene change | `metro/core.py`, `lights.py`, `art.py`, `city.py`, `heatmap.py`, `degrees.py`, `journey.py` | `test_modes.py`, corresponding scene tests, `test_lights.py` |
| Browser controls, photo or trip inspector | [Local API](#inspect-the-simulator), [`tools/simulate.py`](../tools/simulate.py), [`web/`](../web/) | Demo for controls; replay for recorded reports |
| Broker pairing, state, or rejected command | [MQTT reference](mqtt.md), [`metro/broker.py`](../metro/broker.py), `Control.change` | `test_broker.py`, `test_modes.py`, relevant feature test |
| Boot, GPIO, memory, frame stalls or packaging | [C3 runbook](device.md), [diagnostics](diagnostics.md), `device/standalone.py`, `metro/runtime.py`, `metro/panel.py`, `tools/build_standalone.py` | `test_standalone.py`, `test_c3.py`, compiled bench and physical checks as applicable |
| Original app loader, slots or PH1 trace | [Peak Hold](peak-hold.md), `device/peak_hold.py`, `device/train_trace.py` | `test_prepare_firmware.py`, `test_peak_hold.py` |

## Run the tests

Use a little-endian host with Python 3.13. Run the commands from the repository root. The default suite uses the standard library, synthetic inputs and local sockets. No board, private firmware, live MTA traffic, real broker or Home Assistant instance is required.

```sh
# One behavior. Use discovery so tests can import their neighboring fixtures.
python3 -m unittest discover -s tests -p 'test_handoff.py' -v

# The same boundary check and suite as CI.
.githooks/pre-commit
python3 -m unittest discover -s tests -v
```

If the system Python is not 3.13 and you use `uv`, substitute `uv run --no-project --python 3.13 python` for `python3`. The [CI workflow](../.github/workflows/ci.yml) runs on pushes and pull requests. The [pre-commit hook](../.githooks/pre-commit) checks the **index**. It does not scan document contents, untracked files or ignored data for secrets.

### Private data checks

Supply an [atlas and captures](atlas.md). Do not commit them to make optional tests pass.

```sh
# Compare every origin with the independent routing calculation.
NYC_ATLAS=artifacts/standalone/atlas \
  python3 -m unittest discover -s tests -p 'test_wave.py' -v

# Include the official protobuf comparison and private feed, route and prediction checks.
GTFS_CAPTURES=artifacts/standalone/probe NYC_ATLAS=artifacts/standalone/atlas \
  uv run --no-project --python 3.13 --exclude-newer 7d \
  --with gtfs-realtime-bindings==3.0.0 python -B -m unittest discover -s tests -v
```

| What passed | What this establishes | What it does not establish |
| --- | --- | --- |
| Synthetic suite | Behavior for controlled cases, including timing, truncation and expiry | That the current feed layout or map matches those cases |
| Optional capture and atlas tests | Agreement on the supplied data, packed projections and routing | Current MTA service or an optical match to the faceplate |
| CPython C3 tests | Logic and checked buffer indices with substituted Viper operations | Native execution, memory use, integer behavior on the chip or physical timing |
| Compiled Unix MicroPython check | The tested modules run in that interpreter | That C3 Wi-Fi, TLS, MQTT and the strip driver can coexist |
| Image readback | The files or flash bytes match the plan | That the application boots, stays healthy, or produces the expected light |

Look at the skip reasons, not a fixed historical test count. A missing optional input can turn a comparison into a skip.

## Inspect the simulator

Use the [demo instructions](../STANDALONE.md#try-the-simulator) for the UI. For a reproducible local example, start `python3 -m tools.simulate --demo` and leave it running. Use a second terminal:

```sh
base=http://127.0.0.1:8765
curl -fsS "$base/api/frame" -o /dev/null
curl -fsS -H 'Content-Type: application/json' \
  -d '{"field":"effect","value":"Normal (Trains)"}' "$base/api/control" -o /dev/null
curl -fsS "$base/api/state" | python3 -c '
import json, sys
s = json.load(sys.stdin)
print(s["mode"], s["values"]["effect"])
for t in s["trains"]:
    if t["stop"].startswith("A15"):
        print(t["route"], t["stop"], t["moving"])
'
```

With the default filters, expect `demo Normal (Trains)`, `A A15N False` and `D A15S True`. If another tab changed the controls, restart the demo. Stop it with `Ctrl+C`.

| Request | Meaning |
| --- | --- |
| `GET /api/map` | Private photo geometry, LED-to-stop metadata, service lists, rail and control options. |
| `GET /api/frame` | Packed preview RGB, three bytes per front LED in LED order. The first request starts the animation and, in live mode, polling. A state request alone does not. |
| `GET /api/state` | Controls, revision, mode, visible reports, per-feed status and feature details. Demo has synthetic trains and no live feed rows. Power off returns a reduced state. |
| `POST /api/control` | Exactly `field` and `value` in JSON. Use booleans for switches and integers for brightness and seconds. A valid command returns updated state. An invalid request gives HTTP 400. |

The server binds only to loopback. It checks the host, origin, content type and request size. Use the matching port and `application/json`, with bodies no larger than 512 bytes. Do not expose it through a public tunnel. The browser API is not MQTT. For example, browser power is a boolean; the [MQTT payload](mqtt.md#command-reference) is `ON` or `OFF`.

## Add or change a feature

### A new control

1. Define its exact name, type and default in [`Control`](../metro/core.py). Validate it in `change`. Keep invalid input from changing other settings. Check which controls depend on the atlas.
2. Decide whether it survives power off, wake and reboot. Check `saved`, [`runtime.restore`](../metro/runtime.py), and the order of related settings. An effect selection is intentionally transient.
3. If the browser needs it, expose options or state in [`tools/simulate.py`](../tools/simulate.py). Update [HTML](../web/index.html), [JavaScript](../web/board.js) and [CSS](../web/board.css) as needed. Restart the simulator after editing these files. It reads the assets at startup.
4. If the board exposes it to Home Assistant, update the field list, discovery, command validation and state serialization in [`broker.py`](../metro/broker.py). Preserve the unique ID and payload spelling for existing entities. Only change [`panel.py`](../metro/panel.py) if a physical control must change.
5. Check the default, a valid change, invalid input, restore and interaction with other controls. Update the user guide and payload table with any changed labels.

### A new effect or mode

1. Identify what drives it: static geometry, the directed network, fresh reports, predictions or historical activity. Reuse existing snapshots. Do not add a parallel poller.
2. For an effect, register the label in `OPTIONS`. Use `DURATIONS` for a one-shot or the scene lifecycle for a loop. Check interruption, power-off behavior and the wave destination. For a motion mode, check both train implementations and the rear motion grouping.
3. Keep optional allocations out of the per-frame path. Release unused modes in `runtime._release_modes`. Check that an in-flight response still owns what it needs.
4. If you add a device module, add it to `MODULES` or `NATIVE` in [`tools/build_standalone.py`](../tools/build_standalone.py). The build uses an explicit list. A working desktop import does not put a file in the image.
5. Run the relevant checks above. If the change affects the device, review the [C3 memory constraints](device.md#memory-and-timing) before a hardware trial.

## Hand off the work

Record the source revision, private input set, commands, results, skips and unresolved limits. Keep any image digests, board-specific logs and recovery locations in the private work record. State whether the change was source-only, simulated, packaged, installed or observed on hardware. A Git commit is not a device release.
