"""The factoryd ASGI app: MCP at /mcp, the human API at /api, the runner API at
/api/runner, the web UI at /ui (``/`` redirects there), and a lifespan that
opens and closes the Workflow.

Closing is also reachable from outside the lifespan, through ``shutdown(app)``:
uvicorn skips the lifespan shutdown on a forced exit (a second Ctrl-C), and
factoryd's own shutdown must run on every path (factoryd-server, Shutdown).
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Mount, Route

from refinery.factoryd.api import build_api
from refinery.factoryd.config import ServerConfig
from refinery.factoryd.mcp import build_mcp
from refinery.factoryd.runner_api import build_runner_api
from refinery.factoryd.workflow import Workflow
from refinery.review.service import Review
from refinery.run.archive import TraceValidator
from refinery.web.app import VENDOR_DIR, build_web


def create_app(
    config: ServerConfig,
    *,
    validator: TraceValidator | None = None,
    vendor_dir: Path = VENDOR_DIR,
) -> Starlette:
    """The app; ``app.state.workflow`` is the Workflow while it runs, and
    ``app.state.closing`` the event that ends the UI's streams (D8)."""
    closing = asyncio.Event()
    opened: dict[str, Workflow] = {}

    async def close() -> None:
        # Idempotent: the lifespan and serve() may both call it.
        workflow = opened.pop("workflow", None)
        if workflow is not None:
            await workflow.close()

    def workflow() -> Workflow:
        try:
            return opened["workflow"]
        except KeyError:
            raise RuntimeError("factoryd is not started") from None

    def review() -> Review:
        return Review(workflow())

    api = build_api(workflow, review)
    runner_api = build_runner_api(workflow)
    web = build_web(config, workflow, review, closing, vendor_dir)
    mcp_app = build_mcp(config, workflow).streamable_http_app(
        streamable_http_path="/mcp", host=config.host
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncGenerator[None]:
        # Startup order (factoryd-server spec): Workflow.open reaps, recovers,
        # then schedules gates, all before the first request is served.
        opened["workflow"] = app.state.workflow = await Workflow.open(
            config, validator=validator
        )
        try:
            async with mcp_app.router.lifespan_context(mcp_app):
                yield
        finally:
            await close()

    app = Starlette(
        # /api/runner before /api: the human API would otherwise take its
        # requests, and every human route requires a human token.
        routes=[
            Route("/", _to_ui),
            Mount("/api/runner", app=runner_api),
            Mount("/api", app=api),
            Mount("/ui", app=web),
            Mount("/", app=mcp_app),
        ],
        lifespan=lifespan,
    )
    app.state.shutdown = close
    app.state.closing = closing
    return app


async def _to_ui(request: Request) -> Response:
    """``GET /``: a redirect (307) to ``/ui/``."""
    return RedirectResponse("/ui/", status_code=307)


async def shutdown(app: Starlette) -> None:
    """factoryd's own shutdown (cancel gate runs, close the run index), if the
    lifespan has not already run it."""
    close = cast(Callable[[], Awaitable[None]], app.state.shutdown)
    await close()
