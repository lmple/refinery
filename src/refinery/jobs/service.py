"""Jobs: factoryd's side of the runner protocol (runner D4, D5).

Claims are serialised by one lock. A claim first releases the caller's open
jobs it did not list (lost claim responses), then hands out the run that has
wanted an agent longest, with a fresh agent token that revokes the run's
others. Only a job's own runner closes it: finish, release, hello or an
unlisted claim. ``spec/Runner.tla`` models the protocol.
"""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from refinery.adapters.claude_code import prompt
from refinery.auth.tokens import Role, TokenStore
from refinery.jobs import log
from refinery.jobs.log import Claim, Finish, JobEvent, Release, ReleaseReason, Retry
from refinery.jobs.state import (
    AGENT_PHASES,
    DEFAULT_MAX_ATTEMPTS,
    JobsView,
    OpenJob,
    fold,
    is_stuck,
    job_state,
    wants_agent,
)
from refinery.run.model import TERMINAL, RunRecord
from refinery.run.store import RunStore

type Json = dict[str, object]


class JobError(Exception):
    """A refused runner or human operation: ``status`` is the HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        """404 unknown job or run, 409 wrong state, 503 job log not writable."""
        super().__init__(message)
        self.status = status
        self.message = message


class Jobs:
    """Jobs of every run in ``store``, logged under ``data_dir``."""

    def __init__(
        self,
        store: RunStore,
        tokens: TokenStore,
        data_dir: Path,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        """``max_attempts``: failed attempts that make a run stuck."""
        self.store = store
        self.tokens = tokens
        self.data_dir = data_dir
        self.max_attempts = max_attempts
        # One lock for every job log write: claims are serialised (Runner.tla
        # Claim is atomic), and a finish never interleaves with a claim.
        self._lock = asyncio.Lock()
        # In memory only: a restart forgets it until the runner's next call.
        self._last_seen: dict[str, datetime] = {}

    async def claim(
        self, runner: str, holding: Sequence[str], mcp_url: str
    ) -> Json | None:
        """Reconcile ``runner``'s jobs with ``holding``, then a job, or None (204).

        A job is ``{job, run_id, change, phase, worktree, agent_token, mcp_url,
        prompt}``.
        """
        async with self._lock:
            self._seen(runner)
            # A job of this runner that it does not list is one whose claim
            # response it never got (Runner.tla, claim reconciliation).
            kept = set(holding)
            for record, opened in self._open_jobs(runner):
                if opened.job not in kept:
                    self._close(record.run_id, opened, ReleaseReason.LOST)
            chosen = self._longest_waiting()
            if chosen is None:
                return None
            record, view = chosen
            issued = self.tokens.create(Role.AGENT, run_id=record.run_id)
            self.tokens.revoke_run(record.run_id, keep=issued.token.id)
            job = f"{record.run_id}.j{view.claims + 1}"
            event = Claim(job, runner, issued.token.id, record.seq, _now())
            try:
                log.append(self._log(record.run_id), event)
            except log.JobLogError as exc:
                # Fail closed: no job, and no token left that nothing holds.
                self.tokens.revoke(issued.token.id)
                raise JobError(503, str(exc)) from exc
            return {
                "job": job,
                "run_id": record.run_id,
                "change": record.change,
                "phase": record.phase.value,
                "worktree": str(self.store.worktree(record.run_id)),
                "agent_token": issued.secret,
                "mcp_url": mcp_url,
                "prompt": prompt(record.run_id),
            }

    async def poll(self, runner: str, job: str) -> Json:
        """``{"action": "continue"}`` or ``{"action": "stop", "why": ...}``."""
        record, view = self._job(runner, job)
        self._seen(runner)
        if record.phase in TERMINAL:
            return _stop(f"the run is {record.phase}")
        if view.open is None or view.open.job != job:
            return _stop("the job is closed")
        if record.phase not in AGENT_PHASES:
            return _stop(f"it is not the agent's turn ({record.phase})")
        return {"action": "continue"}

    async def finish(
        self, runner: str, job: str, outcome: str, exit_code: int | None, log: str
    ) -> Json:
        """Record how the agent call ended; idempotent on a closed job."""
        async with self._lock:
            record, view = self._job(runner, job)
            self._seen(runner)
            opened = _if_open(view, job)
            if opened is not None:
                event = Finish(job, outcome, exit_code, log, record.seq, _now())
                self._append(record.run_id, event)
                self.tokens.revoke(opened.token_id)
            return {"job": job, "closed": True}

    async def release(self, runner: str, job: str) -> Json:
        """Release (runner_shutdown); idempotent on a closed job."""
        async with self._lock:
            record, view = self._job(runner, job)
            self._seen(runner)
            opened = _if_open(view, job)
            if opened is not None:
                self._close(record.run_id, opened, ReleaseReason.RUNNER_SHUTDOWN)
            return {"job": job, "closed": True}

    async def hello(self, runner: str) -> Json:
        """Release (runner_restart) every open job of ``runner``: ``{released}``."""
        async with self._lock:
            self._seen(runner)
            released: list[str] = []
            for record, opened in self._open_jobs(runner):
                self._close(record.run_id, opened, ReleaseReason.RUNNER_RESTART)
                released.append(opened.job)
            return {"released": released}

    async def retry(self, run_id: str) -> Json:
        """Retry a stuck run; JobError(409) if it is not stuck."""
        async with self._lock:
            record = self._record(run_id)
            if not is_stuck(self._view(record), self.max_attempts):
                raise JobError(409, f"{run_id} is not stuck: nothing to retry")
            self._append(run_id, Retry(_now()))
            return {"run_id": run_id, "phase": record.phase.value}

    def view(self, run_id: str) -> Json:
        """``{id, state, runner, runner_last_seen, attempts, log}`` for status."""
        record = self._record(run_id)
        view = self._view(record)
        opened = view.open
        seen = None if opened is None else self._last_seen.get(opened.runner)
        return {
            "id": None if opened is None else opened.job,
            "state": job_state(record.phase, view, self.max_attempts).value,
            "runner": None if opened is None else opened.runner,
            "runner_last_seen": None if seen is None else seen.isoformat(),
            "attempts": view.attempts,
            "log": view.last_log,
            "last_finish_at": None
            if view.last_finish_at is None
            else view.last_finish_at.isoformat(),
        }

    def stuck(self, run_id: str) -> bool:
        """Whether ``run_id`` is stuck."""
        record = self._record(run_id)
        return record.phase in AGENT_PHASES and is_stuck(
            self._view(record), self.max_attempts
        )

    # Internals

    def _log(self, run_id: str) -> Path:
        return log.log_path(self.data_dir, run_id)

    def _events(self, run_id: str) -> list[JobEvent]:
        return log.read(self._log(run_id))

    def _view(self, record: RunRecord) -> JobsView:
        return fold(self._events(record.run_id), record.seq)

    def _record(self, run_id: str) -> RunRecord:
        try:
            return self.store.get(run_id)
        except KeyError:
            raise JobError(404, f"no run {run_id}") from None

    def _job(self, runner: str, job: str) -> tuple[RunRecord, JobsView]:
        """The job's run and view; 404 unless ``runner`` claimed ``job``."""
        run_id, _, n = job.rpartition(".j")
        try:
            record = self.store.get(run_id) if run_id and n.isdigit() else None
        except KeyError:
            record = None
        if record is None:
            raise JobError(404, f"no job {job}")
        events = self._events(run_id)
        claimed = any(
            isinstance(e, Claim) and e.job == job and e.runner == runner for e in events
        )
        if not claimed:
            raise JobError(404, f"no job {job} for this runner")
        return record, fold(events, record.seq)

    def _open_jobs(self, runner: str) -> list[tuple[RunRecord, OpenJob]]:
        """Every open job of ``runner``, in any run and any phase."""
        found: list[tuple[RunRecord, OpenJob]] = []
        for record in self.store.runs():
            opened = self._view(record).open
            if opened is not None and opened.runner == runner:
                found.append((record, opened))
        return found

    def _longest_waiting(self) -> tuple[RunRecord, JobsView] | None:
        """The run that has wanted an agent longest: oldest last event in the
        run's log or its job log, then run id (fairness per run, Runner.tla)."""
        waiting: list[tuple[datetime, str, RunRecord, JobsView]] = []
        for record in self.store.runs():
            events = self._events(record.run_id)
            view = fold(events, record.seq)
            if wants_agent(record.phase, view, self.max_attempts):
                since = max([record.updated_at, *(e.at for e in events)])
                waiting.append((since, record.run_id, record, view))
        if not waiting:
            return None
        _, _, record, view = min(waiting, key=lambda w: (w[0], w[1]))
        return record, view

    def _close(self, run_id: str, opened: OpenJob, why: ReleaseReason) -> None:
        self._append(run_id, Release(opened.job, why, _now()))
        self.tokens.revoke(opened.token_id)

    def _append(self, run_id: str, event: JobEvent) -> None:
        try:
            log.append(self._log(run_id), event)
        except log.JobLogError as exc:
            raise JobError(503, str(exc)) from exc

    def _seen(self, runner: str) -> None:
        self._last_seen[runner] = _now()


def _if_open(view: JobsView, job: str) -> OpenJob | None:
    return view.open if view.open is not None and view.open.job == job else None


def _stop(why: str) -> Json:
    return {"action": "stop", "why": why}


def _now() -> datetime:
    return datetime.now(UTC)
