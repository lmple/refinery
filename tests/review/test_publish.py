"""Scenarios of specs/review-publishing/spec.md (review-queue,
publish-outlives-agent): publishing at review gates, in factoryd's background,
queued per run, failing open, and the branch-worktree rule."""

import asyncio
import contextlib
import json
import logging
import time

import pytest

from refinery.factoryd.workflow import Workflow
from refinery.review.publish import publish_path, read_state
from refinery.review.service import Review, ReviewError
from refinery.run.model import Action, Outcome, Phase, TransitionRequest
from refinery.run.store import RunStore
from tests.factoryd.conftest import HUMAN, to_phase
from tests.gate.conftest import BRANCH, CHANGE, git
from tests.review.conftest import PR_URL, ReviewFactory, started, to_review
from tests.run.helpers import accepted, request

A = Action
P = Phase


# Requirement: Publishing at review gates


def test_first_review_gate(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        head = rf.current_head()
        assert rf.remote_head(BRANCH) == head
        record = git(rf.root, "show", f"HEAD:.refinery/runs/{run_id}.json")
        assert json.loads(record)["phase"] == "spec_review"
        assert git(rf.root, "log", "-1", "--format=%s") == f"run: {run_id} spec_review"
        creates = [c for c in rf.log("gh") if c.startswith("pr create")]
        assert len(creates) == 1
        assert "--draft" in creates[0]
        assert f"--head {BRANCH}" in creates[0]
        assert "--base main" in creates[0]
        state = read_state(rf.data, run_id)
        assert (state.pr, state.branch, state.published) == (PR_URL, BRANCH, head)
        assert state.last_error is None
        assert publish_path(rf.data, run_id).exists()

    rf.run_review(scenario)


def test_later_gates_reuse_the_pr(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        first = rf.current_head()
        await review.approve(run_id)
        await wf.submit_for_review(agent)  # tests -> tests_review
        await wf.wait_idle()
        assert rf.remote_head(BRANCH) == rf.current_head() != first
        assert len([c for c in rf.log("gh") if c.startswith("pr create")]) == 1
        assert read_state(rf.data, run_id).pr == PR_URL

    rf.run_review(scenario)


def test_escalation_is_published(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        await review.approve(run_id)
        await wf.escalate(agent, "spec_bug", "scenario 2 contradicts scenario 3")
        await wf.wait_idle()
        assert git(rf.root, "log", "-1", "--format=%s") == f"run: {run_id} escalated"
        assert rf.remote_head(BRANCH) == rf.current_head()

    rf.run_review(scenario)


def test_get_task_and_show_report_the_pr(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        assert (await wf.get_task(agent))["pr"] is None
        await to_review(wf, rf, run_id, agent)
        assert (await wf.get_task(agent))["pr"] == PR_URL
        assert (await review.show(run_id))["pr"] == PR_URL

    rf.run_review(scenario)


def assert_published(rf: ReviewFactory, run_id: str, phase: Phase) -> None:
    """publish.json has the PR and HEAD, and origin has the record for ``phase``."""
    state = read_state(rf.data, run_id)
    assert (state.pr, state.published, state.last_error) == (
        PR_URL,
        rf.current_head(),
        None,
    )
    assert rf.remote_head(BRANCH) == rf.current_head()
    record = git(rf.remote, "show", f"{BRANCH}:.refinery/runs/{run_id}.json")
    assert json.loads(record)["phase"] == phase.value


# Requirement: Publishing is factoryd's work


def test_cancelled_request(rf: ReviewFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_phase(wf, rf, run_id, agent, P.MODEL)
        transition = wf.store.transition

        async def then_cancel(run: str, wanted: TransitionRequest) -> Outcome:
            outcome = await transition(run, wanted)
            call = asyncio.current_task()
            assert call is not None
            call.cancel()  # delivered at the call's first suspension from here
            return outcome

        monkeypatch.setattr(wf.store, "transition", then_cancel)
        call = asyncio.create_task(wf.submit_for_review(agent))
        with contextlib.suppress(asyncio.CancelledError):
            await call
        monkeypatch.undo()
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW
        await wf.wait_idle()
        assert_published(rf, run_id, P.SPEC_REVIEW)

    rf.run_review(scenario)


def test_shutdown_with_a_publish_in_flight(rf: ReviewFactory) -> None:
    async def scenario() -> None:
        wf = await Workflow.open(rf.config, validator=rf.validator)
        try:
            run_id, agent = await started(wf, rf)
            await to_phase(wf, rf, run_id, agent, P.MODEL)
            gh = rf.block_gh("pr create")
            call = asyncio.create_task(wf.submit_for_review(agent))
            await gh.blocked()
            assert wf.store.get(run_id).phase is P.SPEC_REVIEW
            assert wf.publishing(run_id)
        finally:
            begun = time.monotonic()
            await wf.close()
            closed_in = time.monotonic() - begun
        assert closed_in < 5, f"shutdown waited {closed_in:.1f}s for gh"
        if not call.done():  # the publish ran inside the call: drop it too
            call.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await call
        assert read_state(rf.data, run_id).pr is None
        gh.release()
        restarted = await Workflow.open(rf.config, validator=rf.validator)
        try:
            await restarted.wait_idle()
            assert_published(rf, run_id, P.SPEC_REVIEW)
        finally:
            await restarted.close()

    asyncio.run(scenario())


# Requirement: Startup re-publishes gates


def test_restart_after_an_interrupted_publish(rf: ReviewFactory) -> None:
    async def leave_unpublished() -> str:
        store = await RunStore.open(rf.data, [rf.root])
        try:
            outcome = await store.start_run(CHANGE, rf.root, request(A.START_RUN))
            run_id = accepted(outcome).record.run_id
            for name in (A.COMPLETE_SPEC, A.COMPLETE_MODEL):
                accepted(await store.transition(run_id, request(name)))
            return run_id
        finally:
            store.close()

    run_id = asyncio.run(leave_unpublished())
    assert not publish_path(rf.data, run_id).exists()

    async def scenario(wf: Workflow, review: Review) -> None:
        assert wf.publishing(run_id)
        await wf.wait_idle()
        assert not wf.publishing(run_id)
        assert_published(rf, run_id, P.SPEC_REVIEW)

    rf.run_review(scenario)


# Requirement: Background work for a run is queued


def test_two_publishes_in_a_row(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        views = len([c for c in rf.log("gh") if c.startswith("pr view")])
        gh = rf.block_gh("pr view")
        wf.schedule_publish(run_id)
        wf.schedule_publish(run_id)
        await gh.blocked()
        await asyncio.sleep(0.5)  # time enough for a second publish to reach gh
        assert len(gh.calls()) == 1
        assert wf.publishing(run_id)
        gh.release()
        await wf.wait_idle()
        assert not wf.publishing(run_id)
        after = len([c for c in rf.log("gh") if c.startswith("pr view")])
        assert after == views + 2
        assert_published(rf, run_id, P.SPEC_REVIEW)

    rf.run_review(scenario)


def test_a_failing_piece_does_not_block_the_queue(
    rf: ReviewFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        publish_path(rf.data, run_id).unlink()
        real = wf.publish
        calls: list[str] = []

        async def first_raises(run: str) -> None:
            calls.append(run)
            if len(calls) == 1:
                raise RuntimeError("unexpected (test)")
            await real(run)

        monkeypatch.setattr(wf, "publish", first_raises)
        wf.schedule_publish(run_id)
        wf.schedule_publish(run_id)
        await wf.wait_idle()
        assert calls == [run_id, run_id]
        assert_published(rf, run_id, P.SPEC_REVIEW)

    rf.run_review(scenario)
    logged = [
        r
        for r in caplog.records
        if r.levelno >= logging.ERROR and "demo.1" in r.getMessage()
    ]
    assert len(logged) == 1, [r.getMessage() for r in caplog.records]
    assert logged[0].exc_info is not None
    assert logged[0].exc_info[0] is RuntimeError


# Requirement: Publishing fails open


def test_push_rejected(rf: ReviewFactory) -> None:
    rf.flag("push_rejected")

    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW
        state = read_state(rf.data, run_id)
        assert state.last_error
        assert state.published == rf.current_head()  # reviewable locally
        assert (await review.show(run_id))["publish_error"]
        assert not any(c.startswith("pr create") for c in rf.log("gh"))
        assert (await review.approve(run_id))["phase"] == "tests"

    rf.run_review(scenario)


def test_publishing_recovers_at_the_next_gate(rf: ReviewFactory) -> None:
    rf.flag("push_rejected")

    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        await review.approve(run_id)
        rf.flag("push_rejected", on=False)
        await wf.submit_for_review(agent)  # tests -> tests_review
        await wf.wait_idle()
        state = read_state(rf.data, run_id)
        assert state.last_error is None
        assert state.pr == PR_URL
        assert rf.remote_head(BRANCH) == rf.current_head()

    rf.run_review(scenario)


# Requirement: Runs need a branch worktree. Its scenarios ("Start on main",
# "Start on a detached HEAD", "Publishing pushes the run's branch") are in
# test_worktrees.py, with the worktree factoryd creates (runner).


def test_start_through_review(rf: ReviewFactory) -> None:
    git(rf.root, "checkout", "-q", "main")  # runs start from the main checkout

    async def scenario(wf: Workflow, review: Review) -> None:
        started_run = await review.start(HUMAN, CHANGE, str(rf.root))
        assert (started_run["run_id"], started_run["phase"]) == ("demo.1", "spec")
        assert "agent_token" not in started_run
        assert str(started_run["worktree"]).endswith("repo.worktrees/demo")

    rf.run_review(scenario)


def test_start_through_review_refused(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        with pytest.raises(ReviewError) as refused:
            await review.start(HUMAN, CHANGE, str(rf.root / "not-a-root"))
        assert refused.value.status == 409
        assert wf.store.runs() == []

    rf.run_review(scenario)
