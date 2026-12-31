# Standalone architecture and feed rules

[Maintainer guide](README.md) · [Display behavior](../STANDALONE.md) · [Rendering](rendering.md)

When a dot looks wrong, identify the feed, trip, service date, platform and status. Then check the filter, station lookup, LED indications and final strip bytes in that order. A station name, a line color and an LED number are not interchangeable.

## Trace a frame

```text
MTA HTTPS ──▶ fetch.poll ──▶ streaming decoder ──▶ staged Batch
                                                       │
                         complete response + timestamp ▼
controls ──▶ Control.change                     Board.commit
                   │                                   │
                   └──────────▶ Board.refresh ◀─────────┘
                                      │
                         active feeds + selection
                                      ▼
                               Renderer.draw
                                      │
                         full-range RGB frame
                          ┌───────────┴───────────┐
                          ▼                       ▼
                  simulate.preview             Panel.show
                  browser RGB                  calibrated GRB
```

1. [`fetch.poll`](../metro/fetch.py) owns the request order and the connection. `response` checks the HTTP framing as it streams into a decoder. A valid protobuf prefix does not prove the response is complete.
2. [`Board.stage`](../metro/core.py) allocates a separate `Batch`. A decoder calls `emit` for vehicle reports. Never update the displayed batch in place. The renderer can run between reads.
3. After `finish()`, `Board.commit` checks the feed and timestamp, seals the batch, transfers eligible Pulse clocks, updates Heatmap and replaces **one** feed. A failure leaves the previous batch intact.
4. `Board.refresh` excludes expired feeds, projects the selected reports and updates the departure countdown. `Board.draw` advances the animation clock, changes scenes as necessary and calls the [renderer](../metro/lights.py).
5. The [simulator](../tools/simulate.py) scales RGB for a screen. The [panel](../metro/panel.py) applies the physical channel limits, creates the rear indicators and writes the strip. Copy bytes before a later draw if you need to compare frames. The renderer reuses its buffers.

### Example: two trains on one dot

In the offline demo, the A at `A15N` is stopped and the D at `A15S` is moving. [`Atlas.find`](../metro/atlas.py) resolves both to parent `A15`. Their direction bits differ. Both map to the same LED. With **Both** and **Line colors**, the renderer gets a steady blue indication and a moving orange indication. **Northbound** removes the D before the renderer sees it. **Warm white** with both directions gives one color with two motion states. Use this case to distinguish a selection problem from a turn-timing problem.

## Data structures and clocks

