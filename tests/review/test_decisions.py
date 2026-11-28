"""Scenarios of specs/review-queue/spec.md (review-queue) against Review, and
"Decisions wait for publishing" (review-publishing, publish-outlives-agent)."""

import asyncio
from collections.abc import Awaitable

import pytest

from refinery.auth.tokens import Principal
from refinery.factoryd.workflow import Json, Workflow
from refinery.review.publish import read_state
from refinery.review.service import Review, ReviewError
from refinery.run.model import Action, BugKind, Phase
from tests.factoryd.conftest import to_phase
from tests.review.conftest import (
    HeldGh,
    ReviewFactory,
    commit_file,
    started,
    to_final_review,
    to_review,
)

A = Action
P = Phase


# Requirement: Decisions at review gates


def test_approve_the_spec(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        result = await review.approve(run_id)
        assert result["phase"] == "tests"
        assert wf.store.events(run_id)[-1].name is A.APPROVE_SPEC

    rf.run_review(scenario)


def test_reject_the_tests_with_a_note(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        await review.approve(run_id)
        await wf.submit_for_review(agent)  # tests -> tests_review
        await wf.wait_idle()
        result = await review.reject(run_id, "test 4 tests nothing")
        assert result["phase"] == "tests"
        last = wf.store.events(run_id)[-1]
        assert (last.name, last.note) == (A.REJECT_TESTS, "test 4 tests nothing")

    rf.run_review(scenario)


@pytest.mark.parametrize("note", [None, "", "   "])
def test_rejection_needs_a_note(rf: ReviewFactory, note: str | None) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        with pytest.raises(ReviewError) as refused:
            await review.reject(run_id, note)
        assert refused.value.status == 422
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW

    rf.run_review(scenario)


def test_nothing_to_decide(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, _ = await started(wf, rf)
        before = wf.store.events(run_id)
        with pytest.raises(ReviewError) as refused:
            await review.approve(run_id)
        assert refused.value.status == 409
        assert wf.store.events(run_id) == before

    rf.run_review(scenario)


def test_unknown_run(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        with pytest.raises(ReviewError) as refused:
            await review.approve("nope.1")
        assert refused.value.status == 404
        assert "nope.1" in refused.value.message

    rf.run_review(scenario)


# Requirement: factoryd records the reviewed commit


def test_commit_recorded_on_approval(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        head = rf.current_head()
        await review.approve(run_id)
        assert wf.store.get(run_id).spec_commit == head
        assert wf.store.events(run_id)[-1].commit == head

    rf.run_review(scenario)


def test_new_commit_after_publishing(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        published = rf.current_head()
        sneaked = commit_file(rf, "src/late.py", "LATE = 1\n", "after publishing")
        with pytest.raises(ReviewError) as refused:
            await review.approve(run_id)
        assert refused.value.status == 409
        assert published[:7] in refused.value.message
        assert sneaked[:7] in refused.value.message
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW

    rf.run_review(scenario)


def test_dirty_worktree_at_approval(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        await review.approve(run_id)
        await wf.submit_for_review(agent)  # tests -> tests_review
        await wf.wait_idle()
        (rf.root / "tests" / "test_x.py").write_text("# edited after submitting\n")
        with pytest.raises(ReviewError) as refused:
            await review.approve(run_id)
        assert refused.value.status == 409
        assert "uncommitted" in refused.value.message
        assert wf.store.get(run_id).phase is P.TESTS_REVIEW

    rf.run_review(scenario)


def test_final_approval_also_needs_a_clean_worktree(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_final_review(wf, review, rf, run_id, agent)
        (rf.root / "src" / "x.py").write_text("X = 99\n")
        with pytest.raises(ReviewError) as refused:
            await review.approve(run_id)
        assert refused.value.status == 409
        assert wf.store.get(run_id).phase is P.FINAL_REVIEW

    rf.run_review(scenario)


# Requirement: Recovery decisions


async def _escalated(wf: Workflow, review: Review, rf: ReviewFactory) -> str:
    run_id, agent = await started(wf, rf)
    await to_review(wf, rf, run_id, agent)
    await review.approve(run_id)
    await wf.submit_for_review(agent)
    await wf.wait_idle()
    await review.approve(run_id)  # impl
    await wf.escalate(agent, BugKind.TEST_BUG.value, "test 2 contradicts scenario 1")
    await wf.wait_idle()
    assert wf.store.get(run_id).phase is P.ESCALATED
    return run_id


def test_resolve_to_tests(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id = await _escalated(wf, review, rf)
        result = await review.resolve(run_id, "tests")
        assert result["phase"] == "tests"
        assert wf.store.events(run_id)[-1].name is A.RESOLVE_TO_TESTS

    rf.run_review(scenario)


@pytest.mark.parametrize(
    ("to", "action"), [("spec", A.RESOLVE_TO_SPEC), ("impl", A.RESOLVE_TO_IMPL)]
)
def test_resolve_to_spec_or_impl(rf: ReviewFactory, to: str, action: Action) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id = await _escalated(wf, review, rf)
        await review.resolve(run_id, to)
        assert wf.store.events(run_id)[-1].name is action

    rf.run_review(scenario)


def test_resolve_outside_an_escalation(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, _ = await started(wf, rf)
        with pytest.raises(ReviewError) as refused:
            await review.resolve(run_id, "spec")
        assert refused.value.status == 409
        assert wf.store.get(run_id).phase is P.SPEC

    rf.run_review(scenario)


def test_resolve_to_nowhere(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id = await _escalated(wf, review, rf)
        with pytest.raises(ReviewError) as refused:
            await review.resolve(run_id, "verify")
        assert refused.value.status == 422

    rf.run_review(scenario)


def test_cancel(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, _ = await started(wf, rf)
        assert (await review.cancel(run_id))["phase"] == "cancelled"
        with pytest.raises(ReviewError) as refused:
            await review.cancel(run_id)
        assert refused.value.status == 409

    rf.run_review(scenario)


def test_retry_archive_outside_archive(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, _ = await started(wf, rf)
        with pytest.raises(ReviewError) as refused:
            await review.retry_archive(run_id)
        assert refused.value.status == 409

    rf.run_review(scenario)


# Requirement: The review queue


def test_queue_contents(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        a, agent_a = await started(wf, rf, "a")
        await to_review(wf, rf, a, agent_a)
        b, agent_b = await started(wf, rf, "b")
        await to_review(wf, rf, b, agent_b)
        await review.approve(b)
        await wf.submit_for_review(agent_b)
        await wf.wait_idle()
        await review.approve(b)  # b.1 now in impl
        c = await _escalated(wf, review, rf)
        queue = await review.queue()
        assert {q["run_id"] for q in queue} == {a, c}
        for entry in queue:
            assert {"run_id", "change", "phase", "waiting_s"} <= set(entry)
            assert isinstance(entry["waiting_s"], float | int)
            assert entry["waiting_s"] >= 0
        assert {r["run_id"] for r in await review.runs()} == {a, b, c}

    rf.run_review(scenario)


def test_show_a_run(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        shown = await review.show(run_id)
        assert (shown["run_id"], shown["phase"]) == (run_id, "spec_review")
        assert {"frozen", "last_decision", "pr", "publish_error", "gate"} <= set(shown)

    rf.run_review(scenario)


# Requirement: Decisions wait for publishing


async def refused_while_publishing(decision: Awaitable[Json]) -> None:
    """``decision`` is refused with 409, saying publishing is in progress."""
    with pytest.raises(ReviewError) as refused:
        await decision
    assert refused.value.status == 409
    assert "publishing" in refused.value.message
    assert "in progress" in refused.value.message


async def held_at_spec_review(
    wf: Workflow, rf: ReviewFactory
) -> tuple[str, HeldGh, asyncio.Task[Json]]:
    """demo.1 submitted into spec_review, its publish held in ``gh pr create``;
    returns the run, the held gh and the submitting call."""
    run_id, agent = await started(wf, rf)
    await to_phase(wf, rf, run_id, agent, P.MODEL)
    gh = rf.block_gh("pr create")
    call = asyncio.create_task(wf.submit_for_review(agent))
    await gh.blocked()
    assert wf.store.get(run_id).phase is P.SPEC_REVIEW
    return run_id, gh, call


async def finish(wf: Workflow, gh: HeldGh, call: asyncio.Task[Json]) -> None:
    """Release gh and let the publish (and the call) end."""
    gh.release()
    await call
    await wf.wait_idle()


def test_approval_during_and_after_publishing(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, gh, call = await held_at_spec_review(wf, rf)
        before = wf.store.events(run_id)
        await refused_while_publishing(review.approve(run_id))
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW
        assert wf.store.events(run_id) == before
        await finish(wf, gh, call)
        assert (await review.approve(run_id))["phase"] == "tests"
        assert wf.store.events(run_id)[-1].name is A.APPROVE_SPEC

    rf.run_review(scenario)


def test_approval_with_head_unchanged_since_the_previous_gate(
    rf: ReviewFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        await review.reject(run_id, "scenario 3 has no THEN")
        await wf.submit_for_review(agent)  # spec -> model
        head = rf.current_head()
        assert read_state(rf.data, run_id).published == head
        real = wf.publish
        entered, go = asyncio.Event(), asyncio.Event()

        async def held_before_committing(run: str) -> None:
            entered.set()
            await go.wait()
            await real(run)

        monkeypatch.setattr(wf, "publish", held_before_committing)
        call = asyncio.create_task(wf.submit_for_review(agent))  # -> spec_review
        await asyncio.wait_for(entered.wait(), timeout=10)
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW
        assert rf.current_head() == head  # the record is not committed yet
        await refused_while_publishing(review.approve(run_id))
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW
        go.set()
        await call
        await wf.wait_idle()

    rf.run_review(scenario)


def test_rejection_during_publishing(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, gh, call = await held_at_spec_review(wf, rf)
        before = wf.store.events(run_id)
        await refused_while_publishing(review.reject(run_id, "scenario 3 is vague"))
        assert wf.store.get(run_id).phase is P.SPEC_REVIEW
        assert wf.store.events(run_id) == before
        await finish(wf, gh, call)

    rf.run_review(scenario)


async def _in_impl(
    wf: Workflow, review: Review, rf: ReviewFactory
) -> tuple[str, Principal]:
    run_id, agent = await started(wf, rf)
    await to_review(wf, rf, run_id, agent)
    await review.approve(run_id)
    await wf.submit_for_review(agent)  # tests -> tests_review
    await wf.wait_idle()
    await review.approve(run_id)
    assert wf.store.get(run_id).phase is P.IMPL
    return run_id, agent


def test_resolution_during_publishing(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await _in_impl(wf, review, rf)
        gh = rf.block_gh("pr view")
        call = asyncio.create_task(
            wf.escalate(agent, BugKind.SPEC_BUG.value, "scenario 2 contradicts D3")
        )
        await gh.blocked()
        assert wf.store.get(run_id).phase is P.ESCALATED
        before = wf.store.events(run_id)
        await refused_while_publishing(review.resolve(run_id, "spec"))
        assert wf.store.get(run_id).phase is P.ESCALATED
        assert wf.store.events(run_id) == before
        await finish(wf, gh, call)
        assert (await review.resolve(run_id, "spec"))["phase"] == "spec"

    rf.run_review(scenario)


def test_cancel_during_publishing(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, gh, call = await held_at_spec_review(wf, rf)
        assert (await review.cancel(run_id))["phase"] == "cancelled"
        assert wf.store.get(run_id).phase is P.CANCELLED
        await finish(wf, gh, call)

    rf.run_review(scenario)
