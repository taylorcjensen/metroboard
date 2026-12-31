"""ESP32-C3 hot loops. Only use the fixed-size buffers built by Renderer and Panel.

No pointers into network data. The simulator and other architectures use the
reference path in lights.py and panel.py. Test both paths against each other.
"""
import micropython


@micropython.viper
def fade(frame, level: int):
    buf = ptr8(frame)
    for i in range(int(len(frame))):
        buf[i] = (buf[i] * level + 127) // 255


@micropython.viper
def grb(frame, output, limits, brightness: int) -> int:
    # One output pass. Gain denominator = 255 (mix) * 255 (master).
    buf = ptr8(frame)
    dest = ptr8(output)
    r = int(limits[0]) * brightness
    g = int(limits[1]) * brightness
    b = int(limits[2]) * brightness
    j = 0
    n = int(len(frame))
    changed = 0
    while j < n:
        green = (buf[j + 1] * g + 32512) // 65025
        red = (buf[j] * r + 32512) // 65025
        blue = (buf[j + 2] * b + 32512) // 65025
        changed |= (dest[j] ^ green) | (dest[j + 1] ^ red) | (dest[j + 2] ^ blue)
        dest[j] = green
        dest[j + 1] = red
        dest[j + 2] = blue
        j += 3
    return changed


@micropython.viper
def clear(wanted):
    dest = ptr32(wanted)
    for i in range(int(len(wanted))):
        dest[i] = 0


@micropython.viper
def project(wanted, batch, codes, route: int, direction: int):
    # Batch.emit packs checked station keys and service IDs, not raw GTFS.
    # Check each variable offset again before using it as a pointer index.
    dest = ptr32(wanted)
    entries = ptr8(batch.entries)
    stations = ptr8(batch.atlas.rows)
    turns = ptr8(codes)
    n = int(len(wanted))
    end = int(len(batch.entries))
    limit = int(len(batch.atlas.rows))
    services = int(len(codes))
    off = 0
    while off + 2 < end:
        flags = entries[off + 2]
        key = entries[off] | (entries[off + 1] << 8)
        off += 3
        service = flags >> 2
        if service >= services or (flags & 3) == 3:
            continue
        if route >= 0 and route != service:
            continue
        if direction >= 0 and direction != (key & 1):
            continue
        j = (key >> 1) * 5 + 3
        if j + 1 >= limit:
            continue
        led = stations[j] | (stations[j + 1] << 8)
        if led < n:
            bit = turns[service]
            if (flags & 3) != 1:
                bit += 1
            dest[led] = int(dest[led]) | (1 << bit)


@micropython.viper
def index(r, holds: int, white: int, solid: int, enter: int):
    wanted = ptr32(r.wanted)
    masks = ptr32(r.masks)
    fades = ptr16(r.fade)
    phases = ptr16(r.phase)
    dipping = ptr8(r.dipping)
    src = ptr8(r.source)
    buf = ptr8(r.train)
    for i in range(int(len(r.masks))):
        new = int(wanted[i])
        if solid:
            new = (new | (new >> 1)) & holds
        if white:
            pair = 0
            if new & holds:
                pair = white
            if new & (holds << 1):
                pair |= white << 1
            new = pair
        old = int(masks[i])
        if new == old:
            continue
        masks[i] = new
        # Compare zero/one/two turns per hue, ignoring motion-only flips.
        # Test both presence and duplicates: A/A/B -> A/B/B must retarget.
        present = (old | (old >> 1)) ^ (new | (new >> 1))
        double = (old & (old >> 1)) ^ (new & (new >> 1))
        if ((present | double) & holds) == 0:
            continue
        j = i * 3
        src[j] = buf[j]
        src[j + 1] = buf[j + 1]
        src[j + 2] = buf[j + 2]
        fades[i] = enter
        phases[i] = 0
        dipping[i] = 0


