"""Pure render functions from Review's JSON to Html, and the phase -> actions
table (D5, D6). No I/O: the web app gathers the data, these only render it.

The inputs:
- a **run view** is ``Review.show(run_id)`` plus ``seq`` (the run's seq, int),
  ``worktree`` (str) and ``archive_finished`` (bool, the archive sequence
  completed);
- a **history** is ``Review.history(run_id)``: ``events`` (event-log JSON,
  in seq order) and ``progress`` (the last 20 entries);
- a **queue entry** is one of ``Review.queue()``;
- a **runs entry** is one of ``Review.runs()`` plus ``job_state`` (str).

What the markup guarantees (the tests and the browser rely on it):
- the live region is the element ``id="live"``, with ``hx-ext="sse"``,
  ``sse-connect`` (``/ui/stream``, or ``/ui/runs/<id>/stream?seq=<seq>``) and
  ``sse-swap="view"``; its content is exactly what its stream sends;
- the queue is the table ``id="queue"`` and every run the table ``id="runs"``,
  one ``tr`` of ``td`` cells per run, in the order given; the queue's cells
  include why the run waits: ``review``, ``escalated``, ``stuck`` or
  ``archive stopped``;
- the run page's region has the sections ``id="run"`` (phase, PR, publish
  error, published commit, worktree, frozen commits), ``id="decision"``,
  ``id="gate"``, ``id="job"`` and ``id="progress"``, and the event log, the
  table ``id="events"`` with one row per event; an escalation's bug and
  reason are shown with the resolve form;
- every run id links to ``/ui/runs/<id>``;
- an action form posts to ``/ui/runs/<id>/<action>`` and carries a hidden
  ``seq``; the reject form's note is a ``textarea`` named ``note``, the cancel
  form a checkbox named ``confirm``, the resolve form radios named ``to``;
- an error banner has ``class="error"``, the stale-page banner
  ``class="stale"``.
"""

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import cast
from urllib.parse import quote

from refinery.factoryd.workflow import Json
from refinery.jobs.state import JobState
from refinery.run.model import TERMINAL, Phase, Verdict
from refinery.run.model import Action as RunAction
from refinery.web.html import Child, Html, el, fragment, page, pr_link
from refinery.web.live import LOGOUT_EVENT

_REVIEWS = frozenset({Phase.SPEC_REVIEW, Phase.TESTS_REVIEW, Phase.FINAL_REVIEW})
# Event fields shown after the transition, when present (D5).
_EVENT_EXTRAS = ("note", "reason", "bug", "gate", "commit")
_COMMIT_CHARS = 12


class Action(StrEnum):
    """A form the run page can offer; the value is its URL segment."""

    APPROVE = "approve"
    REJECT = "reject"
    RESOLVE = "resolve"
    RETRY = "retry"
    RETRY_ARCHIVE = "retry-archive"
    CANCEL = "cancel"


# Where a resolve form can send an escalated run (Review.resolve).
RESOLVE_TO = ("spec", "tests", "impl")


def actions_for(view: Json) -> tuple[Action, ...]:
    """The forms a run view allows (the table in design D6)."""
    phase = Phase(str(view["phase"]))
    if phase is Phase.CANCELLED:
        return ()
    if phase is Phase.ARCHIVED:
        return () if view["archive_finished"] else (Action.RETRY_ARCHIVE,)
    stopped = view["trace"] == Verdict.FAIL.value or view["publish_error"] is not None
    allowed = {
        Action.APPROVE: phase in _REVIEWS,
        Action.REJECT: phase in _REVIEWS,
        Action.RESOLVE: phase is Phase.ESCALATED,
        Action.RETRY: _job(view)["state"] == JobState.STUCK.value,
        Action.RETRY_ARCHIVE: phase is Phase.ARCHIVE and stopped,
        Action.CANCEL: phase not in TERMINAL,
    }
    return tuple(action for action in Action if allowed[action])


# Small helpers


def _job(view: Json) -> Json:
    return cast(Json, view["job"])


def _text(value: object) -> str:
    """A JSON value as text; a dash for nothing."""
    return "-" if value is None else str(value)


def _when(value: object) -> str:
    """An ISO timestamp as ``YYYY-MM-DD HH:MM:SS``; anything else as text."""
    if not isinstance(value, str):
        return _text(value)
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return value


def _commit(value: object) -> Html:
    if not isinstance(value, str):
        return fragment(_text(value))
    return el("code", {"title": value}, value[:_COMMIT_CHARS])


def _waited(seconds: object) -> str:
    if not isinstance(seconds, int | float):
        return _text(seconds)
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {secs}s" if minutes else f"{secs}s"


