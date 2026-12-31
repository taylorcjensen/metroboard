"""ESP32-C3 standalone tasks. No dependence on the factory application."""
import asyncio
import gc
import json
import os
import time

from .atlas import Atlas
from .core import Board, CITY, Control, FEEDS, NORMAL, RANDOM, TICK_MASK, WAVE
from .fetch import buffers, poll, release_for_strip, trust, unix
from .panel import Panel, PINS, PIXELS, INDICATORS
from .wave import HOP


def _read(path, missing=None):
    try:
        with open(path) as f:
            return json.load(f)
    except OSError as exc:
        if exc.args[0] == 2:
            return missing
        raise


def save(state):
    # Only display preferences. No connection settings or effect playback state.
    with open("nyc.tmp", "w") as f:
        json.dump(state, f)
    os.rename("nyc.tmp", "nyc.json")


def restore(control, config):
    if "origin" in config and not control.change("origin", config["origin"]):
        raise ValueError("unknown startup origin")
    if not control.change("home", config.get("home", control.home_name())):
        raise ValueError("unknown home")
    try:
        state = _read("nyc.json", {})
        if isinstance(state, dict):
            for key in control.saved():
                if key != "spotlight" and key in state:
                    control.change(key, state[key])
            # Selecting a route cancels Spotlight. MicroPython dict order
            # must not decide whether a saved highlight survives a reboot.
            if "spotlight" in state:
                control.change("spotlight", state["spotlight"])
    except (ValueError, OSError, TypeError):
        print("NYC: preferences unavailable")


async def settings(control):
    # Coalesce slider changes and avoid flash writes on effect launches.
    saved = control.saved()
    revision = control.revision
    while True:
        await asyncio.sleep(5)
        if revision == control.revision:
            continue
        revision = control.revision
        await asyncio.sleep(10)
        if revision != control.revision:
            revision = -1
            continue
        latest = control.saved()
        if latest != saved:
            try:
                save(latest)
                saved = latest
            except OSError:
                print("NYC: could not save preferences")


def _exhausted(board):
    # Only a complete loss of live data to local allocation failures.
    # A bad feed, DNS failure or ordinary network outage is not a reset.
    return (board.control.values["power"] and not board.active and
            all(board.errors.get(n) == "MemoryError" for n in FEEDS))


async def network_tasks(board, config, scratch):
    import network
    import ntptime
    wlan = network.WLAN(network.WLAN.IF_STA)
    wlan.active(True)
    wlan.config(reconnects=3)
    context = trust("mta.der")
    # Do not start any TLS connection until the clock has been set.
    ready = False
    feed_task = mqtt_task = None
    synced = 0
    healthy = False
    lost = None
    retry = 4
    while True:
        if not wlan.isconnected():
            ready = False
            lost = None
            try:
                wlan.connect(config["ssid"], config["password"])
            except OSError:
                pass
            for _ in range(20):
                await asyncio.sleep(1)
                if wlan.isconnected():
                    break
            if not wlan.isconnected():
                await asyncio.sleep(10)
                continue
        if config.get("mqtt") and mqtt_task is None:
            from . import broker
            mqtt_task = asyncio.create_task(broker.run(config["mqtt"], board.control))
        if not ready or unix() - synced > 86400:
            try:
                ntptime.settime()
                synced = unix()
                ready = True
                retry = 4
            except (OSError, ValueError, OverflowError):
                await asyncio.sleep(retry)
                retry = min(60, retry * 2)
                continue
        if not feed_task:
            feed_task = asyncio.create_task(poll(board, context,
                online=lambda: ready and wlan.isconnected(), scratch=scratch))
        if feed_task.done() or (mqtt_task and mqtt_task.done()):
            raise RuntimeError("network task stopped")
        # Once this boot has delivered a full live map, allow one last
        # resort for a fragmented native heap. Give the poller a further
        # minute after expiry; never reboot just because Wi-Fi is down.
        healthy = healthy or len(board.active) == len(FEEDS)
        if healthy and _exhausted(board):
            if lost is None:
                lost = time.ticks_ms()
                gc.collect()
            elif time.ticks_diff(time.ticks_ms(), lost) >= 60000 and wlan.isconnected():
                import machine
                print("NYC: heap-reset 1")
                machine.reset()
        else:
            lost = None
        await asyncio.sleep(3)


def _room_for_rmt(esp, receiving=False):
    # MP 1.25 installs a temporary native driver on every write. Its task
    # can block if native RAM runs out while TLS holds packet buffers.
    # These are conservative device watermarks, not driver size guarantees.
    free = largest = 0
    for region in esp.idf_heap_info(esp.HEAP_DATA):
        free += region[1]
        largest = max(largest, region[2])
    # During an HTTPS response packets can arrive between this sample
    # and the native driver's temporary task allocation.
    return free >= (15000 if receiving else 12000) and largest >= 4096


