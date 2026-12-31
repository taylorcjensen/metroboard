"""HTTPS fetches with verified peers, bounded input and atomic feed replacement."""
import asyncio
from errno import ENOMEM
import gc
import ssl
import sys
import time

from .core import FEEDS
from .gtfs import Decoder, MAX_RECORD

# Optional C3 accelerator. Hosts and simulator inspection use the full decoder.
_projector = None

HOST = "api-endpoint.mta.info"
BASE = "/Dataservice/mtagtfsfeeds/nyct-v2%2Fgtfs"
_LIMIT = 2097152
_MAX_SWEEPS = 8  # bound TLS lifetime, not the request rate
_EPOCH = 946684800 if time.gmtime(0)[0] == 2000 else 0


def unix():
    return int(time.time()) + _EPOCH


def trust(root=None):
    if root is None:
        return ssl.create_default_context()  # simulator's OS trust store
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_mode = ssl.CERT_REQUIRED
    with open(root, "rb") as f:
        context.load_verify_locations(cadata=f.read())  # single DER root, MicroPython
    return context


def _ms():
    if hasattr(time, "ticks_ms"):
        return time.ticks_ms()
    return int(time.monotonic() * 1000)


def _elapsed(start):
    if hasattr(time, "ticks_diff"):
        return time.ticks_diff(_ms(), start)
    return _ms() - start


async def _line(reader):
    line = await reader.readline()
    if not line.endswith(b"\r\n") or len(line) > 2048:
        raise ValueError("invalid HTTP line")
    return line[:-2]


async def _body(reader, decoder, n, scratch):
    while n:
        if scratch is None:
            data = await reader.read(min(2048, n))
        else:
            # Never consume the CRLF or next chunk header. A nonblocking
            # MicroPython TLS stream can still report would-block after poll.
            view = scratch if n >= len(scratch) else scratch[:n]
            used = await reader.readinto(view)
            if used is None:
                await asyncio.sleep(0)
                continue
            data = view[:used]
        if not data:
            raise ValueError("truncated body")
        decoder.feed(data)
        if decoder.error:
            raise ValueError(decoder.error)
        n -= len(data)
        await asyncio.sleep(0)  # even on a fully buffered socket


async def response(reader, decoder, scratch=None, link=None):
    if not hasattr(reader, "readinto"):
        scratch = None
    status = (await _line(reader)).split()
    if len(status) < 2 or status[1] != b"200":
        raise ValueError("HTTP status")
    reusable = status[0] == b"HTTP/1.1"
    length = None
    chunked = False
    for _ in range(64):
        line = await _line(reader)
        if not line:
            break
        key, value = line.split(b":", 1)
        key, value = key.lower(), value.strip().lower()
        if key == b"connection":
            for token in value.split(b","):
                if token.strip() == b"close":
                    reusable = False
        if key == b"content-length":
            if length is not None or not value.isdigit():
                raise ValueError("invalid length")
            length = int(value)
        if key == b"transfer-encoding":
            if value != b"chunked" or chunked:
                raise ValueError("transfer encoding")
            chunked = True
        if key == b"content-encoding" and value != b"identity":
            raise ValueError("encoded body")
    else:
        raise ValueError("header count")
    if chunked and length is None:
        total = 0
        while True:
            size = int((await _line(reader)).split(b";", 1)[0], 16)
            if size < 0 or total + size > _LIMIT:
                raise ValueError("chunk length")
            if not size:
                # Reject trailers rather than relying on a connection close.
                if await _line(reader):
                    raise ValueError("unexpected trailers")
                break
            await _body(reader, decoder, size, scratch)
            if await _line(reader):
                raise ValueError("bad chunk delimiter")
            total += size
    elif not chunked and length and 0 < length <= _LIMIT:
        await _body(reader, decoder, length, scratch)
    else:
        raise ValueError("unframed body")
    stamp = decoder.finish()
    if link is not None:
        link.reusable = reusable
    return stamp


class _Link:
    """One poller per link. No pipelining or cross-host connection pool."""
    def __init__(self):
        self.reader = self.writer = None
        self.opens = self.gets = 0
        self.last = FEEDS[-1]
        self.retire = True

    async def close(self):
        writer = self.writer
        if writer is not None:
            self.reader = self.writer = None
            try:
                writer.close()
                await writer.wait_closed()
            except OSError:
                pass  # the peer may have already closed the idle socket


async def release_for_strip(board):
    # The strip can need native RAM while poll sleeps between GETs. Return
    # idle TLS buffers immediately without waking poll or cutting a response
    # short. An in-flight request checks release_tls before keeping its link.
    board.release_tls = True
    if board.idle_link is not None:
        await board.idle_link.close()


def _decoder(stage, record, arrival=False, watch=None):
    if arrival:
        from .arrival import Decoder as Predictions
        # Compact predictions do not depend on the optional native decoder.
        compact = sys.platform == "esp32" or _projector is not None
        decoder = Predictions(stage, record, compact and stage.details is None)
    elif _projector is not None and stage.details is None and watch is None:
        return _projector(stage, record)
    else:
        decoder = Decoder(stage.emit, record, stage)
    if watch is not None:
        from .leave import Departures
        decoder.departures = stage.departures = Departures(watch)
    return decoder


