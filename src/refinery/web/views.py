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
from enum import StrEnum

from refinery.factoryd.workflow import Json
from refinery.web.html import Html


class Action(StrEnum):
    """A form the run page can offer; the value is its URL segment."""

    APPROVE = "approve"
    REJECT = "reject"
    RESOLVE = "resolve"
    RETRY = "retry"
    RETRY_ARCHIVE = "retry-archive"
    CANCEL = "cancel"


def actions_for(view: Json) -> tuple[Action, ...]:
    """The forms a run view allows (the table in design D6)."""
    raise NotImplementedError


def login_page(error: str | None = None) -> Html:
    """The login form: a password field ``token`` posted to ``/ui/login``."""
    raise NotImplementedError


def runs_region(queue: Sequence[Json], runs: Sequence[Json]) -> Html:
    """The runs page's live region: the queue table, then the runs table."""
    raise NotImplementedError


def runs_page(
    queue: Sequence[Json],
    runs: Sequence[Json],
    roots: Sequence[str],
    error: str | None = None,
) -> Html:
    """The runs page: the live region, then the start form (``change`` text,
    ``root`` select of ``roots``, preselected when there is only one), posted
    to ``/ui/runs``. ``error`` is shown in a banner."""
    raise NotImplementedError


def run_region(view: Json, history: Json, form_seq: int | None) -> Html:
    """The run page's live region: the run, last decision, gate, job, progress
    and event log. It holds no form. When ``form_seq`` is set and differs from
    the view's ``seq``, it shows the stale-page banner."""
    raise NotImplementedError


def run_page(view: Json, history: Json, error: str | None = None) -> Html:
    """The run page: the live region (``run_region`` at the view's seq), then
    one form per ``actions_for(view)``. ``error`` is shown in a banner."""
    raise NotImplementedError


def error_page(message: str) -> Html:
    """A page with only an error banner, e.g. for an unknown run."""
    raise NotImplementedError
