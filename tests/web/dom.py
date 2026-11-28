"""A minimal DOM over the stdlib ``html.parser``, for asserting on rendered
pages without trusting the code that rendered them."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser

VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
     "source", "track", "wbr"}
)  # fmt: skip


@dataclass
class Node:
    """An element (``tag``) or the document root (``tag`` is empty)."""

    tag: str
    attrs: list[tuple[str, str | None]]
    children: list[Node | str]

    def attr(self, name: str) -> str | None:
        """The attribute's value (the first, if repeated)."""
        return next((v for k, v in self.attrs if k == name), None)

    def has(self, name: str) -> bool:
        return any(k == name for k, _ in self.attrs)

    def classes(self) -> list[str]:
        return (self.attr("class") or "").split()

    def text(self) -> str:
        """All text below this node, concatenated."""
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def iter(self) -> Iterator[Node]:
        """Every element below this node, in document order."""
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.iter()

    def find_all(self, tag: str | None = None, **attrs: str) -> list[Node]:
        """Elements with ``tag`` (any if None) and these attribute values;
        ``class_`` matches one class among several."""
        found: list[Node] = []
        for node in self.iter():
            if tag is not None and node.tag != tag:
                continue
            ok = True
            for key, value in attrs.items():
                if key == "class_":
                    ok = ok and value in node.classes()
                else:
                    ok = ok and node.attr(key.replace("_", "-")) == value
            if ok:
                found.append(node)
        return found

    def one(self, tag: str | None = None, **attrs: str) -> Node:
        found = self.find_all(tag, **attrs)
        assert len(found) == 1, f"expected one {tag} {attrs}, found {len(found)}"
        return found[0]

    def by_id(self, element_id: str) -> Node:
        return self.one(id=element_id)

    def rows(self) -> list[list[str]]:
        """The ``td`` cells' stripped text of each row holding ``td`` cells."""
        return [
            [td.text().strip() for td in tr.find_all("td")]
            for tr in self.find_all("tr")
            if tr.find_all("td")
        ]


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("", [], [])
        self.stack = [self.root]
        self.doctype: str | None = None

    def handle_decl(self, decl: str) -> None:
        self.doctype = decl

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, list(attrs), [])
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(Node(tag, list(attrs), []))

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return
        assert self.stack[-1].tag == tag, (
            f"</{tag}> closes <{self.stack[-1].tag}>: unbalanced markup"
        )
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def parse(markup: str) -> Node:
    """The document's root; asserts that every element is closed."""
    builder = _Builder()
    builder.feed(markup)
    builder.close()
    assert builder.stack == [builder.root], (
        f"unclosed: {[n.tag for n in builder.stack[1:]]}"
    )
    return builder.root