@micropython.viper
def trains(r, colors, curves, ease, timing, dt: int, flags: int):
    # Same timeline as Renderer._trains. Only the current and following
    # turns need a palette lookup. No allocations inside the pixel loop.
    buf = ptr8(r.train)
    src = ptr8(r.source)
    masks = ptr32(r.masks)
    phases = ptr16(r.phase)
    fades = ptr16(r.fade)
    dipping = ptr8(r.dipping)
    resume = flags & 1
    rate_mode = flags >> 1
    fraction = ptr8(r.fraction)
    if rate_mode == 2:
        rates = ptr8(r.speeds)
    palette = ptr8(colors)
    wave = ptr8(curves[0])
    glide = ptr8(curves[1])
    shape = 1
    if rate_mode == 3:
        shape = 2
    smooth = ptr8(ease)
    span = int(timing[0])
    pulse = int(timing[1])
    period = int(timing[2])
    fade_ms = int(timing[3])
    for i in range(int(len(r.masks))):
        mask = int(masks[i])
        fade = fades[i]
        if not fade:
            if not mask:
                continue
            # A stopped single hue at peak already has its exact RGB in
            # train. Retargets enter with a fade, even on effect exit.
            if not (mask & (mask - 1)) and not (mask & 0x2AAAAAA) and not phases[i] and not dipping[i]:
                continue
        elapsed = dt
        if fade > fade_ms:
            fraction[i] = 0
            elapsed = 0
            fade = fade_ms
            if resume:
                fade = 0
        step = elapsed - fade
        if step < 0:
            step = 0
        if rate_mode == 3:
            # Pulse: same 2/5 clock for single and shared LEDs. The
            # 29-bit elapsed time can safely double in a Viper int.
            scaled = step * 2 + fraction[i] % 5
            fraction[i] = scaled % 5
            step = scaled // 5
        phase = phases[i]
        j = i * 3
        if not mask:
            buf[j] = 0
            buf[j + 1] = 0
            buf[j + 2] = 0
        else:
            # Remove the lowest set bit until only the selected one and
            # its successors remain. Bit order matches the Python renderer.
            bits = mask
            level = 255
            blend = 0
            tick = 0
            many = mask & (mask - 1)
            boundary = 0
            if many:
                count = 1
                while many:
                    count += 1
                    many &= many - 1
                tick = phase % span
                if tick == 0 or tick + step >= span:
                    boundary = 1
                phase = (phase + step) % (count * span)
                tick = phase % span
                slot = phase // span
                while slot:
                    bits &= bits - 1
                    slot -= 1
            # Skip empty groups of bits on the way to the next turn.
            turn = 0
            if not (bits & 65535):
                turn = 16
            elif not (bits & 255):
                turn = 8
            if not ((bits >> turn) & 15):
                turn += 4
            while not (bits & (1 << turn)):
                turn += 1
            if (mask & (mask - 1)) == 0:
                moving = turn & 1
                if moving:
                    if not phase and not dipping[i]:
                        step = 0
                    elif rate_mode == 1 or rate_mode == 2:
                        if rate_mode == 2:
                            rate = rates[i]
                        else:
                            rate = 72 + ((i * 40503 >> 10) & 63)
                        scaled = (step % (period * 128)) * rate + fraction[i]
                        fraction[i] = scaled & 127
                        step = scaled >> 7
                    # Latch the curve at peak, never on a mid-dip mode change.
                    if not phase or phase + step >= period:
                        dipping[i] = shape
                    phase = (phase + step) % period
                elif not phase or phase + step >= period or (dipping[i] != 2 and phase <= 200):
                    fraction[i] = 0
                    dipping[i] = 0
                    phase = 0
                else:
                    phase += step
                if dipping[i] == 2:
                    level -= glide[phase * 256 // period]
                elif phase > 200:
                    level -= wave[(phase - 200) * 256 // (period - 200)]
            else:
                if boundary:
                    dipping[i] = (turn & 1) * shape
                if tick < pulse:
                    if dipping[i] == 2:
                        level -= glide[tick * 256 // pulse]
                    elif dipping[i]:
                        level -= wave[tick * 256 // pulse]
                else:
                    blend = smooth[(tick - pulse) * 255 // (span - pulse)]
            a = (turn >> 1) * 3
            if blend:
                bits &= bits - 1
                if not bits:
                    bits = mask
                following = 0
                while not (bits & (1 << following)):
                    following += 1
                b = (following >> 1) * 3
                for k in range(3):
                    buf[j + k] = (palette[a + k] * (255 - blend) + palette[b + k] * blend + 127) // 255
            else:
                for k in range(3):
                    buf[j + k] = (palette[a + k] * level + 127) // 255
        phases[i] = phase
        if fade:
            fade -= elapsed
            if fade < 0:
                fade = 0
            w = smooth[fade * 255 // fade_ms]
            for k in range(3):
                buf[j + k] = (buf[j + k] * (255 - w) + src[j + k] * w + 127) // 255
        fades[i] = fade
