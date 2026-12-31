# Standalone NYC

[Project guide](README.md) · [Development](docs/README.md) · [Troubleshooting](docs/diagnostics.md)

The standalone application gets train positions from the MTA. It runs on the NYC ESP32-C3 without a computer, Home Assistant or the original application. The simulator runs the same display logic with a portable renderer. It cannot control a physical board.

**Start here:** [Try the simulator](#try-the-simulator) · [Use the display](#display-behavior) · [Read the motion patterns](#motion) · [Use the buttons](#device-controls-and-recovery) · [Connect Home Assistant](#optional-home-assistant-controls)

For hardware, the application replaces the **filesystem**, not the MicroPython runtime. Do not combine it with [Peak Hold](docs/peak-hold.md). This is an unofficial display. Do not use it to make travel decisions.

## Try the simulator

Use a little-endian host with Python 3.13. The simulator needs no additional Python packages. Run the commands from the repository root.

1. Put the [private calibration files](docs/atlas.md#required-inputs) in `artifacts/standalone/atlas/`. The demo uses synthetic trains but still needs the map and photo.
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

For a check without a browser or a network connection, run `python3 -m tools.simulate --demo --once`. For recorded feeds, use `--replay artifacts/standalone/probe --once`. See [development checks](docs/README.md#inspect-the-simulator) for the local API.

Use `--port` to select another port. Use `--atlas` to select another calibration directory. All browser tabs on the same server share one set of controls. Simulator changes last until the server stops.

## Startup wave

**Startup station** defaults to Harlem–148 St on the 3 (`301`). Select any station, or choose **Random station on each start** to pick a different station on each launch. To distinguish stations that share an LED, search by station name or parent stop ID and select **Start at** for the exact stop. For example, Court Sq on the G (`G22`) and the 7 (`719`) share a light but have different connections. The startup station is independent of **Home**.

- On startup and wake, the first LED lights alone. The wave follows directed service patterns and branches at permitted transfers. After the last station lights, the colors fade into the train display or the loop that was active before power-off. If no live feed is ready, the completed map can hold for up to 15 seconds before the fade to trains.
- Select **Play wave** to replay from the current origin. Manual playback returns to trains. Selecting another effect interrupts the wave immediately.
- Use `--origin` with the simulator or image builder. Supply a three-character parent stop ID or `Random`. The device saves later changes to its display preferences.

The board computes the order locally. It uses the static service patterns and explicit parent-stop links in [GTFS transfers.txt](https://gtfs.org/documentation/schedule/reference/#transferstxt), not LED proximity, live service changes or a trip planner. A shared LED never creates a transfer. To reach Staten Island Railway, it models the [Staten Island Ferry](https://www.nyc.gov/html/dot/html/ferrybus/sif-traveler-info.shtml) between Whitehall Terminal and St. George as a separate passenger connection. On Staten Island, the wave uses only the all-stop service in each direction. It lights each station in order from St. George or spreads in both directions from an island origin. If a network delay prevents an LED update, the device slows the wave instead of skipping stops to catch up. Timing is for the animation, not a journey estimate.

## Display behavior

**Motion** controls how trains move or share an LED. **Effect** selects what the map shows. To see a motion change, select **Trains**. In MQTT the same effect is called `Normal (Trains)`.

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

See [Rendering and brightness](docs/rendering.md) for the event-by-event timing and the physical output values.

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

The board polls the train feeds one at a time. A train appears at the reported stop, not at an interpolated position between stops. Each feed expires independently after 60 seconds. A failed refresh leaves the previous snapshot available until it expires. A dark station can mean missing data.

See [Feed rules and limits](docs/architecture.md#data-source-and-limits) for polling intervals, alerts, prediction rules and data terms.

## Private calibration

If the simulator prints `Missing local input`, check the filename and the selected directory against the [input table](docs/atlas.md#required-inputs). Neither the calibration nor the replay files come with a clone. The [synthetic tests](docs/README.md#run-the-tests) work without them.

## Build an application filesystem

Use the [build guide](docs/device.md#build-an-application-filesystem) for a bench or provisioned image. A bench image plays the wave and Comets, not live trains. Building does not install anything. Never write a filesystem image at address zero.

## Device controls and recovery

A single press changes the setting and shows the rear indicators for 5 seconds. When the display is off, the first press only wakes it. Release the button between presses.

| Rear button, top to bottom | Cycle |
| --- | --- |
| Color | Line colors, Warm white |
| Brightness | Low, Medium, High |
| Motion | Pulse, Organic, Arrival, Quiet, Solid |
| Feed cadence | Fast, Standard, Slow |
| Direction | Northbound, Southbound, Both |

The two motion indicators distinguish animated modes from Quiet and Solid. Outside a settings preview, **blue** indicates the offline bench, **amber** indicates incomplete data and **red at startup** can indicate recovery. See [USB diagnostics and recovery](docs/diagnostics.md) before you restart or change the board.

### Brightness and LED output

The rear button and Home Assistant share one brightness value. The presets are Low **64**, Medium **128** and High **255**. The closest preset lights on the back. Power off preserves the setting. See the [channel limits and power precautions](docs/rendering.md#brightness-and-led-output).

### Device operation

A provisioned board saves display preferences after changes stop. It does not save the active effect or Heatmap history. See [startup and saved settings](docs/device.md#startup-and-saved-settings) for the difference between a wake and a reboot.

## Optional Home Assistant controls

Use [MQTT discovery and commands](docs/mqtt.md) for the physical board. The Display light controls power and brightness. Other entities select trains, motion, effects, lists and departure settings. An available device has a broker connection. That does **not** prove that the feeds are current.

## Checks

See [development and testing](docs/README.md#run-the-tests) for the synthetic suite, capture comparison and routing checks. For an installation, also check the [physical board](docs/diagnostics.md#after-a-restart).
