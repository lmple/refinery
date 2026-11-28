# Proposal: publish-outlives-agent

> Seeded by the human with the bug report below. The spec-phase agent
> completes this proposal (What Changes, Impact) and writes the design,
> tasks and spec deltas, as AGENTS.md describes.

## Why

On 2026-11-28, run `web-ui.1` reached `spec_review` with a pushed branch and
a draft PR, but no publish state: `<data>/runs/web-ui.1/publish.json` was
never written. `refine approve` would have been refused ("HEAD … is not the
commit published for this gate (nothing)"). Restarting factoryd repaired it,
because startup re-publishes every run in a review gate (Review.tla
`Recover`).

**What happened, from the logs:**

1. 20:50:52: the agent called `submit_for_review` (`SkipModel`), and the run
   moved to `spec_review`.
2. Still inside that tool call, `Workflow.submit_for_review` awaited
   `self.publish(...)` (`src/refinery/factoryd/workflow.py`). That commits the
   record, pushes, then `gh pr view` / `gh pr create`.
3. 20:50:58: the runner's poll saw a non-agent phase and answered
   `stop: it is not the agent's turn (spec_review)`. The runner killed the
   agent at 20:50:59, as `agent-jobs` / runner D6 require.
4. The agent's MCP connection closed with the tool call unanswered. The agent
   log shows "connection closed before the tool call was answered". That
   cancelled the request's handler, and with it `publish()`, after the PR was
   created but before `write_state`. `publish()` handles `GitError`, not
   cancellation.

`escalate` publishes the same way. The gate task (`Workflow._gate`) already
publishes in the background and is not affected.

**Why the model missed it.** `spec/Review.tla` lets publishing be
interrupted only by `Crash`, and then repaired by `Recover` at startup. So
`GatesGetPublished` holds there. In the implementation, a cancelled request
also interrupts publishing, with no restart to follow. The pending publish is
then never finished. `spec/Runner.tla` treats the agent's `Progress` as
atomic, so a kill during the agent's own call was never considered.

**Classification:** a code bug, with a model gap that let it through. It
became reachable with the runner, which kills agents as soon as the run
leaves their turn. It will recur at roughly every gate an agent submits into:
the poll interval is 10 s, and a publish takes a few seconds.

## What Changes

- **Publishing is factoryd's work, not the request's.**
  - Every publish goes through one factoryd background task per run. That
    covers `submit_for_review` and `escalate` into a gate, `PassGate` into
    `final_review`, and startup `Recover`.
  - The tool call schedules the publish and returns, with
    `"publish": "started"` in its result. The caller disconnecting, or being
    killed, cannot cancel it.
  - A publish still in flight at shutdown is cancelled and left to startup
    `Recover`, as today.
- **Publishes never get lost.** If a run already has a publish in flight,
  the next one queues behind it and runs after it. Today, `_schedule` would
  silently drop it.
  The archive sequence shares that queue (design D2).
- **Decisions wait for publishing.** `approve`, `reject` and `resolve` are
  refused with 409 while the run has a publish in flight. `Review.tla`
  already requires this (`CanApprove` and `Reject` need `~pubPending`), but
  the implementation never enforced it: an approval could race a publish
  whenever HEAD had not moved since the last gate. `cancel` is still always
  allowed.
- **Model.**
  - `spec/Review.tla` models the caller of a publishing tool going away
    while the publish is in flight, which is not a crash.
  - A constant selects where publishing runs: in factoryd (the fix) or
    inside the request (the bug).
  - A new safety invariant says that while factoryd is up, a gate whose
    record is uncommitted always has its publish pending.
  - A variant module checked with the bug planted must reach a gate left
    stranded, through `make tla`'s existing reachability machinery.
- **Runner.** `refinery runner` logs when it starts shutting down, with the
  signal that caused it, and logs again when it has stopped. On 2026-11-28 a
  runner stopped silently and looked like a crash.

## Impact

- **Specs:**
  - `review-publishing`: publishing in the background, startup
    re-publishing, queued publishes, and decisions waiting for publishing.
  - `agent-tools`: `submit_for_review` and `escalate` return before
    publishing finishes.
  - `runner`: the shutdown is logged.
- **TLA+:**
  - `spec/Review.tla`, `Review.cfg`, `Review_big.cfg` and
    `Review_reach.cfg` get the caller going away, the `PublishInRequest`
    constant, the new invariant and a witness.
  - New `spec/ReviewInRequest.tla`, `.cfg` and `_reach.cfg` hold the
    planted-bug variant.
  - `spec/Runner.tla` is unchanged (design D5).
- **Code:**
  - `src/refinery/factoryd/workflow.py`: schedule publishes, queue them, and
    add `publishing(run_id)`.
  - `src/refinery/review/service.py`: refuse decisions while publishing.
  - `src/refinery/runner/loop.py`: log the shutdown.
- **Tests:** `tests/factoryd/` and `tests/review/` (submit with a slow or
  cancelled caller, queued publishes, refused decisions), and
  `tests/runner/` (the shutdown log).
- **Behaviour visible to users:**
  - Right after `submit_for_review`, `get_task`'s `pr` and `refine show`'s
    `published` can lag by a few seconds.
  - A decision made in that window is refused with a message saying
    publishing is in progress.
- **Not affected:**
  - Event names and trace validation: no new events.
  - The runner API and the job model.
  - The README, which documents neither publishing nor the runner.
- **Dependencies:** none added.
