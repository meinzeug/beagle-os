"""USB/IP multiplexer protocol tests with real local TCP connections."""
import asyncio
import importlib.util
from pathlib import Path
import struct
import unittest

PATH = Path(__file__).resolve().parents[2] / 'thin-client-assistant/runtime/beagle_usbip_mux.py'
spec = importlib.util.spec_from_file_location('usb_mux', PATH)
mux = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mux)


def descriptor(busid):
    result = bytearray(312)
    result[256:256 + len(busid)] = busid
    result[311] = 1
    return bytes(result) + bytes([255, 66, 1, 0])


class UsbMuxTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.servers = []

    async def asyncTearDown(self):
        for server in self.servers:
            server.close()
            await server.wait_closed()

    async def server(self, handler):
        server = await asyncio.start_server(handler, '127.0.0.1', 0)
        self.servers.append(server)
        return server.sockets[0].getsockname()[:2]

    async def backend(self, busid):
        async def handler(reader, writer):
            try:
                version, cmd, _ = mux.HEADER.unpack(await reader.readexactly(8))
                if cmd == mux.REQ_LIST:
                    writer.write(mux.HEADER.pack(version, mux.REP_LIST, 0) + struct.pack('!I', 1) + descriptor(busid))
                    await writer.drain()
                elif cmd == mux.REQ_IMPORT:
                    requested = await reader.readexactly(32)
                    assert requested.split(b'\0', 1)[0] == busid
                    writer.write(mux.HEADER.pack(version, mux.REP_IMPORT, 0) + b'ready')
                    await writer.drain()
                    data = await reader.readexactly(4)
                    writer.write(data.upper())
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
        return await self.server(handler)

    async def test_merge_and_route_import(self):
        backends = [await self.backend(b'1-4'), await self.backend(b'1-2.1')]
        address = await self.server(lambda r, w: mux.handle(r, w, backends))
        devices = await mux.inventory(backends)
        self.assertEqual(set(devices), {b'1-4', b'1-2.1'})
        reader, writer = await asyncio.open_connection(*address)
        writer.write(mux.HEADER.pack(mux.VERSION, mux.REQ_IMPORT, 0) + b'1-2.1'.ljust(32, b'\0'))
        await writer.drain()
        self.assertEqual(await reader.readexactly(13), mux.HEADER.pack(mux.VERSION, mux.REP_IMPORT, 0) + b'ready')
        writer.write(b'test')
        await writer.drain()
        self.assertEqual(await reader.readexactly(4), b'TEST')
        writer.close()
        await writer.wait_closed()

    async def test_ambiguous_bus_id_is_never_exported(self):
        backends = [await self.backend(b'1-2'), await self.backend(b'1-2')]
        self.assertEqual(await mux.inventory(backends), {})
        address = await self.server(lambda r, w: mux.handle(r, w, backends))
        reader, writer = await asyncio.open_connection(*address)
        writer.write(mux.HEADER.pack(mux.VERSION, mux.REQ_IMPORT, 0) + b'1-2'.ljust(32, b'\0'))
        await writer.drain()
        self.assertEqual(await reader.readexactly(8), mux.HEADER.pack(mux.VERSION, mux.REP_IMPORT, 1))
        writer.close()
        await writer.wait_closed()

    async def test_unavailable_backend_preserves_other_exporter(self):
        backend = await self.backend(b'1-4')
        dead = await self.server(lambda r, w: w.close())
        self.servers[-1].close()
        await self.servers[-1].wait_closed()
        self.assertEqual(set(await mux.inventory([backend, dead])), {b'1-4'})

    async def test_changed_device_address_releases_session(self):
        endpoint = await self.backend(b'1-2')
        old = bytearray(descriptor(b'1-2'))
        old[295] = 9
        await asyncio.wait_for(mux.watch_android_device(b'1-2', endpoint, bytes(old), .01), 1)


if __name__ == '__main__':
    unittest.main()
