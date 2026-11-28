# web-ui Specification

## Purpose

TBD - created by archiving change web-ui. Update Purpose after archive.

## Requirements

### Requirement: Logging in with a human token
factoryd SHALL serve a login form at `/ui/login`. A `POST /ui/login` with a
valid human token SHALL set the cookie `refinery_token` to that token, with
`HttpOnly`, `SameSite=Strict` and `Path=/ui`, and redirect (303) to `/ui/`.
An unknown or revoked token SHALL get 401, and an agent or runner token
SHALL get 403, both without setting a cookie. `POST /ui/logout` SHALL clear
the cookie.

#### Scenario: Log in
- **GIVEN** a human token
- **WHEN** it is posted to `/ui/login`
- **THEN** the response is 303 to `/ui/`, and sets `refinery_token` with `HttpOnly`, `SameSite=Strict` and `Path=/ui`

#### Scenario: Agent token at login
- **GIVEN** the agent token of a claimed job
- **WHEN** it is posted to `/ui/login`
- **THEN** the response is 403 and sets no cookie

#### Scenario: Unknown token at login
- **WHEN** `rft_h_00000000_bogus` is posted to `/ui/login`
- **THEN** the response is 401 and sets no cookie

### Requirement: Every UI request is authenticated
Every `/ui` request other than the login form, static files and vendored
files SHALL authenticate its `refinery_token` cookie as a human token,
anew on each request. Without a valid human token:
- a page SHALL redirect (303) to `/ui/login`;
- a stream or a POST SHALL get 401 and change nothing;
- a valid agent or runner token SHALL get 403 and change nothing.

#### Scenario: No cookie
- **WHEN** a browser without the cookie GETs `/ui/`
- **THEN** the response is 303 to `/ui/login`

#### Scenario: Revoked token logs out
- **GIVEN** a browser logged in with a human token
- **WHEN** the token is revoked with `refinery token revoke`
- **THEN** its next GET of `/ui/` is 303 to `/ui/login`, and its next POST to `/ui/runs/demo.1/cancel` is 401 and `demo.1` is unchanged

#### Scenario: Runner token in the cookie
- **GIVEN** a cookie holding a runner token
- **WHEN** it POSTs to `/ui/runs/demo.1/cancel`
- **THEN** the response is 403 and `demo.1` is unchanged

### Requirement: Requests are checked before any handler
A `/ui` request SHALL be refused before any handler runs:
- with 400, when its `Host` header is not the configured host, `localhost`,
  `127.0.0.1` or `[::1]` with the configured port;
- with 403, for a POST whose `Origin` header is missing or is not
  `http://<Host>`;
- with 413, for a POST body over 64 KiB;
- with 415, for a POST body that is not `application/x-www-form-urlencoded`.

#### Scenario: Cross-site form post
- **GIVEN** a logged-in browser
- **WHEN** a POST to `/ui/runs/demo.1/cancel` arrives with `Origin: http://evil.example`
- **THEN** the response is 403 and `demo.1` is unchanged

#### Scenario: Rebound host name
- **WHEN** a request to `/ui/` arrives with `Host: evil.example:8740`
- **THEN** the response is 400

### Requirement: Security headers
Every `/ui` response SHALL carry a `Content-Security-Policy` allowing only
same-origin scripts, styles, images and connections, with no inline script
or style, no framing, `base-uri 'none'` and `form-action 'self'`. It SHALL
also carry `X-Content-Type-Options: nosniff`. Pages and streams SHALL carry
`Cache-Control: no-store`.

#### Scenario: Security headers
- **WHEN** a logged-in browser GETs `/ui/`
- **THEN** the response has a `Content-Security-Policy` with `script-src 'self'` and no `unsafe-inline`, `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`

### Requirement: Untrusted text is escaped
Every text the UI renders SHALL be HTML-escaped: notes, reasons, progress
messages, change names, gate output, paths and error messages. No text
SHALL become an element, an attribute or a script. A PR URL SHALL be
rendered as a link only if it starts with `https://`, and as text otherwise.

#### Scenario: A progress message with markup
- **GIVEN** run `demo.1` with the progress message `<script>alert(1)</script>`
- **WHEN** a logged-in browser GETs `/ui/runs/demo.1`
- **THEN** the page shows that text literally and contains no `script` element other than the vendored ones

#### Scenario: Any text renders as text
- **GIVEN** any string
- **WHEN** it is rendered as an element's text and as an attribute's value
- **THEN** parsing the HTML yields exactly that string as text or value, and no other element or attribute

