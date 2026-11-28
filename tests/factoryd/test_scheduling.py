"""Requirements "Gate starts automatically", "Dry runs and gate runs never
overlap" (submit side) and "Gate errors fail closed" (verify-gate, from
mcp-workflow) against the Workflow service; and the per-run background queue
(review-publishing, "Background work for a run is queued", design D2), as a
hypothesis property mirroring Review.tla's PendingWhileUncommitted."""

import asyncio
import tempfile
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from refinery.auth.tokens import TokenStore
from refinery.factoryd.config import ServerConfig
from refinery.factoryd.workflow import Workflow, WorkflowError
from refinery.gate.runner import GateRunner, Step
from refinery.proc.supervisor import Supervisor
from refinery.run.model import Action, Phase
from refinery.run.store import RunStore
from tests.factoryd.conftest import Factory, start, to_phase
from tests.gate.conftest import RUN, drive_to_verify
from tests.proc.test_supervisor import wait_for

A = Action
P = Phase


def test_entering_verify_starts_the_gate(fx: Factory) -> None:
    pidfile = fx.behaviours / "test.pid"
    fx.behave(Step.TEST, f"echo $$ > {pidfile}; sleep 0.3")

    async def scenario(wf: Workflow) -> None:
        run_id, agent = await start(wf, fx)
        await to_phase(wf, fx, run_id, agent, P.IMPL)
        await wf.submit_for_review(agent)
        await wait_for(pidfile)  # the gate's test step is running
        assert wf.gates.running(run_id)
        await wf.wait_for_gates()
        assert wf.store.events(run_id)[-1].name is A.PASS_GATE

    fx.run(scenario)


def test_submit_during_a_dry_run_is_refused(fx: Factory) -> None:
    pidfile = fx.behaviours / "test.pid"
    fx.behave(Step.TEST, f"echo $$ > {pidfile}; exec sleep 30")

    async def scenario(wf: Workflow) -> None:
        run_id, agent = await start(wf, fx)
        await to_phase(wf, fx, run_id, agent, P.IMPL)
        dry = asyncio.create_task(wf.run_gate(agent))
        await wait_for(pidfile)
        with pytest.raises(WorkflowError):
            await wf.submit_for_review(agent)
        assert wf.store.get(run_id).phase is P.IMPL
        wf.gates.cancel(run_id)
        with pytest.raises((asyncio.CancelledError, WorkflowError)):
            await dry

    fx.run(scenario)


def test_gate_restarts_after_a_restart(fx: Factory) -> None:
    """A run left in verify (its gate never ran) gets a gate run on startup."""

    async def leave_in_verify() -> None:
        store = await RunStore.open(fx.data, [fx.root])
        await drive_to_verify(store, fx.root, fx.head)
        store.close()

    asyncio.run(leave_in_verify())

    async def scenario(wf: Workflow) -> None:
        assert wf.gates.running(RUN) or wf.store.get(RUN).phase is not P.VERIFY
        await wf.wait_for_gates()
        assert wf.store.get(RUN).phase is P.FINAL_REVIEW
        assert wf.store.events(RUN)[-1].gate == "g1"

    fx.run(scenario)


def test_internal_gate_error_fails_closed(fx: Factory) -> None:
    async def scenario(wf: Workflow) -> None:
        run_id, agent = await start(wf, fx)
        await to_phase(wf, fx, run_id, agent, P.IMPL)
        # The gate records cannot be created: a file where the directory goes.
        (fx.data / "runs" / run_id).mkdir(parents=True, exist_ok=True)
        (fx.data / "runs" / run_id / "gates").write_text("not a directory\n")
        await wf.submit_for_review(agent)
        await wf.wait_for_gates()
        assert wf.store.get(run_id).phase is P.IMPL
        last = wf.store.events(run_id)[-1]
        assert last.name is A.FAIL_GATE
        assert last.reason is not None
        assert last.reason.startswith("gate error:")

    fx.run(scenario)


# review-publishing, Requirement: Background work for a run is queued (D2)

type Kind = Literal["publish", "archive"]
type Ending = Literal["succeed", "fail", "raise"]
RUNS = ("a.1", "b.1")


@dataclass
class Piece:
    """One scheduled piece of background work and what became of it."""

    run: str
    kind: Kind
    ending: Ending
    release: asyncio.Event = field(default_factory=asyncio.Event)
    starts: int = 0
    ended: bool = False


