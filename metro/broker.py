"""Optional Home Assistant MQTT 3.1.1 client. Trusted LAN only (plaintext).

Schedule run(config, control) alongside trains. Supply host (prefer an IP:
MicroPython resolves names synchronously), optional port (1883), username,
password, id (metroboard_nyc; unique per board), discovery_prefix (homeassistant).
Use non-retained QoS 0 commands. No offline queue, persistent session or TLS.
"""

import asyncio
import json
import os
import struct

from .core import MAX_WALK


_SELECTS = ('color', 'route', 'direction', 'motion', 'effect')
_ORIGINS = "origins.json"
_MAP_FIELDS = ("spotlight", "disruptions", "degrees", "journey", "stations", "pairs",
               "leave_by", "my_train", "leave_station", "leave_route", "leave_direction", "walk_seconds")
_SWITCHES = ("leave_by", "my_train")
_LISTS = ("stations", "pairs")
_NAMES = {"degrees": "Six Degrees rotation", "journey": "Journey rotation",
          "stations": "Six Degrees stations", "pairs": "Journey pairs",
          "leave_by": "Leave by", "my_train": "My Train", "leave_station": "Leave by station",
          "leave_route": "Leave by train", "leave_direction": "Leave by direction",
          "walk_seconds": "Time to platform"}


def _fields(control):
    fields = _SELECTS + (('origin',) if 'origin' in control.values else ())
    return fields + tuple(k for k in _MAP_FIELDS if k in control.values)


def _origin_label(code):
    if code == "Random":
        return code
    prefix = '"' + code + ' '
    with open(_ORIGINS) as f:
        for line in f:
            if line.startswith(prefix):
                return json.loads(line.rstrip().rstrip(","))
    raise ValueError("unknown startup station")


_TIMEOUT = 10
_RETRY = 5


def _string(value):
    data = value.encode()
    return struct.pack('>H', len(data)) + data


def _connect(config, board, availability):
    # Clean session, retained QoS 0 last will. No DISCONNECT on socket
    # teardown: the broker must replace retained online even on cancellation.
    flags = 0x26
    payload = _string(board) + _string(availability) + _string('offline')
    if config.get('username') is not None:
        flags |= 0x80
        payload += _string(config['username'])
        if config.get('password') is not None:
            flags |= 0x40
            payload += _string(config['password'])
    elif config.get('password') is not None:
        raise ValueError('MQTT password requires username')
    return _string('MQTT') + struct.pack('>BBH', 4, flags, 60) + payload


def _header(header, size):
    prefix = bytearray([header])
    while size >= 128:
        prefix.append(128 | (size & 127))
        size >>= 7
    prefix.append(size)
    return bytes(prefix)


async def _send(writer, header, body):
    writer.write(_header(header, len(body)) + body)
    await asyncio.wait_for(writer.drain(), _TIMEOUT)


async def _publish(writer, topic, value):
    await _send(writer, 0x31, _string(topic) + value.encode())


async def _discover_origins(writer, topic, item, stations_only=False):
    # Avoid simultaneously materializing hundreds of strings and a full packet
    # in the ESP32 heap. This is still one retained publication on the wire.
    start = _string(topic) + json.dumps(item)[:-1].encode() + b',"options":'
    remaining = os.stat(_ORIGINS)[6]
    with open(_ORIGINS, "rb") as f:
        if stations_only:
            # Reuse the startup options on flash, without its Random entry.
            first, random = f.readline(), f.readline()
            if first.strip() != b'[' or random.strip() != b'"Random",':
                raise ValueError("station options header")
            remaining -= len(first) + len(random)
            start += b'['
        writer.write(_header(0x31, len(start) + remaining + 1) + start)
        while True:
            chunk = f.read(768)
            if not chunk:
                break
            writer.write(chunk)
            await asyncio.wait_for(writer.drain(), _TIMEOUT)
            await asyncio.sleep(0)
    writer.write(b'}')
    await asyncio.wait_for(writer.drain(), _TIMEOUT)


