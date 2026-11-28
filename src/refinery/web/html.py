"""A small typed HTML builder that escapes all text (D4).

Notes, reasons and progress messages are agent-written, so no text may ever
become markup: a ``str`` child or attribute value is always escaped, and tag
and attribute names are checked rather than rendered.
"""

import html
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

# Tag and attribute names: anything else raises instead of rendering.
NAME_PATTERN = r"[a-z][a-z0-9-]*"
_NAME = re.compile(NAME_PATTERN)

# The vendored scripts every page loads, under /ui/vendor/ (D9).
SCRIPTS = ("htmx.min.js", "sse.js")
STYLESHEET = "refinery.css"

VOID = frozenset({"input", "meta", "link", "br"})

# D3: htmx must not inject a <style> (the CSP blocks it) nor evaluate code.
HTMX_CONFIG = json.dumps({"includeIndicatorStyles": False, "allowEval": False})


@dataclass(frozen=True)
class Html:
    """Markup that is safe to send as is. Only this module's functions make
    one from text; everything else composes them."""

    markup: str


type Child = Html | str


def _checked(name: str, kind: str) -> str:
    if not _NAME.fullmatch(name):
        raise ValueError(f"bad {kind} name {name!r}: must match {NAME_PATTERN}")
    return name


def _render(child: Child) -> str:
    return child.markup if isinstance(child, Html) else html.escape(child, quote=True)


def el(tag: str, attrs: Mapping[str, str] | None = None, *children: Child) -> Html:
    """``<tag attrs>children</tag>``: ``str`` children and every attribute value
    are escaped (``html.escape(quote=True)``) and values are double-quoted.

    Raises ``ValueError``, saying "tag" or "attribute", if ``tag`` or an
    attribute name does not fully match ``NAME_PATTERN``. Void elements
    (``input``, ``meta``, ``link``, ``br``) take no children and have no end
    tag.
    """
    _checked(tag, "tag")
    rendered = "".join(
        f' {_checked(name, "attribute")}="{html.escape(value, quote=True)}"'
        for name, value in (attrs or {}).items()
    )
    if tag in VOID:
        if children:
            raise ValueError(f"void tag <{tag}> takes no children")
        return Html(f"<{tag}{rendered}>")
    return Html(f"<{tag}{rendered}>{''.join(map(_render, children))}</{tag}>")


def fragment(*children: Child) -> Html:
    """Children side by side, with no element around them."""
    return Html("".join(map(_render, children)))


def pr_link(url: str | None) -> Html:
    """A link to ``url`` if it starts with ``https://``; else ``url`` as text
    (so a ``javascript:`` URL is never a link). ``None`` renders as a dash."""
    if url is None:
        return fragment("-")
    if url.startswith("https://"):
        return el("a", {"href": url}, url)
    return fragment(url)


def page(title: str, body: Html) -> Html:
    """The layout: doctype, ``<title>``, the stylesheet at
    ``/ui/static/refinery.css``, the vendored ``SCRIPTS`` from ``/ui/vendor/``,
    the ``<meta name="htmx-config">`` tag (``includeIndicatorStyles`` and
    ``allowEval`` false, D3), and a header with a logout form posting to
    ``/ui/logout``."""
    head = el(
        "head",
        None,
        el("meta", {"charset": "utf-8"}),
        el("meta", {"name": "viewport", "content": "width=device-width"}),
        el("meta", {"name": "htmx-config", "content": HTMX_CONFIG}),
        el("title", None, title),
        el("link", {"rel": "stylesheet", "href": f"/ui/static/{STYLESHEET}"}),
        *(el("script", {"src": f"/ui/vendor/{name}"}) for name in SCRIPTS),
    )
    header = el(
        "header",
        None,
        el("a", {"href": "/ui/", "class": "home"}, "Refinery"),
        el(
            "form",
            {"method": "post", "action": "/ui/logout", "class": "logout"},
            el("button", {"type": "submit"}, "Log out"),
        ),
    )
    document = el("html", {"lang": "en"}, head, el("body", None, header, body))
    return Html(f"<!doctype html>\n{document.markup}\n")
