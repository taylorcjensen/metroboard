"""NYC optical ID sequence. Run from RAM via tools/calibrate.py, not at boot."""

COUNT = 464
BITS = 14
DATA = (3, 5, 6, 7, 9, 10, 11, 12, 13)
DARK = (0, 0, 0)
RED = (32, 0, 0)
GREEN = (0, 21, 0)
BLUE = (0, 0, 24)


def word(led):
    # Spread adjacent indices across patterns. Extended Hamming code:
    # 9 data bits, 4 check bits and overall parity. Positions start at 1.
    value = (led * 173 + 91) & 511
    code = syndrome = parity = 0
    for pos in DATA:
        if value & 1:
            code |= 1 << (pos - 1)
            syndrome ^= pos
            parity ^= 1
        value >>= 1
    for pos in (1, 2, 4, 8):
        if syndrome & pos:
            code |= 1 << (pos - 1)
            parity ^= 1
    return code | (parity << 13)


def play(strip, wait, report):
    codes = [word(i) for i in range(COUNT)]

    def solid(color, ms, tag):
        for i in range(COUNT):
            strip[i] = color
        strip.write()
        report(tag)
        wait(ms)

    strip.fill(DARK)  # leave the rear indicators off
    solid(BLUE, 2000, "START")
    solid(DARK, 1200, "DARK")
    solid(RED, 1100, "RED")
    solid(GREEN, 1100, "GREEN")
    for bit in range(BITS):
        mask = 1 << bit
        for inverse in (False, True):
            for i in range(COUNT):
                on = bool(codes[i] & mask) != inverse
                strip[i] = GREEN if on else RED
            strip.write()
            report(bit * 2 + int(inverse))
            wait(850)
    solid(BLUE, 2000, "END")
    solid(DARK, 1000, "CLEAR")


def run():
    import machine
    import time
    from neopixel import NeoPixel

    def report(tag):
        print("CAL1", tag, time.ticks_ms())

    try:
        strip = NeoPixel(machine.Pin(0, machine.Pin.OUT), COUNT + 13)
        play(strip, time.sleep_ms, report)
        report("DONE")
    finally:
        time.sleep_ms(250)
        machine.reset()


if __name__ == "__main__":
    run()
