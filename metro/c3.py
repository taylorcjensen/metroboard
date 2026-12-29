"""ESP32-C3 hot loops. Only use the fixed-size buffers built by Renderer and Panel.

No pointers into network data. The simulator and other architectures use the
reference path in lights.py and panel.py. Test both paths against each other.
"""
import micropython


@micropython.viper
def dim(frame, table):
    buf = ptr8(frame)
    lut = ptr8(table)
    for i in range(int(len(frame))):
        buf[i] = lut[buf[i]]


@micropython.viper
def grb(frame, output, table):
    buf = ptr8(frame)
    dest = ptr8(output)
    lut = ptr8(table)
    j = 0
    n = int(len(frame))
    while j < n:
        dest[j] = lut[buf[j + 1]]
        dest[j + 1] = lut[buf[j]]
        dest[j + 2] = lut[buf[j + 2]]
        j += 3


@micropython.viper
def singles(r, colors, curve, dt: int):
    # Fast path for settled single indications. The shared clock and the
    # reference renderer still handle every change, fade and multi-line LED.
    buf = ptr8(r.train)
    codes = ptr8(r.single)
    phases = ptr16(r.phase)
    fades = ptr16(r.fade)
    dipping = ptr8(r.dipping)
    palette = ptr8(colors)
    wave = ptr8(curve)
    n = int(len(r.single))
    for i in range(n):
        turn = codes[i]
        if turn == 255 or fades[i]:
            continue
        phase = phases[i]
        moving = turn & 1
        if moving:
            if phase or dipping[i]:
                phase = (phase + dt) % 2400
        elif phase <= 200 or phase + dt >= 2400:
            phase = 0
        else:
            phase += dt
        phases[i] = phase
        dipping[i] = moving
        step = 0
        if phase > 200:
            step = (phase - 200) * 256 // 2200
        level = 255 - (wave[step] * 7 >> 3)
        p = (turn >> 1) * 3
        j = i * 3
        buf[j] = palette[p] * level // 255
        buf[j + 1] = palette[p + 1] * level // 255
        buf[j + 2] = palette[p + 2] * level // 255