async def fetch(board, name, context, host=HOST, buffers=None, link=None):
    alerts = name == "alerts"
    cfg = board.control.values
    if not cfg["power"] or (alerts and cfg["disruptions"] != "On"):
        return
    if alerts:
        from . import disruptions
        if host != disruptions.HOST:
            raise ValueError("different alert host")
        path = disruptions.PATH
    elif name in FEEDS:
        path = BASE + ("" if name == "irt" else "-" + name)
    else:
        raise ValueError("unknown feed")
    single = link is None
    if single:
        link = _Link()
    keep = False
    try:
        if link.writer is None:
            board.release_tls = False
            link.reader, link.writer = await asyncio.open_connection(
                host, 443, ssl=context, server_hostname=host)
            link.opens += 1
        reader, writer = link.reader, link.writer
        # Power can change during DNS, TCP or TLS setup. Do not issue a GET
        # in that case. A GET already sent may finish its bounded response.
        if not cfg["power"] or (alerts and cfg["disruptions"] != "On"):
            return
        policy = "close" if single or (link.retire and name == link.last) else "keep-alive"
        writer.write(("GET " + path + " HTTP/1.1\r\nHost: " + host +
                      "\r\nAccept-Encoding: identity\r\nConnection: " + policy + "\r\n\r\n").encode())
        link.gets += 1
        await writer.drain()
        sent = _ms()
        board.receiving = True
        record, scratch = buffers or (None, None)
        if alerts:
            decoder = disruptions.Decoder(board.atlas, record)
            stamp = await response(reader, decoder, scratch, link)
            if not -30 <= unix() - stamp <= 60 or stamp < board.alert_stamp:
                raise ValueError("stale alerts")
            board.alert_stamp = stamp
            board.alerts = decoder.affected
            board.errors.pop(name, None)
        else:
            stage = board.stage(name)
            watch = board.control.watch
            decoder = _decoder(stage, record, cfg["motion"] == "Arrival",
                               watch if watch and name == watch[0] else None)
            stamp = await response(reader, decoder, scratch, link)
            board.commit(name, stage, stamp, unix())
        # A timeout, cancellation, invalid body or failed commit must discard
        # the stream. Never retry a possibly sent GET inside its interval.
        keep = (policy == "keep-alive" and link.reusable and
                board.control.values["power"] and not board.release_tls)
        return _elapsed(sent)
    finally:
        board.receiving = False
        if not keep:
            await link.close()


def buffers(chunk=2048):
    # Reserve contiguous blocks once before the C3 heap fragments.
    return bytearray(MAX_RECORD), memoryview(bytearray(chunk))


async def poll(board, context, host=HOST, online=None, once=False, scratch=None):
    """Space GETs globally. Count successful downloads toward the interval."""
    board.live = True
    gc.collect()
    if scratch is None:
        scratch = buffers()
    interval = {"Fast": 1250, "Standard": 2500, "Slow": 5000}
    last_alert = None
    # A new handshake needs a large contiguous native block on the C3.
    # Keep a healthy stream across polls, but periodically renew it. Never
    # change the request spacing or carry an unconsumed response forward.
    link = _Link()
    sweeps = 0
    try:
        while True:
            sweeps += 1
            link.opens = link.gets = 0
            link.last = FEEDS[-1]
            link.retire = once or sweeps >= _MAX_SWEEPS
            # Never start a second connection or a concurrent poller for alerts.
            # The optional snapshot gets a normal, rate-limited slot.
            for name in FEEDS + ("alerts",):
                if name == "alerts" and link.last != name:
                    break
                while not board.control.values["power"] or (online and not online()):
                    await link.close()
                    if not board.control.values["power"]:
                        if once:
                            return
                        await board.control.awake.wait()
                    else:
                        await asyncio.sleep(1)
                # Check near the end, not the start, of a potentially slow
                # sweep. Tell the final train GET whether to keep TLS open.
                if (name == FEEDS[-1] and board.control.values["disruptions"] == "On"
                        and (last_alert is None or not 0 <= _elapsed(last_alert) < 30000)):
                    link.last = "alerts"
                if name == "alerts":
                    if board.control.values["disruptions"] != "On":
                        break
                    last_alert = _ms()
                if board.release_tls:
                    await link.close()
                if link.writer is None or (board.control.values["motion"] == "Pulse" and name in board.feeds):
                    # Reclaim the last staging buffer before either a TLS
                    # handshake or a fresh set of packed run identifiers.
                    gc.collect()
                spent = 0
                try:
                    request = fetch(board, name, context, host, scratch, link=link)
                    spent = await asyncio.wait_for(request, 18) or 0
                except Exception as exc:
                    # Do not store exception objects: they can retain a TLS socket.
                    # mbedTLS allocation failure is reported as OSError
                    # ENOMEM, unlike a failed Python heap allocation.
                    if isinstance(exc, OSError) and exc.args and exc.args[0] == ENOMEM:
                        board.errors[name] = "MemoryError"
                    else:
                        board.errors[name] = type(exc).__name__
                # After errors, wait the whole interval. Never burst to catch up.
                remaining = interval[board.control.values["cadence"]] - spent
                if board.release_tls:
                    await link.close()
                board.idle_link = link if link.writer is not None else None
                try:
                    await asyncio.sleep(max(1, remaining) / 1000)
                finally:
                    board.idle_link = None
            board.last_sweep = (link.opens, link.gets)
            if once:
                return
            if link.retire:
                # Also close if the scheduled last GET was skipped.
                await link.close()
                sweeps = 0
    finally:
        await link.close()
