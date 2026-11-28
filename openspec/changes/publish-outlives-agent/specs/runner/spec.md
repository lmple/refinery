# Spec Delta

## MODIFIED Requirements

### Requirement: Runner shutdown
On SIGINT or SIGTERM, the runner SHALL:
1. log, at INFO, that it is shutting down, naming the signal;
2. cancel every running agent;
3. delete their MCP config files;
4. send `release` for each job, best effort;
5. log, at INFO, that it has stopped;
6. exit.

The runner SHALL also log that it has stopped when it ends because of an
error, before the error is reported.

#### Scenario: Shutdown with a running agent
- **GIVEN** a running agent for job `demo.1.j1`
- **WHEN** the runner gets SIGTERM
- **THEN** the agent's group is gone, the job log has `Release` with reason `runner_shutdown`, and `demo.1` is not stuck

#### Scenario: Shutdown is logged
- **GIVEN** a running runner
- **WHEN** it gets SIGTERM
- **THEN** its log has a line saying it is shutting down on `SIGTERM`, followed by a line saying it has stopped, and it exits 0
