# Working on Metroboard

Start with [the maintainer guide](docs/README.md) for the source map, focused tests and offline reproduction. [Standalone NYC](STANDALONE.md) and [Peak Hold](docs/peak-hold.md) are different applications. Identify which one the task concerns.

- For train motion or brightness, read [the rendering contract](docs/rendering.md). The portable and C3 implementations must agree. A host check does not establish native memory headroom.
- For device work, read [the hardware guide](docs/device.md) and [the recovery guide](docs/diagnostics.md). A successful write is not proof of a healthy boot.
- On the commissioning Mac, `artifacts/standalone/MAINTENANCE.md` is the **private runbook**. It records the toolchain, paired update procedure, failed-trial warning, backup locations and Home Assistant policy. Check the latest device records and live state before relying on historical observations.
- Keep `firmware/`, `artifacts/` and `private/` ignored. They can contain the only working copies of recovery data. Do not use `git clean -x` or `git clean -X`. Never copy private files or site details into tracked documentation. Building, installing, changing a live automation and publishing are separate operations.
