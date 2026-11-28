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

Direction (the agent refines it in spec and design):

- **Publishing is factoryd's work, not the request's.** `submit_for_review`
  and `escalate` schedule the publish as a factoryd background task (like
  `_gate` and the archive sequence) and return. The caller disconnecting, or
  being killed, cannot cancel it. A publish still in flight at shutdown is
  left to startup `Recover`, as today.
- **Model.** Review.tla gains an interruption of publishing that is not a
  crash (the caller goes away). `GatesGetPublished` must hold with it, and
  the planted bug (publish inside the request) must violate it.
- **Runner.** `refinery runner` logs when it starts shutting down, and why
  (signal). On 2026-11-28 a runner stopped silently and looked like a crash.

## Impact

To be completed by the spec phase.