class FakeWork(Workflow):
    """A Workflow whose publishes and archives are fake pieces of work: each
    waits for its release, then succeeds, fails open (returns) or raises."""

    def __init__(
        self,
        config: ServerConfig,
        store: RunStore,
        tokens: TokenStore,
        supervisor: Supervisor,
        gates: GateRunner,
    ) -> None:
        super().__init__(config, store, tokens, supervisor, gates)
        self.scheduled: dict[str, deque[Piece]] = {r: deque() for r in RUNS}
        self.running: dict[str, int] = dict.fromkeys(RUNS, 0)
        self.violations: list[str] = []

    async def publish(self, run_id: str) -> None:
        await self._play(run_id, "publish")

    async def _archive(self, run_id: str) -> None:
        await self._play(run_id, "archive")

    async def _play(self, run_id: str, kind: Kind) -> None:
        waiting = self.scheduled[run_id]
        if not waiting:
            self.violations.append(f"{kind} of {run_id} ran but was not scheduled")
            return
        piece = waiting.popleft()  # the oldest piece not yet started
        if piece.kind != kind:
            self.violations.append(f"{run_id}: {kind} ran before {piece.kind}")
        piece.starts += 1
        self.running[run_id] += 1
        if self.running[run_id] > 1:
            self.violations.append(f"two pieces of {run_id} at a time")
        try:
            await piece.release.wait()
            # "fail" ends as a publish that failed open does: it returns.
            if piece.ending == "raise":
                raise RuntimeError(f"{kind} of {run_id} raised (test)")
        finally:
            self.running[run_id] -= 1
            piece.ended = True

    def schedule(self, piece: Piece) -> None:
        self.scheduled[piece.run].append(piece)
        if piece.kind == "publish":
            self.schedule_publish(piece.run)
        else:
            self.schedule_archive(piece.run)


type Op = tuple[Literal["schedule"], str, Kind, Ending] | tuple[Literal["release"], int]

OPS: st.SearchStrategy[Op] = st.one_of(
    st.tuples(
        st.just("schedule"),
        st.sampled_from(RUNS),
        st.sampled_from(["publish", "archive"]),
        st.sampled_from(["succeed", "fail", "raise"]),
    ),
    st.tuples(st.just("release"), st.integers(min_value=0, max_value=20)),
)


async def settle() -> None:
    """Let every task that can run do so."""
    for _ in range(20):
        await asyncio.sleep(0)


def check_publishing(wf: FakeWork, pieces: list[Piece]) -> None:
    """publishing(run) exactly while a scheduled publish of it has not ended."""
    for run in RUNS:
        owed = any(p.run == run and p.kind == "publish" and not p.ended for p in pieces)
        assert wf.publishing(run) is owed, (run, pieces)


@settings(max_examples=60, deadline=None)
@given(ops=st.lists(OPS, max_size=25))
def test_background_queue_property(ops: list[Op]) -> None:
    """Every scheduled piece runs exactly once, in schedule order, never two at
    a time for one run; publishing(run) tracks the publishes not yet ended."""

    async def scenario(base: Path) -> None:
        (base / "root").mkdir()
        config = ServerConfig(data_dir=base / "data", roots=(base / "root",))
        wf = await FakeWork.open(config)
        pieces: list[Piece] = []
        try:
            for op in ops:
                if op[0] == "schedule":
                    piece = Piece(op[1], op[2], op[3])
                    pieces.append(piece)
                    wf.schedule(piece)
                    if piece.kind == "publish":
                        assert wf.publishing(piece.run)  # owed from scheduling on
                else:
                    unreleased = [p for p in pieces if not p.release.is_set()]
                    if unreleased:
                        unreleased[op[1] % len(unreleased)].release.set()
                await settle()
                assert wf.violations == []
                check_publishing(wf, pieces)
            for piece in pieces:
                piece.release.set()
            await asyncio.wait_for(wf.wait_idle(), timeout=10)
            await settle()
            assert wf.violations == []
            assert [p.starts for p in pieces] == [1] * len(pieces)
            assert all(p.ended for p in pieces)
            check_publishing(wf, pieces)
        finally:
            await wf.close()

    with tempfile.TemporaryDirectory() as base:
        asyncio.run(scenario(Path(base)))
