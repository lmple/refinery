"""web-ui, Requirements "The runs page", "The run page", "Actions follow the
phase", "Stale pages are flagged", "Untrusted text is escaped" and "Vendored
assets are pinned", against the pure views (design D5, D6) with fixed views
shaped like Review's JSON."""

from collections.abc import Sequence
from typing import cast

import pytest
from hypothesis import given
from hypothesis import strategies as st

from refinery.factoryd.workflow import Json
from refinery.jobs.state import JobState
from refinery.run.model import Action as RunAction
from refinery.run.model import Phase, Verdict
from refinery.web.html import SCRIPTS, Html
from refinery.web.views import (
    Action,
    actions_for,
    error_page,
    login_page,
    run_page,
    run_region,
    runs_page,
    runs_region,
)
from tests.web.dom import Node, parse

P = Phase
AT = "2026-11-28T20:00:00+00:00"
REVIEWS = (P.SPEC_REVIEW, P.TESTS_REVIEW, P.FINAL_REVIEW)
TERMINAL = (P.ARCHIVED, P.CANCELLED)
PHASES = tuple(p for p in Phase if p is not P.NONE)


def job(state: str = "none", runner: str | None = None, **extra: object) -> Json:
    return {
        "id": None if runner is None else "demo.1.j1",
        "state": state,
        "runner": runner,
        "runner_last_seen": None,
        "attempts": 0,
        "log": None,
        "last_finish_at": None,
        **extra,
    }


def view(
    phase: Phase = P.SPEC,
    *,
    seq: int = 1,
    run_id: str = "demo.1",
    job_state: str = "none",
    **extra: object,
) -> Json:
    """``Review.show`` plus seq, worktree and archive_finished (views.py)."""
    return {
        "run_id": run_id,
        "change": run_id.rpartition(".")[0],
        "phase": phase.value,
        "finished": phase in TERMINAL,
        "updated_at": AT,
        "frozen": [],
        "last_decision": None,
        "pr": None,
        "publish_error": None,
        "published": None,
        "gate": None,
        "trace": "none",
        "job": job(job_state),
        "seq": seq,
        "worktree": "/src/repo.worktrees/demo",
        "archive_finished": False,
        **extra,
    }


def event(seq: int, name: RunAction, frm: Phase, to: Phase, **extra: str) -> Json:
    actor = "agent" if name.value.startswith(("Complete", "Escalate")) else "human"
    return {
        "seq": seq,
        "name": name.value,
        "from": frm.value,
        "to": to.value,
        "actor": actor,
        "at": AT,
        **extra,
    }


def history(events: Sequence[Json] = (), messages: Sequence[str] = ()) -> Json:
    return {
        "events": list(events),
        "progress": [{"at": AT, "run_id": "demo.1", "message": m} for m in messages],
    }


EMPTY = history([event(1, RunAction.START_RUN, P.NONE, P.SPEC)])


def summary(run_id: str, phase: Phase, **extra: object) -> Json:
    return {
        "run_id": run_id,
        "change": run_id.rpartition(".")[0],
        "phase": phase.value,
        "finished": phase in TERMINAL,
        "updated_at": AT,
        **extra,
    }


def queued(run_id: str, phase: Phase, *, stuck: bool = False) -> Json:
    return summary(run_id, phase, stuck=stuck, waiting_s=125.0)


def forms(root: Node) -> dict[str, Node]:
    """Action forms by URL (the layout's logout form left out)."""
    return {
        str(f.attr("action")): f
        for f in root.find_all("form")
        if f.attr("action") != "/ui/logout"
    }


def urls(run_id: str, actions: Sequence[Action]) -> set[str]:
    return {f"/ui/runs/{run_id}/{a.value}" for a in actions}


# Requirement: Actions follow the phase (design D6)


def expected_actions(v: Json) -> set[Action]:
    """The table in design D6, transcribed independently of views.py."""
    phase = Phase(str(v["phase"]))
    state = cast(Json, v["job"])["state"]
    if phase is P.CANCELLED:
        return set()
    if phase is P.ARCHIVED:
        return set() if v["archive_finished"] else {Action.RETRY_ARCHIVE}
    actions = {Action.CANCEL}
    if phase in REVIEWS:
        actions |= {Action.APPROVE, Action.REJECT}
    if phase is P.ESCALATED:
        actions.add(Action.RESOLVE)
    if state == JobState.STUCK:
        actions.add(Action.RETRY)
    stopped = v["trace"] == Verdict.FAIL or v["publish_error"] is not None
    if phase is P.ARCHIVE and stopped:
        actions.add(Action.RETRY_ARCHIVE)
    return actions


