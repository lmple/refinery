# Spec Delta

## ADDED Requirements

### Requirement: The web UI is served
factoryd SHALL serve the web UI at `/ui/` (see web-ui), alongside the MCP
endpoint at `/mcp`, the human API at `/api` and the runner API at
`/api/runner`. `GET /` SHALL redirect to `/ui/`.

#### Scenario: The root redirects to the UI
- **WHEN** a client GETs `/`
- **THEN** the response is a redirect to `/ui/`, and `/mcp` still serves MCP

### Requirement: UI poll interval
The interval at which UI streams re-render SHALL be read from
`REFINERY_UI_POLL`, in seconds, and SHALL default to 1 second.

#### Scenario: Setting the UI poll interval
- **WHEN** `REFINERY_UI_POLL` is `0.2`
- **THEN** UI streams re-render every 0.2 seconds, and with the variable unset every second
