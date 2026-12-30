"""Six Degrees: minimize transfers first, then ride hops for the reveal."""
import os
from array import array

CYCLE = 15000
_REVEAL = 8500
_FADE = 320
# Direct, one, two, three, four, five, six or more transfers.
COLORS = ((0, 255, 50), (0, 223, 255), (255, 133, 0), (255, 0, 143),
          (136, 0, 255), (20, 55, 255), (255, 8, 0))
_WHITE = (255, 255, 255)
# Packed lexicographic cost. Even the whole rides table fits in 16 bits;
# an optimal path never needs to board the same pattern twice.
_TRANSFER = 1 << 16
_INF = 1 << 28


def _costs(network, origin):
    rides, walks = network.rides, network.walks
    n = len(network.primary)
    arrive = array('I', bytes(4 * n))
    board = array('I', bytes(4 * n))
    for i in range(n):
        arrive[i] = board[i] = _INF
    arrive[origin] = board[origin] = 0
    # In each round scan entire directed patterns, never switching trips
    # at a common stop unless an explicit transfer permits reboarding.
    for _ in range(n):
        i = 0
        while i < len(rides):
            end = i + 2 + rides[i]
            i += 2
            cost = _INF
            while i < end:
                stop = rides[i]
                if cost < arrive[stop]:
                    arrive[stop] = cost
                if board[stop] < cost:
                    cost = board[stop]
                cost += 1
                i += 1
        changed = False
        for j in range(0, len(walks), 3):
            dest = walks[j + 1]
            cost = arrive[walks[j]] + _TRANSFER
            if cost < board[dest]:
                board[dest] = cost
                changed = True
                if cost < arrive[dest]:
                    arrive[dest] = cost
        if not changed:
            return arrive
    raise ValueError('transfer routing did not converge')


class Degrees:
    def __init__(self, atlas, origins, randomize):
        self.atlas = atlas
        self.origins = origins
        self.randomize = randomize
        self._cycle = -1
        self._index = -1
        self._at = array('I', bytes(4 * atlas.size))
        self._color = bytearray(atlas.size)
        self._select(0)

    def _select(self, cycle):
        atlas = self.atlas
        if self.randomize:
            skip = self._index >= 0 and atlas.count > 1
            raw = os.urandom(2)
            index = (raw[0] * 256 + raw[1]) % (atlas.count - skip)
            if skip and index >= self._index:
                index += 1
        else:
            index = atlas.find(self.origins[cycle % len(self.origins)])
        self._cycle = cycle
        if index == self._index:
            return
        self._index = index
        self.origin = atlas.parent(index)
        costs = _costs(atlas.network, index)
        at, color = self._at, self._color
        # Merge only for display, reusing the reveal buffer as scratch.
        for led in range(atlas.size):
            at[led] = _INF
        for i, cost in enumerate(costs):
            led = atlas.led(i)
            if cost < at[led]:
                at[led] = cost
        # Reserve color 0 for the origin. Pause briefly for handoffs,
        # then scale the whole spread to fit the cycle.
        longest = 1
        for led, cost in enumerate(at):
            if cost == _INF:
                color[led] = 255
            else:
                transfers = cost >> 16
                color[led] = min(len(COLORS), transfers + 1) if cost else 0
                at[led] = (cost & 65535) + 5 * transfers
                if at[led] > longest:
                    longest = at[led]
        for led, rank in enumerate(color):
            if 0 < rank < 255:
                at[led] = 300 + at[led] * _REVEAL // longest

    def draw(self, frame, elapsed_ms):
        if self.randomize or len(self.origins) > 1:
            cycle = elapsed_ms // CYCLE
            if cycle != self._cycle:
                self._select(cycle)
            elapsed_ms %= CYCLE
        j = 0
        for led, rank in enumerate(self._color):
            age = elapsed_ms - self._at[led]
            if rank == 255 or age < 0:
                frame[j] = frame[j + 1] = frame[j + 2] = 0
            else:
                rgb = COLORS[rank - 1] if rank else _WHITE
                if rank and age < _FADE:
                    frame[j] = rgb[0] * age // _FADE
                    frame[j + 1] = rgb[1] * age // _FADE
                    frame[j + 2] = rgb[2] * age // _FADE
                else:
                    frame[j], frame[j + 1], frame[j + 2] = rgb
            j += 3
