# Metroboard

[![CI](https://github.com/taylorcjensen/metroboard/actions/workflows/ci.yml/badge.svg)](https://github.com/taylorcjensen/metroboard/actions/workflows/ci.yml)

An independent project for Metroboard display changes and future Home Assistant controls. The first modification, **Peak Hold**, changes how trains arrive on the NYC board. The tools build and test files locally. They do not connect to the board or install modifications.

## Use your own firmware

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

   If you already have the extracted files, copy them into `firmware/` instead. Keep the directory names from your board. Include at least one application directory. For example:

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

In pulse mode, a moving train normally jumps to full brightness when the renderer marks it as stopped. Peak Hold lets that LED follow the existing pulse to its next peak. It then holds the LED at the selected brightness. Other trains keep their own pulse timing. The physical switch to solid mode does not change.

Use the NYC 1.0.0 application in `firmware/updated_app/` or `firmware/base_app/`. Include the original `firmware/main.py`. Run:

```sh
python3 -m tools.build_peak_hold
```

The tool checks the loader and selected application files against known SHA-256 hashes. It rejects an unknown loader or an unsupported application. It prints the path to a new, private `firmware/peak-hold-*` directory with two files:

- `main.py` is a copy of your loader with a startup hook. **Do not distribute this file.**
- `mb_peak_hold.py` is the modification from `device/peak_hold.py`.

The build does not change the original files or the compiled application. At startup, the hook checks the application files and board variant before it activates the modification. It skips `fallback_app/`.

### Check the display behavior locally

This optional check **executes code from your board on your computer**. Use only your own trusted files. Include `firmware/colormaps.json`. Use the Unix port of MicroPython 1.25.0 on macOS or Linux, not standard Python. Replace `OVERLAY` with the directory printed by the build:

```sh
micropython tools/check_peak_hold.py OVERLAY
```

The check runs the supplied startup function and renderer with a simulated LED strip and train feed. It compares each arriving LED with a moving LED at the same pulse phase. It also checks interrupted arrivals and shared stops. It does not test a full boot, physical LEDs, or timing on the ESP32-C3.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

GitHub Actions checks the tracked files and runs the tests on every push and pull request. The tests create synthetic inputs. You do not need a board or a backup to run them.

## License

The [MIT license](LICENSE) covers this project's code. It does not grant rights to Design Rules firmware or other files you supply.
