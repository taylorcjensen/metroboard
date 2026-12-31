# Standalone NYC

The simulator and the ESP32-C3 application share the MTA feed rules, station lookup, train filters, animation clock and RGB renderer. The device does not need the simulator, Home Assistant or the Design Rules application. The simulator does not control a physical board.

**Hardware status:** On a production NYC ESP32-C3 with MicroPython 1.25.0, USB diagnostics confirmed the native decoder, all eight live feeds and changing LED output buffers. A temporary test build selected the five motion modes, My Train, Leave by and the three live light effects. The board kept all eight feeds current during the final sequence. A separate installation with MQTT enabled used the native LED renderer and the portable train decoder. Home Assistant discovered 19 entities and received the change from **Transfer wave** to **Normal (Trains)**. These checks did not measure light output. The build tool does not flash a board. This is a replacement filesystem, not a Peak Hold update.

## Try the simulator

Use a little-endian host with Python 3.13. The simulator needs no additional Python packages. Run the commands from the repository root.

1. If the [private calibration](#private-calibration) is not already available, put it in `artifacts/standalone/atlas/`.
2. Start the offline demo:

   ```sh
   python3 -m tools.simulate --demo
   ```

3. Open <http://127.0.0.1:8765/>. The simulator listens on loopback only.
4. Let the startup wave finish, or select **Trains** to skip it.
5. Search for `A15`. The demo keeps a stopped northbound A and a moving southbound D at this stop. The blue turn holds steady. The orange turn pulses. Both colors meet at full brightness.
6. Select **Only 3**. The simulator filters by route ID, not by red LEDs. Select a lit station to follow a specific trip.
7. Select **Home**. When the wave ends, the display returns to trains with the route filter intact.
8. To stop the server, press `Ctrl+C` in the terminal.

Other modes:

| Command | Result |
| --- | --- |
| `python3 -m tools.simulate` | Start live MTA polling when a browser requests the first frame. The feeds become available one at a time. |
| `python3 -m tools.simulate --demo --origin S09` | Start the offline demo at Tottenville. |
| `python3 -m tools.simulate --once` | Fetch one live set, print the feed status and exit. |
| `python3 -m tools.simulate --replay artifacts/standalone/probe` | Use recorded `.pb` files. Freeze feed time but continue the animations. |

Use `--port` to select another port. Use `--atlas` to select another calibration directory. All browser tabs on the same server share one set of controls. Simulator changes last until the server stops.

## Startup wave

**Startup station** defaults to Harlem–148 St on the 3 (`301`). Select any station, or choose **Random station on each start** to pick a different station on each launch. To distinguish stations that share an LED, search by station name or parent stop ID and select **Start at** for the exact stop. For example, Court Sq on the G (`G22`) and the 7 (`719`) share a light but have different connections. The startup station is independent of **Home**.

- On startup and wake, the first LED lights alone. The wave follows directed service patterns and branches at permitted transfers. After the last station lights, the colors fade into the train display or the loop that was active before power-off. If no live feed is ready, the completed map can hold for up to 15 seconds before the fade to trains.
- Select **Play wave** to replay from the current origin. Manual playback returns to trains. Selecting another effect interrupts the wave immediately.
- Use `--origin` with the simulator or image builder. Supply a three-character parent stop ID or `Random`. The device saves later changes to its display preferences.

The board computes the order locally. It uses the static service patterns and explicit parent-stop links in [GTFS transfers.txt](https://gtfs.org/documentation/schedule/reference/#transferstxt), not LED proximity, live service changes or a trip planner. A shared LED never creates a transfer. To reach Staten Island Railway, it models the [Staten Island Ferry](https://www.nyc.gov/html/dot/html/ferrybus/sif-traveler-info.shtml) between Whitehall Terminal and St. George as a separate passenger connection. On Staten Island, the wave uses only the all-stop service in each direction. It lights each station in order from St. George or spreads in both directions from an island origin. If a network delay prevents an LED update, the device slows the wave instead of skipping stops to catch up. Timing is for the animation, not a journey estimate.

## Display behavior

- **Service** selects all trains or one exact route. For example, `6` and `6X` are separate options. Direction uses the `N` or `S` platform suffix, not a compass heading.
- **Spotlight** keeps one service in its line color and shows the other services in dim warm white. Direction still applies. For example, **Spotlight 3** keeps the 3 red. **Only 3** hides all other services. Select **Off** in Spotlight to restore your previous service and color settings. A new service selection cancels Spotlight.
- **Service disruptions** adds amber lights to the train display. An amber light means that an active service alert names the stop. It does **not** mean that the stop is closed. The offline demo uses a simulated alert at 125 St (`A15`). Replay has no alerts.
- **Line colors** and **Warm white** apply to trains when Spotlight is off. Effects have their own colors. Power and brightness apply to both. The simulator applies brightness to the mixed RGB values. The physical board uses its own channel maxima.
- **Home**, **Express** and **Ripple** play once. The selector then returns to `Normal (Trains)`. **Constellation**, **Breathe**, **Rainbow**, **Comets** and **Aurora** repeat until another selection or a restart. A new selection interrupts the current effect.
- The initial Home origin is example stop `225`, not a detected address. Select a station in the simulator to change the origin. Use `--home` when you build a provisioned device image.

### Leave by and My Train

Both switches are off by default. They use the same boarding station, train, direction and time to the platform. You can use either switch or both. They apply only to **Trains**. Effects and the startup wave use the full map.

1. In the simulator, turn on **Leave by** for the Staten Island countdown or **My Train** for a marker on the map.
2. Select the boarding station, train and direction. Use the station ID to distinguish stops with the same name. These selections are independent of the main service, direction and Spotlight filters.
3. Set **Time to platform** in minutes and seconds. Include any extra time you want before the train departs.
4. If an effect is running, select **Show trains**.

**Leave by** replaces the Staten Island Railway lights with a countdown. Subtract the time to the platform from the predicted departure to get the time to leave. Count lights north from Tottenville (minute 1) to St. George (minute 21). For example, if you can leave in 3 minutes or 8 minutes, only lights 3 and 8 are on for those trains. The dots move south. A partial minute rounds up. Trains in the same minute share a light. The simulator lists the separate countdowns in minutes and seconds.

The dots use the selected train’s line color, or warm white in **Warm white** mode. During the last 30 seconds, the southernmost light flashes twice per second. In **Quiet**, it stays steady. After the leave time passes, that train’s dot disappears. Turning off **Leave by** restores the Staten Island trains and alerts.

A dark countdown can mean that no train is in range or that predictions are not available. The simulator shows which condition applies. Predictions can change. The second setting controls the time allowance, not the accuracy of MTA predictions.

**My Train** marks the next departure you can catch if you leave now. Look for two ice-white pulses at the train’s reported stop. In **Quiet** and **Solid**, the light stays ice white. In the simulator, select **Find my train** to zoom to that stop. When the time to leave passes, the marker changes to the next eligible trip. It does not show a route or stay with a train after you board.

A prediction can be available before a train starts. If its position is missing, old or ambiguous, the board does not mark a later train instead. The service and direction filters can hide the marker. An amber service alert takes priority at a shared light. To see the marker for a Staten Island train, turn off **Leave by**.

### Motion

| Mode | Train display |
| --- | --- |
| **Pulse** | A moving train on its own LED fades to black over 3 seconds and back to peak brightness over 3 seconds. There is no programmed pause at either end. When the train stops, the current pulse finishes at peak brightness. |
| **Organic** | Each LED has a repeatable pulse rate. Nearby lights drift out of phase. |
| **Arrival** | The pulse speeds up during the last 120 seconds before a predicted arrival. Without a current prediction for the same trip, stop sequence and platform, it uses a 2.4-second cycle. |
| **Quiet** | Positions fade over 1.2 seconds. Shared colors blend instead of taking turns. A highlighted service takes priority. Amber alert lights stay steady. |
| **Solid** | Trains do not pulse. Different colors still take turns. |

When a train changes position, the old LED fades out and the new LED fades in over 1.2 seconds. In **Pulse**, both LEDs follow the same pulse during this change. For example, if the train moves at the bottom of a pulse, the new LED does not jump to full brightness. The board matches the trip ID, service date, route and direction in consecutive current snapshots of the same feed. If it cannot identify the trip, it starts a new pulse.

In **Pulse**, when stopped and moving trains share an LED and a color, the LED holds that color for 1 second and then pulses for 6 seconds. This also applies to **Warm white**. When a train departs from a steady LED of the same color, its pulse starts immediately.

If the LED shows several colors, it blends from one color to the next over 2 seconds at peak brightness. A color with only stopped or only moving trains holds or pulses for 5 seconds before the blend. Each moving train keeps its own pulse timing for when it returns to a separate LED. In **Organic**, **Arrival** and **Solid**, each indication lasts 2 seconds before a 0.8-second blend. The simulator lists individual trips even when the LED cannot distinguish them.

### Map effects

Select **Trains** to leave a map effect. Six Degrees and Journey use the same transfer rules and ferry connection as the [startup wave](#startup-wave), but include Staten Island express service. They do not use live service changes or estimate travel time.

- **Six Degrees** starts with a white origin. The colors spread out to show the minimum number of transfers: green for a direct ride, cyan for 1, orange for 2, pink for 3, violet for 4, blue for 5 and red for 6 or more. If stations share a light, it shows the lowest count. **Home** keeps one origin. **List** cycles in order every 15 seconds. A single station holds. **Random** picks from all stations every 15 seconds without an immediate repeat.
- **Journey** follows a route from start to destination. The head moves in the line color and transfers show in white. **List** repeats the station pairs in order. **Random** chooses a first station and destination. Each subsequent trip starts at the previous destination.
- **Heatmap** shows estimated train-seconds per LED, **not** a count of arrivals. It accumulates fresh reports for all services and directions, even during other effects. Black means no activity. Blue, violet, magenta, red, orange and pale gold show increasing activity. Gold starts at twice the mean of active LEDs, with a minimum of 60 train-seconds. Each feed uses its own elapsed time between snapshots. The first snapshot and the first after a gap of more than 60 seconds each contribute 15 seconds per eligible train. A reboot or the first fresh snapshot of a new UTC day clears the history.

The following three effects repeat. They use fresh train reports and the service and direction filters. With **Spotlight** on, only the selected service drives these effects. If no matching trains are available, the map is dark.

- **Subway Symphony** groups trains by line color. All groups pulse together on the first beat. The groups then pulse in different rhythms. This effect has no audio.
- **Northern Lights** shows a mint light at each reported position. Concentrations of trains brighten moving curtains of green and violet in nearby columns. Unlike **Aurora**, this effect needs train reports.
- **Breathing City** makes the occupied lights brighten and dim together. Blue indicates motion. Gold indicates a stopped train, including at a light with both indications. More occupied lights increase the rate. The original **Breathe** effect still uses the full map at a fixed rate.

To edit a list in the simulator, select **Six Degrees** or **Journey**, then **List**. Select the station or the start and destination. Select **Add station** or **Add journey**. Use **↑** and **↓** to change the order. Use **×** to remove an entry. Keep 1 to 16 entries in each list. Simulator lists do not change the physical board.

## Data source and limits

When **Power** is off, the board clears the LEDs once and stops making MTA requests. A request already sent can finish. The controls and optional MQTT connection stay available. When you turn the display back on, polling resumes during the startup wave. The simulator follows the same rules. Closing a browser tab does not turn off the server.

The application reads [MTA subway GTFS-Realtime v2 feeds](https://api.mta.info/), including Staten Island Railway. It makes one HTTPS request at a time. One sweep includes all eight train feeds. When the server allows it, the poller reuses a verified TLS connection for up to eight sweeps. This reduces memory use during connection setup. A failed request closes the connection. The single-sweep command closes it after the last feed. If the display turns off or Wi-Fi drops, the poller closes the connection at the next check. If the LED driver needs more memory, it can release an idle connection immediately. A request in progress can finish before the connection closes.

The minimum interval between requests is 1.25 seconds for Fast, 2.5 seconds for Standard and 5 seconds for Slow. Successful response time counts toward that interval. After an error the poller waits the full interval. Slower settings can leave some feeds past the freshness limit on the ESP32-C3. These are application settings, not an MTA quota. Do not run multiple live pollers for the same display.

Each complete feed replaces its own snapshot. A failed transfer does not erase another feed or publish a partial snapshot. The train decoder rejects headers or entities larger than 4096 bytes. All decoders reject responses larger than 2097152 bytes. The display excludes snapshots more than 60 seconds old. The simulator shows a warning. An amber rear indicator means coverage is incomplete. This includes a missing or expired alert snapshot when service disruptions are on.

With service disruptions on, the poller can add a [subway alerts](https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fsubway-alerts) request at the end of a sweep. It checks the 30-second interval before the last train request. It does not start a second poller. The decoder reads [MTA Mercury](https://www.mta.info/document/90881) alerts in sections. It checks active periods against the feed timestamp. It does not infer station impacts from route-wide notices, free text or lists of alternative stations.

`STOPPED_AT` holds at the reported stop. `INCOMING_AT` and `IN_TRANSIT_TO` pulse at the reported stop. These are vehicle reports, not continuous GPS positions. A fresh feed can contain an older vehicle report. For a train in transit to stop sequence 1, the decoder checks the first stop time in the immediately preceding matching trip update. If the time is missing or still in the future, the display omits that train. This rule can omit a train if the feed changes the order of its records.

The simulator uses the portable decoder. It keeps the trip ID, service date, sequence and vehicle timestamp for inspection. The device keeps packed station, direction, route and motion records instead. It does not retain a trip history.

On the C3 with MQTT disabled, the optional native decoder reads matching pairs of trip updates and vehicle reports directly into these records. It uses the same 4096-byte buffer as the portable decoder. If a pair does not fit or the layout differs, the portable decoder resumes at the first unprocessed field. It handles the rest of that response without another request. The next feed starts with the native decoder again. Both paths enforce the same vehicle limit and publish only complete snapshots.

**Leave by** and **My Train** read [trip updates](https://gtfs.org/documentation/realtime/reference/#message-tripupdate) in the existing feed for the selected service. Only that feed needs the portable decoder for these switches. There are no extra requests. The board requires a matching route and platform, a departure timestamp and a subsequent stop in the update. It ignores canceled trips, skipped stops and expired snapshots. It does not need a vehicle report at the selected station. After a selection change, the lights can stay dark until the next matching feed refresh.

For **My Train**, the vehicle report must immediately follow the trip update. The route, trip ID and service date must match. The report must have the correct direction and a stop sequence at or before the boarding stop. At the boarding sequence, the platform must also match. The board rejects vehicle positions more than 60 seconds old or more than 30 seconds ahead of its clock. It keeps only an offset and a timestamp for each match.

**Arrival** uses the portable decoder to read matching stop predictions. After you select it, each service gets predictions at its next refresh. The optional native LED renderer still runs. On the C3, if the header comes first, the board stores each prediction as a one-byte offset from the feed time. This also applies with MQTT enabled. This covers the full pulse interval and the lifetime of the snapshot. The offline demo uses synthetic predictions. Replay uses predictions from the recording and holds feed time fixed.

This is an unofficial display. Do not rely on it for travel decisions. Review the [MTA data feed terms](https://www.mta.info/developers/terms-and-conditions) and [licensing information](https://www.mta.info/developers) before deployment or distribution. The terms require a non-MTA server to store data for other users. Do not distribute a direct-fetch client to other users on the assumption that personal use is exempt. The standalone design is for evaluation on an owner-controlled device. The MTA has not confirmed that interpretation for this project.

## Private calibration

The repository does not contain a board photo, MTA snapshots, vendor firmware or a station map. The standalone build does not read `firmware/`. Keep these local inputs together under the ignored `artifacts/standalone/atlas/` directory, or supply their directory with `--atlas`:

| File | Required contents |
| --- | --- |
| `gtfs-to-led.json` | `reference.width`, `reference.height`, `leds` with `led` and `xy_px` pairs, and `stop_to_led` indexed by parent and platform ID |
| `station-leds.csv` | `led,parent_stop_id,stop_name,daytime_routes,borough,line` with one row per parent stop |
| `services.json` | Array of `[route_id, ordered_parent_stop_ids, frequency]` rows. Include each directed trip pattern, not just a list of stops on each line. |
| `transfers.txt` | Parent-stop transfer rules from the matching [MTA subway GTFS schedule](https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip). Use the original CSV header. |
| `board-photo.png` | Simulator only. The coordinate system must match the reference image. |

The loader checks 464 LEDs, 496 parent stops and both platforms for each parent. It checks each lookup against the compact `stations.dat` file. A fresh clone can run the synthetic tests without these files, but it cannot simulate this board or build an image without the calibration.

For replay, put `irt.pb`, `ace.pb`, `bdfm.pb`, `g.pb`, `jz.pb`, `nqrw.pb`, `l.pb` and `si.pb` in the replay directory. Use uncompressed v2 response bodies from one sweep.

## Build an application filesystem

Use [MicroPython v1.25.0](https://github.com/micropython/micropython/tree/v1.25.0/mpy-cross) `mpy-cross` and `littlefs-python==0.19.2`. Python's default certificate store must contain Amazon Root CA 1. The builder checks the root fingerprint and compiles 31-bit MicroPython modules with `-O3` to save memory. `metro/c3.py` and `metro/c3_gtfs.py` target RV32IMC. The first module maps train reports to LEDs and handles pulses, shared colors, fades, brightness and GRB output. The second module decodes the common NYC feed layout. The driver compares the final channel values after it applies brightness. When these values and the rear indicators stay the same, it refreshes the strip once per second instead of sending every frame. The simulator uses the portable rendering path. The builder mounts a second copy of the filesystem and reads back each file.

For an offline check, run:

```sh
uv run --no-project --python 3.13 --with littlefs-python==0.19.2 python -m tools.build_standalone --mpy-cross /path/to/mpy-cross
```

The tool writes `vfs.bin` and `SHA256SUMS` under `artifacts/standalone/nyc-*/`. This image has no credentials. It plays the startup wave, then runs Comets without Wi-Fi and lights a blue rear indicator. It never presents simulated trains as live data.

For a private network image, use an interactive terminal. Replace `225` with the three-character parent stop ID for the Home effect:

```sh
uv run --no-project --python 3.13 --with littlefs-python==0.19.2 python -m tools.build_standalone --mpy-cross /path/to/mpy-cross --provision --home 225 --origin 301
```

The tool prompts for Wi-Fi credentials and an optional MQTT broker. Leave the broker blank for a standalone display. A provisioned image contains **plaintext credentials** in `local.json`. Keep it outside version control. The output directory is `~/Library/Application Support/Metroboard/Images.noindex/` on macOS or `~/.local/share/Metroboard/Images.noindex/` on other hosts. Rebuild the private image to change the connection settings.

**Do not write `vfs.bin` to flash address zero.** It contains only a LittleFS filesystem. It does not contain a bootloader, partition table or MicroPython runtime. Installing it in place of the original filesystem removes the original startup scripts, applications, local settings, update mechanism and fallback application. Before a hardware trial, verify the board identity, partition table, runtime, full private backup and independent USB recovery access. Keep the original backup separate from this image. There is no automatic rollback to the factory application.

## Device controls and recovery

The target is the production NYC panel with a GRB strip on GPIO 0, 464 front LEDs and 13 rear indicators. The active-low buttons, from top to bottom, control color (GPIO 3), brightness (1), motion (4), feed cadence (5) and direction (6). When the display is off, the first press wakes it. A press shows the current settings on the rear indicators. The motion button cycles through Pulse, Organic, Arrival, Quiet and Solid. The two motion indicators group the first three modes as animated and the last two as steady. Use MQTT for Spotlight, service disruptions, Leave by, My Train, map effects and lists on the physical board. The device saves display preferences and lists after changes stop. It does not save an active effect or Heatmap history.

### Brightness and LED output

The rear button and Home Assistant change the same brightness setting. The rear indicator shows the nearest preset. Home Assistant can also select intermediate values. Power off blanks the strip and keeps the brightness setting.

| Rear preset | Brightness | Maximum red | Maximum green | Maximum blue |
|---|---:|---:|---:|---:|
| Low | 64 | 15 | 14 | 15 |
| Medium | 128 | 31 | 28 | 30 |
| High | 255 | 61 | 56 | 59 |

The renderer mixes colors, pulses, fades and overlays in the range 0–255. A stopped train has a pulse level of 255. A moving train can reach 0. The last step for each front LED is `round(mixed_channel × brightness × channel_max / 255²)`. The driver then sends the bytes in GRB order. For example, a 3 train uses RGB (255, 0, 0). At High, the red channel goes from 61 to 0 and back. At very low settings, a channel can round to zero.

These maxima match the individual primary colors on the NYC TX1812 board with voltage code 35. They are not a rating for simultaneous full-map output. There is no minimum brightness or total PWM limiter. Use the [supplied 15 W adapter and cable](https://downloads.designrules.co/metroboard-docs/manual.pdf) for operation. Check current draw before using dense, multicolor effects at High. Do not assume that a computer USB port can supply the operating current.

### Device operation

On a provisioned board, startup reserves two unconnected TLS buffers and loads the native LED renderer before the MicroPython heap grows. If MQTT is enabled, the board also reserves space for certificate processing. It releases these reservations before it starts network requests. With MQTT enabled, the board uses the portable train decoder to leave memory for the broker connection, HTTPS and the LED driver. This does not change the feed URLs or the freshness limit. The board computes the startup wave for a fixed origin. With MQTT, it keeps the schedule for replay. Without MQTT, it releases the schedule after the wave. For later route calculations, it reads sections of the validated station file from flash. It reserves the feed buffers before it creates the renderer. When you change modes, the board releases code and buffers it no longer needs. The device synchronizes its clock before it starts verified HTTPS.

If the board previously had all eight feeds, it can restart to recover from persistent memory allocation failures. All eight feeds must have expired, and all eight must report memory errors for another minute with Wi-Fi connected and the display on. `NYC: heap-reset 1` identifies this restart. It clears Heatmap history and the active effect, not saved preferences. An ordinary network outage does not trigger this restart.

The C3 uses hardware timing on RMT channel 0. Software timing can [stretch the first pulse](https://github.com/micropython/micropython/issues/10554#issuecomment-2332296283) and light the green channel of LED 0 (Pelham Bay Park) even when the buffer says black. When native memory is low, the device holds the previous frame and retries instead of switching to software timing. `NYC: deferred` counts frames deferred for memory pressure. `NYC: held` counts intentional repeats skipped while the LEDs already show the requested values. `NYC: first-rgb` reports the requested color, not a measurement of the LED. DNS and clock synchronization can briefly block MicroPython. Verify brightness, current, frame gaps and available memory on the actual panel before unattended use.

On USB, `NYC: accelerated 1` confirms that the native LED module loaded. On a provisioned board, `NYC: decoder 1` confirms that the native feed decoder loaded. `NYC: decoder 0` means the board will use the portable decoder. This is normal with MQTT enabled. `NYC: projected` reports the number of vehicle reports decoded by the native path, then the total number of vehicle reports in the current feeds. These counts include trains that have not departed. With MQTT enabled, `NYC: memory` reports the allocated MicroPython heap, the available native data memory and the largest available native block, in bytes.

The first number in `NYC: feeds frames max-work-ms max-gap-ms free` is the count of fresh feeds. `NYC: timing-ms` reports the maximum time to prepare a frame, the maximum time to send it to the strip and the longest interval between completed writes, in milliseconds. The interval includes deferrals for memory pressure. The timer resets after a power-off or an intentional hold. `NYC: https` gives the number of TLS connections opened and GET requests issued in the last completed sweep. For example, `1 8` means the poller opened one connection and sent eight requests. With `0 8`, all eight requests used an existing connection. `NYC: front-age` reports the number of nonblack front LEDs in the strip buffer and the age of the oldest active feed in seconds. A failed refresh leaves the last good snapshot in place until it expires. The error clears after the next successful refresh of that feed.

**Only on the standalone image**, all five buttons held at startup, a watchdog reset or a `nyc.failed` marker selects recovery. Recovery skips the application and attempts to light a red rear indicator. It clears the marker for the next boot. If a normal power cycle does not resolve the fault, use independent USB recovery with the verified backup. Do not apply this button procedure to vendor firmware.

## Optional Home Assistant controls

Use a trusted private LAN. The client uses plaintext MQTT 3.1.1, not TLS. Use a separate broker account and a unique device ID. The default ID is `metroboard_nyc`. The broker must permit the device to publish discovery, state and availability and to subscribe to its command topics.

With [MQTT discovery](https://www.home-assistant.io/integrations/mqtt/) enabled, the device advertises a [light](https://www.home-assistant.io/integrations/light.mqtt/) for power and brightness, [selects](https://www.home-assistant.io/integrations/select.mqtt/) for display settings and [text fields](https://www.home-assistant.io/integrations/text.mqtt/) for the two lists. Discovery, state and availability are retained. Send commands without retention at QoS 0.

The **Leave by** and **My Train** [switches](https://www.home-assistant.io/integrations/switch.mqtt/) are separate from display power. Select the boarding station, train and direction. Set **Time to platform** as a [number](https://www.home-assistant.io/integrations/number.mqtt/) of whole seconds. Then turn on one or both switches. The board saves these settings.

Use the topics below after the prefix `metroboard/metroboard_nyc/set/`. For a list, send its contents first, select `List` for the rotation, then select the effect. For example, send `301>127,127>R27` to `pairs`, `List` to `journey` and `Journey` to `effect`.

| Topic suffix | Payload |
| --- | --- |
| `spotlight` | `Off` or an exact service ID, e.g. `3` |
| `motion` | `Pulse`, `Organic`, `Arrival`, `Quiet` or `Solid` |
| `disruptions` | `Off` or `On` |
| `leave_by` | `ON` or `OFF` |
| `my_train` | `ON` or `OFF` |
| `leave_station` | Named station option or exact parent stop ID, e.g. `225` |
| `leave_route` | Exact service ID, e.g. `3` |
| `leave_direction` | `Northbound` or `Southbound` |
| `walk_seconds` | Whole seconds from `0` to `5999` |
| `effect` | `Subway Symphony`, `Northern Lights`, `Breathing City`, `Six Degrees`, `Heatmap`, `Journey`, `Normal (Trains)` or another effect label |
| `degrees` | `Home`, `List` or `Random` |
| `stations` | Parent stop IDs, e.g. `301,225,A15,631,S09` |
| `journey` | `List` or `Random` |
| `pairs` | Start and destination pairs, e.g. `301>127,127>R27,R27>S31,S31>S09` |

Use three-character parent stop IDs, not platform IDs. Each pair must have different start and destination IDs. A list can contain 1 to 16 entries and a maximum of 127 characters. Invalid commands leave the previous list intact.

**Startup station** offers named stops and `Random`. The MQTT topic `metroboard/metroboard_nyc/set/origin` accepts the exact option label, the parent stop ID or `Random`. To replay the wave while the board is on, send `Transfer wave` to `metroboard/metroboard_nyc/set/effect`.

For example, an arrival automation can send these commands in order with the default ID:

| Topic | Payload |
| --- | --- |
| `metroboard/metroboard_nyc/set/power` | `ON` |
| `metroboard/metroboard_nyc/set/effect` | `Home` |

The device publishes `Home` and then `Normal (Trains)` to `metroboard/metroboard_nyc/state/effect`. The automation does not need a timer or a separate Home button. Availability indicates the MQTT connection, not feed freshness.

## Checks

Run the synthetic tests with `python3 -m unittest discover -s tests -v`. To compare the streaming decoder with the standard protobuf bindings, supply local captures:

```sh
GTFS_CAPTURES=artifacts/standalone/probe uv run --no-project --python 3.13 --with gtfs-realtime-bindings==3.0.0 python -m unittest discover -s tests -v
```

If you also set `NYC_ATLAS=artifacts/standalone/atlas`, the tests compare the packed records from both decoders with different read sizes. The Python tests check buffer indexes. They do not measure ESP32-C3 performance.

To check every origin, run `NYC_ATLAS=artifacts/standalone/atlas python3 -m unittest discover -s tests -p test_wave.py -v`. This compares the compact routing algorithm with an independent shortest-path calculation on the uncompressed trip patterns. It also checks that every station starts on the correct light, fills the entire board and returns to trains.

These tests do not connect to a board, a live broker or Home Assistant.