#### Scenario: A javascript PR URL
- **GIVEN** a run whose PR URL is `javascript:alert(1)`
- **WHEN** its page is rendered
- **THEN** the URL is shown as text and there is no link to it

### Requirement: The runs page
`GET /ui/` SHALL show, in this order:
- the review queue, as `Review.queue()` gives it, oldest first, with each
  run's id, change, phase, why it waits (review, escalated, stuck, archive
  stopped) and how long;
- every run, newest first, with its id, change, phase, job state and last
  update;
- a start form with a `change` field and a `root` chosen from the configured
  roots.

Each run id SHALL link to its run page.

#### Scenario: Queue and runs
- **GIVEN** run `a.1` in `spec_review`, run `b.1` in `impl` whose job is stuck, and run `c.1` in `tests`
- **WHEN** a logged-in browser GETs `/ui/`
- **THEN** the queue lists `a.1` (review) and `b.1` (stuck) and not `c.1`, and the runs table lists all three, each linking to `/ui/runs/<id>`

#### Scenario: Start from the browser
- **GIVEN** configured root `/src/repo`
- **WHEN** a logged-in browser posts `change=demo` and `root=/src/repo` to `/ui/runs`
- **THEN** the response is 303 to `/ui/runs/demo.1`, and `demo.1` is in `spec` with worktree `/src/repo.worktrees/demo`

#### Scenario: Refused start
- **GIVEN** change `demo` with an unfinished run
- **WHEN** a logged-in browser posts `change=demo` to `/ui/runs`
- **THEN** the response is 409, showing the runs page with the refusal's message, and no run is created

### Requirement: The run page
`GET /ui/runs/{id}` SHALL show the run's phase, PR, publishing error,
published commit, worktree, frozen commits, last decision with its note,
latest gate result and job (state, runner, runner's last-seen time,
attempts, log path). It SHALL also show its last 20 progress messages and
its event log in `seq` order, with each event's action, phases, actor and
any note, reason, bug, gate and commit. An unknown run SHALL get 404.

#### Scenario: A rejected run
- **GIVEN** run `demo.1` whose spec was rejected with the note `split D3`, now in `spec` with job `demo.1.j2` running on runner `x`
- **WHEN** a logged-in browser GETs `/ui/runs/demo.1`
- **THEN** the page shows phase `spec`, the last decision `RejectSpec` with `split D3`, the job `running` on `x`, and the events `StartRun`, `CompleteSpec`, `CompleteModel`, `RejectSpec` in that order

#### Scenario: Unknown run page
- **WHEN** a logged-in browser GETs `/ui/runs/nope.1`
- **THEN** the response is 404, naming `nope.1`

### Requirement: Actions follow the phase
The run page SHALL offer exactly the actions its state allows:
- approve and reject in `spec_review`, `tests_review` and `final_review`;
- resolve to `spec`, `tests` or `impl` in `escalated`, showing the
  escalation's bug and reason;
- retry when the job is stuck;
- retry-archive when an archive is stopped;
- cancel in any phase that is not terminal;
- nothing in `archived` or `cancelled`.

#### Scenario: Forms in a review
- **GIVEN** run `demo.1` in `tests_review`
- **WHEN** its page is rendered
- **THEN** it has approve, reject and cancel forms and no resolve, retry or retry-archive form

#### Scenario: No forms when finished
- **GIVEN** run `demo.1` in `archived` with its archive finished
- **WHEN** its page is rendered
- **THEN** it has no action form

### Requirement: Actions go through Review
Each action SHALL be a form POSTed to `/ui/runs/{id}/{action}` that works
without JavaScript, calling the same `Review` operation as `/api`. On
success the response SHALL be 303 to the run page. A refusal SHALL
re-render the run page with the refusal's message, with the status `/api`
would answer (404, 409 or 422), and change nothing. A reject SHALL need a
non-blank note, and a cancel a `confirm` field, else 422.

#### Scenario: Approve from the browser
- **GIVEN** run `demo.1` in `spec_review`, its published commit the worktree's clean `HEAD`
- **WHEN** a logged-in browser posts its approve form
- **THEN** the response is 303 to `/ui/runs/demo.1`, and `demo.1` is in `tests` with the spec commit recorded

#### Scenario: Approval refused with unreviewed commits
- **GIVEN** run `demo.1` in `spec_review` with a commit after the published one
- **WHEN** a logged-in browser posts its approve form
- **THEN** the response is 409 with the run page saying `HEAD` is not the published commit, and `demo.1` is still in `spec_review`