def _release_modes(board):
    # On the C3, keeping every mode visited since boot can force a new
    # Python heap segment to consume the last contiguous TLS allocation.
    # Only drop optional pure-Python modules. The in-flight decoder, if
    # any, owns its cursors and keeps its code alive until commit or abort.
    import metro
    import sys
    c, r = board.control, board.renderer
    cfg = c.values
    effect = board.scene_key[0]
    for batch in board.feeds.values():
        if cfg['motion'] != 'Arrival' and hasattr(batch, 'eta'):
            del batch.eta
        if c.watch is None and hasattr(batch, 'departures'):
            del batch.departures
    art = effect not in CITY and effect not in (NORMAL, WAVE, 'Six Degrees', 'Journey', 'Heatmap')
    if not art:
        r.center = r.radius = None
        r.paths = board.atlas.paths
    for name, keep in (('art', art), ('city', effect in CITY),
                       ('degrees', effect == 'Six Degrees'), ('journey', effect == 'Journey'),
                       ('arrival', cfg['motion'] == 'Arrival'), ('quiet', r.quiet is not None),
                       ('leave', c.watch is not None), ('disruptions', cfg['disruptions'] == 'On')):
        if not keep and hasattr(metro, name):
            sys.modules.pop('metro.' + name, None)
            delattr(metro, name)
    gc.collect()


def _pace_wave(control, previous, dt, blocked):
    # A network stall must not skip stops. Retry a deferred frame at the
    # same wave time. Otherwise leave at least two frames per ride hop.
    # Don't stretch the live-data timeout once the map has filled.
    if (control.values["effect"] == WAVE and control.start is not None
            and (previous - control.start) & TICK_MASK < control.wave.full):
        limit = 0 if blocked else HOP // 2
        if dt > limit:
            control.start = (control.start + dt - limit) & TICK_MASK


async def frames(board, panel, watchdog, configured):
    import sys
    esp = None
    if sys.platform == "esp32":
        import esp32 as esp
        print("NYC: rmt", esp.RMT.bitstream_channel())
    deferred = held = 0
    revision = -1
    log = time.ticks_ms()
    previous = log
    last_write = blocked = None
    max_draw = max_show = max_interval = 0
    peak, gap, count = 0, 0, 0
    while True:
        start = time.ticks_ms()
        dt = time.ticks_diff(start, previous)
        gap = max(gap, dt)
        now = start & TICK_MASK
        panel.buttons(now, board.control)
        _pace_wave(board.control, previous & TICK_MASK, dt, blocked is not None)
        previous = start
        stamp = unix()
        frame = board.draw(now, stamp)
        if esp and revision != board.control.revision and board.control.values['power']:
            revision = board.control.revision
            # Without remote control no further wave can be requested
            # until reboot. Do not retain its LED times and hues all day.
            if not configured.get("mqtt") and board.control.values['effect'] != WAVE:
                board.control.wave = None
            _release_modes(board)
        max_draw = max(max_draw, time.ticks_diff(time.ticks_ms(), start))
        missing = len(board.active) != len(FEEDS)
        if board.control.values["disruptions"] == "On" and board.current_alerts(stamp) is None:
            missing = True
        status = 1 if not configured else 2 if missing else 0
        # Hold the last latched frame during native heap pressure. Never
        # switch to bit-banging. A deferred blackout retries until written.
        if (esp and not (panel.dark and not board.control.values["power"])
                and not _room_for_rmt(esp, board.receiving)):
            deferred += 1
            if blocked is None:
                blocked = start
            # Packet buffers can dip below the watermark briefly during
            # a download. Do not turn each such dip into another handshake.
            # Release idle TLS immediately, or retire a busy link if the
            # pressure persists. Never write until the RMT check passes.
            if (board.idle_link is not None or not board.control.values["power"]
                    or time.ticks_diff(start, blocked) >= 350):
                await release_for_strip(board)
            await asyncio.sleep_ms(25)
            continue
        blocked = None
        before_show = time.ticks_ms()
        written = panel.show(frame, board.control.values, now, status)
        done = time.ticks_ms()
        watchdog.feed()
        # Count the full gap between completed writes, including deferrals.
        # Neither a deliberate blackout nor holding identical PWM is a stall.
        if panel.dark or not written:
            if not panel.dark:
                held += 1
            last_write = None
        else:
            max_show = max(max_show, time.ticks_diff(done, before_show))
            if last_write is not None:
                max_interval = max(max_interval, time.ticks_diff(done, last_write))
            last_write = done
        duration = time.ticks_diff(done, start)
        peak = max(peak, duration)
        count += 1
        if time.ticks_diff(start, log) >= 15000:
            print("NYC: feeds frames max-work-ms max-gap-ms free", len(board.active),
                  count, peak, gap, gc.mem_free())
            print("NYC: timing-ms", max_draw, max_show, max_interval)
            if esp and configured.get("mqtt"):
                free = largest = 0
                for region in esp.idf_heap_info(esp.HEAP_DATA):
                    free += region[1]
                    largest = max(largest, region[2])
                print("NYC: memory", gc.mem_alloc(), free, largest)
            max_draw = max_show = max_interval = 0
            if board.last_sweep:
                print("NYC: https", *board.last_sweep)
            if held:
                print("NYC: held", held)
                held = 0
            if deferred:
                print("NYC: deferred", deferred)
                deferred = 0
            # Post-write buffer, not an optical measurement. No trip IDs.
            if board.active and board.control.values["power"]:
                oldest = min(board.feeds[n].stamp for n in board.active)
                lit = 0
                buf = panel.strip.buf
                for j in range(0, PIXELS * 3, 3):
                    if buf[j] or buf[j + 1] or buf[j + 2]:
                        lit += 1
                print("NYC: front-age", lit, unix() - oldest)
                projected = total = 0
                for name in board.active:
                    projected += board.feeds[name].projected
                    total += board.feeds[name].count
                print("NYC: projected", projected, total)
                print("NYC: first-rgb", buf[1], buf[0], buf[2])
            if board.errors:
                print("NYC: feed errors", board.errors)
            log, peak, gap, count = start, 0, 0, 0
        # Give the temporary RMT task time to retire, even after a slow frame.
        target = 82 if board.receiving else 50 if board.control.values["power"] else 70
        await asyncio.sleep_ms(max(20, target - duration))


