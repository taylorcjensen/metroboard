# Metroboard

[![CI](https://github.com/taylorcjensen/metroboard/actions/workflows/ci.yml/badge.svg)](https://github.com/taylorcjensen/metroboard/actions/workflows/ci.yml)

This project has two independent ways to customize a New York City Metroboard. **Choose one.** Both supply a startup file. Neither build tool connects to the board or writes flash.

| I want to… | Use | What I need |
| --- | --- | --- |
| Run live MTA feeds, follow trains, change the animations or use Home Assistant | [Standalone NYC](STANDALONE.md) | A private NYC station calibration. The board runs a replacement LittleFS filesystem on MicroPython. |
| Keep the original data source and change only the train animation | [Peak Hold](docs/peak-hold.md) | The original loader and a supported NYC 1.0.0 application from the board. |
| Read or change the code without a board | [Development guide](docs/README.md) | Python 3.13 for the synthetic checks. No private files required. |

## First run

From the repository root, use Python 3.13. If you already have Git hooks, integrate the check instead of replacing your hook path.

```sh
git config --local core.hooksPath .githooks
.githooks/pre-commit
python3 -m unittest discover -s tests -v
```

The default tests use synthetic inputs. Checks that need private captures or calibration will skip. CI runs the boundary check and tests on pushes and pull requests. If your system Python is not 3.13, see the [alternative commands using `uv`](docs/README.md#run-the-tests).

If you have the [private atlas and photo](docs/atlas.md#required-inputs), start a local demo:

```sh
python3 -m tools.simulate --demo
```

Open <http://127.0.0.1:8765/>. Select **Trains** and search for `A15` to see two colors share one LED. The demo uses no live data. The browser controls the simulator only.

## Documentation

| Task | Guide |
| --- | --- |
| Use the controls, wave, effects, Leave by or My Train | [Standalone display guide](STANDALONE.md) |
| Decide what to edit and which checks to run | [Maintainer guide](docs/README.md) |
| Trace a train from an HTTPS response to a frame | [Architecture and feed rules](docs/architecture.md) |
| Change Pulse, shared colors, fades or brightness | [Rendering and LED output](docs/rendering.md) |
| Fix a station, prepare a map or replay captured trains | [Calibration and replay](docs/atlas.md) |
| Build a filesystem or plan a hardware update | [ESP32-C3 build and installation](docs/device.md) |
| Read USB diagnostics, investigate a fault or recover a board | [Troubleshooting and recovery](docs/diagnostics.md) |
| Pair Home Assistant or find a command payload | [MQTT reference](docs/mqtt.md) |
| Prepare the original application, build the overlay or trace a missing color | [Peak Hold](docs/peak-hold.md) |

## Keep private files private

- `firmware/` is for the original application inputs and generated overlays. `artifacts/` is for private calibration, captures, bench images and work records. `private/` is reserved for local device records. Git ignores all three directories. A fresh clone has none of them.
- Keep an independent backup **outside** the checkout. `git clean -fdx` can erase ignored files. If you keep device files in `private/`, restrict access to your account. An image can contain plaintext Wi-Fi and broker credentials. Never attach a backup, private image, board photo or raw serial log to an issue.
- Review staged **content** as well as filenames. The [hook](.githooks/pre-commit) checks ignored paths, not secrets pasted into a tracked file. CI runs after a push.
- A filesystem image is not a complete flash backup. There is no automatic factory rollback. Read the [hardware precautions](docs/device.md#before-a-hardware-change) before any device operation.

## Use your own firmware for Peak Hold

**Put the original application files from your Metroboard in `firmware/` at the repository root.** Do not put a full flash backup there. If you have a filesystem ZIP, [prepare the local files](docs/peak-hold.md#use-your-own-firmware-for-peak-hold) with `tools/prepare_firmware.py`. Standalone NYC does not read `firmware/`.

## Build Peak Hold

With the original files in place, run `python3 -m tools.build_peak_hold`. It writes a private overlay, not a standalone image. See [compatibility and output files](docs/peak-hold.md#build-peak-hold), [USB tracing](docs/peak-hold.md#trace-missing-colors-over-usb) and [local playback checks](docs/peak-hold.md#check-the-display-behavior-locally).

## Tests

See [test commands and prerequisites](docs/README.md#run-the-tests). A successful host test is not a measurement of timing, light output or current on the panel.

## License

The [MIT license](LICENSE) covers this project's code. It does not grant rights to Design Rules firmware, MTA data or other files you supply.

**Standalone NYC requests live data directly from the MTA.** The [MTA feed terms](https://www.mta.info/developers/terms-and-conditions) require applications that provide data to others to store and serve it from a non-MTA server. This project does not include that server. Do not deploy the direct-fetch design for other users. See [data source and limits](docs/architecture.md#data-source-and-limits).
