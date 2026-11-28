"""The web tests run against a served factoryd over the review fixtures: a
temporary repo, a bare remote, fake ``gh`` and ``openspec`` (tests/review)."""

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from urllib.parse import urlencode

import httpx2

from refinery.auth.tokens import Role, TokenStore
from refinery.run.model import RunRecord
from tests.review.conftest import ReviewFactory
from tests.review.conftest import rf as rf
from tests.web.serve import Served, serving


def run_web(
    rf: ReviewFactory,
    scenario: Callable[[Served], Awaitable[None]],
    *,
    ui_poll_s: float | None = None,
) -> None:
    """Serve ``rf``'s factoryd (optionally with ``REFINERY_UI_POLL``) and run
    ``scenario`` against it, in one event loop."""
    config = rf.config
    if ui_poll_s is not None:
        config = dataclasses.replace(config, ui_poll_s=ui_poll_s)

    async def go() -> None:
        async with serving(config, rf.validator) as served:
            await scenario(served)

    asyncio.run(go())


def human_token(rf: ReviewFactory) -> str:
    return TokenStore(rf.data).create(Role.HUMAN).secret


def runner_token(rf: ReviewFactory) -> str:
    return TokenStore(rf.data).create(Role.RUNNER).secret


def token_id(secret: str) -> str:
    """The id in ``rft_<r>_<id>_<secret>``."""
    return secret.split("_")[2]


async def post_form(
    http: httpx2.AsyncClient, path: str, fields: dict[str, str] | None = None
) -> httpx2.Response:
    """A browser form post: urlencoded body (even when empty), the client's
    Origin and cookie."""
    return await http.post(
        path,
        content=urlencode(fields or {}),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )


def unchanged(before: RunRecord, after: RunRecord) -> None:
    assert (after.phase, after.seq) == (before.phase, before.seq)