AGENT_PHASES = (P.SPEC, P.MODEL, P.TESTS, P.IMPL)


@st.composite
def views(draw: st.DrawFn) -> Json:
    phase = draw(st.sampled_from(PHASES))
    # As Jobs.view has it: waiting and stuck only on the agent's turn.
    states = JobState if phase in AGENT_PHASES else (JobState.NONE, JobState.RUNNING)
    return view(
        phase,
        seq=draw(st.integers(1, 99)),
        job=job(draw(st.sampled_from([s.value for s in states]))),
        trace=draw(st.sampled_from([v.value for v in Verdict])),
        publish_error=draw(st.sampled_from([None, "push rejected"])),
        archive_finished=draw(st.booleans()),
    )


@given(views())
def test_actions_follow_the_table(v: Json) -> None:
    actions = actions_for(v)
    assert len(actions) == len(set(actions))
    assert set(actions) == expected_actions(v)


@pytest.mark.parametrize(
    ("v", "expected"),
    [
        (view(P.SPEC_REVIEW), {Action.APPROVE, Action.REJECT, Action.CANCEL}),
        (view(P.TESTS_REVIEW), {Action.APPROVE, Action.REJECT, Action.CANCEL}),
        (view(P.FINAL_REVIEW), {Action.APPROVE, Action.REJECT, Action.CANCEL}),
        (view(P.ESCALATED), {Action.RESOLVE, Action.CANCEL}),
        (view(P.IMPL, job=job("stuck")), {Action.RETRY, Action.CANCEL}),
        (view(P.IMPL, job=job("running", "x")), {Action.CANCEL}),
        (view(P.SPEC, job=job("waiting")), {Action.CANCEL}),
        (view(P.VERIFY), {Action.CANCEL}),
        (view(P.ARCHIVE), {Action.CANCEL}),
        (view(P.ARCHIVE, trace="fail"), {Action.RETRY_ARCHIVE, Action.CANCEL}),
        (
            view(P.ARCHIVE, publish_error="push rejected"),
            {Action.RETRY_ARCHIVE, Action.CANCEL},
        ),
        (view(P.ARCHIVED, archive_finished=False), {Action.RETRY_ARCHIVE}),
        (view(P.ARCHIVED, archive_finished=True), set[Action]()),
        (view(P.CANCELLED), set[Action]()),
    ],
)
def test_actions_table_rows(v: Json, expected: set[Action]) -> None:
    assert set(actions_for(v)) == expected


@given(views())
def test_the_run_page_has_exactly_the_allowed_forms(v: Json) -> None:
    root = parse(run_page(v, EMPTY).markup)
    assert set(forms(root)) == urls("demo.1", actions_for(v))


def test_forms_in_a_review() -> None:
    root = parse(run_page(view(P.TESTS_REVIEW), EMPTY).markup)
    assert set(forms(root)) == urls(
        "demo.1", [Action.APPROVE, Action.REJECT, Action.CANCEL]
    )


def test_no_forms_when_finished() -> None:
    root = parse(run_page(view(P.ARCHIVED, archive_finished=True), EMPTY).markup)
    assert forms(root) == {}


@given(views())
def test_every_form_posts_and_carries_the_seq(v: Json) -> None:
    for form in forms(parse(run_page(v, EMPTY).markup)).values():
        assert (form.attr("method") or "").lower() == "post"
        [seq] = form.find_all("input", name="seq")
        assert (seq.attr("type"), seq.attr("value")) == ("hidden", str(v["seq"]))


def test_form_fields() -> None:
    review = forms(parse(run_page(view(P.SPEC_REVIEW, seq=3), EMPTY).markup))
    reject = review["/ui/runs/demo.1/reject"]
    assert reject.find_all("textarea", name="note")
    approve = review["/ui/runs/demo.1/approve"]
    notes = approve.find_all(name="note")
    assert all(not n.has("required") for n in notes)
    cancel = review["/ui/runs/demo.1/cancel"]
    [confirm] = cancel.find_all("input", name="confirm")
    assert confirm.attr("type") == "checkbox"


