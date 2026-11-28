"""web-ui, Requirements "Logging in with a human token", "Every UI request is
authenticated", "Requests are checked before any handler" and "Security
headers", over real HTTP against a served factoryd (design D2, D3)."""

import httpx2
import pytest

from refinery.factoryd.workflow import Workflow
from refinery.web.auth import COOKIE
from tests.factoryd.conftest import start_with_token
from tests.review.conftest import ReviewFactory
from tests.web.conftest import (
    human_token,
    post_form,
    run_web,
    runner_token,
    token_id,
    unchanged,
)
from tests.web.serve import Served

FORM = {"Content-Type": "application/x-www-form-urlencoded"}
CANCEL = "/ui/runs/demo.1/cancel"


def cookies_set(response: httpx2.Response) -> list[str]:
    return response.headers.get_list("set-cookie")


def token_cookie(response: httpx2.Response) -> str:
    [cookie] = [c for c in cookies_set(response) if c.startswith(f"{COOKIE}=")]
    return cookie


def attributes(cookie: str) -> set[str]:
    """The cookie's attributes, lower-cased, without their values for flags."""
    return {part.strip().lower() for part in cookie.split(";")[1:]}


async def status_of_stream(http: httpx2.AsyncClient, path: str) -> int:
    async with http.stream("GET", path) as response:
        return response.status_code


async def a_run(wf: Workflow, rf: ReviewFactory) -> str:
    run_id, _ = await start_with_token(wf, rf)
    assert run_id == "demo.1"
    return run_id


# Requirement: Logging in with a human token


def test_login_form(rf: ReviewFactory) -> None:
    async def scenario(s: Served) -> None:
        async with s.browser() as http:
            response = await http.get("/ui/login")
        assert response.status_code == 200
        assert 'action="/ui/login"' in response.text
        assert cookies_set(response) == []

    run_web(rf, scenario)


