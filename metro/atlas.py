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


class _Words:
    """Window over one validated table of little-endian uint16s on flash."""
    def __init__(self, path, offset, size):
        self.path, self.offset, self.size = path, offset, size
        self.start = -1
        self.data = None

    def __len__(self):
        return self.size

    def __getitem__(self, i):
        if not 0 <= i < self.size:
            raise IndexError
        if self.data is None or not self.start <= i < self.start + len(self.data):
            start = i & ~511
            n = min(512, self.size - start)
            with open(self.path, "rb") as f:
                f.seek(self.offset + 2 * start)
                self.data = array("H", _read(f, 2 * n))
            self.start = start
        return self.data[i - self.start]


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
        self._paths_at = f.tell()
        self._count = paths
        for i in range(parents):
            if self.led(i) >= self.size:
                raise ValueError("bad station")
        self.paths = self._paths(f)
        self.network = None
        if version == b"NYC2":
            primary = _read(f, parents)
            self._rides_at = f.tell() + 2
            rides = array("H", _read(f, 2 * _number(f)))
            self._walks_at = f.tell() + 2
            walks = array("H", _read(f, 2 * _number(f)))
            self.network = Network(primary, rides, walks, max(PALETTE.values()) + 1)
        if f.read(1):
            raise ValueError("trailing atlas data")

    def _paths(self, f):
        paths = []
        for _ in range(self._count):
            length = _number(f)
            if not 1 <= length <= self.size:
                raise ValueError("bad path size")
            path = array("H", _read(f, length * 2))
            if max(path) >= self.size:
                raise ValueError("bad path")
            paths.append(path)
        return paths

    def _read_paths(self):
        with open(self._path, "rb") as f:
            f.seek(self._paths_at)
            return self._paths(f)

    def compact(self, path):
        # Call after the initial routing pass, before creating the renderer.
        # Reuse the validated file for later origin changes and map effects.
        self._path = path
        self.paths = self._read_paths
        net = self.network
        if net:
            net.rides = _Words(path, self._rides_at, len(net.rides))
            net.walks = _Words(path, self._walks_at, len(net.walks))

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
        # Compare the sorted ASCII keys as 24-bit integers. A slice at
        # every probe creates garbage for every vehicle in the live feed.
        raw = stop.encode()
        if len(raw) != 3:
            return -1
        key = (raw[0] << 16) | (raw[1] << 8) | raw[2]
        rows = self.rows
        lo, hi = 0, self.count
        while lo < hi:
            mid = (lo + hi) >> 1
            off = mid * 5
            test = (rows[off] << 16) | (rows[off + 1] << 8) | rows[off + 2]
            if key == test:
                return mid
            if key < test:
                hi = mid
            else:
                lo = mid + 1
        return -1
