"""Compile the owner's directed service patterns and MTA parent-level transfer rules."""
import csv
import struct

from metro.lights import PALETTE

# A real passenger connection, not a subway transfer or an inferred rail edge.
# Whitehall Terminal (1 or R/W) <-> St George (SI), via the free NYC DOT ferry.
FERRY = (("142", "S31"), ("R27", "S31"), ("S31", "142"), ("S31", "R27"))


def transfer_rules(rows):
    rules = {}
    for row in rows:
        if any(row.get(k) for k in ("from_route_id", "to_route_id", "from_trip_id", "to_trip_id")):
            raise ValueError("expected parent-level rules, not route/trip overrides")
        edge = row["from_stop_id"], row["to_stop_id"]
        if edge in rules:
            raise ValueError("duplicate transfer rule")
        kind = int(row["transfer_type"] or 0)
        if kind == 3:
            rules[edge] = None
        elif kind in (0, 1, 2):
            seconds = int(row["min_transfer_time"]) if kind == 2 else 0
            if seconds < 0:
                raise ValueError("negative transfer time")
            # Use minimum walking times to separate slow and quick transfers.
            # This is a visual delay, not a timetable or a fare guarantee.
            rules[edge] = 110 + seconds
        else:
            raise ValueError("unsupported transfer rule")
    return rules


def compile_network(keys, services, rules, ferry=FERRY):
    index = {s: i for i, s in enumerate(keys)}
    primary = bytearray([255]) * len(keys)
    # A shorter contiguous fragment on the same route cannot add a ride.
    # Never splice two branches together just because they share a route ID.
    kept = []
    for route, path, frequency in sorted(services, key=lambda r: -len(r[1])):
        if len(path) < 2:
            continue
        signature = " ".join(path)
        if any(route == r and signature in seq for r, _, _, seq in kept):
            continue
        kept.append((route, path, frequency, signature))
    rides = []
    for route, path, _, _ in sorted(kept, key=lambda row: -row[2]):
        hue = PALETTE[route]
        rides.extend((len(path), hue))
        for stop in path:
            i = index[stop]
            rides.append(i)
            if primary[i] == 255:
                primary[i] = hue
    links = rules.copy()
    for pair in ferry:
        links.setdefault(pair, 1350)
    walks = []
    for (a, b), delay in sorted(links.items()):
        if delay is not None:
            walks.extend((index[a], index[b], delay))
    out = bytearray(primary)
    for words in (rides, walks):
        out.extend(struct.pack("<H%dH" % len(words), len(words), *words))
    return out


def network_data(folder, keys, services):
    with (folder / "transfers.txt").open(newline="", encoding="utf-8-sig") as f:
        return compile_network(keys, services, transfer_rules(csv.DictReader(f)))