| Item | Representation and lifetime |
| --- | --- |
| Stop | A three-character parent ID and an optional platform suffix `N` or `S`. `Atlas.find` returns a **parent index**, not an LED. `Atlas.led(index)` returns the physical LED. |
| Vehicle | Three bytes in `Batch.entries`. The little-endian key contains the parent index and a low bit for southbound. The last byte contains the route index above the two status bits. `255` marks a withheld record. The compact path can omit known future records entirely. |
| Pulse identity | Per-row packed tags and peak clocks for consecutive snapshots. An inspection batch also keeps the original trip data. See [handoffs](rendering.md#follow-a-train-between-stations). |
| Feed time | Unix seconds from a feed header, compared with the synchronized clock. `fetch.unix` handles the MicroPython epoch. A replay fixes time at the newest recorded header. |
| Animation time | Monotonic milliseconds. Use masked differences with `TICK_MASK` or MicroPython tick helpers. Integrate frame deltas before applying a cycle. Taking the raw tick counter modulo the cycle causes a phase jump at wrap. |
| Control revision | `Control.change` validates a value, applies side effects and advances `revision`. The renderer, preference writer and MQTT publisher observe revisions. `restart` separately identifies a scene that must start over. |

The [portable decoder](../metro/gtfs.py) and [C3 projector](../metro/c3_gtfs.py) must agree on record layout, eligibility, tag alignment and bounds. Check [`ROUTES`](../metro/gtfs.py), [`PALETTE`](../metro/lights.py), [`leave.target`](../metro/leave.py) and the packed offsets in [`c3.project`](../metro/c3.py) together before changing any of them. For example, services `6` and `6X` share a hue but not a route ID.

## Selection, scenes and overlays

- `Control` in [`core.py`](../metro/core.py) is the common entry point for browser, buttons, MQTT and preference restore. Use `change` instead of setting a value directly. Changing a route cancels Spotlight. Enabling Spotlight preserves the previous route and color selections.
- [`spotlight.py`](../metro/spotlight.py) changes the mapping **before** indications merge. It keeps the selected service in color and maps the others to dim warm white. Direction still applies.
- In **Normal (Trains)** the order is train frame, My Train, service alerts, then Leave by. The last layer replaces the entire Staten Island rail. An amber stop can hide a train marker. The countdown can hide both. The countdown and marker do not draw during the wave.
- [`wave.py`](../metro/wave.py) computes an LED schedule. [`degrees.py`](../metro/degrees.py) and [`journey.py`](../metro/journey.py) also use the [directed network](atlas.md#routing-is-not-led-adjacency). [`heatmap.py`](../metro/heatmap.py) observes fresh batches before display filters, not frames.
- [`city.py`](../metro/city.py) draws live effects from filtered reports. [`art.py`](../metro/art.py) draws effects that do not need trains. `DURATIONS` in [`lights.py`](../metro/lights.py) identifies timed one-shots. `Control.advance` handles completion and return. `Board._scene` creates scene objects. [`runtime._release_modes`](../metro/runtime.py) releases inactive code and buffers on the C3.

## Data source and limits

When **Power** is off, the board clears the LEDs once and stops making MTA requests. A request already sent can finish. The controls and optional MQTT connection stay available. When you turn the display back on, polling resumes during the startup wave. The simulator follows the same rules. Closing a browser tab does not turn off the server.

The application reads the Metropolitan Transportation Authority (MTA) [subway GTFS-Realtime v2 feeds](https://api.mta.info/), including Staten Island Railway. The static General Transit Feed Specification (GTFS) schedule supplies the route patterns for the atlas. The live feeds supply updates, not the map. It makes one HTTPS request at a time. One sweep includes all eight train feeds. When the server allows it, the poller reuses a verified TLS connection for up to eight sweeps. This reduces memory use during connection setup. A failed request closes the connection. The single-sweep command closes it after the last feed. If the display turns off or Wi-Fi drops, the poller closes the connection at the next check. If the LED driver needs more memory, it can release an idle connection immediately. A request in progress can finish before the connection closes.

The minimum interval between requests is 1.25 seconds for Fast, 2.5 seconds for Standard and 5 seconds for Slow. Successful response time counts toward that interval. After an error the poller waits the full interval. Slower settings can leave some feeds past the freshness limit on the ESP32-C3. These are application settings, not an MTA quota. Do not run multiple live pollers for the same display.

Each complete feed replaces its own snapshot. A failed transfer does not erase another feed or publish a partial snapshot. The train decoder rejects headers or entities larger than 4096 bytes. All decoders reject responses larger than 2097152 bytes. The display excludes snapshots more than 60 seconds old. The simulator shows a warning. An amber rear indicator means coverage is incomplete. This includes a missing or expired alert snapshot when service disruptions are on.

With service disruptions on, the poller can add a [subway alerts](https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fsubway-alerts) request at the end of a sweep. It checks the 30-second interval before the last train request. It does not start a second poller. The decoder reads [MTA Mercury](https://www.mta.info/document/90881) alerts in sections. It checks active periods against the feed timestamp. It does not infer station impacts from route-wide notices, free text or lists of alternative stations.

`STOPPED_AT` holds at the reported stop. `INCOMING_AT` and `IN_TRANSIT_TO` pulse at the reported stop. These are vehicle reports, not continuous GPS positions. A fresh feed can contain an older vehicle report. For a train in transit to stop sequence 1, the decoder checks the first stop time in the immediately preceding matching trip update. If the time is missing or still in the future, the display omits that train. This rule can omit a train if the feed changes the order of its records.

The simulator uses the portable decoder. It keeps the trip ID, service date, sequence and vehicle timestamp for inspection. The device keeps packed station, direction, route and motion records. Pulse also retains compact matching tags and clocks. The device does not retain a trip history.

On the C3 with MQTT disabled, the optional native decoder reads matching pairs of trip updates and vehicle reports directly into these records. It uses the same 4096-byte buffer as the portable decoder. If a pair does not fit or the layout differs, the portable decoder resumes at the first unprocessed field. It handles the rest of that response without another request. The next feed starts with the native decoder again. Both paths enforce the same vehicle limit and publish only complete snapshots.

**Leave by** and **My Train** read [trip updates](https://gtfs.org/documentation/realtime/reference/#message-tripupdate) in the existing feed for the selected service. Only that feed needs the portable decoder for these switches. There are no extra requests. The board requires a matching route and platform, a departure timestamp and a subsequent stop in the update. It ignores canceled trips, skipped stops and expired snapshots. It does not need a vehicle report at the selected station. After a selection change, the lights can stay dark until the next matching feed refresh.

For **My Train**, the vehicle report must immediately follow the trip update. The route, trip ID and service date must match. The report must have the correct direction and a stop sequence at or before the boarding stop. At the boarding sequence, the platform must also match. The board rejects vehicle positions more than 60 seconds old or more than 30 seconds ahead of its clock. It keeps only an offset and a timestamp for each match.

**Arrival** uses the portable decoder to read matching stop predictions. After you select it, each service gets predictions at its next refresh. The optional native LED renderer still runs. On the C3, if the header comes first, the board stores each prediction as a one-byte offset from the feed time. This also applies with MQTT enabled. This covers the full pulse interval and the lifetime of the snapshot. The offline demo uses synthetic predictions. Replay uses predictions from the recording and holds feed time fixed.

This is an unofficial display. Do not rely on it for travel decisions. Review the [MTA data feed terms](https://www.mta.info/developers/terms-and-conditions) and [licensing information](https://www.mta.info/developers) before deployment or distribution. The terms require a non-MTA server to store the feed and supply data to other users. This client contacts MTA servers directly. Do not distribute it as a ready-to-use service for others or assume a personal-use exemption. The standalone design is for evaluation on an owner-controlled device. The MTA has not confirmed that interpretation for this project.

## Failure boundaries

| Condition | Result |
| --- | --- |
| Non-200 status, ambiguous length, unsupported encoding, bad chunk or incomplete transfer | Reject the response and close the connection. |
| More than 2048 vehicle reports, invalid header or invalid record bounds | Reject the train snapshot. Do not truncate a feed to fit. |
| Unknown route, platform or vehicle status | Count the report as unplaced. Do not assign a substitute LED. |
| Header older than the previous header for that feed or more than 30 seconds ahead | Reject the commit. A timestamp equal to the previous one is not an older timestamp. |
| Train snapshot outside the freshness window | Exclude it from the display. The accepted age range is −30 through 60 seconds. This is a feed test, not a per-vehicle freshness test. |
| Stale or invalid alert response | Keep the prior good alert data until expiry. Missing current alert coverage can cause an amber rear indicator even with eight fresh train feeds. |

For failed downloads, compare the error type, oldest active age and connection counters in [USB diagnostics](diagnostics.md#read-the-serial-report). Identify the failed check before you change a buffer or a timeout.
