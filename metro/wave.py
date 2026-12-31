"""A timetable-independent transfer wave. All routing is by parent stop, not LED."""
from array import array

WAVE = "Transfer wave"
RANDOM = "Random"
HOP = 165             # visual milliseconds, not scheduled travel time
ORIGIN_HOLD = 290
SETTLE = 710
DISSOLVE = 760
_INF = 65535


def _times(n):
    return array("H", b"\xff\xff" * n)


class Network:
    """Directed ride patterns and directed transfer rules, packed as uint16s."""
    def __init__(self, primary, rides, walks, colors):
        self.primary, self.rides, self.walks = primary, rides, walks
        n = len(primary)
        if not n or max(primary) >= colors or not rides or len(walks) % 3:
            raise ValueError("bad network")
        i = 0
        while i < len(rides):
            end = i + 2 + rides[i]
            if end > len(rides) or end < i + 4 or rides[i + 1] >= colors:
                raise ValueError("bad ride")
            for j in range(i + 2, end):
                if rides[j] >= n:
                    raise ValueError("bad ride stop")
            i = end
        for i in range(0, len(walks), 3):
            if walks[i] >= n or walks[i+1] >= n or not walks[i+2]:
                raise ValueError("bad transfer")

    def arrivals(self, origin, local_line=None):
        # Round-based profile: staying aboard a trip can only go forward.
        # Reaching a platform doesn't make it a boarding point on another trip.
        # Only the origin and the destinations of explicit walks can do that.
        rides, walks = self.rides, self.walks
        n = len(self.primary)
        # SI has through locals in both directions. A shorter SI pattern
        # can be an express shortcut, or a redundant local short turn.
        local_stops = sum(h == local_line for h in self.primary) if local_line is not None else 0
        arrive, board = _times(n), _times(n)
        hue = bytearray(self.primary)
        arrive[origin] = board[origin] = 0
        for _ in range(n):
            i = 0
            while i < len(rides):
                length = rides[i]
                end = i + 2 + length
                line = rides[i + 1]
                if line == local_line and length < local_stops:
                    i = end
                    continue
                i += 2
                clock = _INF
                while i < end:
                    stop = rides[i]
                    if clock < arrive[stop]:
                        arrive[stop] = clock
                        hue[stop] = line
                    if board[stop] < clock:
                        clock = board[stop]
                    clock += HOP
                    i += 1
            changed = False
            for j in range(0, len(walks), 3):
                to = walks[j + 1]
                when = arrive[walks[j]] + walks[j + 2]
                if when < board[to]:
                    board[to] = when
                    changed = True
                    if when < arrive[to]:
                        arrive[to] = when
                        hue[to] = self.primary[to]
            if not changed:
                return arrive, hue
        raise ValueError("transfer routing did not converge")


class Wave:
    def __init__(self, atlas, origin):
        self.origin = origin
        # Only the wave uses all-stop SI service. Journey keeps express rides.
        from .lights import PALETTE
        times, colors = atlas.network.arrivals(atlas.find(origin), PALETTE["SI"])
        self.at = _times(atlas.size)
        self.hue = bytearray(atlas.size)
        # A bulb is a display resource, never an interchange. A second
        # platform on the same bulb still propagates on its own clock.
        for i, when in enumerate(times):
            led = atlas.led(i)
            if when < self.at[led]:
                self.at[led] = when
                self.hue[led] = colors[i]
        if max(times) == _INF or max(self.at) == _INF:
            raise ValueError("unreachable station")
        for i in range(atlas.size):
            if self.at[i]:
                self.at[i] += ORIGIN_HOLD
        self.full = max(self.at) + SETTLE
        self.duration = self.full + DISSOLVE
