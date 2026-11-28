# Spec Delta

## ADDED Requirements

### Requirement: Publishing is factoryd's work
factoryd SHALL publish a gate in a background task of its own, never inside
the request or the task that moved the run into the gate. That covers
`submit_for_review` and `escalate` into a gate, `PassGate` into
`final_review`, and re-publishing at startup. Once a publish is scheduled,
only a factoryd shutdown SHALL stop it. The caller disconnecting, the
caller's request being cancelled, and the caller's process being killed
SHALL NOT stop it.

#### Scenario: Agent killed while publishing
- **GIVEN** run `demo.1` in `model`, and a `gh` that blocks on `pr create` until released
- **WHEN** the agent calls `submit_for_review` over MCP, its connection is closed while `pr create` is blocked, and `gh` is then released
- **THEN** `publish.json` has the PR URL and the published HEAD, and the run record committed for `spec_review` is on `origin`

#### Scenario: Cancelled request
- **GIVEN** run `demo.1` in `model`
- **WHEN** the `submit_for_review` call is cancelled at its first suspension after the run entered `spec_review`
- **THEN** the run is published for `spec_review` all the same

#### Scenario: Shutdown with a publish in flight
- **GIVEN** run `demo.1` in `spec_review` with its publish blocked in `gh`
- **WHEN** factoryd shuts down
- **THEN** shutdown does not wait for `gh`, and at the next startup `demo.1` is published for `spec_review`

### Requirement: Startup re-publishes gates
At startup, factoryd SHALL schedule a publish for every run in a review gate
(`spec_review`, `tests_review`, `final_review` or `escalated`), so that a
publish interrupted by a crash or a shutdown is finished.

#### Scenario: Restart after an interrupted publish
- **GIVEN** run `demo.1` in `spec_review` with no `publish.json`
- **WHEN** factoryd starts
- **THEN** `publish.json` has the PR URL and the published HEAD, and the branch is pushed

### Requirement: Background work for a run is queued
factoryd SHALL run the background work of a run (publishes and the archive
sequence) one piece at a time, in the order it was scheduled. Work scheduled
while earlier work for the same run is still running SHALL start after it
ends, whether that work succeeded, failed or raised. No scheduled work SHALL
be dropped. An exception other than a recorded publishing failure SHALL be
logged with the run id and its traceback.

#### Scenario: Two publishes in a row
- **GIVEN** a publish of `demo.1` blocked in `gh`
- **WHEN** factoryd schedules another publish of `demo.1`
- **THEN** the second publish starts only after the first has finished, and both have run

#### Scenario: A failing piece does not block the queue
- **GIVEN** a publish of `demo.1` that raises an unexpected error, and another publish scheduled behind it
- **WHEN** the first one raises
- **THEN** the error is logged with `demo.1` and its traceback, and the second publish runs

### Requirement: Decisions wait for publishing
While a run has a publish scheduled or running, factoryd SHALL refuse
`approve`, `reject` and `resolve` for it with 409. The message SHALL say that
publishing is in progress, and the run SHALL be unchanged. `cancel` SHALL NOT
be refused for publishing.

#### Scenario: Approval during publishing
- **GIVEN** run `demo.1` in `spec_review` with its publish blocked in `gh`
- **WHEN** the human approves it
- **THEN** the request is refused with 409, saying publishing is in progress, and the run is still in `spec_review`

#### Scenario: Approval after publishing
- **GIVEN** the approval above was refused
- **WHEN** the publish finishes and the human approves again
- **THEN** the run is in `tests`, with `ApproveSpec`

#### Scenario: Approval with HEAD unchanged since the previous gate
- **GIVEN** run `demo.1` rejected at `spec_review` and resubmitted with no new commit, its new publish blocked before committing the record
- **WHEN** the human approves it
- **THEN** the request is refused with 409, saying publishing is in progress

#### Scenario: Rejection and resolution during publishing
- **GIVEN** run `demo.1` in a gate with its publish blocked in `gh`
- **WHEN** the human rejects it with a note, or resolves its escalation
- **THEN** each request is refused with 409, and the run is unchanged

#### Scenario: Cancel during publishing
- **GIVEN** run `demo.1` in `spec_review` with its publish blocked in `gh`
- **WHEN** the human cancels it
- **THEN** the run is `cancelled`
