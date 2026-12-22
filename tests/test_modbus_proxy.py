"""python3 -m unittest discover -s tests  – simulated inverter, no real device needed."""
import asyncio
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import modbus_proxy as m

m.TIMEOUT = 0.5


class FakeInverter:
    """Answers FC 3, 6 and 16 on a dict of registers; can go silent or drop the connection once."""

    def __init__(self):
        self.reg = {0x3647: 0, 0x3644: 0, 0x40A1: 1234}
        self.requests, self.busy, self.max_busy, self.silent, self.drop_next = [], 0, 0, False, False

    async def client(self, r, w):
        try:
            while True:
                tid, unit, pdu = await m.read_frame(r)
                self.requests.append(pdu)
                if self.drop_next:
                    self.drop_next = False
                    w.close()
                    return
                if self.silent:
                    continue
                self.busy += 1
                self.max_busy = max(self.max_busy, self.busy)
                await asyncio.sleep(0.01)
                self.busy -= 1
                a, n = struct.unpack('>HH', pdu[1:5])
                if pdu[0] == 3:
                    out = struct.pack('>BB', 3, 2 * n) + b''.join(struct.pack('>H', self.reg.get(a + i, 0)) for i in range(n))
                elif pdu[0] == 6:
                    self.reg[a] = n
                    out = pdu
                else:
                    for i, v in enumerate(struct.unpack(f'>{n}H', pdu[6:])):
                        self.reg[a + i] = v
                    out = pdu[:5]
                w.write(m.frame(tid, unit, out))
                await w.drain()
        except (EOFError, OSError):
            w.close()


READ = struct.pack('>BHH', 3, 0x40A1, 1)
FC6 = struct.pack('>BHH', 6, 0x3647, 3)
FC16 = struct.pack('>BHHB3H', 16, 0x8300, 3, 6, 3, 2, 5000)


class ProxyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.inv = FakeInverter()
        self.s1 = await asyncio.start_server(self.inv.client, '127.0.0.1', 0)
        self.p = m.Proxy('127.0.0.1', self.s1.sockets[0].getsockname()[1], self.d, ['127.0.0.1'])
        self.s2 = await asyncio.start_server(self.p.client, '127.0.0.1', 0)
        self.port = self.s2.sockets[0].getsockname()[1]
        self.open = []
        self.r, self.w = await self.connect()

    async def connect(self):
        r, w = await asyncio.open_connection('127.0.0.1', self.port)
        self.open.append(w)
        return r, w

    async def asyncTearDown(self):
        for w in self.open:
            w.close()
        self.p.disconnect()
        self.s1.close()
        self.s2.close()
        await asyncio.sleep(0.02)
        self.tmp.cleanup()

    async def ask(self, pdu, tid=7, rw=None):
        r, w = rw or (self.r, self.w)
        w.write(m.frame(tid, 1, pdu))
        await w.drain()
        t, u, a = await asyncio.wait_for(m.read_frame(r), 3)
        self.assertEqual((t, u), (tid, 1))
        return a

    def recorded(self):
        p = self.d / 'writes.jsonl'
        return [json.loads(z) for z in p.read_text().splitlines()] if p.exists() else []

    async def test_reads_pass_even_when_blocking(self):
        (self.d / 'mode').write_text('block\n')
        self.assertEqual(await self.ask(READ), struct.pack('>BBH', 3, 2, 1234))
        self.assertEqual(self.recorded(), [])

    async def test_without_mode_file_writes_are_executed_and_logged(self):
        self.assertEqual(await self.ask(FC6), FC6)
        self.assertEqual(await self.ask(FC16), FC16[:5])
        self.assertEqual((self.inv.reg[0x3647], self.inv.reg[0x8302]), (3, 5000))
        self.assertEqual([(x['register'], x['values'], x['ok'], x['unit']) for x in self.recorded()],
                         [('0x3647', [3], True, 1), ('0x8300', [3, 2, 5000], True, 1)])

    async def test_block_acknowledges_but_does_not_write(self):
        (self.d / 'mode').write_text('block')
        self.assertEqual(await self.ask(FC6), FC6)
        self.assertEqual(await self.ask(FC16), FC16[:5])
        self.assertEqual(self.inv.requests, [])
        self.assertEqual(self.inv.reg[0x3647], 0)
        self.assertEqual([x['mode'] for x in self.recorded()], ['block'] * 2)

    async def test_unknown_code_blocked_with_exception(self):
        (self.d / 'mode').write_text('block')
        self.assertEqual(await self.ask(bytes([23, 0, 1, 0, 1])), bytes([0x97, 1]))
        self.assertEqual(self.inv.requests, [])

    async def test_unknown_mode_means_log(self):
        (self.d / 'mode').write_text('sperren')
        await self.ask(FC6)
        self.assertEqual(self.inv.reg[0x3647], 3)
        self.assertEqual(self.recorded()[0]['mode'], 'log')

    async def test_switch_mode_while_running(self):
        await self.ask(FC6)
        (self.d / 'mode').write_text('block')
        await self.ask(struct.pack('>BHH', 6, 0x3647, 0))
        self.assertEqual(self.inv.reg[0x3647], 3)

    async def test_read_retried_after_lost_connection(self):
        await self.ask(READ)
        self.inv.drop_next = True
        self.assertEqual(await self.ask(READ), struct.pack('>BBH', 3, 2, 1234))

    async def test_write_never_retried(self):
        self.inv.drop_next = True
        self.assertEqual(await self.ask(FC6), bytes([0x86, 0x0B]))
        self.assertEqual(self.inv.requests, [FC6])
        self.assertFalse(self.recorded()[0]['ok'])

    async def test_silent_inverter_gives_exception_and_recovers(self):
        self.inv.silent = True
        self.assertEqual(await self.ask(READ), bytes([0x83, 0x0B]))
        self.inv.silent = False
        self.assertEqual(await self.ask(READ), struct.pack('>BBH', 3, 2, 1234))

    async def test_clients_are_serialized_towards_inverter(self):
        rws = [await self.connect() for _ in range(4)]
        await asyncio.gather(*(self.ask(READ, 100 + i, rw) for i, rw in enumerate(rws)))
        self.assertEqual(self.inv.max_busy, 1)

    async def test_foreign_ip_rejected(self):
        self.p.allowed = {'192.0.2.10'}
        r, w = await self.connect()
        self.assertEqual(await asyncio.wait_for(r.read(), 2), b'')


if __name__ == '__main__':
    unittest.main()
