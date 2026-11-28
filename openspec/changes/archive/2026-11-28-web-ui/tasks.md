# Tasks

The phases follow AGENTS.md. `web-ui.1` is the first change driven by
`refine start` and `refinery runner`. The tasks fall in three groups:
- **Group 1 (tests phase):** a skeleton plus tests written failing, then
  frozen at the tests review gate.
- **Group 2 (implementation):** must not touch `spec/`, `openspec/specs/` or
  the frozen tests.
- **Group 3 (verify).**

The work is committed before each submission into a review.

## 0. Model

- [ ] 0.1 Submit the model phase with `skip_model_reason`. The UI adds no
      transition, event, role or lock, and its only new guard (the `seq`
      match) only refuses (design D10). Do this unless the spec review asks
      for a model.

## 1. Tests (written failing; frozen after the tests review gate)

- [x] 1.0 Write the skeleton, with new behaviour raising
      `NotImplementedError`:
      - `refinery.web.html` (`Html`, `el`, `page`);
      - `refinery.web.views` (render functions, `actions_for`);
      - `refinery.web.auth` (login, cookie check, Host / Origin / body
        middleware, headers);
      - `refinery.web.live` (`stream`);
      - `refinery.web.app` (`build_web`);
      - `Review.history`;
      - `ServerConfig.ui_poll_s`;
      - the `/ui` mount and `/` redirect in `create_app`;
      - `app.state.closing`.

      Verify: `uv run pyright` is clean.
- [x] 1.1 In `tests/web/test_html.py`, write unit tests and hypothesis
      properties:
      - any string, as text or as an attribute value, parses back (stdlib
        `html.parser`) to exactly that string, with no other element or
        attribute;
      - bad tag and attribute names raise;
      - only `https://` PR URLs become links.

      Verify: they fail with `NotImplementedError`.
- [x] 1.2 In `tests/web/test_views.py`, write:
      - `actions_for` over every phase, stuck and not, and archive finished
        or not, matching the table in design D6;
      - the runs page and run page from fixed `Review` views (queue order,
        links, events in `seq` order, the hidden `seq` in every form, the
        stale banner);
      - every `script` element under `/ui/vendor/`, none inline.

      Verify: they fail.
- [x] 1.3 In `tests/web/test_auth.py`, over real HTTP against a served
      factoryd, write:
      - login with human, agent, runner and unknown tokens;
      - cookie attributes and logout;
      - pages without a cookie redirect, streams and POSTs answer 401;
      - a revoked token, and a runner token in the cookie;
      - Host, Origin, body size and content type refusals;
      - security headers.

      Verify: they fail.
- [x] 1.4 In `tests/web/test_actions.py`, against the `rf` review fixtures
      (temporary repo, bare remote, fake `gh`), write:
      - start, and a refused start;
      - approve, and an approval refused for unreviewed commits;
      - reject with and without a note;
      - cancel with and without `confirm`;
      - resolve, retry and retry-archive;
      - an unknown run;
      - a stale `seq`.

      Each checks the status and the run's phase and seq afterwards. Verify:
      they fail.
- [x] 1.5 In `tests/web/test_live.py`, against a served factoryd with
      `REFINERY_UI_POLL=0.1`, write:
      - the first `view` event;
      - a transition reaching an open run stream;
      - a run entering the queue stream;
      - nothing sent while nothing changes;
      - keep-alive (with a shortened interval);
      - a revoked token ending with `logout`;
      - `closing` ending every stream.

      Verify: they fail.
- [x] 1.6 In `tests/factoryd/test_shutdown.py`, add: SIGTERM with an open UI
      stream exits in under the 5-second timeout, with no cut-off line. In
      `tests/factoryd/test_server.py`, add: `/` redirects to `/ui/`, `/mcp`
      still works, and `REFINERY_UI_POLL` is parsed with its default.
      Verify: they fail.
- [x] 1.7 In `tests/review/test_history.py`, write: `Review.history` returns
      events in `seq` order and the last 20 progress entries, and an unknown
      run raises 404. Verify: they fail.
- [x] 1.8 In `tests/web/test_vendor.py`, write: every file in
      `vendor/SHA256SUMS` exists and matches, and `create_app` fails, naming
      the file, when one is missing (with a temporary vendor directory).
      Verify: they fail (no `vendor/` yet).
- [x] 1.9 Run `uv run pytest -q`: every new test fails for the stated reason,
      all others pass, and nothing errors in collection. Commit, then submit
      for the tests review.

## 2. Implementation

- [x] 2.1 Vendor the latest htmx 2.x and htmx-ext-sse 2.x into `vendor/`,
      with `README.md` (versions, URLs, licences) and `SHA256SUMS` (D9).
      Verify: 1.8 passes.
- [x] 2.2 `refinery.web.html` (D4). Verify: 1.1 passes.
- [x] 2.3 `Review.history` (D5). Verify: 1.7 passes.
- [x] 2.4 `refinery.web.views` and `src/refinery/web/static/refinery.css` (D5,
      D6). Verify: 1.2 passes.
- [x] 2.5 `refinery.web.auth` and the middleware (D2, D3). Verify: 1.3
      passes.
- [x] 2.6 `refinery.web.app`: pages, start and action handlers with the
      `seq` check, mounted in `create_app` with the `/` redirect (D1, D6).
      Verify: 1.4 passes.
- [x] 2.7 `refinery.web.live`, `ServerConfig.ui_poll_s`, and the `closing`
      event set from `refinery serve` (D7, D8). Verify: 1.5 and 1.6 pass.
- [x] 2.8 Write the README section "Web UI": how to open it and log in,
      `REFINERY_UI_POLL`, and what it can and can't do. Verify: it matches
      this change.

## 3. Verify

- [ ] 3.1 Verify: `make gate` is green.
- [ ] 3.2 End to end, by hand, in a browser against a scratch clone with a
      bare remote and a fake `gh`. Log in, start a run, and watch it move
      live as a fake agent submits. Approve, reject with a note, and cancel
      from the browser. Check, in the browser's console, that the CSP
      reports no violation. Restart factoryd and check that the page
      reconnects and catches up.
