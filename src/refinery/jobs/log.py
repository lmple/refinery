"""The job log: ``<data>/runs/<run-id>/jobs.jsonl``, append-only (runner D4).

One JSON object per line, ``{"event": <name>, ...fields}``. Event names are
``spec/Runner.tla``'s actions: Claim, Finish, Release and Retry. Every event
is fsynced before its effect is reported (agent-jobs, "The job log").
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import cast

JOB_LOG = "jobs.jsonl"


class EventName(StrEnum):
    """Job log event names, equal to Runner.tla's action names."""

    CLAIM = "Claim"
    FINISH = "Finish"
    RELEASE = "Release"
    RETRY = "Retry"


class ReleaseReason(StrEnum):
    """Why a job was released; never an attempt."""

    RUNNER_RESTART = "runner_restart"  # hello after a restart
    RUNNER_SHUTDOWN = "runner_shutdown"  # release on SIGINT/SIGTERM
    LOST = "lost"  # a claim response the runner never got


@dataclass(frozen=True)
class Claim:
    """A runner took the run: ``claim_seq`` is the run's seq at the claim."""

    job: str
    runner: str
    token_id: str
    claim_seq: int
    at: datetime


@dataclass(frozen=True)
class Finish:
    """The agent call ended: ``finish_seq`` is the run's seq when recorded."""

    job: str
    outcome: str  # a supervisor Outcome value
    exit_code: int | None
    log: str
    finish_seq: int
    at: datetime


@dataclass(frozen=True)
class Release:
    """The job was given back without an agent result."""

    job: str
    why: ReleaseReason
    at: datetime


@dataclass(frozen=True)
class Retry:
    """The human re-queued a stuck run."""

    at: datetime


type JobEvent = Claim | Finish | Release | Retry


class JobLogError(Exception):
    """The job log could not be written or read."""


def log_path(data_dir: Path, run_id: str) -> Path:
    """Where ``run_id``'s job log lives."""
    return data_dir / "runs" / run_id / JOB_LOG


def to_json(event: JobEvent) -> str:
    """One log line (no newline)."""
    fields: dict[str, object]
    match event:
        case Claim():
            fields = {
                "event": EventName.CLAIM,
                "job": event.job,
                "runner": event.runner,
                "token_id": event.token_id,
                "claim_seq": event.claim_seq,
            }
        case Finish():
            fields = {
                "event": EventName.FINISH,
                "job": event.job,
                "outcome": event.outcome,
                "exit_code": event.exit_code,
                "log": event.log,
                "finish_seq": event.finish_seq,
            }
        case Release():
            fields = {"event": EventName.RELEASE, "job": event.job, "why": event.why}
        case Retry():
            fields = {"event": EventName.RETRY}
    fields["at"] = event.at.isoformat()
    return json.dumps(fields, sort_keys=True)


def from_json(line: str) -> JobEvent:
    """The event a log line holds."""
    raw = cast(dict[str, object], json.loads(line))
    at = datetime.fromisoformat(str(raw["at"]))
    match EventName(str(raw["event"])):
        case EventName.CLAIM:
            return Claim(
                str(raw["job"]),
                str(raw["runner"]),
                str(raw["token_id"]),
                _int(raw["claim_seq"]),
                at,
            )
        case EventName.FINISH:
            code = raw["exit_code"]
            return Finish(
                str(raw["job"]),
                str(raw["outcome"]),
                None if code is None else _int(code),
                str(raw["log"]),
                _int(raw["finish_seq"]),
                at,
            )
        case EventName.RELEASE:
            return Release(str(raw["job"]), ReleaseReason(str(raw["why"])), at)
        case EventName.RETRY:
            return Retry(at)


def append(path: Path, event: JobEvent) -> None:
    """Append and fsync ``event``; JobLogError if that fails."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(to_json(event) + "\n")
            file.flush()
            os.fsync(file.fileno())
    except OSError as exc:
        raise JobLogError(f"cannot append to the job log {path}: {exc}") from exc


def read(path: Path) -> list[JobEvent]:
    """Every event in the log, oldest first; [] if there is no log.

    A log that cannot be read (for example a directory in its place) also
    reads as empty: losing the log only resets the attempts (runner D4), and
    the next append reports the failure, which fails the claim closed.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    lines = text.split("\n")
    # A crash mid-append can leave a torn last line, without its newline: it
    # was never fsynced as a whole, so it was never reported as recorded.
    complete = lines[:-1]
    return [from_json(line) for line in complete if line.strip()]


def _int(value: object) -> int:
    if not isinstance(value, int):
        raise JobLogError(f"expected an integer in the job log, not {value!r}")
    return value
