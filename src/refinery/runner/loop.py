"""The runner loop: reap, hello, claim, launch, poll, finish (runner D6).

``spec/Runner.tla`` models it: Start, Reap, Hello, Claim, Launch, Stop,
Finish and Shutdown. Agents run through the supervisor, whose registry lives
in the runner's own directory, never factoryd's.
"""

import asyncio
import contextlib
import json
import logging
import os
import signal
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from refinery.adapters.claude_code import agent_env, argv, mcp_config
from refinery.proc.supervisor import Outcome, StreamTo, Supervisor
from refinery.runner.client import (
    FactorydClient,
    FactorydRefusedError,
    FactorydUnreachableError,
    Json,
)
from refinery.runner.config import RunnerConfig

_log = logging.getLogger(__name__)

# How long the runner retries hello and finish between attempts, at most.
_BACKOFF_MAX_S = 2.0
# Shutdown's releases are best effort: the next hello covers them.
_RELEASE_TIMEOUT_S = 5.0
# A poll refused with these means factoryd no longer knows this job as ours.
_FATAL_FOR_JOB = frozenset({401, 403, 404})
# A claim refused with these means this runner's token does not work.
_FATAL_FOR_RUNNER = frozenset({401, 403})


class RunnerError(Exception):
    """The runner cannot work (its token was refused)."""


@dataclass(frozen=True)
class ClaimedJob:
    """What a claim hands the runner (runner D5)."""

    id: str
    run_id: str
    worktree: Path
    agent_token: str
    mcp_url: str
    prompt: str

    @classmethod
    def from_json(cls, claimed: Json) -> "ClaimedJob":
        """From the claim response."""
        return cls(
            id=str(claimed["job"]),
            run_id=str(claimed["run_id"]),
            worktree=Path(str(claimed["worktree"])),
            agent_token=str(claimed["agent_token"]),
            mcp_url=str(claimed["mcp_url"]),
            prompt=str(claimed["prompt"]),
        )


