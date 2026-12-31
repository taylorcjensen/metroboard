"""Local photo simulator. Run from the repo root: python3 -m tools.simulate."""
import argparse
import asyncio
import json
import time
from pathlib import Path

from metro.core import Board, FEEDS, MAX_WALK, NORMAL
from metro.degrees import COLORS
from metro.fetch import _decoder, poll, trust, unix
from metro.leave import Departures
from metro.wave import WAVE
from tools.local_atlas import DEFAULT, ROOT, load


def _json(value):
    return json.dumps(value, separators=(",", ":")).encode()


def _tick():
    return time.monotonic_ns() // 1_000_000


def preview(frame, brightness):
    """A screen has full-scale RGB channels, not the panel's GRB calibration."""
    return bytes((v * brightness + 127) // 255 for v in frame)


class Simulator:
    def __init__(self, folder=DEFAULT, replay=None, demo=False, origin=None):
        atlas, _, panel = load(folder)
        self.board = Board(atlas, inspect=True)
        if origin is not None and not self.board.control.change("origin", origin):
            raise ValueError("invalid startup station")
        services = json.loads((folder / "services.json").read_text())
        self.routes = {}
        for route, stops, _ in services:
            for stop in stops[:-1]:
                self.routes.setdefault(stop, set()).add(route)
        panel["services"] = {key: sorted(routes) for key, routes in self.routes.items()}
        panel["rail"] = list(self.board.control.rail or ())
        panel["degrees"] = COLORS
        panel["options"] = dict(self.board.control.options,
                                home=[atlas.parent(i) for i in range(atlas.count)])
        self.assets = {"/api/map": ("application/json", _json(panel)),
                       "/board.png": ("image/png", (folder / "board-photo.png").read_bytes())}
        for route, file, mime in (("/", "index.html", "text/html; charset=utf-8"),
                                  ("/board.js", "board.js", "text/javascript"),
                                  ("/board.css", "board.css", "text/css")):
            self.assets[route] = mime, (ROOT / "web" / file).read_bytes()
        self.mode = "demo" if demo else ("replay" if replay else "live")
        self.frozen = None
        self.start = _tick()
        self.viewed = asyncio.Event()
        self.demo_step = -1
        self.loaded_watch = None
        self.replay = replay
        if replay:
            for name in FEEDS:
                self._recording(name)
            self.frozen = max(b.stamp for b in self.board.feeds.values())
        elif demo:
            self.frozen = self.demo_epoch = unix()
            self.examples = {}
            self.patterns = sorted(services, key=lambda row: -row[2])
            for route, stops, _ in self.patterns:
                self.examples.setdefault(route, stops)
        self.frame = b""
        self.render()

    def _recording(self, name, watch=None):
        stage = self.board.stage()
        decoder = _decoder(stage, None, arrival=True, watch=watch)
        with (self.replay / (name + ".pb")).open("rb") as f:
            while True:
                data = f.read(768)
                if not data:
                    break
                decoder.feed(data)
        stamp = decoder.finish()
        self.board.commit(name, stage, stamp, stamp)

    def demo(self, step):
        self.demo_step = step
        stage = self.board.stage()
        # Fixed mixed-motion reference at 125 St. All other traffic changes.
        reference = self.board.atlas.led(self.board.atlas.find("A15"))
        stage.emit("A", "A15N", 1, "demo-A", "", 0, 2, 0)
        stage.emit("D", "A15S", 2, "demo-D", "", 0, 2, 0)
        for i, (route, path) in enumerate(self.examples.items()):
            for offset in range(0, len(path), 9):
                j = (step + i + offset) // 2
                reverse = bool((offset + i) & 1)
                parent = path[(-j if reverse else j) % len(path)]
                if self.board.atlas.led(self.board.atlas.find(parent)) == reference:
                    continue
                stop = parent + ("S" if reverse else "N")
                stage.emit(route, stop, 1 if (step + i + offset) % 2 else 2,
                           "demo-%s-%s" % (route, offset), "", 0, 2, 0)
        # Keep demo observations separate from real MTA forecasts and alerts.
        watch = self.board.control.watch
        if self.loaded_watch and watch != self.loaded_watch:
            self.board.feeds.pop(self.loaded_watch[0], None)
        if watch:
            name, route, platform = watch
            part = stage if name == "irt" else self.board.stage()
            part.departures = Departures(watch)
            if watch != self.loaded_watch:
                self.demo_anchor = self.frozen
            if route in self.routes.get(platform[:3], ()):
                # Fixed departures: changing the walk time moves the dots,
                # not the trains. Default walk gives minute 3, 8, etc.
                gap = 5 * 60
                first = self.demo_anchor + (5 + 3) * 60
                first += max(0, (self.frozen - first) // gap) * gap
                end = self.frozen + MAX_WALK + len(self.board.control.rail) * 60
                path = next(stops for line, stops, _ in self.patterns
                            if line == route and platform[:3] in stops[:-1])
                if platform[-1] == "S":
                    path = path[::-1]
                index = path.index(platform[:3])
                for due in range(first, end + gap, gap):
                    part.departures.times.append(due)
                    seconds = due - self.frozen
                    if not 0 <= seconds <= 16 * 60:
                        continue
                    # Synthetic approaching trains, with stable identities
                    # and a current stop distinct from the boarding stop.
                    pos = max(0, index - seconds // 180)
                    stop = path[pos] + platform[-1]
                    offset = part.emit(route, stop, 1 if seconds < 30 else 2,
                                       "demo-watch-%s" % due, "demo", self.frozen, pos + 2, 0)
                    part.departures.sequence = index + 2
                    part.departures.position(offset, stop, pos + 2, self.frozen)
            if part is not stage:
                self.board.commit(name, part, self.frozen, self.frozen)
        stage.eta = [self.frozen + 1 + (j * 19 + step * 7) % 120
                     for j in range(len(stage.details))]
        self.board.commit("irt", stage, self.frozen, self.frozen)
        self.board.alerts = bytearray(self.board.atlas.size)
        self.board.alerts[reference] = 1
        self.board.alert_stamp = self.frozen

    def render(self):
        ms = _tick() - self.start
        watch = self.board.control.watch
        if self.board.control.values["power"]:
            if self.mode == "demo":
                self.frozen = max(self.frozen, self.demo_epoch + ms // 1000)
                if ms // 3200 != self.demo_step or watch != self.loaded_watch:
                    self.demo(ms // 3200)
            elif self.replay and watch and watch != self.loaded_watch:
                self._recording(watch[0], watch)
            self.loaded_watch = watch
        frame = self.board.draw(ms, self.frozen or unix())
        self.frame = preview(frame, self.board.control.values["brightness"])

    async def animate(self):
        # The first viewer sees the origin even if the server started hours ago.
        await self.viewed.wait()
        while True:
            await self.board.control.awake.wait()
            if self.board.control.values["power"]:
                self.render()
            await asyncio.sleep(1 / 30)

    def state(self):
        board, now = self.board, self.frozen or unix()
        if not board.control.values["power"]:
            return dict(values=board.control.values, revision=board.control.revision, mode=self.mode,
                        trains=[], feeds=[], visible=0, wave_origin=None,
                        home_stop=board.control.home_name())
        board.refresh(now)
        countdown = board.renderer.countdown
        rail = ()
        leave_in = next_leave = mine = None
        if countdown and board.control.values["effect"] == NORMAL:
            if board.control.values["leave_by"]:
                rail = countdown.rail
            if countdown.times is not None:
                leave_in = sorted(countdown.remaining())
                next_leave = countdown.next_in
                if countdown.offset is not None:
                    mine = board.control.watch[0], countdown.offset // 3
        trains, feeds = [], []
        for name in FEEDS:
            part = board.feeds.get(name)
            age = max(0, now - part.stamp) if part else None
            if self.mode != "demo":
                feeds.append(dict(id=name, age=age, stale=part is not None and name not in board.active,
                                  error=board.errors.get(name), vehicles=part.count if part else 0,
                                  unplaced=part.unknown if part else 0, scheduled=part.future if part else 0))
            if name not in board.active:
                continue
            for i, key, route, moving in part.rows(board.control.values):
                led = board.atlas.led(key >> 1)
                if led in rail:
                    continue
                trip, date, seen, sequence = part.details[i]
                d = "S" if key & 1 else "N"
                trains.append(dict(led=led, route=route, direction=d, mine=mine == (name, i),
                                   stop=board.atlas.parent(key >> 1) + d, moving=moving,
                                   trip=trip, date=date, timestamp=seen, sequence=sequence,
                                   eta=part.eta[i] if hasattr(part, "eta") else 0))
        alerts = board.current_alerts(now)
        return dict(values=board.control.values, revision=board.control.revision, mode=self.mode,
                    feeds=feeds, trains=trains, visible=len(trains), now=now,
                    home_stop=board.control.home_name(), leave_in=leave_in, next_leave=next_leave,
                    scene_origin=getattr(board.renderer.scene, "origin", None),
                    destination=getattr(board.renderer.scene, "destination", None),
                    affected=([i for i, value in enumerate(alerts) if value and i not in rail]
                              if alerts is not None else None),
                    alert_error=board.errors.get("alerts"),
                    wave_origin=board.control.wave.origin if board.control.values["effect"] == WAVE else None)

    def route(self, method, path, data):
        if method == "GET":
            if path in self.assets:
                return self.assets[path]
            if path == "/api/frame":
                if not self.viewed.is_set():
                    self.start = _tick()
                    self.board.control.start = 0
                    self.viewed.set()
                    self.render()
                return "application/octet-stream", self.frame
            if path == "/api/state":
                return "application/json", _json(self.state())
        if method == "POST" and path == "/api/control":
            value = json.loads(data)
            if (type(value) is not dict or set(value) != {"field", "value"}
                    or not self.board.control.change(value["field"], value["value"])):
                raise ValueError("bad command")
            self.render()
            return "application/json", _json(self.state())
        raise ValueError("no route")

    async def request(self, reader, port):
        # Only a browser or CLI on loopback can access the private calibration.
        head = (await reader.readuntil(b"\r\n\r\n")).decode("ascii").split("\r\n")
        method, path, version = head[0].split()
        headers = {}
        for line in head[1:-2]:
            name, value = line.split(":", 1)
            name = name.strip().lower()
            if name in headers:
                raise ValueError("duplicate header")
            headers[name] = value.strip()
        host = headers.get("host")
        if (host not in ("127.0.0.1:%s" % port, "localhost:%s" % port)
                or "transfer-encoding" in headers
                or headers.get("sec-fetch-site") in ("cross-site", "same-site")
                or headers.get("origin", "http://" + host) != "http://" + host):
            raise ValueError("not local")
        if method == "POST" and headers.get("content-type") != "application/json":
            raise ValueError("not JSON")
        size = int(headers.get("content-length", "0"))
        if not 0 <= size <= 512:
            raise ValueError("length")
        return self.route(method, path, await reader.readexactly(size))

    async def handle(self, reader, writer):
        try:
            try:
                port = writer.get_extra_info("sockname")[1]
                mime, payload = await asyncio.wait_for(self.request(reader, port), 5)
                code = "200 OK"
            except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError,
                    asyncio.LimitOverrunError, RecursionError):
                mime, payload, code = "text/plain", b"Bad request", "400 Bad Request"
            writer.write(("HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                          "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
                          "Content-Security-Policy: default-src 'self'; img-src 'self' data:; "
                          "frame-ancestors 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'\r\n"
                          "Connection: close\r\n\r\n" % (code, mime, len(payload))).encode())
            writer.write(payload)
            await asyncio.wait_for(writer.drain(), 5)
        except (ConnectionError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()


async def main(args):
    sim = Simulator(args.atlas, args.replay, args.demo, args.origin)
    if args.once:
        if sim.mode == "live":
            await poll(sim.board, trust(), once=True)
        sim.render()
        state = sim.state()
        print(json.dumps({k: v for k, v in state.items() if k != "trains"}, indent=2))
        if any(f["stale"] or f["error"] for f in state["feeds"]):
            raise SystemExit("Not all feeds are current")
        return
    server = await asyncio.start_server(sim.handle, "127.0.0.1", args.port, limit=8192)
    print("NYC Metroboard · %s · http://127.0.0.1:%s/" %
          (sim.mode, server.sockets[0].getsockname()[1]), flush=True)
    jobs = [sim.animate(), server.serve_forever()]
    if sim.mode == "live":
        async def live():
            await sim.viewed.wait()
            await poll(sim.board, trust())
        jobs.append(live())
    async with server:
        await asyncio.gather(*jobs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path, help="freeze one local set of eight .pb snapshots")
    mode.add_argument("--demo", action="store_true", help="synthetic trains; no network")
    parser.add_argument("--once", action="store_true", help="print health once, without a server")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--origin", help="startup parent stop ID or Random")
    parser.add_argument("--atlas", type=Path, default=DEFAULT)
    try:
        asyncio.run(main(parser.parse_args()))
    except KeyboardInterrupt:
        pass
    except FileNotFoundError as error:
        raise SystemExit("Missing local input: %s. See STANDALONE.md." % error.filename)
