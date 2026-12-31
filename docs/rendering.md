# Rendering and LED output

[Maintainer guide](README.md) · [Motion controls](../STANDALONE.md#motion) · [USB diagnostics](diagnostics.md)

This describes **Standalone NYC**, not [Peak Hold](peak-hold.md). A train clock, a turn on a shared LED, a station transition and the final output level have separate controls.

## From a report to a color

1. Filter by service and direction. Apply Spotlight before merging same-color services.
2. Build a mask for each LED. Each hue has a stopped bit and a moving bit. Duplicate reports with the same hue and motion do not add light or extra turns.
3. Select the turn, pulse level and transition weights. Keep the palette and the pulse level in the range **0–255**. Mix RGB at full resolution. Apply overlays to the output frame, not the saved train buffer.
4. Apply the **one master brightness** at the output boundary. Do not dim the palette first, add another gain, raise the black level or split an aggregate power budget across channels.

[`lights.Renderer`](../metro/lights.py) owns the clocks and buffers. [`portable.py`](../metro/portable.py) is the readable train implementation. [`c3.py`](../metro/c3.py) uses packed masks instead of turn lists. It has a separate implementation of the same rules. [`quiet.py`](../metro/quiet.py) handles Quiet for both.

## Pulse timing

| Event | Expected output | Where to look |
| --- | --- | --- |
| Moving alone | Peak to black in 3 seconds, then back to peak in 3 seconds. No timed pause at either end. | `CYCLE`, `_PULSE`, `Renderer._trains` |
| Moving train stops | Finish the active dip at peak. Remain steady. | Latched `dipping` state in both train loops |
| Stopped train departs on its steady LED | Start at peak immediately. Do not insert a peak-to-peak entry fade. | `Batch.inherit`, `DEPART`, the `_ENTER + 1` case |
| Stopped and moving trains share a color | Hold for 1 second, then play a full 6-second pulse. Repeat. Applies to Warm white too. Do not blend a color into itself. | Paired bits in `portable.trains` and `c3.trains` |
| Different colors share an LED | A single stopped or moving indication has a 5-second hold or pulse. Then blend to the next color over 2 seconds at peak. A paired hue keeps its 1-second hold and 6-second pulse before a blend to another hue. | `_TURN`, `_DIP`, `_PERIOD`, `_EASE` |
| One train changes station | Crossfade the old LED to the new LED over 1.2 seconds. Keep both on the train's moving clock. | `_FADE`, `_LIVE_IN`, `_LIVE_OUT` |
| Another update arrives during a fade | Start from the mix already on the LED. Do not jump back to a source color. | `source`, `train`, `fade`, `phase` |

**Timing units matter.** The Pulse phase advances **2 ticks per 5 ms**. The loop carries the remainder in `fraction`. The turn constants are base ticks, not Pulse milliseconds. The station fade uses elapsed milliseconds. Do not slow the whole frame loop to change Pulse. The phase and fade buffers have 16-bit entries. Check the longest possible shared cycle and the flag bits when changing the scale.

The `_PULSE` curve is separate from `_WAVE`. Organic and Arrival adjust the rate for a single moving indication. Their shared turns and Solid use 2 seconds per indication and a 0.8-second blend. Solid folds moving bits into stopped bits. Quiet instead averages distinct hues, gives Spotlight priority and fades between targets over 1.2 seconds.

## Follow a train between stations

Consider a train that moves at the bottom of a pulse. An independent pulse on the next LED would flash at peak. Freezing the old LED's last RGB value would leave a bright or dark trail.

- [`Batch.tag` and `Batch.inherit`](../metro/core.py) match a compact CRC32 tag derived from trip ID, service date, route and direction. Station, status, row order and report time are not the identity. This is a space-saving match, not a guaranteed unique ID.
- Match only adjacent, complete snapshots of the **same feed** with a current predecessor. Require a nonzero tag at a record boundary and a unique match in both batches. A missing, repeated or expired identity cannot inherit a clock.
- The peak clock is one-based. Zero means no clock. A fresh moving sighting normally starts after its entry fade. A departure starts now. An existing run keeps its phase. The resident clock has priority when another run with the same moving color joins it.
- Shared turn schedules belong to the LED. Individual clocks remain with their runs so they can separate again. When a solo train moves, the outgoing and incoming colors can both advance during the fade. Switching away from Pulse releases the tracking data.
- Keep the portable path (`Batch.visible`, `portable._index`, `portable.trains`) consistent with `c3.project`, `c3.index` and `c3.trains`. The C3 code uses numeric flag values in hot loops. Changing the named constants alone is insufficient.

## Brightness and LED output

The rear button and Home Assistant change the same brightness setting. The rear indicator shows the nearest preset. Home Assistant can also select intermediate values. Power off blanks the strip and keeps the brightness setting.

| Rear preset | Brightness | Maximum red | Maximum green | Maximum blue |
|---|---:|---:|---:|---:|
| Low | 64 | 15 | 14 | 15 |
| Medium | 128 | 31 | 28 | 30 |
| High | 255 | 61 | 56 | 59 |

The renderer mixes colors, pulses, fades and overlays in the range 0–255. A stopped train has a pulse level of 255. A moving train can reach 0. The last step for each front LED is `round(mixed_channel × brightness × channel_max / 255²)`. The driver then sends the bytes in GRB order. For example, a 3 train uses RGB (255, 0, 0). At High, the red channel goes from 61 to 0 and back. At very low settings, a channel can round to zero.

These maxima match the individual primary colors on the NYC TX1812 board with voltage code 35. They are not a rating for simultaneous full-map output. There is no minimum brightness or total PWM limiter. Use the [supplied 15 W adapter and cable](https://downloads.designrules.co/metroboard-docs/manual.pdf) for operation. Check current draw before using dense, multicolor effects at High. Do not assume that a computer USB port can supply the operating current.

[`Panel.show`](../metro/panel.py) and `c3.grb` implement the same integer rounding: `(channel * brightness * maximum + 32512) // 65025`. The front LEDs use these limits. The rear status and preview indicators have separate fixed values. Power off clears both. The browser uses [`simulate.preview`](../tools/simulate.py) without the physical ceilings or the GRB reorder.

## Check a change

Run from the repository root:

```sh
python3 -m unittest discover -s tests -p 'test_handoff.py' -v
python3 -m unittest discover -s tests -p 'test_lights.py' -v
python3 -m unittest discover -s tests -p 'test_c3.py' -v
```

- [`test_handoff.py`](../tests/test_handoff.py) compares a moving pair of LEDs with an uninterrupted reference train. Before final scaling, the old and new channels should sum to the reference within rounding. Check a move at peak, at black, mid-dip, across clock wrap and with reordered reports.
- [`test_lights.py`](../tests/test_lights.py) checks the turn schedule and effect changes. [`test_c3.py`](../tests/test_c3.py) compares the implementations, the final slider values and the strip bytes. Check Line colors and Warm white. Use [`test_quiet.py`](../tests/test_quiet.py) for Quiet.
- For a long hold, compare **the logical level**, **the first lower strip code** and **the time between successful writes**. Rounding can keep the same output code for several frames even while the curve changes. Memory deferrals can extend the visible hold further.
- A host test checks values, not C3 execution, optical brightness, power or flicker. Use the [hardware checklist](diagnostics.md#after-a-restart) for a device trial.
