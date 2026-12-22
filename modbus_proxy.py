#!/usr/bin/env python3
"""Logging Modbus TCP proxy between an IQ box (KiwiGrid energy manager) and a SAJ inverter.

    IQ box  ->  this proxy (LISTEN_HOST:LISTEN_PORT)  ->  inverter (TARGET_HOST:TARGET_PORT)

Reads (function codes 1-4) are always passed through. Everything else counts as a write:
  log    writes are executed and recorded in writes.jsonl (behaves like a plain proxy)
  block  writes are recorded but NOT executed; the box still gets a normal "done" response

The mode is read from the file DATA_DIR/mode on every write, so it can be switched without a restart.
A missing or unknown mode file means "log".

Environment:
  TARGET_HOST   inverter address (required)
  TARGET_PORT   default 502
  LISTEN_HOST   default 0.0.0.0
  LISTEN_PORT   default 1502
  ALLOWED       optional comma-separated client IPs; others are disconnected
  DATA_DIR      folder for "mode" and writes.jsonl, default ./data

No dependencies beyond the Python standard library (3.8+).
"""
import asyncio
import json
import os
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

READ_CODES = {1, 2, 3, 4}
ECHO_CODES = {5, 6, 15, 16}        # response = first 5 bytes of the request (FC, address, value/count)
MODES = ('log', 'block')
TIMEOUT = 5.0


def log(text):
    print(datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), text, flush=True)


def parse_write(pdu):
    """Write PDU -> {fc, register, values}; unknown codes only as hex."""
    fc = pdu[0]
    if fc in (5, 6) and len(pdu) == 5:
        reg, value = struct.unpack('>HH', pdu[1:5])
        return {'fc': fc, 'register': f'0x{reg:04X}', 'values': [value]}
    if fc == 16 and len(pdu) >= 6:
        reg, n, nbytes = struct.unpack('>HHB', pdu[1:6])
        if nbytes == 2 * n and len(pdu) == 6 + nbytes:
            return {'fc': fc, 'register': f'0x{reg:04X}', 'values': list(struct.unpack(f'>{n}H', pdu[6:]))}
    return {'fc': fc, 'hex': pdu.hex()}


async def read_frame(reader):
    """One Modbus TCP frame -> (transaction id, unit id, PDU)."""
    header = await reader.readexactly(7)
    tid, proto, length, unit = struct.unpack('>HHHB', header)
    if proto != 0 or not 2 <= length <= 254:
        raise ValueError(f'not a Modbus frame (protocol {proto}, length {length})')
    return tid, unit, await reader.readexactly(length - 1)


def frame(tid, unit, pdu):
    return struct.pack('>HHHB', tid, 0, len(pdu) + 1, unit) + pdu


class Proxy:
    def __init__(self, target_host, target_port, data_dir, allowed=()):
        self.target = (target_host, target_port)
        self.data = Path(data_dir)
        self.allowed = set(allowed)
        self.mode_file = self.data / 'mode'
        self.lock = asyncio.Lock()        # the inverter's network stick handles one request at a time
        self.upstream = None              # (reader, writer) to the inverter, shared by all clients
        self.tid = 0
        self.last_mode = None

    def mode(self):
        try:
            m = self.mode_file.read_text().strip()
        except OSError:
            m = ''
        m = m if m in MODES else 'log'
        if m != self.last_mode:
            log(f'mode: {m}')
            self.last_mode = m
        return m

    def record(self, entry):
        entry = {'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'), **entry}
        try:
            with open(self.data / 'writes.jsonl', 'a') as f:
                f.write(json.dumps(entry) + '\n')
        except OSError as e:
            log(f'cannot write log: {e}')

    def disconnect(self):
        if self.upstream:
            self.upstream[1].close()
        self.upstream = None

    async def ask_inverter(self, unit, pdu):
        """Forward a request. A read is retried once after a lost connection, a write never
        (it may already have been executed)."""
        async with self.lock:
            error = None
            for _ in range(2 if pdu[0] in READ_CODES else 1):
                try:
                    if self.upstream is None:
                        self.upstream = await asyncio.wait_for(asyncio.open_connection(*self.target), TIMEOUT)
                    self.tid = self.tid % 65535 + 1
                    self.upstream[1].write(frame(self.tid, unit, pdu))
                    await self.upstream[1].drain()
                    tid, _, response = await asyncio.wait_for(read_frame(self.upstream[0]), TIMEOUT)
                    if tid != self.tid:
                        raise ValueError('response belongs to another request')
                    return response
                except (OSError, ValueError, EOFError, asyncio.TimeoutError) as e:
                    self.disconnect()
                    error = e
            log(f'inverter not responding: {type(error).__name__} {error}')
            return bytes([pdu[0] | 0x80, 0x0B])        # exception 0x0B: gateway target failed to respond

    async def handle(self, unit, pdu):
        if pdu[0] in READ_CODES:
            return await self.ask_inverter(unit, pdu)
        mode = self.mode()
        if mode == 'block':
            response = pdu[:5] if pdu[0] in ECHO_CODES and len(pdu) >= 5 else bytes([pdu[0] | 0x80, 0x01])
        else:
            response = await self.ask_inverter(unit, pdu)
        self.record({'mode': mode, 'unit': unit, **parse_write(pdu), 'ok': not response[0] & 0x80})
        return response

    async def client(self, reader, writer):
        ip = writer.get_extra_info('peername')[0]
        if self.allowed and ip not in self.allowed:
            log(f'rejected: {ip}')
            writer.close()
            return
        log(f'connected: {ip}')
        try:
            while True:
                tid, unit, pdu = await read_frame(reader)
                writer.write(frame(tid, unit, await self.handle(unit, pdu)))
                await writer.drain()
        except (EOFError, OSError, ValueError) as e:
            log(f'disconnected: {ip} ({type(e).__name__})')
        finally:
            writer.close()


async def main():
    env = os.environ.get
    if not env('TARGET_HOST'):
        sys.exit('TARGET_HOST (address of the inverter) is required')
    data = Path(env('DATA_DIR', './data'))
    data.mkdir(parents=True, exist_ok=True)
    p = Proxy(env('TARGET_HOST'), int(env('TARGET_PORT', '502')), data,
              [x.strip() for x in env('ALLOWED', '').split(',') if x.strip()])
    p.mode()
    server = await asyncio.start_server(p.client, env('LISTEN_HOST', '0.0.0.0'), int(env('LISTEN_PORT', '1502')))
    log(f'listening on {server.sockets[0].getsockname()}, target {p.target}')
    async with server:
        await server.serve_forever()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