async def run():
    import machine
    import sys
    if sys.platform == "esp32":
        try:
            from . import lights, c3
            lights._c3 = c3
            print("NYC: accelerated 1")
        except (ImportError, ValueError, MemoryError):
            # Other MicroPython builds may not accept RV32IMC bytecode.
            print("NYC: accelerated 0")
    from neopixel import NeoPixel
    Pin = machine.Pin
    pins = [Pin(i, Pin.IN, Pin.PULL_UP) for i in PINS]
    panel = Panel(NeoPixel(Pin(0), PIXELS + INDICATORS), pins)
    with open("stations.dat", "rb") as f:
        atlas = Atlas(f)
    if atlas.size != PIXELS:
        raise ValueError("wrong panel")
    config = _read("local.json", {})
    control = Control(atlas)
    restore(control, config)
    if config and sys.platform == "esp32":
        # Cache the fixed launch before we reuse its routing space for the
        # strip and HTTPS. Random origins must still be picked at launch.
        gc.collect()
        if atlas.network and control.values["origin"] != RANDOM:
            control._launch()
        atlas.compact("stations.dat")
        gc.collect()
    scratch = buffers(1024) if config else None
    board = Board(atlas, control=control)
    board.live = bool(config)
    if config and sys.platform == "esp32":
        # Allocate long-lived tables before MQTT and the first live feed
        # interleave small, short-lived allocations with the display state.
        from .heatmap import Heatmap
        board.heat = Heatmap(atlas)
        if control.values["motion"] == "Pulse":
            board.renderer.track(True)
        gc.collect()
        # Keep native rendering, but share the portable parser with
        # Arrival when MQTT has to coexist with TLS and the RMT driver.
        from . import fetch
        if not config.get("mqtt"):
            gc.collect()
            try:
                from .c3_gtfs import Projector
                fetch._projector = Projector
            except (ImportError, ValueError, MemoryError):
                pass
        print("NYC: decoder", int(fetch._projector is not None))
    if not config:
        # The credential-free test image never joins Wi-Fi or fakes live trains.
        board.control.resume = "Comets"
        print("NYC: offline bench mode")
    gc.collect()
    # Collect transient decoding objects before waiting for a failed allocation.
    # Keep a contiguous region available for the next entity and TLS session.
    if hasattr(gc, "threshold"):
        gc.threshold(3072 if config.get("mqtt") else 4096)
    watchdog = machine.WDT(timeout=60000)
    tasks = [frames(board, panel, watchdog, config)]
    if config:
        tasks.append(settings(board.control))
        tasks.append(network_tasks(board, config, scratch))
    await asyncio.gather(*tasks)
