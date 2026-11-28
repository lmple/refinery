"""web-ui, Requirement "Untrusted text is escaped", against the HTML builder
(design D4). The stdlib parser is the oracle: whatever the builder writes,
it must read back the text that went in, and no markup."""

import json
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from refinery.web.html import NAME_PATTERN, SCRIPTS, Html, el, fragment, page, pr_link
from tests.web.dom import Node, parse

NAME = re.compile(NAME_PATTERN)


def elements(node: Node) -> list[Node]:
    return list(node.iter())


# Scenario: Any text renders as text


@given(st.text())
def test_any_text_renders_as_text(text: str) -> None:
    root = parse(el("p", None, text).markup)
    [p] = elements(root)
    assert (p.tag, p.attrs) == ("p", [])
    assert all(isinstance(c, str) for c in p.children)
    assert p.text() == text


@given(st.text())
def test_any_attribute_value_renders_as_that_value(value: str) -> None:
    root = parse(el("span", {"title": value}).markup)
    [span] = elements(root)
    assert span.tag == "span"
    assert span.attrs == [("title", value)]
    assert span.children == []


@given(st.lists(st.text(), max_size=5))
def test_text_children_stay_text(texts: list[str]) -> None:
    root = parse(el("div", {"class": "x"}, *texts).markup)
    [div] = elements(root)
    assert div.text() == "".join(texts)


@given(st.text(), st.text())
def test_nested_elements_keep_their_text(outer: str, inner: str) -> None:
    root = parse(el("div", None, outer, el("b", None, inner)).markup)
    assert [n.tag for n in elements(root)] == ["div", "b"]
    assert root.text() == outer + inner


@given(st.lists(st.text(), max_size=5))
def test_a_fragment_is_its_children(texts: list[str]) -> None:
    root = parse(fragment(*texts, el("i", None, "x")).markup)
    assert [n.tag for n in elements(root)] == ["i"]
    assert root.text() == "".join(texts) + "x"


def test_markup_in_text_is_escaped() -> None:
    payload = '<script>alert(1)</script><img src=x onerror="alert(2)">&amp;'
    root = parse(el("p", {"data-x": payload}, payload).markup)
    [p] = elements(root)
    assert p.text() == payload
    assert p.attrs == [("data-x", payload)]


def test_html_children_are_not_escaped_again() -> None:
    inner = el("b", None, "a & b")
    assert parse(el("p", None, inner).markup).one("b").text() == "a & b"
    assert isinstance(inner, Html)


def test_void_elements_have_no_end_tag() -> None:
    markup = el("input", {"type": "hidden", "name": "seq", "value": "3"}).markup
    assert "</input>" not in markup
    [node] = elements(parse(markup))
    assert node.attrs == [("type", "hidden"), ("name", "seq"), ("value", "3")]


# Bad names raise rather than render.


@pytest.mark.parametrize(
    "tag",
    ["", "P", "1p", "p x", "p>", "script/", "<b", 'a"b', "-p", "p_q", "ü"],
)
def test_bad_tag_names_raise(tag: str) -> None:
    with pytest.raises(ValueError, match="tag"):
        el(tag)


@pytest.mark.parametrize(
    "name",
    ["", "Onclick", "on click", 'a="b"', "x>", "x/", "1x", "-x", "x_y", "x=y"],
)
def test_bad_attribute_names_raise(name: str) -> None:
    with pytest.raises(ValueError, match="attribute"):
        el("p", {name: "v"})


@given(st.text(min_size=1, max_size=12).filter(lambda s: not NAME.fullmatch(s)))
def test_any_tag_outside_the_pattern_raises(tag: str) -> None:
    with pytest.raises(ValueError, match="tag"):
        el(tag)


@given(st.from_regex(NAME, fullmatch=True).filter(lambda s: len(s) < 20))
def test_any_name_inside_the_pattern_renders(name: str) -> None:
    root = parse(el("p", {name: "v"}).markup)
    assert root.one("p").attrs == [(name, "v")]


# Scenario: A javascript PR URL


def test_an_https_pr_url_is_a_link() -> None:
    url = "https://github.com/lmple/refinery/pull/10"
    root = parse(pr_link(url).markup)
    [a] = root.find_all("a")
    assert a.attr("href") == url
    assert a.text() == url


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        " https://example.com",
        "http://github.com/lmple/refinery/pull/10",
        "data:text/html,<script>alert(1)</script>",
        "//evil.example/pull/1",
        "HTTPS://github.com/x",
    ],
)
def test_other_pr_urls_are_text(url: str) -> None:
    root = parse(pr_link(url).markup)
    assert root.find_all("a") == []
    assert root.text() == url


@given(st.text().filter(lambda s: not s.startswith("https://")))
def test_no_other_url_is_ever_a_link(url: str) -> None:
    root = parse(pr_link(url).markup)
    assert root.find_all("a") == []
    assert all(not n.has("href") for n in root.iter())


def test_no_pr_is_no_link() -> None:
    assert parse(pr_link(None).markup).find_all("a") == []


# The layout (D3, D4, D9)


def layout() -> Node:
    return parse(page("Runs <&>", el("main", None, "body")).markup)


def test_page_is_a_document_with_an_escaped_title() -> None:
    markup = page("Runs <&>", el("main", None, "body")).markup
    assert markup.lower().startswith("<!doctype html>")
    root = parse(markup)
    assert root.one("title").text() == "Runs <&>"
    assert root.one("main").text() == "body"


def test_page_loads_the_vendored_scripts_only() -> None:
    scripts = layout().find_all("script")
    assert [s.attr("src") for s in scripts] == [f"/ui/vendor/{f}" for f in SCRIPTS]
    assert all(s.children == [] for s in scripts)


def test_page_has_no_inline_style_or_handlers() -> None:
    root = layout()
    assert root.find_all("style") == []
    for node in root.iter():
        names = [k for k, _ in node.attrs]
        assert "style" not in names
        assert not [n for n in names if n.startswith(("on", "hx-on"))], node.tag


def test_page_links_the_stylesheet() -> None:
    links = layout().find_all("link", rel="stylesheet")
    assert [link.attr("href") for link in links] == ["/ui/static/refinery.css"]


def test_page_configures_htmx_for_the_csp() -> None:
    meta = layout().one("meta", name="htmx-config")
    config = json.loads(meta.attr("content") or "")
    assert config["includeIndicatorStyles"] is False
    assert config["allowEval"] is False


def test_page_has_a_logout_form() -> None:
    form = layout().one("form", action="/ui/logout")
    assert (form.attr("method") or "").lower() == "post"