def test_resolve_form_shows_the_escalation() -> None:
    escalated = history(
        [
            event(1, RunAction.START_RUN, P.NONE, P.SPEC),
            event(5, RunAction.ESCALATE, P.TESTS, P.ESCALATED,
                  bug="spec_bug", reason="D3 contradicts D5"),
        ]
    )  # fmt: skip
    root = parse(run_page(view(P.ESCALATED, seq=5), escalated).markup)
    resolve = forms(root)["/ui/runs/demo.1/resolve"]
    radios = resolve.find_all("input", name="to")
    assert {r.attr("value") for r in radios} == {"spec", "tests", "impl"}
    assert all(r.attr("type") == "radio" for r in radios)
    text = root.text()
    assert "spec_bug" in text
    assert "D3 contradicts D5" in text


# Requirement: The run page


REJECTED = history(
    [
        event(1, RunAction.START_RUN, P.NONE, P.SPEC),
        event(2, RunAction.COMPLETE_SPEC, P.SPEC, P.MODEL),
        event(3, RunAction.COMPLETE_MODEL, P.MODEL, P.SPEC_REVIEW),
        event(4, RunAction.REJECT_SPEC, P.SPEC_REVIEW, P.SPEC, note="split D3"),
    ],
    ["read the vision", "writing design.md"],
)


def rejected_view() -> Json:
    return view(
        P.SPEC,
        seq=4,
        last_decision={"action": "RejectSpec", "note": "split D3", "at": AT},
        job=job(
            "running",
            "x",
            id="demo.1.j2",
            attempts=1,
            runner_last_seen="2026-11-28T20:01:02+00:00",
            log="/data/runs/demo.1/agent/demo.1.j2.log",
        ),
        pr="https://github.com/lmple/refinery/pull/10",
        published="0123456789abcdef0123456789abcdef01234567",
        gate="g2",
        frozen=[
            {
                "artifact": "spec",
                "commit": "fedcba9876543210fedcba9876543210fedcba98",
                "paths": ["spec/"],
            }
        ],
    )


def test_a_rejected_run() -> None:
    root = parse(run_page(rejected_view(), REJECTED).markup)
    assert "spec" in root.by_id("run").text()
    decision = root.by_id("decision").text()
    assert "RejectSpec" in decision
    assert "split D3" in decision
    job_text = root.by_id("job").text()
    for shown in ("running", "x", "demo.1.j2.log", "20:01:02"):
        assert shown in job_text
    names = {a.value for a in RunAction}
    logged = [c for row in root.by_id("events").rows() for c in row if c in names]
    assert logged == ["StartRun", "CompleteSpec", "CompleteModel", "RejectSpec"]
    assert "split D3" in root.by_id("events").text()


def test_the_run_section() -> None:
    root = parse(run_page(rejected_view(), REJECTED).markup)
    run = root.by_id("run")
    text = run.text()
    assert "/src/repo.worktrees/demo" in text
    assert "0123456" in text  # the published commit, at least abbreviated
    assert "fedcba9" in text  # the frozen spec commit
    [pr] = run.find_all("a", href="https://github.com/lmple/refinery/pull/10")
    assert pr.text()
    assert "g2" in root.by_id("gate").text()


def test_a_publish_error_is_shown() -> None:
    v = view(P.SPEC_REVIEW, publish_error="push rejected (test)")
    assert (
        "push rejected (test)" in parse(run_page(v, EMPTY).markup).by_id("run").text()
    )


def test_progress_messages_are_shown_in_order() -> None:
    root = parse(run_page(rejected_view(), REJECTED).markup)
    text = root.by_id("progress").text()
    assert text.index("read the vision") < text.index("writing design.md")


def test_event_fields_are_shown() -> None:
    events = history(
        [
            event(1, RunAction.START_RUN, P.NONE, P.SPEC),
            event(2, RunAction.ESCALATE, P.TESTS, P.ESCALATED,
                  bug="test_bug", reason="test 4 is wrong"),
            event(3, RunAction.APPROVE_SPEC, P.SPEC_REVIEW, P.TESTS,
                  commit="abcdef0123456789abcdef0123456789abcdef01"),
            event(4, RunAction.FAIL_GATE, P.VERIFY, P.IMPL, gate="g7"),
        ]
    )  # fmt: skip
    text = parse(run_page(view(P.IMPL, seq=4), events).markup).by_id("events").text()
    for shown in ("test_bug", "test 4 is wrong", "abcdef0", "g7", "verify", "impl"):
        assert shown in text


