"""Browser authentication and hardening for /ui (D2, D3).

The browser holds a human token in the ``refinery_token`` cookie and every
request is authenticated with it, exactly like a bearer token. One ASGI
middleware checks Host, Origin, body size and content type before any
handler runs, and adds the security headers to every response.
"""

from dataclasses import dataclass

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from refinery.auth.tokens import Principal, Role
from refinery.factoryd.workflow import Workflow

COOKIE = "refinery_token"
MAX_BODY_BYTES = 64 * 1024
FORM_TYPE = "application/x-www-form-urlencoded"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
    "base-uri 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}
# Pages, streams and refusals are never cached; static files set their own.
DEFAULT_CACHE_CONTROL = "no-store"


@dataclass(frozen=True)
class Denied:
    """Why a cookie does not authenticate: 401 (none, unknown or revoked) or
    403 (a valid agent or runner token)."""

    status: int
    message: str


NOT_LOGGED_IN = Denied(401, "unknown or revoked token: log in with a human token")
NOT_HUMAN = Denied(
    403, "this UI is for humans: agents use the MCP tools, runners the runner API"
)


def browser_principal(workflow: Workflow, token: str | None) -> Principal | Denied:
    """The human behind the cookie's token, authenticated anew each call."""
    principal = workflow.authenticate(token) if token else None
    if principal is None:
        return NOT_LOGGED_IN
    if principal.role is not Role.HUMAN:
        return NOT_HUMAN
    return principal


def allowed_hosts(host: str, port: int) -> frozenset[str]:
    """The Host header values /ui accepts: ``host``, ``localhost``,
    ``127.0.0.1`` and ``[::1]``, each with ``:port``."""
    # An IPv6 literal appears in a Host header in brackets.
    configured = f"[{host}]" if ":" in host and not host.startswith("[") else host
    names = {configured, "localhost", "127.0.0.1", "[::1]"}
    return frozenset(f"{name}:{port}" for name in names)


class BrowserGuard:
    """ASGI middleware for /ui: Host (400), then on POST Origin (403), body
    size (413) and content type (415); security headers on every response."""

    def __init__(self, app: ASGIApp, *, host: str, port: int) -> None:
        """Guard ``app`` for a factoryd configured at ``host``:``port``."""
        self.app = app
        self.hosts = allowed_hosts(host, port)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse or pass the request on."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        send = _with_security_headers(send)
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if host not in self.hosts:
            await _refuse(400, "unexpected Host header", scope, receive, send)
            return
        if scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        if headers.get("origin") != f"http://{host}":
            await _refuse(403, "cross-origin request refused", scope, receive, send)
            return
        if _declared_length(headers) > MAX_BODY_BYTES:
            await _refuse(413, "request body too large", scope, receive, send)
            return
        media_type = headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type != FORM_TYPE:
            await _refuse(415, f"forms only: {FORM_TYPE}", scope, receive, send)
            return
        body = await _read_body(receive)
        if body is None:
            await _refuse(413, "request body too large", scope, receive, send)
            return
        await self.app(scope, _replay(body, receive), send)


def _declared_length(headers: Headers) -> int:
    try:
        return int(headers.get("content-length", "0"))
    except ValueError:
        return MAX_BODY_BYTES + 1  # unreadable: refused as too large


async def _read_body(receive: Receive) -> bytes | None:
    """The whole body, or None once it passes ``MAX_BODY_BYTES`` (a chunked
    body has no Content-Length to check up front)."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return b"".join(chunks)  # the client went: the handler sees it
        chunk = bytes(message.get("body", b""))
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replay(body: bytes, receive: Receive) -> Receive:
    """A receive that yields the buffered body once, then defers to the
    client's (for disconnects)."""
    sent = False

    async def replayed() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replayed


def _with_security_headers(send: Send) -> Send:
    async def secured(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            for name, value in SECURITY_HEADERS.items():
                headers[name] = value
            if "cache-control" not in headers:
                headers["Cache-Control"] = DEFAULT_CACHE_CONTROL
        await send(message)

    return secured


async def _refuse(
    status: int, message: str, scope: Scope, receive: Receive, send: Send
) -> None:
    await PlainTextResponse(message, status_code=status)(scope, receive, send)