def test_log_in(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser() as http:
            response = await post_form(http, "/ui/login", {"token": token})
        assert response.status_code == 303
        assert response.headers["location"] == "/ui/"
        cookie = token_cookie(response)
        assert cookie.split(";")[0] == f"{COOKIE}={token}"
        attrs = attributes(cookie)
        assert "httponly" in attrs
        assert "samesite=strict" in attrs
        assert "path=/ui" in attrs
        assert not [a for a in attrs if a.startswith(("max-age", "expires"))]
        assert "secure" not in attrs
        # The cookie works: the runs page now renders.
        async with s.browser(token) as http:
            assert (await http.get("/ui/")).status_code == 200

    run_web(rf, scenario)


def test_agent_token_at_login(rf: ReviewFactory) -> None:
    async def scenario(s: Served) -> None:
        await a_run(s.workflow, rf)
        claimed = await s.workflow.jobs.claim("x0000001", [], f"{s.url}/mcp")
        assert claimed is not None
        async with s.browser() as http:
            response = await post_form(
                http, "/ui/login", {"token": str(claimed["agent_token"])}
            )
        assert response.status_code == 403
        assert cookies_set(response) == []

    run_web(rf, scenario)


def test_runner_token_at_login(rf: ReviewFactory) -> None:
    token = runner_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser() as http:
            response = await post_form(http, "/ui/login", {"token": token})
        assert response.status_code == 403
        assert cookies_set(response) == []

    run_web(rf, scenario)


@pytest.mark.parametrize("token", ["rft_h_00000000_bogus", "", "x" * 200])
def test_unknown_token_at_login(rf: ReviewFactory, token: str) -> None:
    async def scenario(s: Served) -> None:
        async with s.browser() as http:
            response = await post_form(http, "/ui/login", {"token": token})
        assert response.status_code == 401
        assert cookies_set(response) == []
        assert 'action="/ui/login"' in response.text  # the form again

    run_web(rf, scenario)


def test_revoked_token_at_login(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        assert s.workflow.tokens.revoke(token_id(token))
        async with s.browser() as http:
            response = await post_form(http, "/ui/login", {"token": token})
        assert response.status_code == 401
        assert cookies_set(response) == []

    run_web(rf, scenario)


def test_log_out(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            response = await post_form(http, "/ui/logout")
        assert response.status_code == 303
        assert response.headers["location"] == "/ui/login"
        cookie = token_cookie(response)
        assert cookie.split(";")[0] in (f"{COOKIE}=", f'{COOKIE}=""')
        attrs = attributes(cookie)
        assert "path=/ui" in attrs
        assert "max-age=0" in attrs or any(a.startswith("expires=") for a in attrs)

    run_web(rf, scenario)


# Requirement: Every UI request is authenticated


@pytest.mark.parametrize("path", ["/ui/", "/ui/runs/demo.1"])
def test_no_cookie_page(rf: ReviewFactory, path: str) -> None:
    async def scenario(s: Served) -> None:
        await a_run(s.workflow, rf)
        async with s.browser() as http:
            response = await http.get(path)
        assert response.status_code == 303
        assert response.headers["location"] == "/ui/login"

    run_web(rf, scenario)


@pytest.mark.parametrize("path", ["/ui/stream", "/ui/runs/demo.1/stream?seq=1"])
def test_no_cookie_stream(rf: ReviewFactory, path: str) -> None:
    async def scenario(s: Served) -> None:
        await a_run(s.workflow, rf)
        async with s.browser() as http:
            assert await status_of_stream(http, path) == 401

    run_web(rf, scenario)


def test_no_cookie_post(rf: ReviewFactory) -> None:
    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        async with s.browser() as http:
            cancel = await post_form(http, CANCEL, {"seq": "1", "confirm": "on"})
            start = await post_form(
                http, "/ui/runs", {"change": "other", "root": str(rf.root)}
            )
        assert (cancel.status_code, start.status_code) == (401, 401)
        unchanged(before, wf.store.get("demo.1"))
        assert [r.run_id for r in wf.store.runs()] == ["demo.1"]

    run_web(rf, scenario)


def test_revoked_token_logs_out(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        async with s.browser(token) as http:
            assert (await http.get("/ui/")).status_code == 200
            assert wf.tokens.revoke(token_id(token))
            page = await http.get("/ui/")
            assert page.status_code == 303
            assert page.headers["location"] == "/ui/login"
            cancel = await post_form(http, CANCEL, {"seq": "1", "confirm": "on"})
            assert cancel.status_code == 401
            assert await status_of_stream(http, "/ui/stream") == 401
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


def test_runner_token_in_the_cookie(rf: ReviewFactory) -> None:
    token = runner_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        async with s.browser(token) as http:
            cancel = await post_form(http, CANCEL, {"seq": "1", "confirm": "on"})
            assert cancel.status_code == 403
            assert (await http.get("/ui/")).status_code == 403
            assert await status_of_stream(http, "/ui/stream") == 403
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


def test_agent_token_in_the_cookie(rf: ReviewFactory) -> None:
    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent_token = await start_with_token(wf, rf)
        before = wf.store.get(run_id)
        async with s.browser(agent_token) as http:
            cancel = await post_form(http, CANCEL, {"seq": "1", "confirm": "on"})
            assert cancel.status_code == 403
            assert (await http.get("/ui/runs/demo.1")).status_code == 403
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


# Requirement: Requests are checked before any handler


def test_rebound_host_name(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            for host in (
                f"evil.example:{s.port}",
                f"127.0.0.1:{s.port + 1}",
                "127.0.0.1",
                f"localhost.evil.example:{s.port}",
            ):
                for path in ("/ui/", "/ui/login", "/ui/static/refinery.css"):
                    response = await http.get(path, headers={"Host": host})
                    assert response.status_code == 400, (host, path)

    run_web(rf, scenario)


def test_rebound_host_name_on_a_post(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        async with s.browser(token, origin=f"http://evil.example:{s.port}") as http:
            response = await http.post(
                CANCEL,
                content="seq=1&confirm=on",
                headers={**FORM, "Host": f"evil.example:{s.port}"},
            )
        assert response.status_code == 400
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


def test_loopback_host_names(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            for host in (
                f"127.0.0.1:{s.port}",
                f"localhost:{s.port}",
                f"[::1]:{s.port}",
            ):
                response = await http.get("/ui/", headers={"Host": host})
                assert response.status_code == 200, host

    run_web(rf, scenario)


@pytest.mark.parametrize("origin", ["http://evil.example", None, "null"])
def test_cross_site_form_post(rf: ReviewFactory, origin: str | None) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        async with s.browser(token, origin=origin) as http:
            cancel = await post_form(http, CANCEL, {"seq": "1", "confirm": "on"})
        assert cancel.status_code == 403
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


def test_origin_must_match_the_host(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        # A loopback origin, but not the Host the request was sent to.
        async with s.browser(token, origin=f"http://localhost:{s.port}") as http:
            cancel = await post_form(http, CANCEL, {"seq": "1", "confirm": "on"})
        assert cancel.status_code == 403
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


def test_cross_site_login(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(origin="http://evil.example") as http:
            response = await post_form(http, "/ui/login", {"token": token})
        assert response.status_code == 403
        assert cookies_set(response) == []

    run_web(rf, scenario)


def test_body_too_large(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        fields = {"seq": "1", "confirm": "on", "pad": "x" * (64 * 1024)}
        async with s.browser(token) as http:
            cancel = await post_form(http, CANCEL, fields)
        assert cancel.status_code == 413
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


@pytest.mark.parametrize(
    ("content_type", "content"),
    [
        ("application/json", '{"seq": "1", "confirm": "on"}'),
        ("multipart/form-data; boundary=x", "--x\r\n--x--\r\n"),
        ("text/plain", "seq=1&confirm=on"),
    ],
)
def test_wrong_content_type(rf: ReviewFactory, content_type: str, content: str) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get(await a_run(wf, rf))
        async with s.browser(token) as http:
            cancel = await http.post(
                CANCEL, content=content, headers={"Content-Type": content_type}
            )
        assert cancel.status_code == 415
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


# Requirement: Security headers


def assert_secure(response: httpx2.Response) -> None:
    csp = response.headers["content-security-policy"]
    directives = {d.strip() for d in csp.split(";")}
    for expected in (
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "connect-src 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
    ):
        assert expected in directives, csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"


def test_security_headers(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            page = await http.get("/ui/")
            assert page.status_code == 200
            assert_secure(page)
            assert page.headers["cache-control"] == "no-store"
            async with http.stream("GET", "/ui/stream") as stream:
                assert stream.status_code == 200
                assert_secure(stream)
                assert stream.headers["cache-control"] == "no-store"
        async with s.browser() as http:
            login = await http.get("/ui/login")
            assert_secure(login)
            assert login.headers["cache-control"] == "no-store"
            assert_secure(await http.get("/ui/"))  # the redirect too
            assert_secure(await http.get("/ui/", headers={"Host": "evil.example"}))

    run_web(rf, scenario)


# Static and vendored files need no login (D1).


def test_static_and_vendored_files(rf: ReviewFactory) -> None:
    async def scenario(s: Served) -> None:
        async with s.browser() as http:
            css = await http.get("/ui/static/refinery.css")
            assert css.status_code == 200
            assert css.headers["content-type"].startswith("text/css")
            assert_secure(css)
            for name in ("htmx.min.js", "sse.js"):
                js = await http.get(f"/ui/vendor/{name}")
                assert js.status_code == 200, name
                assert "javascript" in js.headers["content-type"]
                assert_secure(js)
            assert (await http.get("/ui/vendor/nope.js")).status_code == 404

    run_web(rf, scenario)
