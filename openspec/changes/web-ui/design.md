# Design: web-ui

## Context

Every human operation already exists in `Review`: `runs`, `queue`, `show`,
`start`, `approve`, `reject`, `cancel`, `resolve`, `retry_archive` and
`retry`. `/api` and `refine` are thin clients of it. factoryd is a Starlette
app that mounts `/api/runner`, `/api` and the MCP app at `/`. uvicorn serves
it with a bounded graceful shutdown (factoryd-server). The run's events are
in `RunStore.events`, its progress in `progress.jsonl`, its job view in
`Jobs.view`. See proposal.md for the motivation and `specs/` for the
requirements.

## Goals / Non-Goals

**Goals:**
- **See every run and your queue at a glance, live,** without polling `refine`.
- **Act from the browser:** start, approve, reject, cancel, resolve, retry and
  retry-archive, with the same refusals as `refine`.
- **No new way in.** The browser authenticates with a human token and goes
  through `Review`, so enforcement stays in the server (vision, goal 5).
- **Safe to show agent-written text.** Notes, reasons and progress come from
  agents and are untrusted.
- **No new Python dependency, no npm build, no JavaScript of our own.**

**Non-Goals:**
- **Diffs, spec deltas and TLA+ in the browser.** The PR stays where you read
  them. The page links to it.
- **Rendered state graphs** (Mermaid, Cytoscape.js, Graphviz), charts
  (Observable Plot) and editing (CodeMirror). They're later changes.
- **The agent's log.** It lives in the runner's directory. The page shows its
  path, as `refine status` does.
- **New API routes or `refine` commands.** The UI calls `Review` in-process.
- **Remote access.** factoryd still listens on loopback by default. The UI
  has no TLS and no accounts.

## Approaches

Three choices shaped this change. They were settled without asking, so
check them at the review gate.

1. **How the browser authenticates.**
   - **The human token in an `HttpOnly` cookie (chosen).** It's stateless and
     survives a factoryd restart. Revoking the token logs the browser out,
     and authentication is the existing `Workflow.authenticate`.
   - **A server-side session table.** That's new state, and it is lost or
     must be persisted. It also needs its own revocation, a second path to
     enforce.
2. **How HTML is produced.**
   - **A small typed builder over `html.escape` (chosen).** Text is escaped
     by construction, pyright checks every view, and there's no dependency.
   - **Jinja2.** It's boring and autoescapes, but it is a new dependency and
     templates are untyped, so pyright strict can't see a typo in a template
     variable.
3. **How live updates know something changed.**
   - **Level-triggered re-render (chosen).** Each stream re-renders its
     region every poll interval and sends it only if it changed. It can't
     miss a write path (run events, jobs, progress, publishing, gates), the
     same way the job state is a fold (agent-jobs).
   - **Change notifications from every writer.** This means a hook in
     `RunStore`, `Jobs`, progress and publishing, and one forgotten hook is a
     silently stale page.

## Decisions

### D1. Routes

The web app is a Starlette app mounted at `/ui`, before the MCP mount at
`/`. `GET /` redirects (307) to `/ui/`.

| Route | Does |
|---|---|
| `GET /ui/login` | login form |
| `POST /ui/login` | field `token`: sets the cookie, 303 to `/ui/` |
| `POST /ui/logout` | clears the cookie, 303 to `/ui/login` |
| `GET /ui/` | runs page |
| `GET /ui/stream` | SSE: the runs page's live region |
| `POST /ui/runs` | fields `change`, `root`: start, 303 to the run page |
| `GET /ui/runs/{id}` | run page |
| `GET /ui/runs/{id}/stream` | SSE: the run page's live region |
| `POST /ui/runs/{id}/{action}` | `approve`, `reject`, `cancel`, `resolve`, `retry`, `retry-archive`: 303 to the run page |
| `GET /ui/static/{file}` | our CSS (from the package) |
| `GET /ui/vendor/{file}` | vendored JS (from `vendor/`) |

Static and vendor files need no login: they are public code.

### D2. Authentication

