# refinery

## Web UI

factoryd serves a browser UI at `http://127.0.0.1:8740/ui/` (`/` redirects
there; the host and port are `REFINERY_HOST` and `REFINERY_PORT`).

**Logging in.** Create a human token and paste it into the login form:

```sh
refinery token create --role human
```

factoryd keeps it in an `HttpOnly`, `SameSite=Strict` cookie scoped to `/ui`
and checks it on every request, exactly like `REFINE_TOKEN`. Agent and runner
tokens are refused. `refinery token revoke <id>` logs the browser out, and
open pages show a link back to the login.

**What it shows.**

- **Runs** (`/ui/`): the review queue ("waiting for you": reviews,
  escalations, stuck runs, stopped archives, oldest first), every run (newest
  first), and a form to start a run on a change from a configured root.
- **Run** (`/ui/runs/<id>`): phase, PR link, publishing error, published and
  frozen commits, worktree, last decision and note, latest gate, job (state,
  runner, last seen, attempts, log path), the last 20 progress messages and
  the event log.

Both pages update live over server-sent events: factoryd re-renders them
every `REFINERY_UI_POLL` seconds (default `1`) and sends a page only when it
changed. Streams end at once when factoryd shuts down, and the browser
reconnects when it is back.

**What it can do.** Every form works without JavaScript and calls the same
`Review` operations as `/api` and `refine`, with the same refusals: start,
approve (optional note), reject (note required), cancel (confirmation
required), resolve an escalation, retry a stuck run, retry an archive. Each
form carries the run's `seq` as the page showed it: if the run has changed
since, the action is refused with 409 and the page says to reload.

**What it can't do.** No diffs, spec deltas or TLA+ (follow the PR link), no
agent log contents (the page shows the log's path), no remote access: it is
plain HTTP for loopback. Requests with another `Host`, cross-site `Origin`,
a body over 64 KiB or a non-form body are refused before any handler runs.

The JavaScript is htmx and its SSE extension, vendored in `vendor/` and pinned
by `vendor/SHA256SUMS`; factoryd refuses to start if one is missing.
