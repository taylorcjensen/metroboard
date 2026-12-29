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


def start():
    Pin = machine.Pin
    held = all(not Pin(i, Pin.IN, Pin.PULL_UP).value() for i in (3, 1, 4, 5, 6))
    if held or machine.reset_cause() == machine.WDT_RESET or "nyc.failed" in os.listdir():
        recovery()
        return
    try:
        import asyncio
        from metro.runtime import run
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