def test_a_javascript_pr_url_is_not_a_link() -> None:
    v = view(P.SPEC_REVIEW, pr="javascript:alert(1)")
    root = parse(run_page(v, EMPTY).markup)
    assert not [a for a in root.find_all("a") if "javascript" in (a.attr("href") or "")]
    assert "javascript:alert(1)" in root.by_id("run").text()


def test_an_error_banner() -> None:
    message = "HEAD 1234567 is not the commit published for this gate <b>"
    root = parse(run_page(view(P.SPEC_REVIEW), EMPTY, error=message).markup)
    [banner] = root.find_all(class_="error")
    assert message in banner.text()
    assert root.find_all("b") == []


def test_error_page() -> None:
    root = parse(error_page("no run nope.1").markup)
    [banner] = root.find_all(class_="error")
    assert "no run nope.1" in banner.text()


# Requirement: Live updates, and Stale pages are flagged (the run page's region)


def test_the_run_page_streams_its_region() -> None:
    v = view(P.SPEC, seq=3)
    markup = run_page(v, REJECTED).markup
    live = parse(markup).by_id("live")
    assert live.attr("hx-ext") == "sse"
    assert live.attr("sse-connect") == "/ui/runs/demo.1/stream?seq=3"
    assert live.attr("sse-swap") == "view"
    assert run_region(v, REJECTED, 3).markup in markup


def test_the_region_holds_no_form() -> None:
    for v in (view(P.SPEC_REVIEW, seq=3), view(P.ESCALATED, seq=3)):
        assert parse(run_region(v, EMPTY, 3).markup).find_all("form") == []


def test_a_run_moves_under_an_open_page() -> None:
    root = parse(run_region(view(P.MODEL, seq=4), EMPTY, 3).markup)
    assert root.find_all(class_="stale")
    assert root.find_all("form") == []
    assert "reload" in root.text().lower()


@pytest.mark.parametrize("form_seq", [3, None])
def test_no_stale_banner_when_current(form_seq: int | None) -> None:
    root = parse(run_region(view(P.SPEC, seq=3), EMPTY, form_seq).markup)
    assert root.find_all(class_="stale") == []


# Requirement: The runs page


QUEUE = [
    queued("a.1", P.SPEC_REVIEW),
    queued("b.1", P.IMPL, stuck=True),
]
RUNS = [
    summary("c.1", P.TESTS, job_state="running"),
    summary("b.1", P.IMPL, job_state="stuck"),
    summary("a.1", P.SPEC_REVIEW, job_state="none"),
]


def test_queue_and_runs() -> None:
    root = parse(runs_page(QUEUE, RUNS, ["/src/repo"]).markup)
    queue = root.by_id("queue").rows()
    assert [row[0] for row in queue] == ["a.1", "b.1"]
    assert "review" in queue[0]
    assert "stuck" in queue[1]
    runs = root.by_id("runs").rows()
    assert [row[0] for row in runs] == ["c.1", "b.1", "a.1"]
    for row, state in zip(runs, ("running", "stuck", "none"), strict=True):
        assert state in row
        assert any(p in row for p in ("tests", "impl", "spec_review"))
    for table in ("queue", "runs"):
        links = {a.attr("href") for a in root.by_id(table).find_all("a")}
        ids = [row[0] for row in root.by_id(table).rows()]
        assert {f"/ui/runs/{i}" for i in ids} <= links


@pytest.mark.parametrize(
    ("entry", "why"),
    [
        (queued("a.1", P.SPEC_REVIEW), "review"),
        (queued("a.1", P.FINAL_REVIEW), "review"),
        (queued("a.1", P.ESCALATED), "escalated"),
        (queued("a.1", P.IMPL, stuck=True), "stuck"),
        (queued("a.1", P.ARCHIVE), "archive stopped"),
    ],
)
def test_why_a_run_waits(entry: Json, why: str) -> None:
    [row] = parse(runs_region([entry], []).markup).by_id("queue").rows()
    assert why in row


