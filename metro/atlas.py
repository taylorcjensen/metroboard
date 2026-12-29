"""Compact local calibration. Parents are sorted 3-byte ASCII keys + LE16 LED."""
from array import array

from .lights import PALETTE
from .wave import Network


def _read(f, size):
    b = f.read(size)
    if b is None or len(b) != size:
        raise ValueError("short atlas")
    return b


def _number(f):
    b = _read(f, 2)
    return b[0] | (b[1] << 8)


class Atlas:
    def __init__(self, f):
        version = _read(f, 4)
        if version not in (b"NYC1", b"NYC2"):
            raise ValueError("atlas version")
        self.size = _number(f)
        parents = _number(f)
        paths = _number(f)
        if not (1 <= self.size <= 464 and 1 <= parents <= 1024 and 1 <= paths <= 128):
            raise ValueError("atlas size")
        self.xy = _read(f, self.size * 2)
        self.rows = _read(f, parents * 5)
        self.count = parents
        self.paths = []
        for i in range(parents):
            if self.led(i) >= self.size:
                raise ValueError("bad station")
        for _ in range(paths):
            length = _number(f)
            if not 1 <= length <= self.size:
                raise ValueError("bad path size")
            # Both the C3 and supported simulator hosts are little-endian.
            path = array("H", _read(f, length * 2))
            if max(path) >= self.size:
                raise ValueError("bad path")
            self.paths.append(path)
        self.network = None
        if version == b"NYC2":
            primary = _read(f, parents)
            rides = array("H", _read(f, 2 * _number(f)))
            walks = array("H", _read(f, 2 * _number(f)))
            self.network = Network(primary, rides, walks, max(PALETTE.values()) + 1)
        if f.read(1):
            raise ValueError("trailing atlas data")

    def parent(self, index):
        return self.rows[index * 5:index * 5 + 3].decode()

    def led(self, index):
        j = index * 5 + 3
        return self.rows[j] | (self.rows[j + 1] << 8)

    def find(self, stop):
        if len(stop) == 4 and stop[3] in ("N", "S"):
            stop = stop[:3]
        if len(stop) != 3:
            return -1
        key = stop.encode()
        lo, hi = 0, self.count
        while lo < hi:
            mid = (lo + hi) >> 1
            off = mid * 5
            test = self.rows[off:off + 3]
            if key == test:
                return mid
            if key < test:
                hi = mid
            else:
                lo = mid + 1
        return -1
