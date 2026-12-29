"""Decode Peak Hold trace records from stdin. Never echo raw serial text."""

import json
import re
import sys


class Decoder:
    def __init__(self):
        self.pending = self.current = None

    def feed(self, line):
        # A USB stream can contain boot noise and private application logs.
        if not line.startswith(b"PH1 ") or len(line) > 128:
            return
        fields = line.rstrip(b"\r\n").split(b" ")
        if len(fields) < 3:
            return
        kind, values = fields[1], fields[2:]
        if kind == b"D":
            if self.pending is None or len(values) != 4:
                return
            seq, i, name, packed = values
            if not (seq == str(self.pending["seq"]).encode()
                    and re.fullmatch(rb"[0-9]|1[0-4]", i)
                    and name in (b"JZ", b"123", b"G", b"NQRW", b"ACE", b"7",
                                 b"BDFM", b"SIR", b"456", b"L", b"-")
                    and re.fullmatch(rb"(?:[0-9a-f]{3}){1,10}", packed)):
                return
            for pos in range(0, len(packed), 3):
                led, moving = divmod(int(packed[pos:pos + 3], 16), 2)
                if led >= 464:
                    self.pending = None
                    return
                row = self.pending["leds"].setdefault(led, {})
                bit = 1 << (int(i) + 15 * moving)
                row[bit] = name.decode() + (":moving" if moving else ":stopped")
            return
        if kind == b"V" and len(values) == 9:
            mask, rgb = values[4], values[8]
            if not (re.fullmatch(rb"[0-9a-f]{1,8}", mask)
                    and re.fullmatch(rb"[0-9a-f]{6}", rgb)):
                return
            values = values[:4] + values[5:8]
        elif kind == b"V":
            return
        if not all(re.fullmatch(rb"-?[0-9]{1,16}", x) for x in values):
            return
        nums = tuple(map(int, values))
        if kind == b"B" and len(nums) == 2:
            self.pending = self.current = None
            return dict(event="start", ms=nums[0], reset_cause=nums[1])
        if kind == b"X" and len(nums) == 1:
            return dict(event="fault", stage=nums[0])
        if kind == b"I" and len(nums) == 3:
            self.current = None
            self.pending = dict(seq=nums[0], ms=nums[1], frame=nums[2], leds={})
        if kind == b"E" and len(nums) == 3:
            seq, count, shared = nums
            item, self.pending = self.pending, None
            self.current = None
            if (not item or item["seq"] != seq
                    or sum(map(len, item["leds"].values())) != count
                    or sum(len(row) > 1 for row in item["leds"].values()) != shared):
                return dict(event="incomplete", seq=seq)
            self.current = item
            return dict(item, event="input", shared=shared,
                        leds={led: list(row.values()) for led, row in item["leds"].items()})
        if kind == b"H" and len(nums) == 8:
            seq, ms, frame, gap, heap, free, largest, mode = nums
            return dict(event="health", seq=seq, ms=ms, frame=frame, max_gap_ms=gap,
                        heap=heap, idf_free=free, largest=largest,
                        pulsed=bool(mode & 1), white=bool(mode & 2))
        if kind == b"V":
            seq, ms, frame, led, age, slots, phase = nums
            expected = None
            if self.current and seq == self.current["seq"]:
                expected = sum(self.current["leds"].get(led, {}))
            return dict(event="sample", seq=seq, ms=ms, frame=frame, led=led,
                        expected=expected, shown=int(mask, 16), age=age, slots=slots,
                        phase=phase, rgb=rgb.decode())


if __name__ == "__main__":
    decoder = Decoder()
    for line in sys.stdin.buffer:
        record = decoder.feed(line)
        if record:
            print(json.dumps(record), flush=True)
