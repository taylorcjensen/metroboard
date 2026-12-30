"""Daily estimated train-seconds at reported LEDs, independent of rendering."""

from array import array

from .lights import _blend


_COLORS = ((4, 30, 175), (87, 5, 209), (196, 0, 125), (255, 18, 16),
           (255, 103, 0), (255, 222, 98))


class Heatmap:
    def __init__(self, atlas):
        self.atlas = atlas
        self.seconds = array('I', bytearray(4 * atlas.size))
        self.day = -1
        self.last = {}  # one watermark per committed feed, never per trip
        self.target = self.rgb = None
        self.dirty = self.fading = False
        self.tick = None

    def observe(self, name, batch, now_unix):
        stamp = batch.stamp
        if not stamp or not -30 <= now_unix - stamp <= 60:
            return
        day = stamp // 86400
        if day < self.day:
            return  # another feed already crossed UTC midnight
        counts = self.seconds
        if day != self.day:
            self.day = day
            self.last.clear()
            for i in range(len(counts)):
                counts[i] = 0
            self.dirty = True

        # Right-endpoint sampling. Don't credit an outage to the returning
        # snapshot. Seed all feeds equally, regardless of polling cadence.
        dt = stamp - self.last.get(name, stamp - 15)
        if dt <= 0:
            return
        self.last[name] = stamp
        if dt > 60:
            dt = 15
        entries = batch.entries
        for off in range(0, len(entries), 3):
            if entries[off + 2] != 255:  # skip withheld origins
                key = entries[off] | (entries[off + 1] << 8)
                led = self.atlas.led(key >> 1)
                counts[led] += dt
                self.dirty = True

    def _recolor(self):
        # A single unusually long terminal dwell shouldn't wash out the map.
        counts = self.seconds
        used = 0
        for value in counts:
            if value:
                used += 1
        ceiling = max(60, 2 * sum(counts) // max(1, used))
        target = self.target
        for i in range(len(counts)):
            j = 3 * i
            value = counts[i]
            if not value:
                target[j] = target[j + 1] = target[j + 2] = 0
            else:
                level = min(value, ceiling) * 1275 // ceiling
                k = min(4, level // 255)
                _blend(target, j, _COLORS[k], _COLORS[k + 1], level - k * 255)
        self.dirty = False
        self.fading = True

    def release(self):
        # Only the counts and watermarks persist while other scenes play.
        self.target = self.rgb = self.tick = None
        self.dirty = True

    def draw(self, frame, elapsed_ms):
        if self.rgb is None:
            self.target = bytearray(len(frame))
            self.rgb = bytearray(len(frame))
        if self.dirty:
            self._recolor()
        rgb = self.rgb
        tick = elapsed_ms // 3  # one channel step per 3 ms
        if self.fading:
            target = self.target
            step = 255 if self.tick is None else tick - self.tick
            if step < 0 or step >= 255:
                rgb[:] = target
                self.fading = False
            elif step:
                for j in range(len(rgb)):
                    delta = target[j] - rgb[j]
                    if delta > step:
                        rgb[j] += step
                    elif delta < -step:
                        rgb[j] -= step
                    elif delta:
                        rgb[j] = target[j]
                self.fading = rgb != target
        self.tick = tick
        frame[:] = rgb