- **Login.** `POST /ui/login` authenticates the token with
  `Workflow.authenticate`. The outcomes:
  - a human token sets the cookie `refinery_token` (`HttpOnly`,
    `SameSite=Strict`, `Path=/ui`, no `Max-Age`) and redirects to `/ui/`;
  - an unknown or revoked token re-renders the form with 401;
  - an agent or runner token re-renders it with 403 ("this UI is for
    humans").
- **Every other `/ui` request** (except static, vendor and login) reads the
  cookie and authenticates it the same way, on every request. When it fails:
  - a page answers 303 to `/ui/login`;
  - a stream or POST answers 401 (a stream can't follow a redirect usefully);
  - a valid non-human token in the cookie answers 403.
- **`Secure` is not set.** factoryd serves plain HTTP on loopback.
- **The trade-off.** The token sits in the browser's cookie store, as it sits
  in your shell's `REFINE_TOKEN`. `HttpOnly` keeps it from scripts.

### D3. Browser hardening

These are checks in one middleware, in this order, on every `/ui` request:

1. **Host.** The `Host` header must be one of `<config.host>`, `localhost`,
   `127.0.0.1` or `[::1]`, with `config.port`. Anything else gets 400. A
   rebound DNS name pointing at 127.0.0.1 is refused before any handler runs.
2. **Origin, on POST.** The `Origin` header must equal `http://<Host>`. A
   missing or different `Origin` gets 403, and nothing runs. Together with
   `SameSite=Strict`, this stops cross-site form posts.
3. **Body size, on POST.** At most 64 KiB, else 413. The body is
   `application/x-www-form-urlencoded`, parsed with `urllib.parse.parse_qs`.
   Any other content type gets 415.

**Response headers,** on every `/ui` response:
- `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src
  'self'; img-src 'self'; connect-src 'self'; form-action 'self';
  frame-ancestors 'none'; base-uri 'none'`;
- `X-Content-Type-Options: nosniff`;
- `Referrer-Policy: same-origin`;
- `Cache-Control: no-store` (pages and streams; static files may be cached).

htmx is configured through a `<meta name="htmx-config">` tag, with
`includeIndicatorStyles: false` (it would inject a `<style>` the CSP blocks)
and `allowEval: false`. No `hx-on` attributes are used.

### D4. HTML builder (`refinery.web.html`)

- **`Html`** is a frozen dataclass wrapping a string that is already safe.
  Only the builder makes one.
- **`el(tag, attrs, *children)`.** Children are `Html` or `str`, and a `str`
  is escaped with `html.escape(quote=True)`. Attribute values are always
  escaped and quoted. Attribute names and tags are checked against
  `[a-z][a-z0-9-]*`, so a bad name raises rather than renders.
- **`page(title, body)`** is the layout: doctype, CSS link, vendored scripts,
  htmx config, header with logout.
- **`href` values** are built only by `url_for`-style helpers from run ids,
  plus the PR URL. A PR URL that isn't `https://` is rendered as text, not a
  link, which shuts out `javascript:` URLs.

The views (`refinery.web.views`) are pure functions from the JSON `Review`
returns to `Html`. No I/O is done there, so they are unit-tested directly.

### D5. Pages and live regions

**Runs page.** It has a live region with two tables:
- **Waiting for you:** `Review.queue()`, with run, change, phase, why
  (review, escalated, stuck, archive stopped) and the time waited;
- **All runs:** `Review.runs()`, with run, change, phase, job state and
  updated.

Below the region sits the start form: a `change` text input, and a `root`
select of `config.roots` (preselected when there's only one).

**Run page.** The live region shows:
- **the run:** phase, finished, PR link, publish error, published commit,
  worktree, frozen commits;
- **the last decision:** action, note, at;
- **the latest gate result;**
- **the job;**
- **the last 20 progress messages;**
- **the event log:** seq, at, action, from → to, actor, and the note, reason,
  bug, gate and commit when present.

The forms sit outside the region (D6).

**`Review.history(run_id)`** returns `{events: [...], progress: [...]}`.
Events are `RunStore.events` as JSON in `seq` order, and progress is the last
20 entries of `read_progress`. An unknown run raises `ReviewError(404)`.

A `seq` and a `phase` in each live region tell the page what it shows (D6).

### D6. Actions

**Which forms show.** `actions_for(view) -> tuple[Action, ...]`, a pure
function over the `show` view:

| Condition | Forms |
|---|---|
| phase `spec_review`, `tests_review`, `final_review` | approve (note optional), reject (note required) |
| phase `escalated` | resolve (radio: spec, tests, impl), with the escalation's bug and reason shown |
| job `stuck` | retry |
| phase `archive` and waiting for the human, or `archived` with an unfinished archive | retry-archive |
| any phase not terminal | cancel (checkbox `confirm` required) |
| terminal | none |

**Stale pages.** Every action form carries a hidden `seq`, the run's `seq`
when the page was rendered. The handler compares it with the run's current
`seq` before calling `Review`, and on a mismatch answers 409, "the run
changed since this page was loaded", without acting. At a review gate only
the human moves the run, so this check-then-act has no race with agents. Two
browser tabs acting at once on one run is the only race left, and the second
action is then refused by `Review` itself or acts on the new state. That's
acceptable for one operator.

**Live region and stale forms.** When the live region's `seq` no longer
matches the page's forms, the region shows a "this run has changed: reload to
act on it" banner. The forms are not swapped: that would discard a note being
typed.

**Results:**
- **success:** 303 to the run page (post/redirect/get);
- **a `ReviewError`:** the run page is re-rendered with an error banner
  carrying the error message, with the error's status (404, 409 or 422);
- **a missing field** (reject without a note, cancel without `confirm`):
  422, with a banner.

**Start form.** `POST /ui/runs` calls `Review.start(principal, change,
root)`. A `root` that isn't a configured root is refused by `start_workflow`
(409). On success it redirects to `/ui/runs/<run-id>`. On a refusal, the runs
page is re-rendered with a banner and the error's status.

### D7. Live streams (`refinery.web.live`)

`stream(render, poll_s, closing) -> StreamingResponse` with media type
`text/event-stream`:

1. Render the region and send it as `event: view`, with each line of HTML as
   its own `data:` line. The first message is always sent, so a reconnecting
   browser is up to date at once.
2. Every `poll_s` seconds (`REFINERY_UI_POLL`, default 1), render again.
   Send only if the HTML differs from the last one sent.
3. Every 15 s with nothing sent, send a `: keep-alive` comment. A failed write
   ends the stream.
4. Re-authenticate the cookie before each render. A revoked token ends the
   stream with `event: logout`, and the page links to the login.
5. End the stream when the client disconnects or when `closing` is set.

The browser side is `hx-ext="sse" sse-connect="<stream url>"
sse-swap="view"` on the region. The extension reconnects with backoff after
a restart.

### D8. Shutdown

uvicorn's graceful shutdown waits for open requests and only then runs the
lifespan shutdown. An open stream would therefore hold every shutdown for
the whole timeout, and be logged as cut off. So the streams watch a
`closing` event of their own:
- **Who sets it:** `refinery serve` sets it when uvicorn starts to exit, by
  wrapping `Server.handle_exit`, which uvicorn calls on SIGINT and SIGTERM.
- **What the streams do:** each one checks it at least every 100 ms and
  returns, so its response completes normally.
- **Tests:** `create_app` exposes it as `app.state.closing`, so tests can set
  it.

### D9. Vendored assets

`vendor/` at the repository root (AGENTS.md layout) holds:
- `htmx.min.js` (htmx 2.x) and `sse.js` (htmx-ext-sse 2.x), at the latest
  2.x releases when implemented, from their npm packages;
- `README.md`, with each file's version, source URL and licence (both 0BSD);
- `SHA256SUMS`.

factoryd finds `vendor/` relative to the source checkout, since it always
runs from one (`uv run`). If a file in `SHA256SUMS` is missing at startup,
`create_app` fails, naming it. A test checks every file against `SHA256SUMS`,
so a changed vendored file fails the gate.

Our own CSS is `src/refinery/web/static/refinery.css`: small, light and dark
via `prefers-color-scheme`. Phases are shown as text badges, never by colour
alone.

### D10. Model

No TLA+ change is expected. The UI adds no transition, event, role or
lock. It calls the existing `Review` operations, whose guards
`spec/Review.tla` and `spec/Run.tla` already model, and its one new guard
(the `seq` match) only refuses. In the model phase, the plan is to submit
with `skip_model_reason` saying so. Reject at the spec gate if you want the
stale-page guard modelled.

## Risks / Trade-offs

- **[A token in a cookie]** → `HttpOnly`, `SameSite=Strict`, `Path=/ui`,
  loopback only, and it ends when you revoke the token.
- **[Agent-written text in a browser]** → It's escaped by construction (D4),
  under a CSP with no inline script, and a hypothesis property checks that
  no text input renders as markup.
- **[Polling per open stream]** → For one operator that's a few streams,
  each rendering from the in-memory index plus a few small files every
  second. `REFINERY_UI_POLL` can slow it.
- **[`vendor/` outside the package]** → A wheel install wouldn't find it.
  factoryd runs from the checkout, and startup fails loudly if it's missing.
- **[htmx SSE extension behaviour changes between versions]** → The versions
  are pinned by sha256. The stream format is tested on the server side, and
  the browser side is checked by hand in the verify task.

## Open Questions

- Should `/api` gain `GET /api/runs/{id}/history`, so that the Emacs client
  can read the same history? It's left out, since no client needs it yet.
