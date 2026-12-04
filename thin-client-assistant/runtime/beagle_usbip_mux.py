#!/usr/bin/env python3
"""Combine local USB/IP exporters on one loopback-only listener.

Each import is routed to the sole exporter advertising its complete bus ID.
Ambiguous IDs are withheld. The existing authenticated tunnel provides the
transport to the guest; this process never listens on an external interface.
"""
import asyncio
import logging
import struct

VERSION = 0x0111
REQ_LIST, REP_LIST, REQ_IMPORT, REP_IMPORT = 0x8005, 0x0005, 0x8003, 0x0003
HEADER = struct.Struct('!HHI')
BACKENDS = (('127.0.0.1', 3240), ('127.0.0.1', 13240))
TIMEOUT = 4
MAX_DEVICES = 256


async def device_list(endpoint):
    reader = writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(*endpoint), TIMEOUT)
        writer.write(HEADER.pack(VERSION, REQ_LIST, 0))
        await writer.drain()
        version, code, status = HEADER.unpack(await asyncio.wait_for(reader.readexactly(8), TIMEOUT))
        if (version, code, status) != (VERSION, REP_LIST, 0):
            raise ValueError('invalid USB/IP device-list reply')
        count = struct.unpack('!I', await asyncio.wait_for(reader.readexactly(4), TIMEOUT))[0]
        if count > MAX_DEVICES:
            raise ValueError('too many USB/IP devices')
        result = []
        for _ in range(count):
            dev = await asyncio.wait_for(reader.readexactly(312), TIMEOUT)
            interfaces = await asyncio.wait_for(reader.readexactly(dev[311] * 4), TIMEOUT)
            busid = dev[256:288].split(b'\0', 1)[0]
            if not busid:
                raise ValueError('empty USB/IP bus ID')
            result.append((busid, dev + interfaces))
        return result
    finally:
        if writer:
            writer.close()
            await writer.wait_closed()


async def inventory(backends=BACKENDS):
    responses = await asyncio.gather(*(device_list(ep) for ep in backends), return_exceptions=True)
    devices, ambiguous = {}, set()
    for endpoint, response in zip(backends, responses):
        if isinstance(response, BaseException):
            logging.warning('USB/IP backend %s unavailable: %s', endpoint, response)
            continue
        for busid, data in response:
            if busid in devices or busid in ambiguous:
                devices.pop(busid, None)
                ambiguous.add(busid)
                logging.error('USB/IP bus ID %r appears on multiple backends; withholding it', busid)
            else:
                devices[busid] = (endpoint, data)
    return devices


async def relay(reader, writer):
    while True:
        data = await reader.read(65536)
        if not data:
            return
        writer.write(data)
        await writer.drain()


async def watch_android_device(busid, endpoint, original, interval=3):
    # The userspace exporter may keep the old TCP session alive after physical
    # unplug. Close that session when its device disappears or its USB address
    # changes, so vhci releases the old port and the guest can attach again.
    original_address = original[288:296]  # bus number and device number
    while True:
        await asyncio.sleep(interval)
        try:
            devices = dict(await device_list(endpoint))
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            return
        current = devices.get(busid)
        if current is None or current[288:296] != original_address:
            logging.info('Android USB device %r disappeared or was replugged', busid)
            return


async def handle(reader, writer, backends=BACKENDS):
    remote = None
    try:
        header = await asyncio.wait_for(reader.readexactly(8), TIMEOUT)
        version, code, status = HEADER.unpack(header)
        if version != VERSION or status != 0:
            return
        if code == REQ_LIST:
            devices = await inventory(backends)
            writer.write(HEADER.pack(VERSION, REP_LIST, 0) + struct.pack('!I', len(devices)))
            for _, data in devices.values():
                writer.write(data)
            await writer.drain()
        elif code == REQ_IMPORT:
            requested = await asyncio.wait_for(reader.readexactly(32), TIMEOUT)
            busid = requested.split(b'\0', 1)[0]
            devices = await inventory(backends)
            if busid not in devices:
                writer.write(HEADER.pack(VERSION, REP_IMPORT, 1))
                await writer.drain()
                return
            endpoint, descriptor = devices[busid]
            remote_reader, remote = await asyncio.wait_for(asyncio.open_connection(*endpoint), TIMEOUT)
            remote.write(header + requested)
            await remote.drain()
            tasks = [asyncio.create_task(relay(reader, remote)), asyncio.create_task(relay(remote_reader, writer))]
            if endpoint == backends[1]:
                tasks.append(asyncio.create_task(watch_android_device(busid, endpoint, descriptor)))
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError) as exc:
        logging.warning('USB/IP client disconnected: %s', exc)
    finally:
        if remote:
            remote.close()
        writer.close()


async def main():
    server = await asyncio.start_server(handle, '127.0.0.1', 3242)
    async with server:
        await server.serve_forever()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
