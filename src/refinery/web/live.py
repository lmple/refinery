"""Live regions over server-sent events (D7).

Level-triggered: a stream re-renders its region every poll interval and
sends it only when it changed, so no write path can be missed.
"""

import asyncio
from collections.abc import Awaitable, Callable

from starlette.responses import StreamingResponse

from refinery.web.html import Html

KEEPALIVE_S = 15.0
# How often a stream looks at ``closing``, whatever the poll interval (D8).
CLOSING_CHECK_S = 0.1


def view_event(region: Html) -> str:
    """``event: view`` with one ``data:`` line per line of the region's HTML,
    ending with a blank line."""
    raise NotImplementedError


def stream(
    render: Callable[[], Awaitable[Html]],
    authenticated: Callable[[], bool],
    poll_s: float,
    closing: asyncio.Event,
    *,
    keepalive_s: float = KEEPALIVE_S,
) -> StreamingResponse:
    """A ``text/event-stream`` of ``view`` events.

    The first render is always sent; later ones only when they differ from
    the last one sent. ``authenticated`` is checked before each render: once
    it is false, the stream sends ``event: logout`` and ends. A ``:
    keep-alive`` comment goes out after ``keepalive_s`` without an event. The
    stream ends when the client goes or ``closing`` is set.
    """
    raise NotImplementedError
