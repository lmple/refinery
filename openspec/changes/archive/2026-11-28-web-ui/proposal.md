# Proposal: web-ui

## Why

The MVP is done: `refine start`, a runner and the review gates carry a change
from start to merged PR. But seeing what the factory is doing still means
running `refine runs` and `refine status <run>` over and over, and nothing
tells you when a run reaches your queue. Vision goal 4 ("one place to see
every run") has a CLI answer but no live one. docs/vision.md puts the web UI
first after the MVP: the run list, live events (SSE), the review queue, and
starting and cancelling runs from the browser.

## What Changes

- **factoryd serves a web UI at `/ui/`.** It is server-rendered HTML, with
  htmx and its SSE extension vendored under `vendor/`. There is no npm build
  and no JavaScript of our own. `GET /` redirects to `/ui/`.
- **Pages:**
  - **Runs** (`/ui/`): the review queue first ("waiting for you", oldest
    first, with stuck runs and stopped archives), then every run, newest
    first. It also has the start form (change, and a root picked from the
    configured roots).
  - **Run** (`/ui/runs/{id}`): phase, PR link, published commit, worktree,
    frozen commits, last decision and note, latest gate result, job (state,
    runner, last seen, attempts, log path), recent progress messages and the
    run's event log.
- **Live updates.** Each page has a live region fed by a server-sent event
  stream. factoryd re-renders the region every second (`REFINERY_UI_POLL`)
  and sends it only when it differs from the last one sent. Streams end
  promptly at shutdown, so they never hold it up.
- **Actions** are plain HTML forms that work without JavaScript: approve
  (optional note), reject (note required), cancel (with confirmation),
  resolve an escalation, retry a stuck run, retry an archive. They call the
  same `Review` operations as `/api` and `refine`. Each form carries the run's
  `seq` as the page showed it, and an action on a run that has changed since
  then is refused with 409. You can't approve something you haven't seen.
- **Login.** You paste a human token once. factoryd checks it and keeps it in
  an `HttpOnly`, `SameSite=Strict` cookie scoped to `/ui`, and every request
  is authenticated with it, exactly like a bearer token. Agent and runner
  tokens are refused, and revoking the token logs the browser out.
- **Browser hardening:**
  - a Host allow-list (against DNS rebinding);
  - an `Origin` check on every POST (against CSRF);
  - a strict Content-Security-Policy with no inline script or style;
  - HTML built by a small typed builder that escapes all text, since notes,
    reasons and progress messages are agent-written.
- **`Review.history(run_id)`** returns the run's events and recent progress,
  for the run page.

## Capabilities

### New Capabilities

- `web-ui`: the browser UI served by factoryd. It covers authentication and
  browser hardening, the runs and run pages, actions, live updates, vendored
  assets and escaping.

### Modified Capabilities

- `factoryd-server`: two added requirements, one serving `/ui` (with `/`
  redirecting there), one for the `REFINERY_UI_POLL` option. Ending the
  streams at shutdown is a `web-ui` requirement.

## Impact

- **New:**
  - `src/refinery/web/`: `html.py` (escaping builder), `views.py` (pure
    render functions and the phase → actions table), `auth.py` (cookie
    login, Host and Origin checks, security headers), `live.py` (the SSE
    stream), `app.py` (routes);
  - `src/refinery/web/static/refinery.css`;
  - `vendor/` with `htmx.min.js`, `sse.js`, `README.md` (versions, sources,
    licences) and `SHA256SUMS`.
- **Changed:**
  - `factoryd/app.py` (mount `/ui`, redirect `/`);
  - `factoryd/cli.py` (signal the start of shutdown to the streams);
  - `factoryd/config.py` (`ui_poll_s`);
  - `review/service.py` (`history`);
  - `README.md` (a Web UI section).
- **Dependencies:** none new. HTML is built with the stdlib (`html.escape`),
  SSE with Starlette's `StreamingResponse`, and forms are parsed with
  `urllib.parse` rather than `python-multipart`, which is only a transitive
  dependency of `mcp`. The vendored htmx files are pinned by sha256, and a
  test checks them.
- **Run lifecycle:** unchanged. The UI is one more client of `Review`, and
  adds no transition, event or role.
