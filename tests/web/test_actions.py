"""web-ui, Requirements "Actions go through Review", "Actions are of the state
the page showed", "The runs page" (start) and "The run page", over real HTTP
against the review fixtures (design D6). Each action checks the status, and
the run's phase and seq afterwards."""

import httpx2
import pytest

from refinery.factoryd.workflow import Workflow
from refinery.jobs.state import JobState
from refinery.review.service import Review
from refinery.run.model import Action, Phase, Verdict
from tests.factoryd.conftest import human, start_with_token, to_phase
from tests.gate.conftest import CHANGE, git
from tests.review.conftest import (
    ReviewFactory,
    commit_file,
    started,
    to_final_review,
    to_review,
)
from tests.web.conftest import human_token, post_form, run_web, unchanged
from tests.web.dom import parse
from tests.web.serve import Served

A = Action
P = Phase


def seq_of(wf: Workflow, run_id: str) -> str:
    return str(wf.store.get(run_id).seq)


def banner(response: httpx2.Response) -> str:
    """The error banner's text on a re-rendered page."""
    [error] = parse(response.text).find_all(class_="error")
    return error.text()


def redirected_to_run(response: httpx2.Response, run_id: str) -> None:
    assert response.status_code == 303, response.text
    assert response.headers["location"] == f"/ui/runs/{run_id}"


# Requirement: The runs page (starting a run)


def test_start_from_the_browser(rf: ReviewFactory) -> None:
    token = human_token(rf)
    git(rf.root, "checkout", "-q", "main")  # runs start from the main checkout
    worktree = rf.root.parent / f"{rf.root.name}.worktrees" / CHANGE

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            response = await post_form(
                http, "/ui/runs", {"change": CHANGE, "root": str(rf.root)}
            )
        redirected_to_run(response, "demo.1")
        record = s.workflow.store.get("demo.1")
        assert (record.phase, record.seq) == (P.SPEC, 1)
        assert s.workflow.store.worktree("demo.1") == worktree

    run_web(rf, scenario)


