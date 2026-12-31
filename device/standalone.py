"""Independent NYC filesystem entry point. Install as main.py, never as a patch."""
import machine
import os
import time


def recovery():
    # Do not rely on any application imports for the recovery path.
    print("NYC: recovery; correct the private image or power cycle to retry")
    try:
        from neopixel import NeoPixel
        strip = NeoPixel(machine.Pin(0), 477)
        strip[464] = (10, 0, 0)
        strip.write()
    except Exception:
        pass
    try:
        os.remove("nyc.failed")
    except OSError:
        pass


def load():
    import sys
    if sys.platform != "esp32":
        from metro.runtime import run
        return run

    import esp32
    # On this C3 the software bitstream stretches the first high pulse,
    # setting the high bit of LED 0's green byte even on an all-black frame.
    # Use hardware timing. Keep the TLS reservations below for RMT headroom.
    esp32.RMT.bitstream_channel(0)
    if machine.freq() != 160000000:
        machine.freq(160000000)
    if "local.json" not in os.listdir():
        from metro.runtime import run
        return run

    import json
    import network
    import socket
    import ssl
    with open("local.json") as f:
        mqtt = bool(json.load(f).get("mqtt"))
    station = network.WLAN(network.WLAN.IF_STA)
    station.active(True)
    station.config(pm=network.WLAN.PM_NONE)

    # MicroPython 1.25 doubles its GC heap on demand. Force the first split
    # while two native TLS buffers are reserved so Wi-Fi can still receive
    # full packets later. Neither socket connects or sends a request.
    reserved = []
    try:
        context = None
        for _ in range(2):
            # With a permanent MQTT socket, reserve the native certificate
            # storage too. Otherwise the growing GC heap can take the space
            # needed to write a frame while a train response is in flight.
            if context is None or mqtt:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                if mqtt:
                    context.verify_mode = ssl.CERT_REQUIRED
                    with open("mta.der", "rb") as cert:
                        context.load_verify_locations(cadata=cert.read())
            sock = socket.socket()
            try:
                reserved.append(context.wrap_socket(sock, server_hostname="api-endpoint.mta.info",
                                                    do_handshake_on_connect=False))
            except Exception:
                sock.close()
                raise
        # Viper code uses ESP-IDF executable RAM, not the Python heap.
        # Claim that RAM before the first heap split. Loading it afterwards
        # can leave too little room for live TLS and RMT at the same time.
        try:
            from metro import c3
            # MQTT needs the RAM otherwise used by the optional native
            # decoder. Viper code cannot be unloaded on this port.
            if not mqtt:
                from metro import c3_gtfs
        except (ImportError, ValueError, MemoryError):
            pass  # runtime selects the available accelerators independently
        pad = bytearray(26000)
        import asyncio
        from metro.runtime import run
        del pad
        return run
    finally:
        for stream in reserved:
            stream.close()


def start():
    Pin = machine.Pin
    held = all(not Pin(i, Pin.IN, Pin.PULL_UP).value() for i in (3, 1, 4, 5, 6))
    if held or machine.reset_cause() == machine.WDT_RESET or "nyc.failed" in os.listdir():
        recovery()
        return
    try:
        run = load()
        import asyncio
        import gc
        gc.collect()
        asyncio.run(run())
    except Exception as exc:
        # Do not print untrusted payloads or configuration values.
        print("NYC: application stopped", type(exc).__name__)
    try:
        with open("nyc.failed", "w") as f:
            f.write("1")
    except OSError:
        # A watchdog remains armed if the application had reached the panel.
        recovery()
        return
    time.sleep_ms(500)
    machine.reset()


start()
