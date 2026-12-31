"""Simulator and non-Viper train rendering. Not imported on the native path."""
from .lights import (_COLORS, _DIP, _EASE, _ENTER, _FADE, _HOLDS, _PERIOD, _TURN,
                     _PULSE, _WAVE, _WHITE_BIT, _blend, _put)


def _index(rdr, white, solid):
    # Intern turn lists within this snapshot only. The low bit of each
    # turn is the motion flag; the remaining bits index the palette.
    cache = {0: b''}
    for i, mask in enumerate(rdr.wanted):
        if solid:
            mask = (mask | (mask >> 1)) & _HOLDS
        if white:
            hold = _WHITE_BIT if mask & _HOLDS else 0
            dip = _WHITE_BIT << 1 if mask & (_HOLDS << 1) else 0
            mask = hold | dip
        new = cache.get(mask)
        if new is None:
            new = bytes(j for j in range(2 * len(_COLORS)) if mask & (1 << j))
            cache[mask] = new
        old = rdr.turns[i]
        if old == new:
            continue
        rdr.turns[i] = new
        # Pure motion changes leave the clock and in-flight dip intact.
        if len(old) == len(new) and all((a >> 1) == (b >> 1) for a, b in zip(old, new)):
            continue
        j = 3 * i
        for k in range(j, j + 3):
            rdr.source[k] = rdr.train[k]
        rdr.fade[i] = _ENTER
        rdr.phase[i] = 0
        rdr.dipping[i] = 0
    rdr.style = (white, solid)


def trains(rdr, dt, white, solid, rate_mode, changed):
    if changed:
        _index(rdr, white, solid)
    buf, src = rdr.train, rdr.source
    fades = rdr.fade
    shape = 2 if rate_mode == 3 else 1
    for i, turns in enumerate(rdr.turns):
        fade = fades[i]
        if not fade and not turns:
            continue
        j = i * 3
        # New turns enter at peak; don't charge the previous frame's
        # elapsed time to an update first observed on this frame.
        elapsed = dt
        if fade == _ENTER:
            rdr.fraction[i] = 0
            fade, elapsed = (0 if rdr.in_effect else _FADE), 0
        step = max(0, elapsed - fade)
        if rate_mode == 3:
            # Slow only the phase clock, not the entry fade. Carry fifths
            # across frames; a leftover from another rate must stay sub-tick.
            scaled = step * 2 + rdr.fraction[i] % 5
            rdr.fraction[i] = scaled % 5
            step = scaled // 5
        phase = rdr.phase[i]
        if not turns:
            buf[j] = buf[j + 1] = buf[j + 2] = 0
        elif len(turns) == 1:
            turn = turns[0]
            if turn & 1:
                if not phase and not rdr.dipping[i]:
                    step = 0  # a new departure starts at peak
                elif rate_mode == 1 or rate_mode == 2:
                    # Scatter adjacent LEDs across stable, mostly slow rates.
                    # Reduce long gaps before multiplying (32-bit Viper).
                    rate = rdr.speeds[i] if rate_mode == 2 else 72 + ((i * 40503 >> 10) & 63)
                    scaled = (step % (_PERIOD * 128)) * rate + rdr.fraction[i]
                    rdr.fraction[i] = scaled & 127
                    step = scaled >> 7
                # Switching motions must not change the curve halfway through a dip.
                if not phase or phase + step >= _PERIOD:
                    rdr.dipping[i] = shape
                phase = (phase + step) % _PERIOD
            elif not phase or phase + step >= _PERIOD or (rdr.dipping[i] != 2 and phase <= 200):
                rdr.fraction[i] = rdr.dipping[i] = 0
                phase = 0
            else:
                phase += step
            if rdr.dipping[i] == 2:
                dip = _PULSE[phase * 256 // _PERIOD]
            else:
                dip = _WAVE[max(0, phase - 200) * 256 // (_PERIOD - 200)]
            _put(buf, j, _COLORS[turn >> 1], 255 - dip)
        else:
            # Sample motion only at a turn boundary, including skipped
            # boundaries. Both ends of every color blend are peaks.
            boundary = phase % _TURN == 0 or phase % _TURN + step >= _TURN
            phase = (phase + step) % (_TURN * len(turns))
            slot, tick = phase // _TURN, phase % _TURN
            turn = turns[slot]
            a = _COLORS[turn >> 1]
            if boundary:
                rdr.dipping[i] = shape if turn & 1 else 0
            if tick < _DIP:
                curve = _PULSE if rdr.dipping[i] == 2 else _WAVE
                dip = curve[tick * 256 // _DIP] if rdr.dipping[i] else 0
                _put(buf, j, a, 255 - dip)
            else:
                b = _COLORS[turns[(slot + 1) % len(turns)] >> 1]
                _blend(buf, j, a, b, _EASE[(tick - _DIP) * 255 // (_TURN - _DIP)])
        rdr.phase[i] = phase
        if fade:
            fade = max(0, fade - elapsed)
            weight = _EASE[fade * 255 // _FADE]
            for k in range(j, j + 3):
                buf[k] += ((src[k] - buf[k]) * weight + 127) // 255
        rdr.fade[i] = fade
    rdr.frame[:] = buf
