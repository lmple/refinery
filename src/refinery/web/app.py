"""The /ui Starlette app: pages, actions, streams, static and vendored files
(D1, D6). Every operation goes through Review, as /api and refine do.
"""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import parse_qs

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Route

from refinery.auth.tokens import Principal
from refinery.factoryd.config import ServerConfig
from refinery.factoryd.workflow import Json, Workflow
from refinery.review.publish import read_state
from refinery.review.service import Review, ReviewError
from refinery.web import views
from refinery.web.auth import COOKIE, BrowserGuard, Denied, browser_principal
from refinery.web.html import Html
from refinery.web.live import stream
from refinery.web.views import Action

# factoryd runs from its source checkout (uv run), so vendor/ is found there
# (D9); src/refinery/web/app.py -> the repository root.
VENDOR_DIR = Path(__file__).resolve().parents[3] / "vendor"
STATIC_DIR = Path(__file__).resolve().parent / "static"
SUMS = "SHA256SUMS"
# Public code, pinned or ours: a browser may keep it, but must revalidate.
STATIC_CACHE_CONTROL = "no-cache"


class VendorError(RuntimeError):
    """A file listed in vendor/SHA256SUMS is missing: factoryd cannot start."""


def vendored_files(vendor_dir: Path) -> frozenset[str]:
    """The file names ``vendor_dir/SHA256SUMS`` lists (``sha256sum`` format)."""
    try:
        text = (vendor_dir / SUMS).read_text(encoding="utf-8")
    except OSError as exc:
        raise VendorError(f"cannot read {vendor_dir / SUMS}: {exc}") from exc
    names: set[str] = set()
    for line in text.splitlines():
        if line.strip():
            _, _, name = line.partition(" ")
            names.add(name.strip().lstrip("*"))
    return frozenset(names)


def check_vendor(vendor_dir: Path) -> None:
    """Raise ``VendorError``, naming the file, unless every file listed in
    ``vendor_dir/SHA256SUMS`` exists."""
    missing = sorted(
        n for n in vendored_files(vendor_dir) if not (vendor_dir / n).is_file()
    )
    if missing:
        raise VendorError(
            f"vendored files missing from {vendor_dir}: {', '.join(missing)}"
        )


def _form(body: bytes) -> dict[str, str]:
    """A urlencoded body (BrowserGuard checked its type and size): the first
    value of each field."""
    parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {name: values[0] for name, values in parsed.items()}


