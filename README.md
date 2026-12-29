# Metroboard

[![CI](https://github.com/taylorcjensen/metroboard/actions/workflows/ci.yml/badge.svg)](https://github.com/taylorcjensen/metroboard/actions/workflows/ci.yml)

An independent project for Metroboard display changes and Home Assistant controls. The first target is the NYC board. The current tools prepare a local copy of the application for development. They do not connect to the board or install modifications.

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

## Tests

```sh
python3 -m unittest discover -s tests -v
```

GitHub Actions checks the tracked files and runs the tests on every push and pull request. The tests create synthetic inputs. You do not need a board or a backup to run them.

## License

The [MIT license](LICENSE) covers this project's code. It does not grant rights to Design Rules firmware or other files you supply.
