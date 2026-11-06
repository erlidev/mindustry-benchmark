"""TCP forwarder: the only way out of the sandbox network. Listens on LISTEN_PORT and relays to TARGET_HOST:TARGET_PORT
(the MCP endpoint of the benchmark service on the host). It forwards bytes to one fixed target; nothing else is reachable."""

import asyncio
import os

LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "8750"))
TARGET_HOST = os.environ.get("TARGET_HOST", "host.docker.internal")
TARGET_PORT = int(os.environ.get("TARGET_PORT", "8750"))


async def pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        w.close()


async def handle(cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
    try:
        ur, uw = await asyncio.open_connection(TARGET_HOST, TARGET_PORT)
    except OSError:
        cw.close()
        return
    await asyncio.gather(pipe(cr, uw), pipe(ur, cw))


async def main() -> None:
    server = await asyncio.start_server(handle, "0.0.0.0", LISTEN_PORT)
    async with server:
        await server.serve_forever()


asyncio.run(main())