async def _read(reader):
    header = (await reader.readexactly(1))[0]
    size = 0
    for shift in (0, 7, 14, 21):
        digit = (await reader.readexactly(1))[0]
        size |= (digit & 127) << shift
        if digit < 128:
            break
    else:
        raise ValueError('bad MQTT length')
    if size > 512:
        # Even an oversized retained command must not poison every reconnect.
        if header >> 4 != 3:
            raise ValueError('unexpected MQTT packet')
        while size:
            chunk = min(size, 256)
            await reader.readexactly(chunk)
            size -= chunk
            await asyncio.sleep(0)
        return header, b''
    return header, await reader.readexactly(size)


def _command(control, topics, body):
    if len(body) < 3:
        return
    end = 2 + (body[0] << 8) + body[1]
    field = topics.get(body[2:end])
    data = body[end:]
    if not field or not data:
        return
    if field == 'power' or field in _SWITCHES:
        if data not in (b'ON', b'OFF'):
            return
        value = data == b'ON'
    elif field == 'brightness':
        if len(data) > 3 or not all(48 <= c <= 57 for c in data):
            return
        value = int(data)
        if not 1 <= value <= 255:
            return
    elif field == 'walk_seconds':
        # MQTT Number may serialize a whole-second value as a float.
        if data.endswith(b'.0'):
            data = data[:-2]
        if not 1 <= len(data) <= 4 or not data.isdigit():
            return
        value = int(data)
    elif field in _LISTS:
        if len(data) > 127 or any(not (48 <= c <= 57 or 65 <= c <= 90 or
                                      97 <= c <= 122 or c in (32, 44, 62)) for c in data):
            return
        value = data.decode()
    elif field in ('origin', 'leave_station'):
        if field == 'origin' and data == b'Random':
            value = 'Random'
        else:
            if len(data) < 3 or not all(48 <= c <= 57 or 65 <= c <= 90 for c in data[:3]):
                return
            value = data[:3].decode()
            if control.atlas.find(value) < 0:
                return
            if len(data) > 3 and data != _origin_label(value).encode():
                return
    else:
        # Match encoded options exactly, including on ports without strict UTF-8.
        for value in control.options[field]:
            if value.encode() == data:
                break
        else:
            return
    control.change(field, value)


async def _receive(reader, control, topics, pong):
    try:
        while True:
            header, body = await _read(reader)
            if header == 0xd0 and not body:
                pong.set()
            elif header == 0x30:  # QoS 0 only, never RETAIN or DUP
                _command(control, topics, body)
            elif header >> 4 != 3:
                return
            await asyncio.sleep(0)
    except (EOFError, OSError, ValueError):
        return


async def _discover(writer, control, prefix, board, base, availability):
    for field in ('power',) + _fields(control):
        component = 'text' if field in _LISTS else 'select'
        item = {
            'name': 'Display' if field == 'power' else field[0].upper() + field[1:],
            'unique_id': board + '_' + field,
            'device': {'identifiers': [board], 'name': 'NYC Metroboard'},
            'availability_topic': availability,
            'command_topic': base + 'set/' + field,
            'state_topic': base + 'state/' + field,
            'retain': False,
        }
        if field in _NAMES:
            item["name"] = _NAMES[field]
        if field == 'power':
            component = 'light'
            item['brightness_command_topic'] = base + 'set/brightness'
            item['brightness_state_topic'] = base + 'state/brightness'
            item['brightness_scale'] = 255
        elif field in _SWITCHES:
            component = 'switch'
            item['payload_on'] = 'ON'
            item['payload_off'] = 'OFF'
        elif field == 'walk_seconds':
            component = 'number'
            item.update(min=0, max=MAX_WALK, step=1, unit_of_measurement='s', mode='box')
        elif field in ('origin', 'leave_station'):
            if field == 'origin':
                item['name'] = 'Startup station'
        elif field in _LISTS:
            item['min'] = 3 if field == 'stations' else 7
            item['max'] = 127
        else:
            item['options'] = control.options[field]
        topic = '%s/%s/%s/%s/config' % (prefix, component, board, field)
        if field in ('origin', 'leave_station'):
            await _discover_origins(writer, topic, item, field == 'leave_station')
        else:
            await _publish(writer, topic, json.dumps(item))