def run_url(run_id: str) -> str:
    """``/ui/runs/<id>``, the id percent-quoted."""
    return f"/ui/runs/{quote(run_id, safe='')}"


def _run_link(run_id: object) -> Html:
    return el("a", {"href": run_url(str(run_id))}, str(run_id))


def _badge(phase: object) -> Html:
    # Phases are text badges, never told apart by colour alone (D9).
    return el("span", {"class": f"phase phase-{_phase_class(phase)}"}, str(phase))


def _phase_class(phase: object) -> str:
    try:
        return Phase(str(phase)).value.replace("_", "-")
    except ValueError:
        return "unknown"


def _table(table_id: str, head: Sequence[str], rows: Sequence[Sequence[Child]]) -> Html:
    return el(
        "table",
        {"id": table_id},
        el("thead", None, el("tr", None, *(el("th", None, h) for h in head))),
        el(
            "tbody",
            None,
            *(el("tr", None, *(el("td", None, cell) for cell in row)) for row in rows),
        ),
    )


def _fields(pairs: Sequence[tuple[str, Child]]) -> Html:
    return el(
        "dl",
        None,
        *(
            fragment(el("dt", None, name), el("dd", None, value))
            for name, value in pairs
        ),
    )


def _section(section_id: str, title: str, *children: Child) -> Html:
    return el("section", {"id": section_id}, el("h2", None, title), *children)


def _banner(message: str | None) -> Html:
    if message is None:
        return fragment()
    return el("p", {"class": "error", "role": "alert"}, message)


# The login and error pages


def login_page(error: str | None = None) -> Html:
    """The login form: a password field ``token`` posted to ``/ui/login``."""
    form = el(
        "form",
        {"method": "post", "action": "/ui/login", "class": "login"},
        el("label", {"for": "token"}, "Human token"),
        el(
            "input",
            {
                "type": "password",
                "name": "token",
                "id": "token",
                "autocomplete": "off",
                "required": "",
            },
        ),
        el("button", {"type": "submit"}, "Log in"),
    )
    hint = el(
        "p",
        None,
        "Paste a token from ",
        el("code", None, "refinery token create --role human"),
        ".",
    )
    return page(
        "Log in", el("main", None, el("h1", None, "Log in"), _banner(error), form, hint)
    )


def error_page(message: str) -> Html:
    """A page with only an error banner, e.g. for an unknown run."""
    return page(
        "Error",
        el(
            "main",
            None,
            _banner(message),
            el("p", None, el("a", {"href": "/ui/"}, "All runs")),
        ),
    )


# The runs page


def _why(entry: Json) -> str:
    if entry.get("stuck"):
        return "stuck"
    phase = str(entry["phase"])
    if phase == Phase.ESCALATED.value:
        return "escalated"
    if phase == Phase.ARCHIVE.value:
        return "archive stopped"
    return "review"


def runs_region(queue: Sequence[Json], runs: Sequence[Json]) -> Html:
    """The runs page's live region: the queue table, then the runs table."""
    waiting = _table(
        "queue",
        ("Run", "Change", "Phase", "Why", "Waiting"),
        [
            (
                _run_link(e["run_id"]),
                str(e["change"]),
                _badge(e["phase"]),
                _why(e),
                _waited(e.get("waiting_s")),
            )
            for e in queue
        ],
    )
    every = _table(
        "runs",
        ("Run", "Change", "Phase", "Job", "Updated"),
        [
            (
                _run_link(r["run_id"]),
                str(r["change"]),
                _badge(r["phase"]),
                _text(r.get("job_state")),
                _when(r.get("updated_at")),
            )
            for r in runs
        ],
    )
    return fragment(
        _logout_target(),
        el("h2", None, "Waiting for you"),
        waiting,
        el("p", {"class": "empty"}, "Nothing waits for you.")
        if not queue
        else fragment(),
        el("h2", None, "All runs"),
        every,
        el("p", {"class": "empty"}, "No runs yet.") if not runs else fragment(),
    )


def _live(url: str, region: Html) -> Html:
    # sse-close: once logged out, the browser stops reconnecting (D7).
    attrs = {
        "id": "live",
        "hx-ext": "sse",
        "sse-connect": url,
        "sse-swap": "view",
        "sse-close": LOGOUT_EVENT,
    }
    return el("div", attrs, region)


def _logout_target() -> Html:
    """Where a stream's ``logout`` event puts its link to the login; in the
    region, so each view swapped in brings it back."""
    return el("div", {"class": "logout", "sse-swap": LOGOUT_EVENT})


