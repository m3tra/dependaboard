"""uvicorn server that shuts down promptly instead of waiting on GitHub."""

import logging
import socket

import uvicorn

from dependaboard.cache import SnapshotCache

log = logging.getLogger(__name__)


class GracefulServer(uvicorn.Server):
    """`uvicorn.Server` that cancels the running refresh when it starts shutting down.

    uvicorn waits for open requests to finish before it tells the app to shut down.
    A legacy `POST /refresh` waits for the whole GitHub fetch, so without this a
    Ctrl+C would block until that fetch ended. Cancelling it first releases those
    requests (they redirect as for a user cancel) and shutdown proceeds at once.
    """

    def __init__(self, config: uvicorn.Config, cache: SnapshotCache) -> None:
        super().__init__(config)
        self._cache = cache

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        if self._cache.cancel():
            log.info("Shutting down: cancelled the running refresh")
        await super().shutdown(sockets)
