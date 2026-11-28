# Design: publish-outlives-agent

## Context

See proposal.md for the bug report. In short, `submit_for_review` and
`escalate` await `Workflow.publish` inside the MCP request. The runner kills
the agent as soon as the run leaves the agent's turn. Its MCP connection
closes, the request handler is cancelled, and `publish()` with it. The PR
can already exist at that point while `publish.json` is never written.
Nothing retries the publish until factoryd restarts.

What exists:
- **`Workflow._background`** holds one task per run for publishing or the
  archive sequence. `_schedule` drops new work while that run's task is
  running.
- **`Workflow._gate`** runs in its own task and awaits `publish()` there
  after `PassGate`. No caller can cancel it, but it isn't tracked as
  publishing either.
- **`Workflow.open`** re-publishes every run in a review gate at startup
  (Review.tla `Recover`).
- **`Workflow.close`** cancels every background task at shutdown.
- **`Review.approve`** refuses a HEAD that isn't the published commit.
  `reject` and `resolve` don't look at publishing at all.
- **`spec/Review.tla`** guards `Approve` and `Reject` with `~pubPending`, but
  only `Crash` can interrupt publishing.

## Goals / Non-Goals

**Goals:**
- **A publish, once owed, finishes or fails visibly while factoryd is up.**
  Nothing the caller does can stop it.
- **Decisions are of a finished publish**, as `Review.tla` already requires.
- **The model can tell the bug from the fix.** With publishing inside the
  request, TLC must find a gate left stranded.
- **A runner's shutdown shows in its log.**

**Non-Goals:**
- **Waiting server-side for a publish before deciding.** A decision made too
  early is refused, not held (D4).
- **Showing "publishing" in `get_task`, `refine show` or the web UI.** The
  `pr` and `published` fields simply lag for a few seconds.
- **Changing the runner's kill policy.** The runner still kills the agent at
  the first poll that is not the agent's turn (D5).
- **Making the cancelled-run publish meaningful.** A publish that is still
  queued when the human cancels the run still runs, and commits whatever
  the record says by then (D2).

## Approaches

1. **Where publishing runs.**
   - **A factoryd background task (chosen).** It is what `_gate` and the
     archive sequence already do. The tool call returns at once, so the
     agent is never inside a long call when the runner polls. Its lifetime
     is tied to factoryd's, which `Recover` already covers.
   - **`asyncio.shield` inside the request.** The publish would survive the
     cancellation, but the call would still block for seconds, and its
     answer would be lost exactly when it matters. It would also leave
     publishing untracked, so decisions could still race it.
   - **The runner waits for in-flight tool calls before killing.** That puts
     a server guarantee in a client. Any disconnect would still strand the
     gate, whether a network drop, an agent crash or the agent's time limit.
     AGENTS.md principle 3 rules it out.
2. **A decision made while publishing.**
   - **Refuse with 409 (chosen).** The human retries in a few seconds. It is
     what `Review.tla` says (`~pubPending`), and nothing blocks.
   - **Wait for the publish, then decide.** An HTTP request would then hang
     on `gh`, and a failing push would make the decision's outcome depend
     on timing.

Settled without asking (check them at the review gate):
- every kind of background work for a run shares one queue, archives
  included (D2);
- the tool result gains `"publish": "started"` (D3);
- `cancel` is never refused for publishing (D4).

## Decisions

### D1. One background queue per run, for every publish

`Workflow.schedule_publish(run_id)` replaces every `await self.publish(...)`:
- `submit_for_review` and `escalate`, when the run enters a gate;
- `_gate`, after `PassGate` into `final_review`;
- `open`, for startup `Recover`.

Publishing runs in a task that `asyncio.create_task` creates from
`Workflow`, not in the request's task. Cancelling the request therefore
never reaches it.

`Workflow.publishing(run_id)` is true from the moment a publish is scheduled
until it has finished, whether it published, failed open or raised. Publish
failures stay what they are today: a `GitError` is recorded in
`publish.json`. Any other exception is logged with its traceback, under the
run's id, and ends that publish only. It is not swallowed, and no "Task
exception was never retrieved" warning appears later.

`close()` still cancels every background task, queued or running, and waits
for them. A cancelled publish is left to `Recover` at the next start, as
today.

### D2. The queue never drops work

`_schedule(run_id, work)` appends `work` behind whatever the run already has
scheduled. Each piece starts only after the previous one has ended, however
that one ended. Today's `work.close()` branch goes away.

The same queue carries the archive sequence. In practice the two never meet:
a final approval is refused while publishing (D4). A `retry-archive` sent
while an archive is still running now runs the sequence again afterwards,
instead of being dropped. That second run skips every step already done, so
the only effect is a retry the human asked for.

The work itself is not changed. `publish()` reads the record and HEAD when
it starts, so a queued publish publishes the state as of its own turn. When
the human cancels a run with a publish queued, the publish still runs, which
is harmless. Skipping it would mean a check of the phase inside the queue,
for a case that does no damage.

### D3. The tool returns once the publish is scheduled

`submit_for_review` and `escalate` answer as soon as the transition is
recorded and the publish scheduled. When the run entered a gate, the result
includes `"publish": "started"`, in the same way `"gate": "started"` already
marks a gate run.

Between `store.transition` returning and `schedule_publish` there is no
`await`. So a cancellation cannot fall after the record changed and before
the publish was owed. `RunStore.transition` writes the record and returns
without suspending. A test pins that down: it cancels the call at its first
suspension after the transition, and the publish still happens.

### D4. Decisions are refused while publishing