def runs_page(
    queue: Sequence[Json],
    runs: Sequence[Json],
    roots: Sequence[str],
    error: str | None = None,
) -> Html:
    """The runs page: the live region, then the start form (``change`` text,
    ``root`` select of ``roots``, preselected when there is only one), posted
    to ``/ui/runs``. ``error`` is shown in a banner."""
    only = len(roots) == 1
    options = [
        el("option", {"value": r, **({"selected": ""} if only else {})}, r)
        for r in roots
    ]
    start = el(
        "form",
        {"method": "post", "action": "/ui/runs", "class": "start"},
        el("h2", None, "Start a run"),
        el("label", {"for": "change"}, "Change"),
        el("input", {"type": "text", "name": "change", "id": "change", "required": ""}),
        el("label", {"for": "root"}, "Root"),
        el("select", {"name": "root", "id": "root", "required": ""}, *options),
        el("button", {"type": "submit"}, "Start"),
    )
    body = el(
        "main",
        None,
        el("h1", None, "Runs"),
        _banner(error),
        _live("/ui/stream", runs_region(queue, runs)),
        start,
    )
    return page("Runs", body)


# The run page


def _run_section(view: Json) -> Html:
    frozen = cast(list[Json], view["frozen"])
    frozen_cell: Child = (
        el(
            "ul",
            None,
            *(
                el("li", None, f"{f['artifact']}: ", _commit(f["commit"]))
                for f in frozen
            ),
        )
        if frozen
        else "-"
    )
    return _section(
        "run",
        "Run",
        _fields(
            [
                ("Phase", _badge(view["phase"])),
                ("Finished", "yes" if view["finished"] else "no"),
                ("PR", pr_link(cast(str | None, view["pr"]))),
                ("Publish error", _text(view["publish_error"])),
                ("Published", _commit(view["published"])),
                ("Worktree", el("code", None, _text(view["worktree"]))),
                ("Frozen", frozen_cell),
                ("Updated", _when(view["updated_at"])),
            ]
        ),
    )


def _decision_section(view: Json) -> Html:
    decision = cast(Json | None, view["last_decision"])
    if decision is None:
        return _section("decision", "Last decision", el("p", None, "None yet."))
    return _section(
        "decision",
        "Last decision",
        _fields(
            [
                ("Action", _text(decision["action"])),
                ("Note", _text(decision.get("note"))),
                ("At", _when(decision.get("at"))),
            ]
        ),
    )


def _gate_section(view: Json, events: Sequence[Json]) -> Html:
    gate = view["gate"]
    if gate is None:
        return _section("gate", "Latest gate", el("p", None, "No gate yet."))
    # The event that recorded the gate says how it went (PassGate, FailGate).
    recorded = next((e for e in reversed(events) if e.get("gate") == gate), None)
    return _section(
        "gate",
        "Latest gate",
        _fields(
            [
                ("Gate", _text(gate)),
                ("Result", "-" if recorded is None else _text(recorded["name"])),
                ("At", "-" if recorded is None else _when(recorded["at"])),
                ("Trace", _text(view["trace"])),
            ]
        ),
    )


def _job_section(view: Json) -> Html:
    job = _job(view)
    return _section(
        "job",
        "Job",
        _fields(
            [
                ("State", _text(job["state"])),
                ("Job", _text(job.get("id"))),
                ("Runner", _text(job.get("runner"))),
                ("Runner last seen", _when(job.get("runner_last_seen"))),
                ("Attempts", _text(job.get("attempts"))),
                ("Log", el("code", None, _text(job.get("log")))),
            ]
        ),
    )


def _progress_section(progress: Sequence[Json]) -> Html:
    if not progress:
        return _section("progress", "Progress", el("p", None, "No progress reported."))
    return _section(
        "progress",
        "Progress",
        el(
            "ol",
            None,
            *(
                el(
                    "li",
                    None,
                    el("time", None, _when(p.get("at"))),
                    " ",
                    _text(p.get("message")),
                )
                for p in progress
            ),
        ),
    )


def _event_details(event: Json) -> Html:
    shown = [(k, event[k]) for k in _EVENT_EXTRAS if event.get(k) is not None]
    return fragment(
        *(
            el(
                "span",
                {"class": "detail"},
                f"{k}: ",
                _commit(v) if k == "commit" else _text(v),
            )
            for k, v in shown
        )
    )


def _events_table(events: Sequence[Json]) -> Html:
    return fragment(
        el("h2", None, "Events"),
        _table(
            "events",
            ("Seq", "At", "Action", "From → to", "Actor", "Details"),
            [
                (
                    _text(e["seq"]),
                    _when(e["at"]),
                    _text(e["name"]),
                    f"{e['from']} → {e['to']}",
                    _text(e["actor"]),
                    _event_details(e),
                )
                for e in events
            ],
        ),
    )