#### Scenario: Reject without a note
- **GIVEN** run `demo.1` in `spec_review`
- **WHEN** its reject form is posted with a blank note
- **THEN** the response is 422 and `demo.1` is still in `spec_review`

#### Scenario: Cancel needs confirmation
- **GIVEN** run `demo.1` in `impl`
- **WHEN** its cancel form is posted without `confirm`
- **THEN** the response is 422 and `demo.1` is still in `impl`

### Requirement: Actions are of the state the page showed
Every action form SHALL carry the run's `seq` as rendered. An action whose
`seq` differs from the run's current `seq` SHALL be refused with 409, saying
the run changed since the page was loaded, before any `Review` operation
runs.

#### Scenario: Approving a stale page
- **GIVEN** a run page for `demo.1` in `spec_review` rendered at seq 3, after which `demo.1` was rejected, resubmitted and is in `spec_review` again at seq 6
- **WHEN** the stale page's approve form is posted with seq 3
- **THEN** the response is 409, and `demo.1` is still in `spec_review` at seq 6

### Requirement: Live updates
The runs page and the run page SHALL each have a live region, fed by a
server-sent event stream at `/ui/stream` and `/ui/runs/{id}/stream`. A
stream SHALL:
- send the region's current HTML as its first `view` event;
- re-render the region every `REFINERY_UI_POLL` seconds, and send a `view`
  event only when the HTML differs from the last one sent;
- send a keep-alive comment after 15 seconds without an event.

#### Scenario: A transition reaches an open page
- **GIVEN** a browser streaming `/ui/runs/demo.1/stream` with `demo.1` in `spec`
- **WHEN** the agent submits the spec
- **THEN** within two poll intervals the stream sends a `view` event showing phase `model` and the `CompleteSpec` event

#### Scenario: Nothing changed, nothing sent
- **GIVEN** a stream that has sent its first `view` event, and a run that does not change
- **WHEN** five poll intervals pass
- **THEN** no further `view` event is sent

#### Scenario: A run enters the queue
- **GIVEN** a browser streaming `/ui/stream`
- **WHEN** run `demo.1` enters `spec_review`
- **THEN** the next `view` event lists `demo.1` in the queue

### Requirement: Streams stay authenticated
A stream SHALL re-authenticate its cookie before each render. Once the token
is no longer a valid human token, the stream SHALL send a `logout` event and
end.

#### Scenario: Revoked while streaming
- **GIVEN** an open stream
- **WHEN** its token is revoked
- **THEN** the stream sends a `logout` event and ends

### Requirement: Stale pages are flagged
When the run's `seq` in the live region no longer matches the `seq` in the
page's forms, the run page's region SHALL say that the run has changed and
the page should be reloaded before acting. The live update SHALL NOT replace
the forms.

#### Scenario: A run moves under an open page
- **GIVEN** a run page for `demo.1` rendered at seq 3, streaming `/ui/runs/demo.1/stream`
- **WHEN** `demo.1` moves to seq 4
- **THEN** the next `view` event carries the reload banner and contains no `form` element, so the page's forms and any note typed in them stay as they were

### Requirement: Live streams do not hold up shutdown
On SIGINT or SIGTERM, factoryd SHALL end every open UI stream within one
second, before the shutdown timeout. Ended streams SHALL NOT be reported as
cut-off requests.

#### Scenario: Shutdown with a browser open
- **GIVEN** factoryd with a shutdown timeout of 5 seconds and a browser streaming `/ui/runs/demo.1/stream`
- **WHEN** factoryd receives SIGTERM
- **THEN** the stream ends within one second, the process exits in under 5 seconds, and its log has no cut-off line

### Requirement: Vendored assets are pinned
The UI SHALL load only the JavaScript vendored in `vendor/` (htmx and its SSE
extension), served at `/ui/vendor/`, and its own stylesheet at
`/ui/static/`. `vendor/SHA256SUMS` SHALL list every vendored file's sha256,
and `vendor/README.md` its version, source and licence. factoryd SHALL fail
to start, naming the file, if a file listed in `SHA256SUMS` is missing. The
tests SHALL fail if a vendored file does not match its checksum.

#### Scenario: Pages load vendored scripts only
- **WHEN** any UI page is rendered
- **THEN** every `script` element has a `src` under `/ui/vendor/`, and none has inline content

#### Scenario: A tampered vendored file
- **GIVEN** `vendor/htmx.min.js` changed by one byte
- **WHEN** the tests run
- **THEN** the checksum test fails, naming `htmx.min.js`
