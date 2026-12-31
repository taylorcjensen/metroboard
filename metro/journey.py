"""Animated trips on the transfer wave's directed, timetable-free network."""
import os
from array import array

from .lights import _COLORS, _EASE, _put
from .wave import HOP, _INF, _times

_WALK = 255
_WHITE = (255, 255, 255)
_START = 480
_FINISH = 1250
_FADE = 520
_MASK = (1 << 29) - 1


def _pick(n):
    raw = os.urandom(2)
    return (raw[0] * 256 + raw[1]) % n


def _ride(rides, board, end, clock):
    # Trace an entire contiguous ride, never individual predecessor hops:
    # an earlier arrival on a different branch need not allow boarding here.
    i = 0
    while i < len(rides):
        limit = i + 2 + rides[i]
        for j in range(i + 3, limit):
            if rides[j] != end:
                continue
            for k in range(j - 1, i + 1, -1):
                if board[rides[k]] == clock - (j - k) * HOP:
                    return k, j, rides[i + 1]
        i = limit
    raise ValueError("missing journey leg")


def _trace(net, arrive, start, end):
    # Recover the wave's earliest *boarding* times from final arrival times.
    # Only an explicit walk (including self-transfers) or the origin qualifies.
    rides, walks = net.rides, net.walks
    board = _times(len(arrive))
    board[start] = 0
    for i in range(0, len(walks), 3):
        stop = walks[i + 1]
        when = arrive[walks[i]] + walks[i + 2]
        if when < board[stop]:
            board[stop] = when

    # Reverse triples: parent, outgoing hue, time. Keep parent IDs until draw.
    clock = arrive[end]
    path = array('H', (end, _WALK, clock))
    while clock:
        if board[end] == clock:
            for i in range(0, len(walks), 3):
                src = walks[i]
                if walks[i + 1] == end and arrive[src] + walks[i + 2] == clock:
                    end = src
                    clock = arrive[src]
                    path.append(end)
                    path.append(_WALK)
                    path.append(clock)
                    break
            else:
                raise ValueError("missing journey transfer")
        else:
            first, last, hue = _ride(rides, board, end, clock)
            for j in range(last - 1, first - 1, -1):
                clock -= HOP
                end = rides[j]
                path.append(end)
                path.append(hue)
                path.append(clock)
    path[1] = path[4]  # finish in the final leg's color
    return path


class Journey:
    def __init__(self, atlas, pairs, randomize):
        if not atlas.network or atlas.count < 2 or not (pairs or randomize):
            raise ValueError("missing journey network or pairs")
        self.atlas, self.pairs, self.randomize = atlas, pairs, randomize
        self._index = self._start = 0
        self.destination = pairs[0][0] if pairs else atlas.parent(_pick(atlas.count))
        self._next()

    def _next(self):
        atlas = self.atlas
        if self.randomize:
            origin = self.destination
        else:
            origin, destination = self.pairs[self._index]
            self._index = (self._index + 1) % len(self.pairs)
        start = atlas.find(origin)
        if len(origin) != 3 or start < 0:
            raise ValueError("invalid journey origin")
        arrive, _ = atlas.network.arrivals(start)
        if self.randomize:
            end = _pick(atlas.count - 1)
            if end >= start:
                end += 1
            for _ in range(atlas.count):
                if end != start and arrive[end] != _INF:
                    break
                end = (end + 1) % atlas.count
        else:
            end = atlas.find(destination) if len(destination) == 3 else -1
        if end < 0 or end == start or arrive[end] == _INF:
            raise ValueError("invalid or unreachable journey destination")
        self._path = _trace(atlas.network, arrive, start, end)
        self.origin, self.destination = origin, atlas.parent(end)
        self.duration = _START + arrive[end] + _FINISH

    def draw(self, frame, elapsed_ms):
        age = (elapsed_ms - self._start) & _MASK
        if age >= self.duration:
            # Don't route a backlog of invisible trips after a long pause.
            self._next()
            self._start = elapsed_ms
            age = 0
        for i in range(len(frame)):
            frame[i] = 0
        path = self._path
        t = max(0, age - _START)
        level = _EASE[min(255, (self.duration - age) * 255 // _FADE)]
        for i in range(len(path) - 3, -1, -3):
            pos = self.atlas.led(path[i]) * 3
            hue = path[i + 1]
            rgb = _WHITE if hue == _WALK else _COLORS[hue]
            if not i:
                _put(frame, pos, rgb, level)
                break
            if t >= path[i - 1]:
                _put(frame, pos, rgb, level // 3)
                continue
            # A colored head leaves a dim trail. Transfers pulse white even
            # when both platforms share one bulb, then take the new color.
            phase = (t - path[i + 2]) * 255 // (path[i - 1] - path[i + 2])
            dest = self.atlas.led(path[i - 3]) * 3
            if hue == _WALK:
                level -= _EASE[255 - abs(2 * phase - 255)] // 2
            if pos == dest:
                _put(frame, pos, rgb, level)
            else:
                w = _EASE[phase] * level // 255
                _put(frame, pos, rgb, level - 2 * w // 3)
                _put(frame, dest, rgb, w)
            break