def run_region(view: Json, history: Json, form_seq: int | None) -> Html:
    """The run page's live region: the run, last decision, gate, job, progress
    and event log. It holds no form. When ``form_seq`` is set and differs from
    the view's ``seq``, it shows the stale-page banner."""
    events = cast(list[Json], history["events"])
    progress = cast(list[Json], history["progress"])
    stale = (
        el(
            "p",
            {"class": "stale", "role": "status"},
            "This run has changed since the page was loaded: reload to act on it.",
        )
        if form_seq is not None and form_seq != view["seq"]
        else fragment()
    )
    return el(
        "div",
        {
            "class": "region",
            "data-seq": str(view["seq"]),
            "data-phase": str(view["phase"]),
        },
        _logout_target(),
        stale,
        _run_section(view),
        _decision_section(view),
        _gate_section(view, events),
        _job_section(view),
        _progress_section(progress),
        _events_table(events),
    )


def _form(view: Json, action: Action, *fields: Child) -> Html:
    return el(
        "form",
        {
            "method": "post",
            "action": f"{run_url(str(view['run_id']))}/{action.value}",
            "class": f"action action-{action.value}",
        },
        el("input", {"type": "hidden", "name": "seq", "value": str(view["seq"])}),
        *fields,
    )


def _escalation(events: Sequence[Json]) -> Html:
    escalated = next(
        (e for e in reversed(events) if e["name"] == RunAction.ESCALATE.value), None
    )
    if escalated is None:
        return fragment()
    return _fields(
        [
            ("Bug", _text(escalated.get("bug"))),
            ("Reason", _text(escalated.get("reason"))),
        ]
    )


def _action_form(view: Json, events: Sequence[Json], action: Action) -> Html:
    match action:
        case Action.APPROVE:
            return _form(
                view,
                action,
                el("h3", None, "Approve"),
                el("label", {"for": "approve-note"}, "Note (optional)"),
                el("textarea", {"name": "note", "id": "approve-note", "rows": "2"}),
                el("button", {"type": "submit"}, "Approve"),
            )
        case Action.REJECT:
            return _form(
                view,
                action,
                el("h3", None, "Reject"),
                el("label", {"for": "reject-note"}, "What to change"),
                el(
                    "textarea",
                    {"name": "note", "id": "reject-note", "rows": "4", "required": ""},
                ),
                el("button", {"type": "submit"}, "Reject"),
            )
        case Action.RESOLVE:
            radios = [
                el(
                    "label",
                    None,
                    el(
                        "input",
                        {"type": "radio", "name": "to", "value": to, "required": ""},
                    ),
                    f" {to}",
                )
                for to in RESOLVE_TO
            ]
            return _form(
                view,
                action,
                el("h3", None, "Resolve the escalation"),
                _escalation(events),
                el("fieldset", None, el("legend", None, "Back to"), *radios),
                el("button", {"type": "submit"}, "Resolve"),
            )
        case Action.RETRY:
            return _form(
                view,
                action,
                el("h3", None, "Retry"),
                el("p", None, "The agent failed every attempt: queue a new one."),
                el("button", {"type": "submit"}, "Retry"),
            )
        case Action.RETRY_ARCHIVE:
            return _form(
                view,
                action,
                el("h3", None, "Retry the archive"),
                el("button", {"type": "submit"}, "Retry archive"),
            )
        case Action.CANCEL:
            return _form(
                view,
                action,
                el("h3", None, "Cancel"),
                el(
                    "label",
                    None,
                    el(
                        "input", {"type": "checkbox", "name": "confirm", "required": ""}
                    ),
                    " Cancel this run for good",
                ),
                el("button", {"type": "submit", "class": "danger"}, "Cancel run"),
            )


def run_page(view: Json, history: Json, error: str | None = None) -> Html:
    """The run page: the live region (``run_region`` at the view's seq), then
    one form per ``actions_for(view)``. ``error`` is shown in a banner."""
    run_id = str(view["run_id"])
    seq = cast(int, view["seq"])
    events = cast(list[Json], history["events"])
    actions = actions_for(view)
    stream_url = f"{run_url(run_id)}/stream?seq={seq}"
    body = el(
        "main",
        None,
        el("h1", None, run_id),
        _banner(error),
        _live(stream_url, run_region(view, history, seq)),
        el(
            "section",
            {"id": "actions"},
            el("h2", None, "Actions"),
            *(_action_form(view, events, a) for a in actions),
            el("p", None, "Nothing to do: the run is finished.")
            if not actions
            else fragment(),
        ),
    )
    return page(run_id, body)
