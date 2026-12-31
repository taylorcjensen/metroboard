# Home Assistant and MQTT

[Maintainer guide](README.md) · [Display behavior](../STANDALONE.md) · [Troubleshooting](diagnostics.md)

Standalone NYC can run without a broker. When configured, the board is the MQTT client. Home Assistant discovers the controls. The simulator does not publish to MQTT. The firmware does not include household automations.

## Connect a display

1. Use a trusted private LAN. The client uses **plaintext MQTT 3.1.1**, not TLS. Do not expose the broker or forward these topics to an untrusted network. MTA HTTPS is a separate connection.
2. Enable [MQTT discovery](https://www.home-assistant.io/integrations/mqtt/) in Home Assistant. Confirm the broker and discovery prefix. The default prefix is `homeassistant`.
3. Use a dedicated broker account and a unique, stable client ID. The default ID is `metroboard_nyc`. The provisioner accepts up to 48 ASCII letters, digits, hyphens or underscores. Do not use this same client ID for a diagnostic subscriber. That can disconnect the board.
4. Grant the board the topic access below. Grant the controller the corresponding state and discovery reads and command writes. Do not send retained commands.
5. When [provisioning a new image](device.md#provisioned-image), enter the LAN broker host, port, device ID, username and password interactively. The default port is `1883`. A stable IP avoids synchronous name resolution on MicroPython. If the unit is already commissioned, use its private configuration procedure. Do not rebuild it just to inspect the connection.
6. After an authorized installation, find the MQTT device **NYC Metroboard**. On the full NYC atlas, expect 19 entities. Compare their current values with the intended settings. Instance-specific entity IDs can differ. Use the device and the unique ID, not an assumed entity name.

## Topic contract

Replace `<id>` with the configured ID. The default command prefix is `metroboard/metroboard_nyc/set/`. Payloads are plain text unless noted.

| Topic | Board action | Payload and delivery |
| --- | --- | --- |
| `homeassistant/<component>/<id>/<field>/config` | Publish | Retained discovery JSON. The unique ID is `<id>_<field>`. The light uses field `power`. |
| `metroboard/<id>/availability` | Publish | Retained `online` after initial synchronization. Retained `offline` is the last will. |
| `metroboard/<id>/state/<field>` | Publish | Retained value, including a separate brightness state for the light. |
| `metroboard/<id>/set/+` | Subscribe | **QoS 0, not retained.** One field per message. Only explicitly supported suffixes are accepted. |

The board uses a clean session. On connection, it publishes discovery, subscribes, publishes the current state and announces availability. Later it publishes changed values. A command is not a durable job. Do not expect a queue, a reply to an invalid command or a new state publication for an unchanged value. Check the current state before issuing another command.

`online` means the MQTT session reached synchronization. It does **not** mean power is on, the MTA feeds are current or the panel wrote a frame. The broker can connect before the device clock is ready for HTTPS.

## Command reference

Use the suffixes below for both `set/` and `state/`. Preserve case, spaces and punctuation. For example, `ON` is a switch payload but `On` is a select option. Do not send JSON strings with quotation marks around these values.

| Suffix | Home Assistant control | Command payload |
| --- | --- | --- |
| `power` | [Display light](https://www.home-assistant.io/integrations/light.mqtt/) | `ON` or `OFF` |
| `brightness` | Same Display light | Decimal integer `1` through `255`. Use power for blackout. |
| `color` | [Select](https://www.home-assistant.io/integrations/select.mqtt/) | `Line colors` or `Warm white` |
| `route` | Select | `All trains` or an exact service ID. Selecting a route cancels Spotlight. |
| `direction` | Select | `Both`, `Northbound`, `Southbound` |
| `motion` | Select | `Pulse`, `Organic`, `Arrival`, `Quiet`, `Solid` |
| `effect` | Select | One exact [effect label](#effect-labels) |
| `origin` | Startup station | Exact discovery label, three-character parent ID, or `Random` |
| `spotlight` | Select | `Off` or an exact service ID |
| `disruptions` | Select | `Off` or `On` |
| `degrees` | Six Degrees rotation | `Home`, `List`, `Random` |
| `stations` | [Six Degrees stations text](https://www.home-assistant.io/integrations/text.mqtt/) | Parent IDs, e.g. `301,225,A15,631,S09` |
| `journey` | Journey rotation | `Random` or `List` |
| `pairs` | Journey pairs text | Ordered pairs, e.g. `301>127,127>R27,R27>S31,S31>S09` |
| `leave_by` | [Leave by switch](https://www.home-assistant.io/integrations/switch.mqtt/) | `ON` or `OFF` |
| `my_train` | My Train switch | `ON` or `OFF` |
| `leave_station` | Leave by station | Exact discovery label or parent ID, e.g. `225`. No `Random`. |
| `leave_route` | Leave by train | Exact service ID, e.g. `3`. No `All trains`. |
| `leave_direction` | Leave by direction | `Northbound` or `Southbound` |
| `walk_seconds` | [Time to platform number](https://www.home-assistant.io/integrations/number.mqtt/) | Whole seconds `0` through `5999`. The client also accepts a whole value ending in `.0`. |

**Service IDs:** `1`, `2`, `3`, `4`, `5`, `6`, `6X`, `7`, `7X`, `A`, `B`, `C`, `D`, `E`, `F`, `FX`, `G`, `H`, `J`, `L`, `M`, `N`, `Q`, `R`, `W`, `Z`, `FS`, `GS`, `SI`. Select the service, not its line color. The source is [`ROUTES`](../metro/gtfs.py).

**Stations and lists:** Use parent IDs, not platform IDs. For `origin` and `leave_station` the returned state uses the full label, even when the command was a short ID. A list accepts 1 to 16 entries and up to 127 characters total. Use commas between entries and `>` between different endpoints. The board normalizes list codes to uppercase and removes surrounding spaces. Invalid input leaves the previous list intact.

**Not MQTT controls:** `home` is a provisioned or saved preference. The `Home` effect uses it. `origin` selects the startup wave instead. `cadence` is a rear-button setting. Neither `home` nor `cadence` is a command suffix.

### Effect labels

| Behavior | Exact payloads |
| --- | --- |
| Trains | `Normal (Trains)` |
| Play once | `Home`, `Express`, `Ripple`, `Transfer wave` |
| Repeat without live trains | `Constellation`, `Breathe`, `Rainbow`, `Comets`, `Aurora` |
| Route-based displays | `Six Degrees`, `Journey` |
| Accumulated activity | `Heatmap` |
| Fresh train reports | `Subway Symphony`, `Northern Lights`, `Breathing City` |

## Command sequences

These are examples for an authorized controller. Each step is one non-retained command. Wait for the expected state before the next dependent change. Do not actuate a display merely to check the docs.

| Goal | Sequence under `metroboard/<id>/set/` | Expected result |
| --- | --- | --- |
| Play Home | `power` = `ON`, then `effect` = `Home` | The selection interrupts a wake wave. `state/effect` returns to `Normal (Trains)` automatically. No timer is needed. |
| Start a wave from Tottenville | `origin` = `S09`, then `effect` = `Transfer wave` while on | The wave starts at the selected parent. Manual playback returns to trains. |
| Play a Journey list | `pairs` = `301>127,127>R27`, `journey` = `List`, `effect` = `Journey` | Set the list before starting playback. Editing a saved list does not interrupt Random playback. |
| Show a departure marker | Set `leave_station`, `leave_route`, `leave_direction` and `walk_seconds`. Then set `my_train` = `ON` and `effect` = `Normal (Trains)`. | Wait for the selected feed to update. A valid departure may not yet have a position. `leave_by` independently enables the rail countdown. |

## Diagnose a connection

- **No device:** Check that this is a provisioned image, that MQTT is configured, and that discovery uses the same prefix. Check account permissions for retained discovery **and** the wildcard subscription. Do not publish a test command as a connectivity probe.
- **Missing station selectors:** Check the atlas and `origins.json`. The publisher streams one large retained packet per station selector. Check broker packet limits and the generated file format before changing C3 memory allocation.
- **Unavailable or repeatedly reconnecting:** Check for a duplicate client ID, broker rejection, network reachability and native memory pressure. A retained state can outlive its session. Check availability separately.
- **Value unchanged:** Check the exact topic, case, payload type, bounds and current value. The client accepts only ordinary QoS 0 command frames, not retained replays. It drains oversized inbound publishes rather than allocating the whole packet. Never use retention to make a command persist.
- **Value changes back:** Check whether a one-shot completed, a route selection canceled Spotlight, a rear button changed a setting or an automation sent another command. Read the active automation before changing firmware.

The protocol implementation is in [`metro/broker.py`](../metro/broker.py). Validation and persistence start in [`Control.change` and `Control.saved`](../metro/core.py). See [`test_broker.py`](../tests/test_broker.py) for loopback discovery and reconnect cases and [`test_modes.py`](../tests/test_modes.py) for options and lists. These checks do not contact a real broker or Home Assistant.