def test_refused_start(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        before = wf.store.get((await start_with_token(wf, rf))[0])
        async with s.browser(token) as http:
            response = await post_form(
                http, "/ui/runs", {"change": CHANGE, "root": str(rf.root)}
            )
        assert response.status_code == 409
        assert "already has an unfinished run" in banner(response)
        assert parse(response.text).find_all(id="queue")  # the runs page
        assert [r.run_id for r in wf.store.runs()] == ["demo.1"]
        unchanged(before, wf.store.get("demo.1"))

    run_web(rf, scenario)


def test_start_from_an_unconfigured_root(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            response = await post_form(
                http, "/ui/runs", {"change": CHANGE, "root": "/elsewhere"}
            )
        assert response.status_code == 409
        assert "configured roots" in banner(response)
        assert s.workflow.store.runs() == []

    run_web(rf, scenario)


def test_start_without_a_change(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            response = await post_form(http, "/ui/runs", {"root": str(rf.root)})
        assert response.status_code == 422
        assert s.workflow.store.runs() == []

    run_web(rf, scenario)


# Requirement: Actions go through Review


def test_approve_from_the_browser(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        head = rf.current_head()
        seq = wf.store.get(run_id).seq
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/approve", {"seq": str(seq), "note": "lgtm"}
            )
            redirected_to_run(response, run_id)
            record = wf.store.get(run_id)
            assert (record.phase, record.seq, record.spec_commit) == (
                P.TESTS,
                seq + 1,
                head,
            )
            last = wf.store.events(run_id)[-1]
            assert (last.name, last.note) == (A.APPROVE_SPEC, "lgtm")
            page = await http.get(f"/ui/runs/{run_id}")
            assert page.status_code == 200
            assert "tests" in parse(page.text).by_id("run").text()

    run_web(rf, scenario)


def test_approve_without_a_note(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        seq = wf.store.get(run_id).seq
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/approve", {"seq": str(seq), "note": ""}
            )
        redirected_to_run(response, run_id)
        record = wf.store.get(run_id)
        assert (record.phase, record.seq) == (P.TESTS, seq + 1)
        assert not wf.store.events(run_id)[-1].note

    run_web(rf, scenario)


def test_approval_refused_with_unreviewed_commits(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        commit_file(rf, "src/late.py", "LATE = 1\n", "after publishing")
        before = wf.store.get(run_id)
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/approve", {"seq": seq_of(wf, run_id)}
            )
        assert response.status_code == 409
        text = banner(response)
        assert "HEAD" in text
        assert "not the commit published" in text
        assert parse(response.text).find_all(id="live")  # the run page
        unchanged(before, wf.store.get(run_id))
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW

    run_web(rf, scenario)


def test_reject_with_a_note(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        seq = wf.store.get(run_id).seq
        async with s.browser(token) as http:
            response = await post_form(
                http,
                f"/ui/runs/{run_id}/reject",
                {"seq": str(seq), "note": "split D3"},
            )
        redirected_to_run(response, run_id)
        record = wf.store.get(run_id)
        assert (record.phase, record.seq) == (P.SPEC, seq + 1)
        last = wf.store.events(run_id)[-1]
        assert (last.name, last.note) == (A.REJECT_SPEC, "split D3")

    run_web(rf, scenario)


@pytest.mark.parametrize("note", [None, "", "   "])
def test_reject_without_a_note(rf: ReviewFactory, note: str | None) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        before = wf.store.get(run_id)
        fields = {"seq": str(before.seq)} | ({} if note is None else {"note": note})
        async with s.browser(token) as http:
            response = await post_form(http, f"/ui/runs/{run_id}/reject", fields)
        assert response.status_code == 422
        assert banner(response)
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


async def to_impl(wf: Workflow, rf: ReviewFactory) -> str:
    run_id, agent = await started(wf, rf)
    await to_phase(wf, rf, run_id, agent, P.TESTS_REVIEW)
    await human(wf, rf, run_id, A.APPROVE_TESTS)
    assert wf.store.get(run_id).phase is P.IMPL
    return run_id


def test_cancel_needs_confirmation(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id = await to_impl(wf, rf)
        before = wf.store.get(run_id)
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/cancel", {"seq": str(before.seq)}
            )
        assert response.status_code == 422
        assert banner(response)
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


def test_cancel_with_confirmation(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id = await to_impl(wf, rf)
        seq = wf.store.get(run_id).seq
        async with s.browser(token) as http:
            response = await post_form(
                http,
                f"/ui/runs/{run_id}/cancel",
                {"seq": str(seq), "confirm": "on"},
            )
        redirected_to_run(response, run_id)
        record = wf.store.get(run_id)
        assert (record.phase, record.seq) == (P.CANCELLED, seq + 1)

    run_web(rf, scenario)


async def escalated(wf: Workflow, rf: ReviewFactory) -> str:
    run_id, agent = await started(wf, rf)
    await to_review(wf, rf, run_id, agent)
    await Review(wf).approve(run_id)  # spec_review -> tests
    await wf.escalate(agent, "spec_bug", "D3 contradicts D5")
    assert wf.store.get(run_id).phase is P.ESCALATED
    return run_id


def test_resolve(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id = await escalated(wf, rf)
        seq = wf.store.get(run_id).seq
        async with s.browser(token) as http:
            page = await http.get(f"/ui/runs/{run_id}")
            assert "D3 contradicts D5" in parse(page.text).text()
            response = await post_form(
                http, f"/ui/runs/{run_id}/resolve", {"seq": str(seq), "to": "spec"}
            )
        redirected_to_run(response, run_id)
        record = wf.store.get(run_id)
        assert (record.phase, record.seq) == (P.SPEC, seq + 1)
        assert wf.store.events(run_id)[-1].name is A.RESOLVE_TO_SPEC

    run_web(rf, scenario)


@pytest.mark.parametrize("to", ["verify", None])
def test_resolve_to_nowhere(rf: ReviewFactory, to: str | None) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id = await escalated(wf, rf)
        before = wf.store.get(run_id)
        fields = {"seq": str(before.seq)} | ({} if to is None else {"to": to})
        async with s.browser(token) as http:
            response = await post_form(http, f"/ui/runs/{run_id}/resolve", fields)
        assert response.status_code == 422
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


def test_retry_a_stuck_run(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, _ = await started(wf, rf)
        for _ in range(2):
            claimed = await wf.jobs.claim("x0000001", [], f"{s.url}/mcp")
            assert claimed is not None
            await wf.jobs.finish("x0000001", str(claimed["job"]), "exited", 1, "")
        assert wf.jobs.stuck(run_id)
        before = wf.store.get(run_id)
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/retry", {"seq": str(before.seq)}
            )
        redirected_to_run(response, run_id)
        unchanged(before, wf.store.get(run_id))  # a job event, not a transition
        assert wf.jobs.view(run_id)["state"] == JobState.WAITING

    run_web(rf, scenario)


def test_retry_a_run_that_is_not_stuck(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, _ = await started(wf, rf)
        before = wf.store.get(run_id)
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/retry", {"seq": str(before.seq)}
            )
        assert response.status_code == 409
        assert banner(response)
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


def test_retry_archive(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        review = Review(wf)
        await to_final_review(wf, review, rf, run_id, agent)
        rf.validator.passed = False
        await review.approve(run_id)
        await wf.wait_idle()
        record = wf.store.get(run_id)
        assert (record.phase, record.trace.verdict) == (P.ARCHIVE, Verdict.FAIL)
        rf.validator.passed = True
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/retry-archive", {"seq": str(record.seq)}
            )
        redirected_to_run(response, run_id)
        await wf.wait_idle()
        after = wf.store.get(run_id)
        assert after.phase is P.ARCHIVED
        assert after.seq == record.seq + 2  # RetryArchive, then Archive
        assert [e.name for e in wf.store.events(run_id)][-2:] == [
            A.RETRY_ARCHIVE,
            A.ARCHIVE,
        ]

    run_web(rf, scenario)


def test_retry_archive_with_no_archive(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, _ = await started(wf, rf)
        before = wf.store.get(run_id)
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/retry-archive", {"seq": str(before.seq)}
            )
        assert response.status_code == 409
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


def test_nothing_to_approve(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, _ = await started(wf, rf)
        before = wf.store.get(run_id)
        async with s.browser(token) as http:
            response = await post_form(
                http, f"/ui/runs/{run_id}/approve", {"seq": str(before.seq)}
            )
        assert response.status_code == 409
        assert "nothing to approve" in banner(response)
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


# Unknown runs


@pytest.mark.parametrize(
    "action", ["approve", "reject", "cancel", "resolve", "retry", "retry-archive"]
)
def test_an_unknown_run(rf: ReviewFactory, action: str) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        fields = {"seq": "1", "note": "n", "confirm": "on", "to": "spec"}
        async with s.browser(token) as http:
            response = await post_form(http, f"/ui/runs/nope.1/{action}", fields)
        assert response.status_code == 404
        assert "nope.1" in response.text
        assert s.workflow.store.runs() == []

    run_web(rf, scenario)


def test_unknown_run_page(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        async with s.browser(token) as http:
            response = await http.get("/ui/runs/nope.1")
        assert response.status_code == 404
        assert "nope.1" in response.text

    run_web(rf, scenario)


# Requirement: Actions are of the state the page showed


def test_approving_a_stale_page(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        shown = wf.store.get(run_id).seq
        assert shown == 3
        async with s.browser(token) as http:
            rejected = await post_form(
                http,
                f"/ui/runs/{run_id}/reject",
                {"seq": str(shown), "note": "redo"},
            )
            redirected_to_run(rejected, run_id)
            await wf.submit_for_review(agent)  # spec -> model
            await wf.submit_for_review(agent)  # model -> spec_review
            before = wf.store.get(run_id)
            assert (before.phase, before.seq) == (P.SPEC_REVIEW, 6)
            response = await post_form(
                http, f"/ui/runs/{run_id}/approve", {"seq": str(shown)}
            )
        assert response.status_code == 409
        assert "changed since" in banner(response)
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


@pytest.mark.parametrize("seq", [None, "", "three", "-1"])
def test_an_action_without_a_valid_seq(rf: ReviewFactory, seq: str | None) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        before = wf.store.get(run_id)
        fields = {} if seq is None else {"seq": seq}
        async with s.browser(token) as http:
            response = await post_form(http, f"/ui/runs/{run_id}/approve", fields)
        assert response.status_code in (409, 422)
        unchanged(before, wf.store.get(run_id))

    run_web(rf, scenario)


# Requirement: The run page (served), and Untrusted text is escaped


def test_a_progress_message_with_markup(rf: ReviewFactory) -> None:
    token = human_token(rf)
    payload = "<script>alert(1)</script>"

    async def scenario(s: Served) -> None:
        wf = s.workflow
        _, agent = await started(wf, rf)
        await wf.report_progress(agent, payload)
        async with s.browser(token) as http:
            page = await http.get("/ui/runs/demo.1")
        assert page.status_code == 200
        root = parse(page.text)
        assert payload in root.by_id("progress").text()
        for script in root.find_all("script"):
            assert script.children == []
            assert (script.attr("src") or "").startswith("/ui/vendor/")

    run_web(rf, scenario)


def test_the_runs_page_lists_runs(rf: ReviewFactory) -> None:
    token = human_token(rf)

    async def scenario(s: Served) -> None:
        wf = s.workflow
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        async with s.browser(token) as http:
            page = await http.get("/ui/")
        assert page.status_code == 200
        root = parse(page.text)
        assert [r[0] for r in root.by_id("queue").rows()] == [run_id]
        assert [r[0] for r in root.by_id("runs").rows()] == [run_id]
        [select] = root.find_all("select", name="root")
        assert [o.attr("value") for o in select.find_all("option")] == [str(rf.root)]

    run_web(rf, scenario)
