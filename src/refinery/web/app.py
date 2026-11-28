"""The /ui Starlette app: pages, actions, streams, static and vendored files
(D1, D6). Every operation goes through Review, as /api and refine do.
"""

import asyncio
from collections.abc import Callable
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from refinery.factoryd.config import ServerConfig
from refinery.factoryd.workflow import Workflow
from refinery.review.service import Review

# factoryd runs from its source checkout (uv run), so vendor/ is found there
# (D9); src/refinery/web/app.py -> the repository root.
VENDOR_DIR = Path(__file__).resolve().parents[3] / "vendor"
STATIC_DIR = Path(__file__).resolve().parent / "static"


class VendorError(RuntimeError):
    """A file listed in vendor/SHA256SUMS is missing: factoryd cannot start."""


def check_vendor(vendor_dir: Path) -> None:
    """Raise ``VendorError``, naming the file, unless every file listed in
    ``vendor_dir/SHA256SUMS`` exists."""
    raise NotImplementedError


def build_web(
    config: ServerConfig,
    workflow: Callable[[], Workflow],
    review: Callable[[], Review],
    closing: asyncio.Event,
    vendor_dir: Path,
) -> Starlette:
    """The app mounted at /ui, behind ``BrowserGuard``."""

    async def not_implemented(request: Request) -> Response:
        raise NotImplementedError

    return Starlette(
        routes=[Route("/{path:path}", not_implemented, methods=["GET", "POST"])]
    )
