"""web-ui, Requirements "Live updates", "Streams stay authenticated", "Stale
pages are flagged" and "Live streams do not hold up shutdown" (design D7,
D8): ``live.stream`` on its own, then streams of a factoryd served with
``REFINERY_UI_POLL=0.1``."""

import asyncio
from collections.abc import Awaitable, Callable

from starlette.responses import StreamingResponse

from refinery.web.html import Html
from refinery.web.live import stream, view_event
from tests.review.conftest import ReviewFactory, started, to_review
from tests.web.conftest import human_token, run_web, token_id
from tests.web.dom import parse
from tests.web.serve import ENDED, Served, a_view, open_stream

POLL_S = 0.1
# Spec: a change is sent "within two poll intervals". The tests allow more,
# so a loaded machine does not make them flaky; the unit tests below pin the
# poll loop itself.
CHANGE_WITHIN_S = 1.0


# live.stream on its own


class Body:
    """Reads a StreamingResponse's body in a task, as the server would."""

    def __init__(self, response: StreamingResponse) -> None:
        self.text = ""
        self.ended = False
        self.task = asyncio.create_task(self._read(response))

    async def _read(self, response: StreamingResponse) -> None:
        async for chunk in response.body_iterator:
            self.text += chunk if isinstance(chunk, str) else bytes(chunk).decode()
        self.ended = True

    def blocks(self) -> list[str]:
        """Complete messages, without their blank-line terminator."""
        return [b for b in self.text.split("\n\n")[:-1] if b]

    def views(self) -> list[str]:
        return [b for b in self.blocks() if b.startswith("event: view")]

    async def stop(self) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


def renders(cell: list[str]) -> Callable[[], Awaitable[Html]]:
    """A render function returning the cell's current HTML."""

    async def render() -> Html:
        return Html(cell[0])

    return render


def always() -> bool:
    return True


def test_view_event_is_one_data_line_per_line() -> None:
    assert view_event(Html("<p>a</p>")) == "event: view\ndata: <p>a</p>\n\n"
    assert view_event(Html("<p>a</p>\n<p>b</p>")) == (
        "event: view\ndata: <p>a</p>\ndata: <p>b</p>\n\n"
    )


def test_the_first_view_is_sent_and_nothing_more_while_nothing_changes() -> None:
    async def go() -> None:
        closing = asyncio.Event()
        response = stream(renders(["<p>a</p>"]), always, 0.02, closing)
        assert response.media_type == "text/event-stream"
        body = Body(response)
        await asyncio.sleep(0.5)  # 25 poll intervals
        assert body.views() == ["event: view\ndata: <p>a</p>"]
        assert body.blocks() == body.views()
        await body.stop()

    asyncio.run(go())


def test_a_change_is_sent_once() -> None:
    async def go() -> None:
        cell = ["<p>a</p>"]
        body = Body(stream(renders(cell), always, 0.02, asyncio.Event()))
        await asyncio.sleep(0.2)
        cell[0] = "<p>b</p>"
        await asyncio.sleep(0.2)
        cell[0] = "<p>a</p>"
        await asyncio.sleep(0.2)
        assert body.views() == [
            "event: view\ndata: <p>a</p>",
            "event: view\ndata: <p>b</p>",
            "event: view\ndata: <p>a</p>",
        ]
        await body.stop()

    asyncio.run(go())


def test_a_change_is_sent_within_two_poll_intervals() -> None:
    async def go() -> None:
        cell = ["<p>a</p>"]
        body = Body(stream(renders(cell), always, 0.1, asyncio.Event()))
        await asyncio.sleep(0.15)
        cell[0] = "<p>b</p>"
        await asyncio.sleep(0.2)
        assert len(body.views()) == 2
        await body.stop()

    asyncio.run(go())


def test_keep_alive() -> None:
    async def go() -> None:
        body = Body(
            stream(
                renders(["<p>a</p>"]), always, 0.02, asyncio.Event(), keepalive_s=0.2
            )
        )
        await asyncio.sleep(0.7)
        comments = [b for b in body.blocks() if b.startswith(":")]
        assert len(comments) >= 2
        assert all(c.startswith(": keep-alive") for c in comments)
        assert len(body.views()) == 1
        await body.stop()

    asyncio.run(go())


def test_no_keep_alive_before_the_interval() -> None:
    async def go() -> None:
        body = Body(stream(renders(["<p>a</p>"]), always, 0.02, asyncio.Event()))
        await asyncio.sleep(0.5)
        assert not [b for b in body.blocks() if b.startswith(":")]
        await body.stop()

    asyncio.run(go())


def test_logout_ends_the_stream() -> None:
    async def go() -> None:
        valid = [True]
        body = Body(
            stream(renders(["<p>a</p>"]), lambda: valid[0], 0.02, asyncio.Event())
        )
        await asyncio.sleep(0.1)
        valid[0] = False
        await asyncio.wait_for(body.task, 1)
        assert body.ended
        last = body.blocks()[-1]
        assert last.startswith("event: logout")
        # Browsers drop an event without data, so it carries some.
        assert "\ndata:" in last
        assert len(body.views()) == 1

    asyncio.run(go())