def test_the_runs_page_streams_its_region() -> None:
    markup = runs_page(QUEUE, RUNS, ["/src/repo"]).markup
    live = parse(markup).by_id("live")
    assert live.attr("hx-ext") == "sse"
    assert live.attr("sse-connect") == "/ui/stream"
    assert live.attr("sse-swap") == "view"
    assert runs_region(QUEUE, RUNS).markup in markup
    assert parse(runs_region(QUEUE, RUNS).markup).find_all("form") == []


def test_the_start_form() -> None:
    root = parse(runs_page([], [], ["/src/repo"]).markup)
    start = forms(root)["/ui/runs"]
    assert (start.attr("method") or "").lower() == "post"
    assert start.find_all("input", name="change")
    [select] = start.find_all("select", name="root")
    [option] = select.find_all("option")
    assert option.attr("value") == "/src/repo"
    assert option.has("selected")


def test_the_start_form_with_two_roots() -> None:
    root = parse(runs_page([], [], ["/src/a", "/src/b"]).markup)
    [select] = forms(root)["/ui/runs"].find_all("select", name="root")
    assert [o.attr("value") for o in select.find_all("option")] == ["/src/a", "/src/b"]


def test_a_refused_start_banner() -> None:
    message = "change demo already has an unfinished run: demo.1"
    root = parse(runs_page([], RUNS, ["/src/repo"], error=message).markup)
    [banner] = root.find_all(class_="error")
    assert message in banner.text()


def test_the_login_page() -> None:
    root = parse(login_page("unknown or revoked token <i>").markup)
    login = root.one("form", action="/ui/login")
    assert (login.attr("method") or "").lower() == "post"
    [token] = login.find_all("input", name="token")
    assert token.attr("type") == "password"
    assert "unknown or revoked token <i>" in root.text()
    assert root.find_all("i") == []


# Requirement: Untrusted text is escaped; Vendored assets are pinned


def all_pages(text: str) -> list[Html]:
    """Every page, with ``text`` in each agent- or human-written field."""
    v = view(
        P.ESCALATED,
        seq=5,
        last_decision={"action": "RejectTests", "note": text, "at": AT},
        publish_error=text,
        gate=text,
        job=job("running", text, log=text),
        worktree=text,
        pr=text,
    )
    h = history(
        [
            event(1, RunAction.START_RUN, P.NONE, P.SPEC),
            event(5, RunAction.ESCALATE, P.TESTS, P.ESCALATED,
                  bug="spec_bug", reason=text, note=text),
        ],
        [text, text],
    )  # fmt: skip
    entry = queued("demo.1", P.ESCALATED) | {"change": text}
    row = summary("demo.1", P.ESCALATED, job_state="none") | {"change": text}
    return [
        run_page(v, h, error=text),
        runs_page([entry], [row], [text], error=text),
        login_page(text),
        error_page(text),
    ]


def scripts_are_vendored(root: Node) -> None:
    for script in root.find_all("script"):
        assert script.children == [], "inline script"
        assert script.attr("src") in {f"/ui/vendor/{f}" for f in SCRIPTS}


def shape(root: Node) -> list[tuple[str, list[str]]]:
    return [(n.tag, sorted(k for k, _ in n.attrs)) for n in root.iter()]


def test_a_progress_message_with_markup() -> None:
    payload = "<script>alert(1)</script>"
    root = parse(run_page(view(P.IMPL), history(messages=[payload])).markup)
    assert payload in root.by_id("progress").text()
    scripts_are_vendored(root)
    assert len(root.find_all("script")) == len(SCRIPTS)


def test_every_page_loads_vendored_scripts_only() -> None:
    for markup in all_pages("plain"):
        root = parse(markup.markup)
        scripts_are_vendored(root)
        assert [s.attr("src") for s in root.find_all("script")] == [
            f"/ui/vendor/{f}" for f in SCRIPTS
        ]
        assert root.find_all("style") == []
        assert all(not n.has("style") for n in root.iter())


TEXTS = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc")), min_size=1
).filter(lambda s: s.strip() and not s.startswith("https://"))


@given(TEXTS)
def test_any_text_in_any_field_stays_text(text: str) -> None:
    for page, baseline in zip(all_pages(text), all_pages("plain"), strict=True):
        root = parse(page.markup)
        assert shape(root) == shape(parse(baseline.markup))
        assert text in root.text()
        scripts_are_vendored(root)
