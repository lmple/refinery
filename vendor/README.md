# Vendored JavaScript

The web UI (`/ui`) loads only these files, served at `/ui/vendor/`. There is
no npm build: each file is copied as is from its npm package, and
`SHA256SUMS` pins it (a test checks every file against it, and factoryd
refuses to start if a listed file is missing).

| File | Package | Version | Source | Licence |
|---|---|---|---|---|
| `htmx.min.js` | `htmx.org` (`dist/htmx.min.js`) | 2.0.11 | https://registry.npmjs.org/htmx.org/-/htmx.org-2.0.11.tgz | 0BSD |
| `sse.js` | `htmx-ext-sse` (`dist/sse.js`) | 2.2.4 | https://registry.npmjs.org/htmx-ext-sse/-/htmx-ext-sse-2.2.4.tgz | 0BSD |

Project pages: https://htmx.org and https://github.com/bigskysoftware/htmx-extensions.

The tarballs matched the registry's `dist.integrity` (sha512) when they were
downloaded.

## Updating

1. Download the new tarball from the registry, check it against the
   version's `dist.integrity`, and copy the same `dist/` file here.
2. Run `sha256sum htmx.min.js sse.js > SHA256SUMS` in this directory.
3. Update the table above.
