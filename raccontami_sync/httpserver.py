"""uvicorn's server, with an end that always comes.

A phone with its screen locked neither reads nor says goodbye. uvicorn's own end waits for it: without limit for a
download that stalled, 30 seconds for the goodbye of an encrypted link, and (Python 3.12) without limit for every
connection to be closed, even when asked twice; and asked twice it also skips the end of the app, which is what
takes the icon and the window away. Here the answers under way get a moment to finish, what is left is cut off, and
the app always gets its end. serve.py runs this one; it is a module of its own because uvicorn is needed to import it.
"""

from __future__ import annotations

import asyncio
import logging
import time

import uvicorn

GOODBYE = 0.5  # seconds: for an answer that is finished to leave, and for what was cut off to be gone


def _busy(connection) -> bool:
    """Whether an answer is still being sent on it."""
    cycle = getattr(connection, "cycle", None)
    return cycle is not None and not cycle.response_complete


def _not_cut_off(record: logging.LogRecord) -> bool:
    """False for the traceback uvicorn prints for each answer cut off below: it was meant, and looks like a crash."""
    return not (record.exc_info and isinstance(record.exc_info[1], asyncio.CancelledError))


class Server(uvicorn.Server):
    async def shutdown(self, sockets=None) -> None:
        for server in self.servers:
            server.close()
        for sock in sockets or []:
            sock.close()
        state = self.server_state
        for connection in list(state.connections):
            # one that is closing already is left alone: a second close() makes Python forget the encrypted link
            # under it, and the abort() below would then do nothing
            if not connection.transport.is_closing():
                connection.shutdown()

        await self._wait(lambda: state.tasks or any(_busy(c) for c in state.connections),
                         self.config.timeout_graceful_shutdown or 1.5)
        await self._wait(lambda: any(not _busy(c) for c in state.connections), GOODBYE)

        logging.getLogger("uvicorn.error").addFilter(_not_cut_off)
        for connection in list(state.connections):
            connection.transport.abort()
        tasks = list(state.tasks)
        for task in tasks:  # or a stalled download reads the rest of its file for nobody
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=GOODBYE)
        for server in self.servers:
            try:
                # with a limit: a connection still agreeing on its encryption is in no list and cannot be cut off
                await asyncio.wait_for(server.wait_closed(), GOODBYE)
            except asyncio.TimeoutError:
                pass

        await self.lifespan.shutdown()  # also when asked twice (force_exit): it takes the icon and the window away

    async def _wait(self, going_on, seconds: float) -> None:
        """Until [going_on] says no, for at most [seconds]; not at all once asked twice (Ctrl+C)."""
        until = time.monotonic() + seconds
        while going_on() and not self.force_exit and time.monotonic() < until:
            await asyncio.sleep(0.05)