def test_not_authenticated_at_the_start() -> None:
    async def go() -> None:
        body = Body(stream(renders(["<p>a</p>"]), lambda: False, 0.02, asyncio.Event()))
        await asyncio.wait_for(body.task, 1)
        assert body.views() == []
        assert body.blocks()[-1].startswith("event: logout")

    asyncio.run(go())


def test_closing_ends_the_stream_within_its_check_interval() -> None:
    async def go() -> None:
        closing = asyncio.Event()
        body = Body(
            stream(renders(["<p>a</p>"]), always, 30.0, closing, keepalive_s=30.0)
        )
        await asyncio.sleep(0.1)
        closing.set()
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        await asyncio.wait_for(body.task, 1)
        assert body.ended
        assert loop.time() - started_at < 0.5
        assert len(body.views()) == 1

    asyncio.run(go())


# Streams of a served factoryd


def test_the_first_view(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        run_id, _ = await started(s.workflow, rf)
        async with (
            s.browser(token) as http,
            open_stream(http, f"/ui/runs/{run_id}/stream?seq=1") as (response, sse),
        ):
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            first = await a_view(sse, 5)
            root = parse(first.data)
            assert "spec" in root.by_id("run").text()
            assert "StartRun" in root.by_id("events").text()
            assert root.find_all("form") == []

    run_web(rf, scenario, ui_poll_s=POLL_S)


def test_a_transition_reaches_an_open_page(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        run_id, agent = await started(s.workflow, rf)
        async with (
            s.browser(token) as http,
            open_stream(http, f"/ui/runs/{run_id}/stream?seq=1") as (_, sse),
        ):
            await a_view(sse, 5)
            await s.workflow.submit_for_review(agent)  # spec -> model
            update = await a_view(sse, CHANGE_WITHIN_S)
            root = parse(update.data)
            assert "model" in root.by_id("run").text()
            assert "CompleteSpec" in root.by_id("events").text()

    run_web(rf, scenario, ui_poll_s=POLL_S)


def test_nothing_changed_nothing_sent(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        run_id, _ = await started(s.workflow, rf)
        async with (
            s.browser(token) as http,
            open_stream(http, f"/ui/runs/{run_id}/stream?seq=1") as (_, sse),
        ):
            await a_view(sse, 5)
            assert await sse.next(5 * POLL_S) is None

    run_web(rf, scenario, ui_poll_s=POLL_S)


def test_a_run_enters_the_queue(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        async with (
            s.browser(token) as http,
            open_stream(http, "/ui/stream") as (response, sse),
        ):
            assert response.status_code == 200
            first = await a_view(sse, 5)
            assert parse(first.data).by_id("queue").rows() == []
            await to_review(wf, rf, run_id, agent)
            # Views may come between (the run passing through model); the
            # one after it reached spec_review lists it in the queue.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5
            queued: list[str] = []
            while not queued:
                update = await a_view(sse, max(0.0, deadline - loop.time()))
                queued = [r[0] for r in parse(update.data).by_id("queue").rows()]
            assert queued == [run_id]

    run_web(rf, scenario, ui_poll_s=POLL_S)


def test_a_run_moves_under_an_open_page(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        run_id, agent = await started(s.workflow, rf)
        async with (
            s.browser(token) as http,
            open_stream(http, f"/ui/runs/{run_id}/stream?seq=1") as (_, sse),
        ):
            first = await a_view(sse, 5)
            assert parse(first.data).find_all(class_="stale") == []
            await s.workflow.submit_for_review(agent)  # seq 1 -> 2
            update = await a_view(sse, CHANGE_WITHIN_S)
            root = parse(update.data)
            assert root.find_all(class_="stale")
            assert root.find_all("form") == []

    run_web(rf, scenario, ui_poll_s=POLL_S)


def test_revoked_while_streaming(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        run_id, _ = await started(s.workflow, rf)
        async with (
            s.browser(token) as http,
            open_stream(http, f"/ui/runs/{run_id}/stream?seq=1") as (_, sse),
        ):
            await a_view(sse, 5)
            assert s.workflow.tokens.revoke(token_id(token))
            logout = await sse.next(CHANGE_WITHIN_S)
            assert logout is not None
            assert logout.event == "logout"
            assert await sse.next(CHANGE_WITHIN_S) is ENDED

    run_web(rf, scenario, ui_poll_s=POLL_S)


def test_closing_ends_every_stream(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        run_id, _ = await started(s.workflow, rf)
        async with (
            s.browser(token) as http,
            open_stream(http, f"/ui/runs/{run_id}/stream?seq=1") as (_, run_sse),
            open_stream(http, "/ui/stream") as (_, runs_sse),
        ):
            await a_view(run_sse, 5)
            await a_view(runs_sse, 5)
            closing: asyncio.Event = s.app.state.closing
            closing.set()
            assert await run_sse.next(1.0) is ENDED
            assert await runs_sse.next(1.0) is ENDED

    run_web(rf, scenario, ui_poll_s=POLL_S)
