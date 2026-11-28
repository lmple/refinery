"""Browser authentication and hardening for /ui (D2, D3).

The browser holds a human token in the ``refinery_token`` cookie and every
request is authenticated with it, exactly like a bearer token. One ASGI
middleware checks Host, Origin, body size and content type before any
handler runs, and adds the security headers to every response.
"""

from dataclasses import dataclass

from starlette.types import ASGIApp, Receive, Scope, Send

from refinery.auth.tokens import Principal
from refinery.factoryd.workflow import Workflow

COOKIE = "refinery_token"
MAX_BODY_BYTES = 64 * 1024
FORM_TYPE = "application/x-www-form-urlencoded"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
    "base-uri 'none'"
)


@dataclass(frozen=True)
class Denied:
    """Why a cookie does not authenticate: 401 (none, unknown or revoked) or
    403 (a valid agent or runner token)."""

    status: int
    message: str


def browser_principal(workflow: Workflow, token: str | None) -> Principal | Denied:
    """The human behind the cookie's token, authenticated anew each call."""
    raise NotImplementedError


def allowed_hosts(host: str, port: int) -> frozenset[str]:
    """The Host header values /ui accepts: ``host``, ``localhost``,
    ``127.0.0.1`` and ``[::1]``, each with ``:port``."""
    raise NotImplementedError


class BrowserGuard:
    """ASGI middleware for /ui: Host (400), then on POST Origin (403), body
    size (413) and content type (415); security headers on every response."""

    def __init__(self, app: ASGIApp, *, host: str, port: int) -> None:
        """Guard ``app`` for a factoryd configured at ``host``:``port``."""
        self.app = app
        self.hosts = (host, port)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse or pass the request on."""
        raise NotImplementedError
