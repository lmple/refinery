"""The job state: a pure fold over a run's job log (runner D4).

``spec/Runner.tla`` models it: a run has at most one open job; a finish is a
failed attempt only if nothing moved the run during the job; releases are
never attempts; Retry resets the attempts; a stuck run is handed to nobody.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from refinery.jobs.log import Claim, Finish, JobEvent, Release, Retry
from refinery.run.model import Phase

# The phases in which it is the agent's turn (agent-jobs).
AGENT_PHASES: frozenset[Phase] = frozenset(
    {Phase.SPEC, Phase.MODEL, Phase.TESTS, Phase.IMPL}
)
DEFAULT_MAX_ATTEMPTS = 2


class JobState(StrEnum):
    """A run's job, as shown to the human."""

    NONE = "none"  # not the agent's turn
    WAITING = "waiting"  # wants an agent
    RUNNING = "running"  # an open job
    STUCK = "stuck"  # failed attempts used up


@dataclass(frozen=True)
class OpenJob:
    """The run's open job: claimed, not finished or released."""

    job: str
    runner: str
    token_id: str
    claim_seq: int
    claimed_at: datetime


@dataclass(frozen=True)
class JobsView:
    """What the job log says about a run, given the run's current seq."""

    open: OpenJob | None
    attempts: int  # failed attempts in the current turn since the last Retry
    claims: int  # how many jobs were ever claimed (the next job is .j<claims+1>)
    last_finish_at: datetime | None
    last_log: str | None


def fold(events: Sequence[JobEvent], current_seq: int) -> JobsView:
    """The view of a run whose seq is ``current_seq``, from its job log."""
    claim_seqs: dict[str, int] = {}
    open_job: OpenJob | None = None
    attempts = 0
    claims = 0
    last_finish: Finish | None = None
    for event in events:
        match event:
            case Claim():
                claims += 1
                claim_seqs[event.job] = event.claim_seq
                open_job = OpenJob(
                    event.job, event.runner, event.token_id, event.claim_seq, event.at
                )
            case Finish():
                last_finish = event
                claim_seq = claim_seqs.get(event.job)
                # A failed attempt: nothing moved the run during the job, and
                # it is still that turn (a move starts the count again).
                if claim_seq == event.finish_seq == current_seq:
                    attempts += 1
                open_job = _closed(open_job, event.job)
            case Release():
                open_job = _closed(open_job, event.job)
            case Retry():
                attempts = 0
    return JobsView(
        open=open_job,
        attempts=attempts,
        claims=claims,
        last_finish_at=None if last_finish is None else last_finish.at,
        last_log=None if last_finish is None else last_finish.log,
    )


def is_stuck(view: JobsView, max_attempts: int) -> bool:
    """Whether the run's attempts are used up."""
    return view.attempts >= max_attempts


def wants_agent(phase: Phase, view: JobsView, max_attempts: int) -> bool:
    """An agent phase, no open job, not stuck."""
    return (
        phase in AGENT_PHASES and view.open is None and not is_stuck(view, max_attempts)
    )


def job_state(phase: Phase, view: JobsView, max_attempts: int) -> JobState:
    """The state shown by ``refine status``.

    An open job is running even once the run has left the agent's turn: its
    agent may still be exiting, and only its runner closes it.
    """
    if view.open is not None:
        return JobState.RUNNING
    if phase not in AGENT_PHASES:
        return JobState.NONE
    if is_stuck(view, max_attempts):
        return JobState.STUCK
    return JobState.WAITING


def _closed(open_job: OpenJob | None, job: str) -> OpenJob | None:
    """The open job after ``job`` was finished or released."""
    return None if open_job is not None and open_job.job == job else open_job
