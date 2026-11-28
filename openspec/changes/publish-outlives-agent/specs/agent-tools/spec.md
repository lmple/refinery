# Spec Delta

## ADDED Requirements

### Requirement: Tools do not wait for publishing
When `submit_for_review` or `escalate` moves the run into a review gate, the
call SHALL schedule the publish (see review-publishing) and return without
waiting for it. Its result SHALL then include `"publish": "started"`.

#### Scenario: Submitting does not wait for publishing
- **GIVEN** a run in `model`, and a `gh` that blocks on `pr create` until released
- **WHEN** the agent calls `submit_for_review()`
- **THEN** the call returns while `gh` is still blocked, with phase `spec_review` and `"publish": "started"`

#### Scenario: Escalating does not wait for publishing
- **GIVEN** a run in `impl`, and a `gh` that blocks until released
- **WHEN** the agent calls `escalate(bug="spec_bug", reason="scenario 2 contradicts D3")`
- **THEN** the call returns while `gh` is still blocked, with phase `escalated` and `"publish": "started"`

#### Scenario: No publish outside a gate
- **GIVEN** a run in `spec`
- **WHEN** the agent calls `submit_for_review()`
- **THEN** the run is in `model`, and the result has no `publish` key