async def _sync(writer, control, base, previous):
    revision = control.revision
    for field in ('power', 'brightness') + _fields(control):
        value = control.values[field]
        if previous.get(field) != value:
            if field == 'power' or field in _SWITCHES:
                payload = 'ON' if value else 'OFF'
            elif field in ('origin', 'leave_station'):
                payload = _origin_label(value)
            else:
                payload = str(value)
            await _publish(writer, base + 'state/' + field, payload)
            previous[field] = value
    return revision


class _Topics:
    # Keep one prefix and the existing field names, not a full copy of
    # every topic in the C3 heap for the lifetime of the connection.
    def __init__(self, base, control):
        self.prefix = (base + 'set/').encode()
        self.fields = ('power', 'brightness') + _fields(control)

    def get(self, topic):
        if topic.startswith(self.prefix):
            suffix = topic[len(self.prefix):]
            for field in self.fields:
                if field.encode() == suffix:
                    return field


async def _subscribe(reader, writer, base, control):
    # One wildcard subscription, QoS 0; exact topic allowlist in _command.
    await _send(writer, 0x82, b'\x00\x01' + _string(base + 'set/+') + b'\x00')
    commands = _Topics(base, control)
    while True:
        header, body = await _read(reader)
        if header == 0x90 and body == b'\x00\x01\x00':
            return commands
        # MQTT allows delivery before SUBACK.
        if header == 0x30:
            _command(control, commands, body)
        elif header >> 4 != 3:
            raise ValueError('MQTT subscription failed')
        await asyncio.sleep(0)


async def _session(config, board, prefix, control):
    base = 'metroboard/' + board + '/'
    availability = base + 'availability'
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(config['host'], config.get('port', 1883)), _TIMEOUT)
    receiver = None
    try:
        await _send(writer, 0x10, _connect(config, board, availability))
        if await asyncio.wait_for(_read(reader), _TIMEOUT) != (0x20, b'\x00\x00'):
            raise ValueError('MQTT connection failed')
        await _discover(writer, control, prefix, board, base, availability)
        topics = await asyncio.wait_for(_subscribe(reader, writer, base, control), _TIMEOUT)
        previous = {}
        revision = await _sync(writer, control, base, previous)
        await _publish(writer, availability, 'online')
        pong = asyncio.Event()
        pong.set()
        receiver = asyncio.create_task(_receive(reader, control, topics, pong))
        # A persistent reader preserves partial frames across state updates.
        # Check PINGRESP even if outgoing state changes keep the broker busy.
        while not receiver.done():
            if not pong.is_set():
                return
            pong.clear()
            await _send(writer, 0xc0, b'')
            for _ in range(100):
                await asyncio.sleep(0.2)
                if receiver.done():
                    return
                if control.revision != revision:
                    revision = await _sync(writer, control, base, previous)
    finally:
        try:
            if receiver is not None:
                receiver.cancel()
                try:
                    await receiver
                except asyncio.CancelledError:
                    pass
        finally:
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), _TIMEOUT)


async def run(config, control):
    """Reconnect indefinitely; cancelling the task closes the connection."""
    board = config.get('id', 'metroboard_nyc')
    prefix = config.get('discovery_prefix', 'homeassistant')
    allowed = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-'
    if not board or not all(c in allowed for c in board):
        raise ValueError('invalid MQTT id')
    if not prefix or any(c in prefix for c in ('+', '#', '\x00')):
        raise ValueError('invalid MQTT discovery prefix')
    while True:
        try:
            await _session(config, board, prefix, control)
        except (OSError, EOFError, ValueError, asyncio.TimeoutError):
            pass
        await asyncio.sleep(_RETRY)