`Review.approve`, `reject` and `resolve` check `workflow.publishing(run_id)`
before anything else that touches git. While it is true, they answer 409
with `publishing <run> is in progress; decide again in a few seconds`, and
the run is unchanged.

`cancel` is never refused for publishing. Getting out of a run must always
work, and `Review.tla` does not model cancellation.

The check closes a real race, not only the bug's aftermath. A rejection
followed by a resubmission with no new commit leaves HEAD at the commit
published for the previous gate. Today's HEAD check would then accept an
approval while the new publish is still committing the record.

### D5. `spec/Runner.tla` is unchanged

The runner kills the agent while one of its tool calls is in flight. For
factoryd that is just a caller going away, and it is the same as a network
drop or the agent dying by itself. The hazard is in what factoryd does with
the abandoned request, so it is modelled in `Review.tla` (D6) as an action
of the environment.

Modelling the call in `Runner.tla` would mean splitting the agent's atomic
`Progress` into a call and its answer. It would add states to every runner
configuration without checking anything new about the runner, whose safety
is about jobs and process groups, not publishing.

### D6. The model: a caller who can go away

`spec/Review.tla` gains:
- **`CONSTANT PublishInRequest`** (`BOOLEAN`), which says where publishing
  runs. `Review.cfg`, `Review_big.cfg` and `Review_reach.cfg` set it to
  `FALSE` (the fix).
- **A variable `caller`**, with values `"none"`, `"waiting"` or `"gone"`:
  the agent's tool call that led into a review gate.
  - `Submit("review")` sets it to `"waiting"`. `Submit("final_review")`
    sets it to `"none"`, because the gate task publishes and has no
    caller. A call left over from an earlier review can then never cancel
    that publish.
  - `Reply` gives the answer: `caller = "waiting"`, plus `~pubPending` when
    `PublishInRequest`, and then `caller' = "none"`.
  - `CallerGone` is the environment: `caller = "waiting"`, then
    `caller' = "gone"`. When `PublishInRequest`, it also sets
    `pubPending' = FALSE`, because the cancelled handler owed the publish.
    Otherwise `pubPending` is unchanged.
  - `Crash` sets `caller' = "none"`, because a crash drops every connection.
- **The safety invariant `PendingWhileUncommitted`**:
  `up /\ phase \in Gates /\ recordDirty => pubPending`. While factoryd is
  up, a gate whose record is not committed always has its publish owed. It
  goes into `Review.cfg` and `Review_big.cfg`.
- **The witness `NeverPublishedAfterCallerGone`** in `Review_reach.cfg`:
  `~(caller = "gone" /\ phase \in Gates /\ ~pubPending /\ atPublished)`. It
  shows that with the fix, a gate whose caller went away still gets
  published.
- **No change to fairness.** `Reply` and `CallerGone` are unconstrained
  environment actions. The fairness for publishing is unchanged.

The planted bug lives in a module that only extends the main one, as
AGENTS.md requires for another configuration:
- **`spec/ReviewInRequest.tla`** `EXTENDS Review` and defines
  `NeverGateStranded == PendingWhileUncommitted`.
- **`ReviewInRequest.cfg`** sets `PublishInRequest = TRUE`. It checks
  `TypeOK` and everything that doesn't depend on where publishing runs:
  - `ArchivedOnlyAfterEverything`, `ReadyOnlyWhenArchived` and
    `PushedGateHasAPR`;
  - `ApprovalsAreOfPublishedCommits`, `ReviewsAreOfCommits` and
    `ArchiveCompletes`;
  - `GatesGetPublished`, which holds with the bug too, since a cancelled
    publish is no longer pending. That is why the model missed the bug.

  It leaves out `PendingWhileUncommitted` and `GateRecordsGetCommitted`,
  which the bug breaks. TLC confirms that both are violated with
  `PublishInRequest = TRUE`.
- **`ReviewInRequest_reach.cfg`** lists `NeverGateStranded`. `make tla` then
  fails unless TLC reaches a stranded gate with the bug planted.

What the invariant pins, and what it leaves out. It catches a caller lost
before `PublishRecord`. web-ui.1 lost its caller after `PublishRecord` and
the push, before `publish.json` was written: in the model, `~atPublished`
with `~pubPending`. The model can't tell that state from the agent committing
after publishing (`NeverApprovalBlockedByNewCommit`), so no invariant can
forbid it. It is the same `CallerGone` step, at a later point, and the fix
removes both. With the bug planted, TLC reaches the earlier point, which is
enough to tell the bug from the fix.

### D7. The runner logs its shutdown

`serve` installs a handler per signal that logs
`runner shutting down on SIGTERM` (or `SIGINT`) at INFO, then sets `stop`.
After `Runner.run` returns or raises, a `finally` logs `runner stopped` at
INFO. A `RunnerError` is still printed by the CLI and exits 1, as today.

## Risks / Trade-offs

- **A short window where the human is refused.** Right after a submission,
  `refine approve` answers 409 for a few seconds. The message says why and
  when to try again.
- **`pr` lags in `get_task`.** An agent that reads `pr` right after
  submitting gets null on the first gate. No agent depends on it: the
  instructions tell it to stop.
- **Errors surface later.** A publish that fails no longer fails inside the
  tool call. It never did either: publishing fails open into `publish.json`,
  which `refine show` displays.
- **Tests wait.** Tests that asserted the publish right after a submission
  now wait for it (`wait_idle`) first.

## Migration

None. There is no new state on disk, and `publish.json` keeps its format.
Runs in a gate whose publish was lost before this change are re-published at
the next startup, as today.
