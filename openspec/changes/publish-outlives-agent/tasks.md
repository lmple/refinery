# Tasks

The phases follow AGENTS.md:
- **Group 1 (model):** written in the model phase, checked by `make tla`.
- **Group 2 (tests phase):** tests written failing, then frozen at the tests
  review gate.
- **Group 3 (implementation):** must not touch `spec/`, `openspec/specs/` or
  the frozen tests.

The work is committed before each submission into a review.

## 1. Model

- [x] 1.1 In `spec/Review.tla`, add `CONSTANT PublishInRequest`, the `caller`
      variable (in `vars` and `TypeOK`), `Reply`, `CallerGone`, `caller` in
      `Submit("review")` and `Crash`, and the invariant
      `PendingWhileUncommitted` (design D6). Leave the fairness as it is.
      Update the header comment. Verify: SANY parses it.
- [x] 1.2 Set `PublishInRequest = FALSE` in `Review.cfg`, `Review_big.cfg` and
      `Review_reach.cfg`. Add `PendingWhileUncommitted` to `Review.cfg` and
      `Review_big.cfg`. Add the witness `NeverPublishedAfterCallerGone` to
      `Review_reach.cfg`. Verify: `make tla` passes, with the witness
      violated.
- [x] 1.3 Add `spec/ReviewInRequest.tla` (`EXTENDS Review`,
      `NeverGateStranded`), `ReviewInRequest.cfg` (`PublishInRequest = TRUE`,
      with the checks D6 lists) and `ReviewInRequest_reach.cfg`
      (`NeverGateStranded`). Verify:
      - `make tla` passes;
      - TLC's counterexample for `NeverGateStranded` ends in `CallerGone`
        right after `Submit("review")`;
      - with `PendingWhileUncommitted` added to `ReviewInRequest.cfg` by
        hand, TLC reports it violated. Then remove it again.
- [x] 1.4 Run `make tla-big`. Verify: no violation.

## 2. Tests (written failing; frozen after the tests review gate)

- [x] 2.1 Write the skeleton, with new behaviour raising `NotImplementedError`:
      - `Workflow.schedule_publish(run_id)`;
      - `Workflow.publishing(run_id)`.

      Verify: `uv run pyright` is clean.
- [x] 2.2 Add a blocking fake `gh` to `tests/review/conftest.py`. It waits
      on a file the test creates to release it, so a publish can be held in
      flight on purpose. Keep the existing fake as the default.
- [x] 2.3 In `tests/review/test_publish.py`, write the review-publishing
      scenarios:
      - a cancelled request;
      - shutdown with a publish in flight, then a restart;
      - a restart after an interrupted publish (no `publish.json`);
      - two publishes in a row;
      - a failing piece that doesn't block the queue, with the traceback in
        the log (`caplog`).

      Verify: they fail for the stated reason.
- [x] 2.4 In `tests/factoryd/test_mcp_http.py`, write "Agent killed while
      publishing" over real streamable HTTP. The client closes its
      connection while `pr create` is blocked, and the test then releases
      `gh` and waits for `wait_idle`. Verify: it fails, with no
      `publish.json`, which is the bug as observed on web-ui.1.
- [x] 2.5 In `tests/factoryd/test_workflow.py`, write "Submitting does not
      wait for publishing" and "Escalating does not wait for publishing":
      the result arrives while `gh` is blocked, with `"publish": "started"`.
      Verify: they fail.
- [x] 2.6 In `tests/review/test_decisions.py`, write the "Decisions wait for
      publishing" scenarios: approval during and after publishing, HEAD
      unchanged since the previous gate, rejection and resolution, and
      cancel. Verify: they fail. Cancel may already pass; say so if it does.
- [x] 2.7 Write a hypothesis property in `tests/factoryd/test_scheduling.py`,
      mirroring D2 and `PendingWhileUncommitted`. It drives a `Workflow`
      queue with fake pieces of work, which may succeed, fail or raise, and
      with random schedule and release orders. The property:
      - every scheduled piece runs exactly once, in schedule order, never
        two at a time for one run;
      - `publishing(run)` is true exactly while a scheduled publish of that
        run has not ended.

      Verify: it fails.
- [x] 2.8 In `tests/runner/test_runner.py`, extend the SIGTERM scenario to
      capture the runner's stderr. It must show the shutting-down line
      naming `SIGTERM`, then the stopped line, and exit 0. Verify: it fails.
- [x] 2.9 Update the existing tests that read publishing state straight after
      a submission or escalation. `to_phase` in `tests/review/conftest.py`
      and the assertions in `test_publish.py`, `test_decisions.py`,
      `test_api.py` and `test_refine.py` first wait for `wait_idle`. Verify:
      every test that passed before still passes, against the skeleton.
- [x] 2.10 Run `uv run pytest -q`. Verify: every new test fails for the
      stated reason, all others pass, and nothing errors in collection.
      Commit, then submit for the tests review.

## 3. Implementation

- [x] 3.1 Rework the background work in `Workflow` (D1, D2):
      - `_schedule` queues per run and drops nothing;
      - unexpected exceptions are logged with the run id and traceback;
      - add `schedule_publish` and `publishing`;
      - `close()` cancels queued and running work.

      Verify: 2.3 (queue scenarios) and 2.7 pass.
- [x] 3.2 Make `submit_for_review`, `escalate`, `_gate` and `open` use
      `schedule_publish`, with no `await` between the transition and the
      schedule. Add `"publish": "started"` to both tools' results (D3). Update
      the module docstring. Verify: 2.3, 2.4 and 2.5 pass.
- [x] 3.3 Refuse `approve`, `reject` and `resolve` while publishing, with
      409. Leave `cancel` alone (D4). Verify: 2.6 passes.
- [x] 3.4 Log the runner's shutdown and stop in `serve` (D7). Verify: 2.8
      passes.
- [x] 3.5 Check the README and `docs/` for any statement that a submission
      returns after publishing. Update it if there is one; otherwise say so.
      None: the README doesn't mention publishing, and `docs/vision.md`
      already says `submit_for_review` returns at once.

## 4. Verify

- [x] 4.1 Verify: `make gate` is green, and `make tla-big` reports no
      violation.
- [ ] 4.2 End to end, by hand, in a scratch clone with a bare remote, a
      `gh` that sleeps 15 s on `pr create`, and a fake `claude` that calls
      `submit_for_review` from `model`. Run `refine start`, then
      `refinery runner`, and check that:
      - the runner kills the agent while `gh` sleeps;
      - `refine approve` is refused while `gh` sleeps;
      - after `gh` returns, `publish.json` has the PR and `refine approve`
        is accepted;
      - stopping the runner with SIGTERM logs both shutdown lines.
