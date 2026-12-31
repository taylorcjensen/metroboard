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


# Clearing and reindexing happen only on a new snapshot or a settings
# change. Keep them in bytecode: Viper functions occupy executable RAM
# for the entire boot, competing with TLS, Wi-Fi and the strip driver.
def clear(r):
    dest, targets = r.wanted, r.targets
    for i in range(len(dest)):
        dest[i] = 0
    if targets is not None:
        for i in range(len(targets)):
            targets[i] = 0


@micropython.viper
def project(r, batch, codes, route: int, direction: int):
    # Batch.emit packs checked station keys and service IDs, not raw GTFS.
    # Check each variable offset again before using it as a pointer index.
    dest = ptr32(r.wanted)
    tracking = 0
    if r.targets and batch.beats:
        tracking = int(len(batch.beats))
        beats = ptr16(batch.beats)
        targets = ptr16(r.targets)
        origins = ptr16(r.origins)
        first = int(r.first)
        now = int(r.clock) + 1
    entries = ptr8(batch.entries)
    stations = ptr8(batch.atlas.rows)
    turns = ptr8(codes)
    n = int(len(r.wanted))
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
            row = off // 3 - 1
            if row < tracking:
                beat = beats[row]
                if (flags & 3) != 1 and (not beat or beat == 0x4000):
                    if beat:
                        beats[row] = beat = now
                    else:
                        beats[row] = first
                        beat = first | 0x8000
                prev = origins[led]
                chosen = targets[led]
                if beat and (not chosen or beat == prev or (chosen != prev and beat < chosen)):
                    targets[led] = beat


def index(r, holds, white, solid, enter, pulse):
    wanted, masks = r.wanted, r.masks
    switch = pulse != r.pulse
    clock = r.clock
    origins, targets, fraction = r.origins, r.targets, r.fraction
    fades, phases, dipping = r.fade, r.phase, r.dipping
    src, buf = r.source, r.train
    for i in range(len(masks)):
        new = wanted[i]
        if solid:
            new = (new | (new >> 1)) & holds
        if white:
            pair = 0
            if new & holds:
                pair = white
            if new & (holds << 1):
                pair |= white << 1
            new = pair
        old = masks[i]
        prior = beat = swap = 0
        if targets is not None:
            prior = origins[i]
            origins[i] = 0
            if new and not (new & (new - 1)):
                beat = targets[i]
                if new & (holds << 1):
                    origins[i] = beat & 0x7fff
                    if old and origins[i] and prior != origins[i]:
                        swap = 1
                elif prior and prior != beat:
                    swap = 1
        if switch and (new & (new >> 1) & holds):
            swap = 1  # mixed turns change length on entry to or exit from Pulse
        if new == old and not swap:
            continue
        masks[i] = new
        # Parked at peak: a same-hue join or departure needs no entry fade.
        if pulse and (old & holds) and not (old & (old - 1)) and not fades[i] and not phases[i]:
            if new == (old | (old << 1)) or (new == (old << 1) and beat == clock + 1):
                fades[i] = enter + 1
                continue
        # Compare zero/one/two turns per hue, ignoring motion-only flips.
        # Test both presence and duplicates: A/A/B -> A/B/B must retarget.
        present = (old | (old >> 1)) ^ (new | (new >> 1))
        double = (old & (old >> 1)) ^ (new & (new >> 1))
        if not swap and ((present | double) & holds) == 0:
            continue
        j = i * 3
        fade = enter
        # As in portable._index, keep the outgoing pulse live unless
        # another update interrupted an existing blend.
        if prior and not fades[i] and dipping[i] == 2:
            hue = 0
            while old > 3:
                old >>= 2
                hue += 1
            src[j] = hue
            src[j + 1] = prior & 255
            src[j + 2] = prior >> 8
            fade |= 0x4000
        else:
            src[j] = buf[j]
            src[j + 1] = buf[j + 1]
            src[j + 2] = buf[j + 2]
        phases[i] = 0
        dipping[i] = 0
        if beat and (not (beat & 0x8000) or r.in_effect):
            scaled = (clock + 6001 - (beat & 0x7fff)) % 6000 * 2
            phases[i] = scaled // 5
            fraction[i] = scaled % 5
            dipping[i] = 2
            fade |= 0x8000
        fades[i] = fade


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
    clock = int(r.clock)
    moving_bits = 0x2AAAAAA
    for i in range(int(r.size)):
        mask = int(masks[i])
        live = fades[i] & 0xc000
        fade = fades[i] & 0x3fff
        if not fade:
            if not mask:
                continue
            # A stopped single hue at peak already has its exact RGB in
            # train. Retargets enter with a fade, even on effect exit.
            if not (mask & (mask - 1)) and not (mask & moving_bits) and not phases[i] and not dipping[i]:
                continue
        elapsed = dt
        if fade > fade_ms:
            if not (live & 0x8000):
                fraction[i] = 0
            elapsed = 0
            if resume or fade > fade_ms + 1:
                fade = 0
            else:
                fade = fade_ms
        step = elapsed - fade
        if live & 0x8000:
            step = elapsed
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
            paired = 0
            if many:
                # Fold each same-hue hold into the moving turn. Only a
                # change to a different hue needs the extra blend time.
                pairs = 0
                if rate_mode == 3:
                    pairs = mask & (mask << 1) & moving_bits
                    bits ^= pairs >> 1
                extra = 0
                if bits & (bits - 1):
                    extra = span - pulse
                cycle = 0
                left = bits
                while left:
                    cycle += span
                    if left & -left & pairs:
                        cycle += extra
                    left &= left - 1
                phase = (phase + step) % cycle
                tick = phase
                while bits:
                    paired = bits & -bits & pairs
                    width = span
                    if paired:
                        width += extra
                    if tick < width:
                        break
                    tick -= width
                    bits &= bits - 1
            turn = 0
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
                if tick <= step:
                    dipping[i] = (turn & 1) * shape
                duration = pulse
                if paired:
                    tick -= span - period
                    if tick < 0:
                        tick = 0
                    duration = period
                if tick < duration:
                    if dipping[i] == 2:
                        level -= glide[tick * 256 // duration]
                    elif dipping[i]:
                        level -= wave[tick * 256 // duration]
                else:
                    blend = smooth[(tick - duration) * 255 // (span - pulse)]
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
            if live & 0x4000:
                a = src[j] * 3
                age = (clock + 6001 - (src[j+1] | (src[j+2] << 8))) % 6000
                level = 255 - glide[(age * 2 // 5) * 256 // period]
            for k in range(3):
                old = src[j + k]
                if live & 0x4000:
                    old = (palette[a + k] * level + 127) // 255
                buf[j + k] = (buf[j + k] * (255 - w) + old * w + 127) // 255
        if fade:
            fade |= live
        fades[i] = fade
