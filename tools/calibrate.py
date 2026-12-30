"""One-shot optical calibration over the MicroPython raw REPL (pyserial).
No files are written on the device. Power cycle to exit if interrupted.
"""
from pathlib import Path
import re
import time


def capture(port, log=print):
    import serial

    code = (Path(__file__).resolve().parents[1] / "device/calibrate.py").read_bytes()
    prompt = b"raw REPL; CTRL-B to exit\r\n>"
    usb = serial.Serial(None, 115200, timeout=0.1, write_timeout=2, exclusive=True)
    usb.port = port
    usb.dtr = usb.rts = False
    with usb:
        def await_bytes(marker, seconds, stage):
            deadline = time.monotonic() + seconds
            buf = b""
            while time.monotonic() < deadline:
                buf = (buf + usb.read(1))[-2048:]
                if marker in buf:
                    return
            raise RuntimeError("No response at " + stage + ". Power cycle to resume trains.")

        usb.reset_input_buffer()
        seen = b""
        for _ in range(45):
            usb.write(b"\r\x03")
            seen = (seen + usb.read(1024))[-4096:]
            if b">>>" in seen or b"raw REPL" in seen:
                break
        else:
            markers = [k.decode() for k in (b'ESP-ROM', b'PH1', b'KeyboardInterrupt', b'Traceback', b'MicroPython', b'waiting for download') if k in seen]
            raise RuntimeError('No interrupt prompt: ' + str((len(seen), markers)))
        usb.write(b"\r\x01")
        await_bytes(prompt, 3, "raw REPL")
        # Start a fresh interpreter without running /main.py.
        usb.write(b"\x04")
        await_bytes(prompt, 5, "RAM reset")
        for start in range(0, len(code), 128):
            usb.write(code[start:start + 128])
            time.sleep(0.015)
        usb.write(b"\x04")
        await_bytes(b"OK", 3, "script upload")
        deadline = time.monotonic() + 45
        expected = ["START", "DARK", "RED", "GREEN"] + [str(i) for i in range(28)]
        expected += ["END", "CLEAR", "DONE"]
        carry = b""
        while time.monotonic() < deadline:
            carry += usb.read(max(1, usb.in_waiting))
            while b"\n" in carry:
                row, carry = carry.split(b"\n", 1)
                match = re.fullmatch(rb"CAL1 ([A-Z]+|[0-9]+) ([0-9]+)", row.strip())
                if not match:
                    continue  # never print unrelated device output
                tag = match[1].decode()
                log("CAL1 " + tag + " " + match[2].decode())
                if expected and tag == expected[0]:
                    expected.pop(0)
                if tag == "DONE":
                    if expected:
                        raise RuntimeError("Sequence finished but some USB markers were missing.")
                    return
            carry = carry[-256:]
        raise RuntimeError("No completion marker. Power cycle to resume trains.")


if __name__ == "__main__":
    import argparse
    from serial.tools.list_ports import comports
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nyc-port", required=True, help="USB serial port of your NYC board")
    args = parser.parse_args()
    if not any(p.device == args.nyc_port and (p.vid, p.pid) == (0x303A, 0x1001)
               for p in comports()):
        parser.error("Expected an attached ESP32 USB Serial/JTAG port.")
    capture(args.nyc_port, lambda s: print(s, flush=True))
