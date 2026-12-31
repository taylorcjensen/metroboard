# Troubleshooting and recovery

[Maintainer guide](README.md) · [Hardware precautions](device.md#before-a-hardware-change) · [MQTT](mqtt.md)

**Identify the application first.** The `NYC:` reports and button procedure below apply only to Standalone NYC. If the console prints `PH1` or `Peak Hold:`, use the [overlay trace guide](peak-hold.md#trace-missing-colors-over-usb). If the console is silent, check the USB connection and application record before drawing a conclusion.

## Start with the symptom

| Symptom | First observation | Next action |
| --- | --- | --- |
| Blank front, no rear status | Check display power, household policy and the selected effect. Power off is a saved setting. | If on, check fresh feeds, route, direction and Spotlight. Live effects can have no matching trains. Do not infer a failed boot from darkness. |
| Wave followed by Comets and a blue rear light | Look for `NYC: offline bench mode`. | This image has no network configuration. Confirm which image was intended. It will not show live trains. |
| Amber rear light | Check the fresh count and whether Service disruptions is on. | Wait for a sweep. With eight fresh train feeds, check the alert snapshot. Amber on the **front** is a service alert, not the rear coverage warning. |
| HA available but no trains | Compare `power`, clock synchronization and the feed reports. | The broker can connect before NTP or HTTPS works. Check time, DNS, Wi-Fi, trust root and feed errors. Do not disable TLS checks. |
| HA unavailable but trains move | Check discovery, broker login, unique client ID and the retained availability topic. | Follow [MQTT diagnosis](mqtt.md#diagnose-a-connection). Do not replace the MTA client or reflash based on HA alone. |
| Display returns to Quiet or turns off | Check actual MQTT state and any active automation before testing buttons. | Inspect the live policy and restore helper. Do not overwrite stored return settings or simulate household states to test it. |
| One train or one color is missing | Compare a complete feed or replay with the [selection rules](architecture.md#selection-scenes-and-overlays). | Check exact service ID, platform, future origin, overlay priority and all turns at that LED. Two reports can become one indication. |
| Missing countdown or My Train marker | Check boarding stop, service, direction and time allowance. | Wait for the selected feed. Check for an onward stop, a fresh matching vehicle and any conflicting overlay. A departure without a valid position can still have a countdown. |
| Pulse pauses or jumps between stations | Compare `timing-ms`, `held` and `deferred`. | If writes progress, check [turn and handoff timing](rendering.md#pulse-timing). If writes stall, inspect native memory and the HTTPS cycle. |
| LED 0 looks green when it should be black | Compare `first-rgb` with the observed LED and check `rmt 0`. | A zero buffer can still produce a timing fault. Check hardware RMT and power before changing the map or suppressing the first pixel. |
| Reboots, red rear indicator or recovery message | Preserve reset markers and the last report before the fault. | Go to [Recovery](#recovery). Do not start a flash retry loop. |

## Read the serial report

Use a passive monitor for the confirmed NYC USB device. The local listener uses 115200 baud. Close it before any installer takes the port. Keep serial output private. If a filter omits a message, absence from the filtered log is not proof of absence on the wire.

The frame task reports approximately every 15 seconds **when it makes progress**. Check several consecutive reports. Startup lines need not recur when a listener attaches late. See [`runtime.frames`](../metro/runtime.py) for field order.

| After `NYC:` | Interpretation |
| --- | --- |
| `accelerated 1` | Native LED module loaded. `0` selects portable rendering. |
| `decoder 0` | Portable train decoder. Expected with MQTT. `1` means the optional native decoder loaded, not that every report used it. |
| `rmt 0` | Hardware bitstream channel 0. Do not confuse this zero with a disabled accelerator. |
| `feeds frames max-work-ms max-gap-ms free` | Current train feed count, completed loop iterations, maximum work time, maximum interval between loop starts, free Python heap bytes. Iterations are not necessarily strip writes. |
| `timing-ms` | Maximum preparation time, maximum strip-show time, longest interval between completed writes. The last value includes memory deferrals. Intentional holds and power off reset the write interval. |
| `memory` | Allocated Python heap, total available native data memory, largest available native block, in bytes. Reported with MQTT on the C3. Compare both native numbers with [the RMT guard](device.md#memory-and-timing). |
| `https` | TLS connections opened and GETs sent in the last completed sweep. `0 8` means reuse, not zero traffic. These are request counts, not success counts. |
| `held` | The panel already had the requested codes. The driver intentionally skipped an equal frame. |
| `deferred` | The native memory guard postponed a write. A short dip is not a reset. Check write progress and the largest block over time. |
| `front-age` | Nonblack front pixels in the strip buffer, then age of the oldest **active** feed in seconds. A low age does not prove all feeds are present. |
| `projected` | Reports processed by the native decoder, then total reports in active feeds. Includes scheduled trains. These are not lit LED counts. |
| `first-rgb` | Requested RGB at LED 0 after conversion back from wire order. Not measured light. |
| `feed errors` | Last errors by feed. A good refresh clears the corresponding error. A previous valid snapshot can remain visible until it expires. |
| `preferences unavailable` / `could not save preferences` | Read or write problem with display preferences. Do not confuse `nyc.json` with the connection file `local.json`. |
| `heap-reset 1` | Deliberate restart after sustained allocation failure. Different from watchdog recovery. |
| `application stopped` | An unhandled exception stopped the application. The entry point prints the type, not untrusted payloads. |

Example from a paired board:

```text
NYC: feeds frames max-work-ms max-gap-ms free 8 151 40 136 12512
NYC: timing-ms 24 25 415
NYC: memory 104256 16584 6656
NYC: https 0 8
NYC: deferred 51
NYC: front-age 254 33
NYC: projected 0 815
```

All eight feeds were current. The portable decoder received reports. The poller reused a connection. The longest interval between writes was **415 ms**, not the **136 ms** maximum loop gap. Deferrals explain why the counters can differ. These are observations from one interval, not performance requirements or optical measurements.

## After a restart

1. Match the application, board and intended power state to the work record. Check the supply. Do not switch on a deliberately dark board merely for a test.
2. Check the boot markers. On a paired C3 expect `accelerated 1`, `decoder 0` and `rmt 0`. If those lines were missed, record that limitation rather than forcing another reboot.
3. For an active provisioned board, allow the feeds to arrive individually. Confirm that all eight become current and stay current across repeated sweeps. Check whether early errors clear. A single good sweep is insufficient evidence of stability.
4. Check frame progress, write intervals, deferrals and native memory. Look for a watchdog, brownout, reset, exception or loss of fresh feeds. Separate initial load from sustained operation.
5. If paired, check the MQTT device, actual settings and availability in Home Assistant. The full NYC configuration exposes 19 entities. A local automation helper is not one of them. Check the expected effect after the wave; a policy may legitimately change it.
6. Record what was actually observed. A flash comparison proves the bytes. Serial data shows software behavior. Confirm visible timing or current draw separately when those are the acceptance criteria.

## Recovery

**Do not apply the standalone button procedure to vendor firmware or Peak Hold.** The [entry point](../device/standalone.py) checks for all five buttons held at startup, a watchdog reset or `nyc.failed`. Any of these selects recovery before importing the application. It attempts to light a red rear indicator, removes the marker if possible and returns. This skips the application. It does not restore files, clear credentials or revert a release.

- **Application exception:** The entry point attempts to write `nyc.failed` and reset. Expect recovery on the next boot. Save the exception type and any reset messages.
- **Watchdog:** The frame task has a 60000 ms watchdog. A persistent inability to complete a panel step can lead to recovery. Inspect recent native-code growth, RMT memory and TLS use. Do not move the watchdog feed above the memory guard.
- **Heap restart:** After one healthy full map, with power on, Wi-Fi connected, no active feeds and every feed reporting `MemoryError` for a further minute, the runtime can request a reset. Ordinary network loss does not meet these conditions. This is not the failed-application marker path.

If a restart is appropriate, release the buttons and power-cycle once on a safe supply. If the fault returns, stop. Compare the last successful backup, planned image, completed readback and boot report. An incomplete write, a mismatched device or a missing backup requires investigation before another write.

For an authorized rollback, use the last **known-working** reference for this board and the [guarded update procedure](device.md#before-a-hardware-change). Preserve current configuration only if it is compatible. A pre-update backup, a clean reference, a provisioned filesystem and a complete flash image are different objects. If you need original firmware, verify that the backup actually predates all overlays. Do not assume a pre-standalone backup is factory stock.
