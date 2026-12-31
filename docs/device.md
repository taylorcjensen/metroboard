# ESP32-C3 build and installation

[Maintainer guide](README.md) · [Power and output limits](rendering.md#brightness-and-led-output) · [Diagnostics and recovery](diagnostics.md)

**Standalone NYC replaces the application filesystem.** It does not replace the MicroPython runtime. Installing it removes the original startup scripts, applications, local settings, update mechanism and fallback application. Neither [`tools/build_standalone.py`](../tools/build_standalone.py) nor the simulator opens a USB port. This repository does not ship a universal flasher.

## Hardware contract

The supported configuration is the production NYC ESP32-C3 with MicroPython 1.25.0. Check the actual hardware and partition table before you use any board-specific information below. VFS refers to the flash partition that holds the application files.

| Part | Expected configuration |
| --- | --- |
| Front and rear | 464 front LEDs followed by 13 rear indicators. GRB strip on GPIO 0. |
| Buttons from top to bottom | Color GPIO 3, brightness GPIO 1, motion GPIO 4, cadence GPIO 5, direction GPIO 6. Active low with pull-ups. |
| Input handling | [`Panel.buttons`](../metro/panel.py) debounces for 45 ms. No repeated action while held. A press when off wakes the display. The runtime ignores chords. Startup recovery is separate. |
| Timing | [`device/standalone.py`](../device/standalone.py) sets 160000000 Hz and hardware RMT channel 0 on the C3. |
| Application filesystem | LittleFS, block size 4096, block count 512, read/program size 32, cache size 128, disk version `0x00020001`. Check `GEOMETRY` in the builder. |

### What has run on hardware

Separate USB trials on the NYC panel confirmed all eight live feeds with the native decoder, and live strip updates with the native LED renderer and portable decoder when MQTT was enabled. A mode trial exercised the five motion modes, My Train, Leave by and the three live city effects. Home Assistant discovered 19 entities on the paired board. These were software observations, not optical or electrical measurements. Recheck the intended configuration after an update.

## Build an application filesystem

Use a little-endian host, Python 3.13, [MicroPython v1.25.0 `mpy-cross`](https://github.com/micropython/micropython/tree/v1.25.0/mpy-cross), `littlefs-python==0.19.2` and the [private atlas](atlas.md#required-inputs). Python's default trust store must contain Amazon Root CA 1. The compiler and the target runtime must match. Run the commands from the repository root.

### Bench image without credentials

Set `CROSS` to the executable path. The first line below is a placeholder. If the tool is already on your path, use `CROSS=mpy-cross`.

```sh
CROSS=/path/to/mpy-cross
"$CROSS" --version
uv run --no-project --python 3.13 --exclude-newer 7d \
  --with littlefs-python==0.19.2 python -m tools.build_standalone \
  --mpy-cross "$CROSS"
```

Expect a version that starts with `MicroPython v1.25.0`. The builder prints `Offline bench image (no credentials)`, the path, size, file count and digest, then `Application filesystem only. Nothing flashed.` It creates a new `artifacts/standalone/nyc-*/` directory with `vfs.bin` and `SHA256SUMS`. Do not select an image by glob if several builds exist.

Use the exact printed directory for the checksum check. On macOS run `shasum -a 256 -c SHA256SUMS` there. On Linux use `sha256sum -c SHA256SUMS`. The expected result is `vfs.bin: OK`. A bench image still contains private calibration. It plays the wave, then Comets with a blue rear indicator. It does not join Wi-Fi or invent trains.

### Provisioned image

For a **new** network image, use a private interactive terminal. Do not use this method to replace the settings on an already commissioned display during an ordinary code update. Use the site's guarded update procedure instead.

```sh
uv run --no-project --python 3.13 --exclude-newer 7d \
  --with littlefs-python==0.19.2 python -m tools.build_standalone \
  --mpy-cross "$CROSS" --provision --home 225 --origin 301
```

- Replace `225` with the parent ID for **Home**. `--origin` selects the startup wave, not Home. It accepts a parent ID or `Random`. Use `--atlas PATH` for a different input directory.
- Enter the SSID and WPA passphrase at the hidden prompts. The builder checks for 1–32 bytes and 8–63 bytes respectively. Do not put credentials in arguments, command history or examples.
- To omit MQTT, leave the broker host blank. Otherwise follow [MQTT setup](mqtt.md#connect-a-display). The client is plaintext on the trusted LAN.
- The output contains **plaintext credentials** in `local.json`. The builder stores it outside the checkout: `~/Library/Application Support/Metroboard/Images.noindex/` on macOS or `~/.local/share/Metroboard/Images.noindex/` elsewhere. Keep it private.

### What the builder verifies

| Image file | Source or purpose |
| --- | --- |
| `boot.py`, `main.py` | Minimal boot stub and [standalone entry point](../device/standalone.py). No vendor loader. |
| `metro/*.mpy` | Explicit `MODULES` and `NATIVE` lists. The builder uses `-O3 -msmall-int-bits=31` and checks the output headers. `c3` and `c3_gtfs` also use `-march=rv32imc`. |
| `stations.dat`, `origins.json` | Validated binary atlas and station options. Keep one quoted option per line with `Random` first. The broker streams this file. |
| `mta.der` | Amazon Root CA 1 selected by the pinned SHA-256 fingerprint. This is a trust anchor, not a server certificate. |
| `nyc.json` | Initial preferences, seeded with the startup origin. |
| `local.json` | Provisioned images only. Wi-Fi credentials, Home and optional broker settings. |

The builder mounts a separate copy without formatting, compares each file and verifies the saved image digest. If the compiler or root certificate check fails, correct the input. Do not edit a header, skip certificate validation or substitute a different root without reviewing the trust chain.

## Before a hardware change

**Never write `vfs.bin` at flash address zero.** It contains no bootloader, partition table or MicroPython runtime. A filesystem ZIP is not a flash image either. The reviewed NYC unit has 4 MB of flash and a VFS starting at `0x200000`. These are checks for that unit, not default write parameters.

1. Confirm the requested target and operation. Distinguish a bench build, update to an existing standalone board, first installation, rollback to another standalone version and restoration of the original application.
2. Confirm safe power during writing **and the next boot**. Use the [supplied 15 W adapter and cable](https://downloads.designrules.co/metroboard-docs/manual.pdf) for operation. Do not assume that a USB programming port can power a startup wave. If necessary, use a reviewed procedure that holds the board until it can boot on its normal supply.
3. Verify a recovery path over USB that works when the application does not start. Close serial listeners. Confirm the target's unique hardware identity, chip, security state, flash geometry, partition table, bootloader and runtime against a known record. Stop on any mismatch.
4. Verify the original full backup and the last **working** standalone version. Check the recorded manifest digest before checking its contents. Keep an independent recovery copy outside the checkout. Git does not back up ignored directories. A backup taken before the most recent change can contain a failed trial.
5. Review the source revision and the exact image digest. Rehearse the update and reverse operation offline. Compare the file list, intended module differences, calibration, root and private configuration. Do not print connection settings.
6. For an approved update, use only a board-specific guarded installer. Require matching full reads, a new verified backup, a final identity and pre-write VFS check, a VFS-only write and a full byte comparison against the plan. On error, stop and inspect. Do not retry a write of uncertain status.
7. After boot, follow the [acceptance checks](diagnostics.md#after-a-restart). Record the result independently of the flash comparison. No automatic factory rollback exists.

If the installer or identity records are missing, stop after the bench build. On the original workstation see the ignored `artifacts/standalone/MAINTENANCE.md` for the board-specific procedure. A clone alone is insufficient.

## Startup and saved settings

1. The [entry point](../device/standalone.py) checks buttons, reset cause and the failure marker before it imports the application. [Recovery](diagnostics.md#recovery) must work even when an application module cannot load.
2. [`runtime.run`](../metro/runtime.py) initializes the panel, loads the atlas, applies configuration and restores preferences. A saved preference can override a provisioned default, including Home. The setting is restored as a parent ID even if several parents share the LED. Spotlight is restored after the service filter.
3. A fixed wave origin can be computed before the atlas switches to flash-backed tables. The network task connects to Wi-Fi. MQTT can start **before** the clock is set. Verified MTA HTTPS waits for time synchronization.
4. The frame task reads buttons, draws, checks native memory, updates the panel and feeds the watchdog. A provisioned board also runs the settings and network tasks. Display power off keeps remote control available.
5. The settings task checks revisions every 5 seconds and waits another 10 seconds for stability. It writes changed preferences to `nyc.tmp`, then renames it to `nyc.json`. Avoid interrupting power after a change. Connection settings do not belong in this file.
6. Saved settings include power, brightness, filters, motion, lists and departure settings. `Control.saved` excludes the active effect. Wake can resume a loop after the wave. A reboot does not restore the loop or Heatmap history. With MQTT disabled, the device releases the wave schedule after playback.

## Memory and timing

**MicroPython heap and native RAM are different resources.** A large `gc.mem_free()` does not guarantee a contiguous native block for TLS or the strip driver. A change that passes every host test can still stall the board.

- During provisioned boot, two unconnected TLS buffers share one context. With MQTT, the context also reserves certificate space. The entry point loads native code before the first heap expansion and releases the temporary reservations before network requests. Do not reorder these allocations as cleanup.
- Native Viper functions occupy executable RAM for the boot. Keep frequent per-frame work native where necessary. Keep snapshot-only work such as `c3.clear` and `c3.index` in bytecode. A larger native renderer previously left too little room for the driver and triggered watchdog recovery.
- With MQTT enabled, the intended combination is **native LED renderer and portable train decoder**. Without MQTT, the optional native decoder can also load. Arrival and watched predictions can require the portable decoder. See [feed selection](architecture.md#data-source-and-limits).
- Allocate reusable feed buffers before the renderer. Release optional data and modules when leaving a mode. Avoid per-vehicle Python objects in the native display path. Check variable offsets before using Viper pointers.
- [`_room_for_rmt`](../metro/runtime.py) requires a native free total of at least 12000 bytes, or 15000 while receiving, and a largest block of at least 4096 bytes. These are conservative thresholds, not a measured driver size. On low memory, hold the last frame and retry. Retire idle TLS or request release of a busy connection when pressure persists. A blackout also retries.
- Keep RMT channel 0. Software timing can [stretch the first pulse](https://github.com/micropython/micropython/issues/10554#issuecomment-2332296283) and turn LED 0 green even with a black buffer. Do not fall back to software timing or feed the watchdog in the deferred-write path.
- The frame target is 82 ms while receiving, otherwise 50 ms with power on or 70 ms off. These are scheduling targets, not output guarantees. The native path skips unchanged final strip codes outside previews when status is unchanged, then refreshes after 1 second. A busy network can stretch a wave; `_pace_wave` prevents skipped stops.

For a timing regression, compare [write intervals and native memory](diagnostics.md#read-the-serial-report) during several complete feed sweeps. Do not use the simulator frame rate as the hardware baseline.
