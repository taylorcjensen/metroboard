"""HTTPS fetches with verified peers, bounded input and atomic feed replacement."""
import asyncio
import gc
import ssl
import time

from .core import FEEDS
from .gtfs import Decoder, MAX_RECORD

HOST = "api-endpoint.mta.info"
BASE = "/Dataservice/mtagtfsfeeds/nyct-v2%2Fgtfs"
_LIMIT = 2097152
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


async def response(reader, decoder, scratch=None):
    if not hasattr(reader, "readinto"):
        scratch = None
    status = (await _line(reader)).split()
    if len(status) < 2 or status[1] != b"200":
        raise ValueError("HTTP status")
    length = None
    chunked = False
    for _ in range(64):
        line = await _line(reader)
        if not line:
            break
        key, value = line.split(b":", 1)
        key, value = key.lower(), value.strip().lower()
        if key == b"content-length":
            if length is not None:
                raise ValueError("duplicate length")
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
    return decoder.finish()


async def fetch(board, name, context, host=HOST, buffers=None):
    if name not in FEEDS:
        raise ValueError("unknown feed")
    if not board.control.values["power"]:
        return
    path = BASE + ("" if name == "irt" else "-" + name)
    reader, writer = await asyncio.open_connection(host, 443, ssl=context, server_hostname=host)
    try:
        # Power can change during DNS, TCP or TLS setup. Do not issue a GET
        # in that case. A GET already sent may finish its bounded response.
        if not board.control.values["power"]:
            return
        writer.write(("GET " + path + " HTTP/1.1\r\nHost: " + host +
                      "\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n").encode())
        await writer.drain()
        sent = _ms()
        board.receiving = True
        stage = board.stage()
        record, scratch = buffers or (None, None)
        stamp = await response(reader, Decoder(stage.emit, record), scratch)
        board.commit(name, stage, stamp, unix())
        return _elapsed(sent)
    finally:
        board.receiving = False
        writer.close()
        await writer.wait_closed()


async def poll(board, context, host=HOST, online=None, once=False):
    """Space GETs globally. Count successful downloads toward the interval."""
    board.live = True
    # One request at a time. Reserve contiguous blocks once, before TLS and
    # the live snapshots fragment the C3 heap. Never reuse parser state.
    gc.collect()
    buffers = (bytearray(MAX_RECORD), memoryview(bytearray(2048)))
    interval = {"Fast": 1250, "Standard": 2500, "Slow": 5000}
    while True:
        for name in FEEDS:
            while not board.control.values["power"] or (online and not online()):
                if not board.control.values["power"]:
                    if once:
                        return
                    await board.control.awake.wait()
                else:
                    await asyncio.sleep(1)
            gc.collect()
            spent = 0
            try:
                spent = await asyncio.wait_for(fetch(board, name, context, host, buffers), 18) or 0
            except Exception as exc:
                # Do not store exception objects: they can retain a TLS socket.
                board.errors[name] = type(exc).__name__
            # After errors, wait the whole interval. Never burst to catch up.
            remaining = interval[board.control.values["cadence"]] - spent
            await asyncio.sleep(max(1, remaining) / 1000)
        if once:
            return
