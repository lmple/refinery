"""factoryd served over real HTTP inside the test's event loop, on a port it
is configured with (the /ui Host check needs the configured port), plus
browser-like clients and an SSE reader."""

import asyncio
import dataclasses
import socket
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import cast

import httpx2
import uvicorn
from starlette.applications import Starlette

from refinery.factoryd.app import create_app
from refinery.factoryd.config import ServerConfig
from refinery.factoryd.workflow import Workflow
from refinery.run.archive import TraceValidator
from refinery.web.auth import COOKIE


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass(frozen=True)
class Served:
    """A running factoryd: its base URL, port, app and Workflow."""

    url: str
    port: int
    app: Starlette
    workflow: Workflow

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def browser(
        self, token: str | None = None, *, origin: str | None = ""
    ) -> httpx2.AsyncClient:
        """A client holding ``token`` in the cookie, sending ``Origin`` (the
        server's own unless given; ``None`` sends none). Never follows
        redirects."""
        headers: dict[str, str] = {}
        if token is not None:
            headers["Cookie"] = f"{COOKIE}={token}"
        if origin is not None:
            headers["Origin"] = origin or self.origin
        return httpx2.AsyncClient(
            base_url=self.url, headers=headers, timeout=30, follow_redirects=False
        )


@asynccontextmanager
async def serving(
    config: ServerConfig, validator: TraceValidator | None = None
) -> AsyncGenerator[Served]:
    """``create_app(config)`` on a free port, with ``config.port`` set to it."""
    port = free_port()
    config = dataclasses.replace(config, host="127.0.0.1", port=port)
    app = create_app(config, validator=validator)
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=port, lifespan="on", log_level="warning"
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                task.result()
            await asyncio.sleep(0.02)
        yield Served(
            f"http://127.0.0.1:{port}", port, app, cast(Workflow, app.state.workflow)
        )
    finally:
        # Open streams end on `closing` (D8); without it shutdown would wait.
        closing = cast(asyncio.Event, app.state.closing)
        closing.set()
        server.should_exit = True
        await asyncio.wait_for(task, timeout=15)


@dataclass(frozen=True)
class Sse:
    """One server-sent event, or a comment (``event`` is ``":"``)."""

    event: str
    data: str


async def sse_events(response: httpx2.Response) -> AsyncIterator[Sse]:
    """The events (and comments) of an open ``text/event-stream`` response."""
    event, data = "message", list[str]()
    async for line in response.aiter_lines():
        if line.startswith(":"):
            yield Sse(":", line[1:].strip())
        elif line.startswith("event:"):
            event = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            value = line.removeprefix("data:")
            data.append(value.removeprefix(" "))
        elif line == "":
            if data or event != "message":
                yield Sse(event, "\n".join(data))
            event, data = "message", []


# What ``SseReader.next`` returns once the stream has ended.
ENDED = Sse("<ended>", "")


class SseReader:
    """Reads an open stream in a task, so waiting for an event with a timeout
    never cancels the read itself."""

    def __init__(self, response: httpx2.Response) -> None:
        self.queue: asyncio.Queue[Sse] = asyncio.Queue()
        self.task = asyncio.create_task(self._pump(response))

    async def _pump(self, response: httpx2.Response) -> None:
        try:
            async for item in sse_events(response):
                await self.queue.put(item)
        except httpx2.HTTPError:
            pass  # the server closed the connection: the stream ended
        finally:
            await self.queue.put(ENDED)

    async def next(self, timeout_s: float, *, comments: bool = False) -> Sse | None:
        """The next event (comments too if ``comments``) within ``timeout_s``;
        ``ENDED`` once the stream is over, None if nothing came in time."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        while True:
            try:
                item = await asyncio.wait_for(
                    self.queue.get(), max(0.0, deadline - loop.time())
                )
            except TimeoutError:
                return None
            if item is ENDED:
                await self.queue.put(ENDED)  # stays ended for later calls
                return item
            if comments or item.event != ":":
                return item


async def a_view(reader: SseReader, timeout_s: float) -> Sse:
    """The next event, which must be a ``view`` within ``timeout_s``."""
    item = await reader.next(timeout_s)
    assert item is not None, f"no event within {timeout_s}s"
    assert item is not ENDED, "the stream ended"
    assert item.event == "view", item
    return item


@asynccontextmanager
async def open_stream(
    http: httpx2.AsyncClient, path: str
) -> AsyncGenerator[tuple[httpx2.Response, SseReader]]:
    """GET ``path`` as a stream; yields the response and a reader of it."""
    async with http.stream("GET", path) as response:
        reader = SseReader(response)
        try:
            yield response, reader
        finally:
            reader.task.cancel()
            await asyncio.gather(reader.task, return_exceptions=True)
