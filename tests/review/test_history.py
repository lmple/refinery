"""Review.history, for the web UI's run page (web-ui, design D5)."""

import json
from typing import cast

import pytest

from refinery.factoryd.workflow import Json, Workflow
from refinery.review.service import Review, ReviewError
from refinery.run.eventlog import to_json
from tests.review.conftest import ReviewFactory, started, to_review


def entries(value: object) -> list[Json]:
    assert isinstance(value, list)
    return cast(list[Json], value)


def test_events_in_seq_order(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        await review.reject(run_id, "split D3")
        history = await review.history(run_id)
        events = entries(history["events"])
        assert [e["seq"] for e in events] == [1, 2, 3, 4]
        assert [e["name"] for e in events] == [
            "StartRun",
            "CompleteSpec",
            "CompleteModel",
            "RejectSpec",
        ]
        assert events[-1]["note"] == "split D3"
        assert (events[-1]["from"], events[-1]["to"]) == ("spec_review", "spec")

    rf.run_review(scenario)


def test_events_are_the_event_log_json(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        await to_review(wf, rf, run_id, agent)
        history = await review.history(run_id)
        logged = [json.loads(to_json(e)) for e in wf.store.events(run_id)]
        assert history["events"] == logged

    rf.run_review(scenario)


def test_the_last_20_progress_entries(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, agent = await started(wf, rf)
        for i in range(25):
            await wf.report_progress(agent, f"step {i}")
        progress = entries((await review.history(run_id))["progress"])
        assert [p["message"] for p in progress] == [f"step {i}" for i in range(5, 25)]
        assert all(p["run_id"] == run_id and p["at"] for p in progress)

    rf.run_review(scenario)


def test_no_progress(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        run_id, _ = await started(wf, rf)
        assert (await review.history(run_id))["progress"] == []

    rf.run_review(scenario)


def test_unknown_run(rf: ReviewFactory) -> None:
    async def scenario(wf: Workflow, review: Review) -> None:
        with pytest.raises(ReviewError) as refused:
            await review.history("nope.1")
        assert refused.value.status == 404
        assert "nope.1" in refused.value.message

    rf.run_review(scenario)
