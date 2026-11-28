"""A small typed HTML builder that escapes all text (D4).

Notes, reasons and progress messages are agent-written, so no text may ever
become markup: a ``str`` child or attribute value is always escaped, and tag
and attribute names are checked rather than rendered.
"""

from collections.abc import Mapping
from dataclasses import dataclass

# Tag and attribute names: anything else raises instead of rendering.
NAME_PATTERN = r"[a-z][a-z0-9-]*"

# The vendored scripts every page loads, under /ui/vendor/ (D9).
SCRIPTS = ("htmx.min.js", "sse.js")
STYLESHEET = "refinery.css"


@dataclass(frozen=True)
class Html:
    """Markup that is safe to send as is. Only this module's functions make
    one from text; everything else composes them."""

    markup: str


type Child = Html | str


def el(tag: str, attrs: Mapping[str, str] | None = None, *children: Child) -> Html:
    """``<tag attrs>children</tag>``: ``str`` children and every attribute value
    are escaped (``html.escape(quote=True)``) and values are double-quoted.

    Raises ``ValueError``, saying "tag" or "attribute", if ``tag`` or an
    attribute name does not fully match ``NAME_PATTERN``. Void elements
    (``input``, ``meta``, ``link``, ``br``) take no children and have no end
    tag.
    """
    raise NotImplementedError


def fragment(*children: Child) -> Html:
    """Children side by side, with no element around them."""
    raise NotImplementedError


def pr_link(url: str | None) -> Html:
    """A link to ``url`` if it starts with ``https://``; else ``url`` as text
    (so a ``javascript:`` URL is never a link). ``None`` renders as a dash."""
    raise NotImplementedError


def page(title: str, body: Html) -> Html:
    """The layout: doctype, ``<title>``, the stylesheet at
    ``/ui/static/refinery.css``, the vendored ``SCRIPTS`` from ``/ui/vendor/``,
    the ``<meta name="htmx-config">`` tag (``includeIndicatorStyles`` and
    ``allowEval`` false, D3), and a header with a logout form posting to
    ``/ui/logout``."""
    raise NotImplementedError
