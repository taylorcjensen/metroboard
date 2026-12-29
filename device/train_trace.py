"""Optional serial diagnostics appended to a private Peak Hold build."""


class _Probe:
    # Never interpolate the payload, device configuration or exception text.
    _NAMES = ("JZ", "123", "G", "NQRW", "ACE", "7", "BDFM", "SIR", "456", "L")

    def __init__(self, watch):
        import time

        try:
            from machine import reset_cause
            cause = reset_cause()
        except ImportError:
            cause = -1
        self.clock = time
        self.watch = watch
        self.active = self.previous = set()
        self.seq = self.frames = self.gap = 0
        self.last = time.ticks_ms()
        print("PH1 B %d %d" % (self.last, cause))

    def accept(self, scene, data):
        # Inspect the accepted lists independently of the renderer's masks.
        self.seq = seq = (self.seq + 1) & 65535
        print("PH1 I %d %d %d" % (seq, self.clock.ticks_ms(), self.frames))
        seen = bytearray(len(scene.shown))
        active = set()
        count = shared = 0
        for i, name in enumerate(scene.routes):
            pair = data.get(name)
            if not pair:
                continue
            label = name if name in self._NAMES else "-"
            chunk = ""
            for motion in (0, 1):
                for led in pair[motion]:
                    if type(led) is not int or not 0 <= led < len(seen):
                        continue
                    mask = 1 + motion
                    # Duplicates within a list are not distinct indications.
                    if seen[led] == i * 2 + mask:
                        continue
                    if seen[led] and led not in active:
                        shared += 1
                        active.add(led)
                    seen[led] = i * 2 + mask
                    count += 1
                    chunk += "%03x" % (led * 2 + motion)
                    if len(chunk) == 30:
                        print("PH1 D %d %d %s %s" % (seq, i, label, chunk))
                        chunk = ""
            if chunk:
                print("PH1 D %d %d %s %s" % (seq, i, label, chunk))
        for led in self.watch:
            if led < len(seen) and seen[led]:
                active.add(led)
        # Observe missing indications through the next fade-out as well.
        self.active = self.previous | active
        self.previous = active
        print("PH1 E %d %d %d" % (seq, count, shared))

    def written(self, scene, pulsed):
        tick = self.clock.ticks_ms()
        self.gap = max(self.gap, self.clock.ticks_diff(tick, self.last))
        self.last = tick
        self.frames = frame = (self.frames + 1) & 0xffffff
        if frame % 64 == 1:
            import gc
            free = total = largest = -1
            if hasattr(gc, "mem_free"):
                free = gc.mem_free()
            try:
                import esp32
                total = largest = 0
                for region in esp32.idf_heap_info(esp32.HEAP_DATA):
                    total += region[1]
                    largest = max(largest, region[2])
            except ImportError:
                pass
            mode = int(pulsed) + 2 * int(scene.m.color_setting == "wht")
            print("PH1 H %d %d %d %d %d %d %d %d" % (
                self.seq, tick, frame, self.gap, free, total, largest, mode))
            self.gap = 0
        if not self.active:
            return
        # Only after strip.write returns. Read its GRB buffer, not a ramp
        # or predicted color. Sample changes, peaks, troughs and progress.
        buf = scene.m.parent.get_buffer()
        for led in self.active:
            phase = scene.phase[led]
            age = scene.age[led]
            slots = scene.slots[led]
            if frame % 6 and age not in (2, _FADE) and not (
                    slots > 1 and not age and phase % scene.steps in (0, 1, scene.steps // 3 + 1)):
                continue
            j = led * 3
            print("PH1 V %d %d %d %d %x %d %d %d %02x%02x%02x" % (
                self.seq, tick, frame, led, scene.shown[led], age, slots, phase,
                buf[j + 1], buf[j], buf[j + 2]))


def _with_trace(Scene, Trains, watch):
    # Keep the normal overlay and all non-train writes unchanged. A failed
    # observer must not trigger the renderer's fallback or block adoption.
    class TracedScene(Scene):
        def __init__(self, metro):
            super().__init__(metro)
            self.probe = None
            try:
                self.probe = _Probe(watch)
            except Exception:
                _status("PH1 X 1")

        def draw(self, pulsed):
            try:
                result = super().draw(pulsed)
            except Exception:
                _status("PH1 X 4")
                raise
            if self.probe and result is not None:
                try:
                    self.probe.written(self, pulsed)
                except Exception:
                    self.probe = None
                    _status("PH1 X 3")
            return result

    class TracedTrains(Trains):
        def adopt_trains(self, data):
            result = self.source.adopt_trains(data)
            if self.scene and self.scene.probe:
                try:
                    self.scene.probe.accept(self.scene, data)
                except Exception:
                    self.scene.probe = None
                    _status("PH1 X 2")
            return result

    return TracedScene, TracedTrains