class Runner:
    """One runner process."""

    def __init__(self, config: RunnerConfig) -> None:
        """Its supervisor and job files live under ``config.directory``."""
        self.config = config
        self.supervisor = Supervisor(config.directory)
        self._jobs: dict[str, asyncio.Task[None]] = {}
        self._claim_not_before = 0.0  # time.monotonic()

    async def run(self, stop: asyncio.Event) -> None:
        """Reap, hello, then claim and run jobs until ``stop`` is set; then
        cancel every agent, delete their MCP files and release their jobs."""
        self.config.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Reap before hello: hello lets factoryd hand our jobs out again, so
        # no agent of ours may be left running by then (Runner.tla).
        reaped = await asyncio.to_thread(self.supervisor.reap)
        if reaped.killed:
            _log.warning("killed orphaned agents %s", reaped.killed)
        async with FactorydClient(self.config.url, self.config.token) as client:
            try:
                hello = await _until_answered(client.hello, stop)
            except FactorydRefusedError as exc:
                raise RunnerError(f"factoryd refused the runner: {exc}") from exc
            if hello is None:
                return
            if hello.get("released"):
                _log.info(
                    "released jobs from before the restart: %s", hello["released"]
                )
            fatal: RunnerError | None = None
            async with asyncio.TaskGroup() as group:
                try:
                    await self._claim_loop(client, group, stop)
                except RunnerError as exc:
                    fatal = exc  # raised past the group, not inside an ExceptionGroup
                finally:
                    # Shutdown (Runner.tla Shutdown): every agent dies with its
                    # job task, which deletes its MCP file and releases it.
                    for task in self._jobs.values():
                        task.cancel()
            if fatal is not None:
                raise fatal

    async def _claim_loop(
        self, client: FactorydClient, group: asyncio.TaskGroup, stop: asyncio.Event
    ) -> None:
        """Claim while there is room, one claim at a time, until ``stop``."""
        interval = self.config.claim_interval_s
        while not stop.is_set():
            room = len(self._jobs) < self.config.max_jobs
            if room and time.monotonic() >= self._claim_not_before:
                self._claim_not_before = time.monotonic() + interval
                job = await self._claim(client)
                if job is not None:
                    self._start(job, client, group, stop)
            await _wait(stop, interval)

    async def _claim(self, client: FactorydClient) -> ClaimedJob | None:
        # Listing the jobs we run lets factoryd release one whose claim
        # response we never got (agent-jobs, "Claims reconcile").
        try:
            claimed = await client.claim(list(self._jobs))
        except FactorydUnreachableError as exc:
            _log.info("claim: factoryd unreachable: %s", exc)
            return None
        except FactorydRefusedError as exc:
            if exc.status in _FATAL_FOR_RUNNER:
                raise RunnerError(f"factoryd refused the runner token: {exc}") from exc
            _log.warning("claim refused: %s", exc)
            return None
        return None if claimed is None else ClaimedJob.from_json(claimed)

    def _start(
        self,
        job: ClaimedJob,
        client: FactorydClient,
        group: asyncio.TaskGroup,
        stop: asyncio.Event,
    ) -> None:
        _log.info("job %s: run %s in %s", job.id, job.run_id, job.worktree)
        task = group.create_task(self._job(client, job, stop))
        self._jobs[job.id] = task

        def done(_: asyncio.Task[None]) -> None:
            self._jobs.pop(job.id, None)
            # A whole claim interval before the next claim, so a run whose
            # agent just exited is not claimed again at once.
            self._claim_not_before = time.monotonic() + self.config.claim_interval_s

        task.add_done_callback(done)

    async def _job(
        self, client: FactorydClient, job: ClaimedJob, stop: asyncio.Event
    ) -> None:
        """Launch, poll, then finish; on cancellation (shutdown), release."""
        files = self.config.directory / "jobs" / job.id
        mcp = files / "mcp.json"
        log = files / "agent.log"
        try:
            try:
                files.mkdir(parents=True, exist_ok=True, mode=0o700)
                _write_private(mcp, mcp_config(job.mcp_url, job.agent_token))
                outcome, exit_code = await self._agent(client, job, mcp, log)
            finally:
                mcp.unlink(missing_ok=True)  # before finish: the token dies there
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(_RELEASE_TIMEOUT_S):
                    await client.release(job.id)
            raise
        except Exception:
            _log.exception("job %s: the agent could not run", job.id)
            outcome, exit_code = Outcome.FAILED_TO_START.value, None
        _log.info("job %s: %s (exit code %s)", job.id, outcome, exit_code)
        await _until_answered(
            lambda: client.finish(job.id, outcome, exit_code, str(log)), stop
        )

    async def _agent(
        self, client: FactorydClient, job: ClaimedJob, mcp: Path, log: Path
    ) -> tuple[str, int | None]:
        """Run the agent, polling alongside; its outcome and exit code."""
        command = argv(job.prompt, mcp, job.run_id, self.config.agent)
        agent = asyncio.create_task(
            self.supervisor.run(
                command,
                cwd=job.worktree,
                timeout_s=self.config.agent_timeout_s,
                output=StreamTo(log),
                env=agent_env(self.config.env),
            )
        )
        try:
            while True:
                done, _ = await asyncio.wait({agent}, timeout=self.config.poll_s)
                if done:
                    result = agent.result()
                    return result.outcome.value, result.exit_code
                if await self._should_stop(client, job):
                    # The supervisor terminates the group, waits, then kills.
                    agent.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await agent
                    return Outcome.CANCELLED.value, None
        finally:
            if not agent.done():
                agent.cancel()
                # Shielded so a second cancellation cannot strand the group.
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.shield(agent)

    async def _should_stop(self, client: FactorydClient, job: ClaimedJob) -> bool:
        """Poll: stop when factoryd says so; keep going while it is unreachable
        (the agent's MCP calls fail meanwhile anyway)."""
        try:
            answer = await client.poll(job.id)
        except FactorydUnreachableError:
            return False
        except FactorydRefusedError as exc:
            if exc.status in _FATAL_FOR_JOB:
                _log.warning("job %s: poll refused, stopping: %s", job.id, exc)
                return True
            return False
        if answer.get("action") == "stop":
            _log.info("job %s: stop: %s", job.id, answer.get("why"))
            return True
        return False


async def serve(config: RunnerConfig) -> None:
    """``refinery runner``: run until SIGINT or SIGTERM, logging the shutdown
    so a stopped runner never looks like a crash (D7)."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def shut_down(sig: signal.Signals) -> None:
        _log.info("runner shutting down on %s", sig.name)
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, shut_down, sig)
    try:
        await Runner(config).run(stop)
    finally:
        _log.info("runner stopped")


async def _until_answered[T](
    call: Callable[[], Awaitable[T]], stop: asyncio.Event
) -> T | None:
    """``call`` retried with backoff while factoryd is unreachable; None if
    ``stop`` was set first."""
    delay = 0.1
    while not stop.is_set():
        try:
            return await call()
        except FactorydUnreachableError as exc:
            _log.info("factoryd unreachable, retrying in %.1fs: %s", delay, exc)
        if await _wait(stop, delay):
            break
        delay = min(delay * 2, _BACKOFF_MAX_S)
    return None


async def _wait(stop: asyncio.Event, delay_s: float) -> bool:
    """Sleep ``delay_s`` or until ``stop``; whether ``stop`` is set."""
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(delay_s):
            await stop.wait()
    return stop.is_set()


def _write_private(path: Path, value: object) -> None:
    """Write JSON to a file created with mode 0600 (never chmodded after)."""
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(value, file)
