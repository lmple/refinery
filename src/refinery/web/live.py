"""Live regions over server-sent events (D7).

Level-triggered: a stream re-renders its region every poll interval and
sends it only when it changed, so no write path can be missed.
"""

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator, Awaitable, Callable

from starlette.responses import StreamingResponse

from refinery.web.html import Html, el

KEEPALIVE_S = 15.0
# How often a stream looks at ``closing``, whatever the poll interval (D8).
CLOSING_CHECK_S = 0.1

# SSE ends a line at CRLF, LF or CR: each becomes a data line of its own.
_SSE_LINE_END = re.compile(r"\r\n|\r|\n")
KEEPALIVE = ": keep-alive\n\n"
LOGOUT_EVENT = "logout"
# What a logged-out page shows, swapped into the region's logout target
# (browsers drop an event without data anyway).
LOGOUT_BANNER = el(
    "p",
    {"class": "error", "role": "alert"},
    "You are logged out: ",
    el("a", {"href": "/ui/login"}, "log in again"),
    ".",
)


def view_event(region: Html) -> str:
    """``event: view`` with one ``data:`` line per line of the region's HTML,
    ending with a blank line."""
    return _event("view", region)


def _event(name: str, markup: Html) -> str:
    lines = _SSE_LINE_END.split(markup.markup)
    return f"event: {name}\n" + "".join(f"data: {line}\n" for line in lines) + "\n"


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
    return StreamingResponse(
        _events(render, authenticated, poll_s, closing, keepalive_s),
        media_type="text/event-stream",
        # Proxies must not buffer the stream; caching is refused by BrowserGuard.
        headers={"X-Accel-Buffering": "no"},
    )


async def _events(
    render: Callable[[], Awaitable[Html]],
    authenticated: Callable[[], bool],
    poll_s: float,
    closing: asyncio.Event,
    keepalive_s: float,
) -> AsyncIterator[str]:
    loop = asyncio.get_running_loop()
    last: str | None = None
    next_render = last_sent = loop.time()
    while not closing.is_set():
        if loop.time() >= next_render:
            if not authenticated():
                yield _event(LOGOUT_EVENT, LOGOUT_BANNER)
                return
            markup = (await render()).markup
            next_render = loop.time() + poll_s
            if markup != last:
                last, last_sent = markup, loop.time()
                yield view_event(Html(markup))
        if loop.time() - last_sent >= keepalive_s:
            last_sent = loop.time()
            yield KEEPALIVE
        due = min(next_render, last_sent + keepalive_s) - loop.time()
        # A client that went away surfaces as a failed write (send raises),
        # which ends this generator; closing is watched in between.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(closing.wait(), min(CLOSING_CHECK_S, max(0.0, due)))