def _html(markup: Html, status: int = 200) -> HTMLResponse:
    return HTMLResponse(markup.markup, status_code=status)


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def build_web(
    config: ServerConfig,
    workflow: Callable[[], Workflow],
    review: Callable[[], Review],
    closing: asyncio.Event,
    vendor_dir: Path,
) -> Starlette:
    """The app mounted at /ui, behind ``BrowserGuard``."""
    check_vendor(vendor_dir)
    vendored = vendored_files(vendor_dir)
    static = frozenset(p.name for p in STATIC_DIR.iterdir() if p.is_file())
    roots = [str(r) for r in config.roots]

    def who(request: Request) -> Principal | Denied:
        return browser_principal(workflow(), request.cookies.get(COOKIE))

    def denied_page(denied: Denied) -> Response:
        # A page can follow a redirect to the login; a non-human token can't
        # log in there, so it is told why instead.
        if denied.status == 401:
            return _see_other("/ui/login")
        return _html(views.error_page(denied.message), denied.status)

    def denied_plain(denied: Denied) -> Response:
        return PlainTextResponse(denied.message, status_code=denied.status)

    # Data for the views (D5)

    async def run_view(run_id: str) -> Json:
        shown = await review().show(run_id)
        wf = workflow()
        return {
            **shown,
            "seq": wf.store.get(run_id).seq,
            "worktree": str(wf.store.worktree(run_id)),
            "archive_finished": read_state(config.data_dir, run_id).finished,
        }

    async def runs_data() -> tuple[list[Json], list[Json]]:
        jobs = workflow().jobs
        runs = [
            {**r, "job_state": jobs.view(str(r["run_id"]))["state"]}
            for r in await review().runs()
        ]
        return await review().queue(), runs

    async def runs_page(error: str | None = None, status: int = 200) -> Response:
        queue, runs = await runs_data()
        return _html(views.runs_page(queue, runs, roots, error), status)

    async def run_page(
        run_id: str, error: str | None = None, status: int = 200
    ) -> Response:
        try:
            view = await run_view(run_id)
            history = await review().history(run_id)
        except ReviewError as exc:
            return _html(views.error_page(exc.message), exc.status)
        return _html(views.run_page(view, history, error), status)

    # Login (D2)

    async def login_form(request: Request) -> Response:
        return _html(views.login_page())

    async def login(request: Request) -> Response:
        token = _form(await request.body()).get("token", "").strip()
        principal = browser_principal(workflow(), token)
        if isinstance(principal, Denied):
            return _html(views.login_page(principal.message), principal.status)
        response = _see_other("/ui/")
        # No Max-Age: the cookie lasts the browser session, or until the
        # token is revoked. Not Secure: factoryd serves plain HTTP on loopback.
        response.set_cookie(COOKIE, token, path="/ui", httponly=True, samesite="strict")
        return response

    async def logout(request: Request) -> Response:
        response = _see_other("/ui/login")
        response.delete_cookie(COOKIE, path="/ui", httponly=True, samesite="strict")
        return response

    # Pages

    async def index(request: Request) -> Response:
        principal = who(request)
        if isinstance(principal, Denied):
            return denied_page(principal)
        return await runs_page()

    async def show(request: Request) -> Response:
        principal = who(request)
        if isinstance(principal, Denied):
            return denied_page(principal)
        return await run_page(request.path_params["run_id"])

    # Streams (D7)

    def live(request: Request, render: Callable[[], Awaitable[Html]]) -> Response:
        token = request.cookies.get(COOKIE)

        def authenticated() -> bool:
            return not isinstance(browser_principal(workflow(), token), Denied)

        return stream(render, authenticated, config.ui_poll_s, closing)

    async def runs_stream(request: Request) -> Response:
        principal = who(request)
        if isinstance(principal, Denied):
            return denied_plain(principal)

        async def render() -> Html:
            return views.runs_region(*await runs_data())

        return live(request, render)

    async def run_stream(request: Request) -> Response:
        principal = who(request)
        if isinstance(principal, Denied):
            return denied_plain(principal)
        run_id: str = request.path_params["run_id"]
        form_seq = _int(request.query_params.get("seq"))
        try:
            await review().history(run_id)  # 404 before the stream opens
        except ReviewError as exc:
            return PlainTextResponse(exc.message, status_code=exc.status)

        async def render() -> Html:
            view = await run_view(run_id)
            return views.run_region(view, await review().history(run_id), form_seq)

        return live(request, render)

    # Acting (D6)

    async def start(request: Request) -> Response:
        principal = who(request)
        if isinstance(principal, Denied):
            return denied_plain(principal)
        fields = _form(await request.body())
        change = fields.get("change", "").strip()
        if not change:
            return await runs_page("name the change to start", 422)
        try:
            started = await review().start(principal, change, fields.get("root", ""))
        except ReviewError as exc:
            return await runs_page(exc.message, exc.status)
        return _see_other(views.run_url(str(started["run_id"])))

    async def act(request: Request) -> Response:
        principal = who(request)
        if isinstance(principal, Denied):
            return denied_plain(principal)
        run_id: str = request.path_params["run_id"]
        try:
            action = Action(request.path_params["action"])
        except ValueError:
            return PlainTextResponse("no such action", status_code=404)
        fields = _form(await request.body())
        try:
            current = workflow().store.get(run_id).seq
        except KeyError:
            return _html(views.error_page(f"no run {run_id}"), 404)
        shown = _int(fields.get("seq"))
        if shown is None:
            return await run_page(run_id, "the form carries no valid seq: reload", 422)
        # Check-then-act: at a review gate only the human moves the run (D6).
        if shown != current:
            return await run_page(
                run_id, "the run changed since this page was loaded: reload it", 409
            )
        missing = _missing_field(action, fields)
        if missing is not None:
            return await run_page(run_id, missing, 422)
        try:
            await _perform(review(), action, run_id, fields)
        except ReviewError as exc:
            return await run_page(run_id, exc.message, exc.status)
        return _see_other(views.run_url(run_id))

    # Public files (D1, D9)

    def file_route(
        directory: Path, allowed: frozenset[str]
    ) -> Callable[[Request], Awaitable[Response]]:
        async def serve(request: Request) -> Response:
            name: str = request.path_params["file"]
            if name not in allowed:
                return PlainTextResponse("not found", status_code=404)
            return FileResponse(
                directory / name, headers={"Cache-Control": STATIC_CACHE_CONTROL}
            )

        return serve

    routes = [
        Route("/login", login_form, methods=["GET"]),
        Route("/login", login, methods=["POST"]),
        Route("/logout", logout, methods=["POST"]),
        Route("/", index, methods=["GET"]),
        Route("/stream", runs_stream, methods=["GET"]),
        Route("/runs", start, methods=["POST"]),
        Route("/runs/{run_id}", show, methods=["GET"]),
        Route("/runs/{run_id}/stream", run_stream, methods=["GET"]),
        Route("/runs/{run_id}/{action}", act, methods=["POST"]),
        Route("/static/{file}", file_route(STATIC_DIR, static), methods=["GET"]),
        Route("/vendor/{file}", file_route(vendor_dir, vendored), methods=["GET"]),
    ]
    guard = Middleware(BrowserGuard, host=config.host, port=config.port)
    return Starlette(routes=routes, middleware=[guard])


def _int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _missing_field(action: Action, fields: dict[str, str]) -> str | None:
    """Why the form can't be acted on as posted, if it can't (422)."""
    if action is Action.REJECT and not fields.get("note", "").strip():
        return "a rejection needs a note saying what to change"
    if action is Action.CANCEL and "confirm" not in fields:
        return "tick the box to confirm the cancellation"
    if action is Action.RESOLVE and not fields.get("to"):
        return "pick where to resolve the escalation to: spec, tests or impl"
    return None


async def _perform(
    review: Review, action: Action, run_id: str, fields: dict[str, str]
) -> Json:
    match action:
        case Action.APPROVE:
            return await review.approve(run_id, fields.get("note", "").strip() or None)
        case Action.REJECT:
            return await review.reject(run_id, fields["note"])
        case Action.RESOLVE:
            return await review.resolve(run_id, fields["to"])
        case Action.RETRY:
            return await review.retry(run_id)
        case Action.RETRY_ARCHIVE:
            return await review.retry_archive(run_id)
        case Action.CANCEL:
            return await review.cancel(run_id)
