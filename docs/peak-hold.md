# Peak Hold: original application overlay

[Project guide](../README.md) · [Standalone NYC instead](../STANDALONE.md)

Use this path **only** to change the train loop in the original NYC 1.0.0 application. It retains the original data source, loader selection, color maps and LED driver. It does not add MTA polling, trip tracking, the standalone effects or MQTT.

The overlay and the standalone filesystem both supply `main.py`. Never install one over the other. The build below is offline. It does not back up a device or provide a way to restore it.

## Use your own firmware for Peak Hold

**Put the application files from your Metroboard in `firmware/` at the root of this checkout.** Git ignores this directory. It is not in a fresh clone. Keep your original backup outside the checkout. A full backup can contain Wi-Fi credentials and device keys.

Use Python 3.9 or later. No additional packages are necessary. Run the commands from the repository root.

1. Enable the local Git check to block accidental commits of ignored files. If you already use Git hooks, integrate `.githooks/pre-commit` with them instead.

   ```sh
   git config --local core.hooksPath .githooks
   ```

2. If you have a filesystem ZIP from your board, run this command with the path to your backup:

   ```sh
   python3 tools/prepare_firmware.py /path/to/filesystem.zip
   ```

   The tool creates `firmware/` and copies the startup scripts, application modules, version files, and available map files. It skips the board settings and device key files. It will not replace a populated directory. Use a ZIP with `boot.py` and `main.py` at the top level, not a raw flash image.

   If you already have the extracted files, copy only the application inputs into `firmware/`. Do not copy settings or device keys. Keep the directory names from your board. Include at least one application directory. For example:

   ```text
   firmware/
   ├── boot.py
   ├── main.py
   ├── base_app/
   │   ├── app_main.py
   │   └── version.json
   ├── updated_app/
   │   ├── app_main.mpy
   │   └── version.json
   └── fallback_app/
       ├── app_main.py
       └── version.json
   ```

3. Check the local files:

   ```sh
   python3 tools/prepare_firmware.py
   ```

   The output lists each application directory, version, and entry file. It does not identify the running version or verify compatibility. The MicroPython runtime image is not required.

Never attach firmware, backups, or credentials to an issue or pull request. Review staged files before you commit. CI runs **after** you push.

## Build Peak Hold

Peak Hold changes live train playback, not the LED driver.

- In Pulse mode, arriving trains finish the current pulse and hold at its peak. Departing trains start pulsing from that peak. The application supplies the brightness curves and line colors.
- In Pulse and Solid modes, trains fade in and out. When the lines at a station change, the LED blends from its last displayed color.
- When lines share an LED, each color gets a turn of about 1.2 seconds. In Pulse mode, a stopped line holds steady and a moving line completes one pulse during its turn. The LED crossfades between colors at full brightness. In Solid mode, it changes colors without pulsing.
- If the same color represents both a stopped train and a moving train, the LED alternates a steady turn with a pulsing turn in Pulse mode. This also works in white. The board reports line groups, not individual trains.

The modification leaves button previews and direct LED writes alone. An effect can pause the train loop, show an instant change, and then resume trains.

Use the NYC 1.0.0 application in `firmware/updated_app/` or `firmware/base_app/`. Include the original `firmware/main.py`. Run:

```sh
python3 -m tools.build_peak_hold
```

The tool checks the loader and selected application files against known SHA-256 hashes. It rejects an unknown loader or an unsupported application. It prints the path to a new, private `firmware/peak-hold-*` directory with two files:

- `main.py` is a copy of your loader with a startup hook. **Do not distribute this file.**
- `mb_peak_hold.py` is the modification from `device/peak_hold.py`.

The build does not change the original files or the compiled application. At startup, the hook checks the application files and board variant before it activates the modification. It skips `fallback_app/`.

The serial console prints each of these messages at most once per train loop:

- `Peak Hold: live frame` — The renderer wrote a nonblank train frame.
- `Peak Hold: shared stop` — An LED with a stopped train blended two different colors.
- `Peak Hold: mixed pulse` — A moving line reached the bottom of its pulse on an LED shared with a stopped line of another color.
- `Peak Hold: stock fallback` — The modification encountered an error and is handing control back to the original renderer.

### Trace missing colors over USB

For a diagnostic build, run `python3 -m tools.build_peak_hold --trace`. Add space-separated LED indices after `--trace` to watch those LEDs even when only one line is present. Use zero-based LED indices from 0 to 463, not station numbers. The default build does not include this observer.

The trace build reports each accepted snapshot by line group, LED and motion. It samples the strip buffer after successful train writes for shared LEDs and any extra watched LEDs. It also reports the reset cause at startup, frame progress, maximum gap between writes, and available memory. Tracing adds work and can affect timing. It does not change network requests, enable the vendor console, or save logs on the board.

Pipe the serial stream into `python3 -m tools.read_trace` to get JSON lines. Never publish raw serial logs. The decoder ignores unrelated output. Match `input` and `sample` by `seq`. Compare the incoming `expected` mask with the current `shown` mask, then check the sampled `rgb` across an entire turn for each line. The masks can differ briefly while the board applies updates. A missing or partial snapshot gives `expected: null`, not an empty station. A sample describes bytes sent to the strip, not measured light.

### Check the display behavior locally

This optional check **executes code from your board on your computer**. Use only your own trusted files. Include `firmware/colormaps.json`. Use the Unix port of MicroPython 1.25.0 on macOS or Linux, not standard Python. Replace `OVERLAY` with the directory printed by the build:

```sh
micropython tools/check_peak_hold.py OVERLAY
```

The check runs the supplied startup function and train loop with a simulated LED strip and train feed. It compares the moving pulses with the original renderer and checks arrivals, departures, fades, shared stations, and instant writes while trains are paused. It does not test a full boot, physical LEDs, or timing on the ESP32-C3.

## Where to change the overlay

| Task | Start here |
| --- | --- |
| Inspect ZIP members and application slots | [`tools/prepare_firmware.py`](../tools/prepare_firmware.py), especially `wanted` and `inspect` |
| Check the original loader and insert the single startup hook | [`tools/build_peak_hold.py`](../tools/build_peak_hold.py) |
| Check the application, wrap the train loop or adjust turns | [`device/peak_hold.py`](../device/peak_hold.py): `compatible`, `install`, `attach`, `_Trains`, `_Scene` |
| Add or interpret a `PH1` observation | [`device/train_trace.py`](../device/train_trace.py) and [`tools/read_trace.py`](../tools/read_trace.py) |
| Compare against an original application | [`tools/check_peak_hold.py`](../tools/check_peak_hold.py) |

Run these checks from the repository root. They do not need the private application.

```sh
python3 -m unittest discover -s tests -p 'test_prepare_firmware.py' -v
python3 -m unittest discover -s tests -p 'test_peak_hold.py' -v
```

## If the overlay does not run

- **Unknown loader or application:** Check that the source is an unmodified backup, not a previous overlay. A version string alone is not sufficient. Do not relax a digest check to make a new release pass.
- **Build succeeds but behavior is unchanged:** Confirm the selected slot and NYC variant. A compatible slot in the ZIP does not prove that the board selected that slot. A fallback boot deliberately bypasses the hook.
- **A color never appears:** Check a complete input snapshot first. If the line group is absent, the overlay cannot invent it. If it is present, compare a full set of turns and the sampled strip bytes. Do not apply the standalone Pulse timings to this loop.

Before any installation, identify the board, verify a complete private backup, and establish a recovery path that does not depend on the application starting. Keep the loader and module together as a matched pair. To undo the overlay, use the verified pre-overlay files for that board. The standalone recovery button sequence and installer do not apply.
