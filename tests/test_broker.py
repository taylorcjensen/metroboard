"""Synthetic TCP peer only; no broker, Home Assistant or board needed."""

import asyncio
import json
import unittest
from unittest.mock import patch

from metro import broker


BASE = 'metroboard/metroboard_nyc/'


class Control:
    options = {
        'color': ('Line colors', 'Warm white'),
        'route': ['All trains', '3'],
        'direction': ('Both', 'North'),
        'motion': ('Still', 'Pulse'),
        'effect': ('Normal (Trains)', 'Home'),
    }

    def __init__(self):
        self.values = {key: options[0] for key, options in self.options.items()}
        self.values.update(power=True, brightness=120)
        self.revision = 0
        self.calls = []

    def change(self, key, value):
        self.calls.append((key, value))
        self.values[key] = value
        self.revision += 1
        return True


def string(text):
    data = text.encode()
    return len(data).to_bytes(2, 'big') + data


def command(key, payload, header=0x30):
    body = string(BASE + 'set/' + key) + payload
    length = len(body)
    prefix = [header]
    while length > 127:
        prefix.append(length % 128 + 128)
        length //= 128
    return bytes(prefix + [length]) + body


async def frame(reader):
    header = (await reader.readexactly(1))[0]
    length = 0
    for shift in range(0, 28, 7):
        n = (await reader.readexactly(1))[0]
        length += (n % 128) << shift
        if n < 128:
            return header, await reader.readexactly(length)
    raise AssertionError('invalid frame')


class BrokerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.peers = asyncio.Queue()
        server = await asyncio.start_server(
            lambda r, w: self.peers.put_nowait((r, w)), '127.0.0.1', 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        self.control = Control()
        config = {'host': '127.0.0.1', 'port': server.sockets[0].getsockname()[1]}
        retry = patch.object(broker, '_RETRY', 0.01)
        retry.start()
        self.addCleanup(retry.stop)
        self.task = asyncio.create_task(broker.run(config, self.control))
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        self.task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.task

    async def packet(self):
        return await asyncio.wait_for(frame(self.reader), 2)

    async def published(self):
        header, data = await self.packet()
        self.assertEqual(header, 0x31)
        end = 2 + int.from_bytes(data[:2], 'big')
        return data[2:end].decode(), data[end:].decode()

    async def connect(self):
        self.reader, self.writer = await asyncio.wait_for(self.peers.get(), 2)
        self.addAsyncCleanup(self.writer.wait_closed)
        self.addCleanup(self.writer.close)
        self.assertEqual(await self.packet(), (
            0x10, string('MQTT') + b'\x04\x26\x00\x3c' + string('metroboard_nyc')
            + string(BASE + 'availability') + string('offline')))
        self.writer.write(b'\x20\x02\x00\x00')
        for key in ['power', *self.control.options]:
            topic, data = await self.published()
            component = 'light' if key == 'power' else 'select'
            self.assertEqual(topic, f'homeassistant/{component}/metroboard_nyc/{key}/config')
            item = json.loads(data)
            self.assertEqual(item['device']['identifiers'], ['metroboard_nyc'])
            self.assertEqual(item['unique_id'], 'metroboard_nyc_' + key)
            self.assertEqual(item['availability_topic'], BASE + 'availability')
            self.assertEqual(item['command_topic'], BASE + 'set/' + key)
            self.assertEqual(item['state_topic'], BASE + 'state/' + key)
            self.assertFalse(item['retain'])
            if key == 'power':
                self.assertEqual(item['brightness_command_topic'], BASE + 'set/brightness')
                self.assertEqual(item['brightness_state_topic'], BASE + 'state/brightness')
                self.assertEqual(item['brightness_scale'], 255)
            else:
                self.assertEqual(item['options'], list(self.control.options[key]))
        self.assertEqual(await self.packet(), (0x82, b'\x00\x01' + string(BASE + 'set/+') + b'\x00'))
        self.writer.write(command('effect', b'Home', 0x31) + b'\x90\x03\x00\x01\x00')
        states = dict([await self.published() for _ in self.control.values])
        expected = {BASE + 'state/' + k: str(v) for k, v in self.control.values.items()}
        expected[BASE + 'state/power'] = 'ON' if self.control.values['power'] else 'OFF'
        self.assertEqual(states, expected)
        self.assertEqual(await self.published(), (BASE + 'availability', 'online'))
        self.assertEqual(await self.packet(), (0xc0, b''))
        self.writer.write(b'\xd0\x00')

    async def test_commands_and_auto_return(self):
        await self.connect()
        bad = [('power', b'1'), ('brightness', b'0'), ('brightness', b'256'),
               ('brightness', b'+3'), ('route', b'X'), ('effect', b'\xff'),
               ('other', b'ON'), ('route', b'3' * 800)]
        for key, payload in bad:
            self.writer.write(command(key, payload))
        self.writer.write(command('effect', b'Home', 0x31))
        self.writer.write(command('effect', b'Home', 0x38))
        commands = [('power', 'OFF'), ('brightness', '255'), ('route', '3'),
                    ('effect', 'Home'), ('effect', 'Home')]
        for key, value in commands:
            self.writer.write(command(key, value.encode()))
        for key, value in commands[:-1]:
            self.assertEqual(await self.published(), (BASE + 'state/' + key, value))
        self.assertEqual(self.control.calls, [('power', False), ('brightness', 255), *commands[2:]])
        # A partial MQTT frame must not hold up the board's autonomous change.
        packet = command('color', b'Warm white')
        self.writer.write(packet[:-1])
        self.control.change('effect', 'Normal (Trains)')
        self.assertEqual(await self.published(), (BASE + 'state/effect', 'Normal (Trains)'))
        self.writer.write(packet[-1:])
        self.assertEqual(await self.published(), (BASE + 'state/color', 'Warm white'))

    async def test_reconnect_republishes_current_state_without_replay(self):
        await self.connect()
        self.writer.close()
        await self.writer.wait_closed()
        self.control.change('power', False)
        await self.connect()
        self.assertEqual(self.control.calls, [('power', False)])


class ConnectTest(unittest.TestCase):
    def test_topic_match_is_exact_and_only_exposes_supported_fields(self):
        topics = broker._Topics(BASE, Control())
        for name in ('power', 'brightness', 'motion', 'effect'):
            self.assertEqual(topics.get((BASE + 'set/' + name).encode()), name)
        for topic in ('set/', 'set/motion/extra', 'set/motions', 'set/home',
                      'set/leave_by', 'state/power'):
            self.assertIsNone(topics.get((BASE + topic).encode()))
        self.assertIsNone(topics.get(b'metroboard/other/set/motion'))
        self.assertIsNone(topics.get((BASE + 'set/').encode() + b'\xff'))

    def test_auth_flags_and_will(self):
        config = {'username': 'example', 'password': 'sample'}
        self.assertEqual(broker._connect(config, 'test', 'status'),
                         string('MQTT') + b'\x04\xe6\x00\x3c' + string('test')
                         + string('status') + string('offline')
                         + string('example') + string('sample'))
