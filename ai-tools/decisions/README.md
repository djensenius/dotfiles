# Pi Aperture Decision Extension (Opt-In, Personal-Only)

`ai-tools/decisions/aperture.ts` is an opt-in, manually loaded Pi extension that
provides a single human-invoked slash command for advisory delegation triage
using Pi's native OpenAI Decisions classifier adapter (`openai/gpt-6-luna`,
`api: "openai-decisions"`) routed to Aperture (`http://ai/v1/decisions`).

It lives under `ai-tools/decisions/` rather than `ai-tools/extensions/` so the
repository installer does not auto-link or auto-enable it.

## Usage

Load the extension explicitly with `--no-extensions` (recommended default) so
no ambient extensions run in the same Pi process:

```sh
pi --no-extensions -e ai-tools/decisions/aperture.ts
```

Before sending anything, verify that plain HTTP `http://ai/v1` resolves to your
intended tailnet Aperture host (see the boundary caveats below).

Run the manual slash command with **both** explicit consent flags and a short,
non-sensitive text summary (at most 4096 UTF-8 bytes):

```text
/aperture-decision --personal --send Locate existing tests for feature X before planning
```

Use `--` before summaries that begin with a hyphen:

```text
/aperture-decision --personal --send -- Investigate -v flag parsing in CLI tests
```

## What It Does (and Does Not Do)

- **Manual slash command only**: registers only `/aperture-decision`. It does
  not register model-callable tools, providers, virtual models, or lifecycle
  hooks, and it does not enable `codemode`.
- **Pinned native adapter**: looks up `classifier/openai/gpt-6-luna` with
  `api: "openai-decisions"` and calls `ctx.modelRegistry.classify()` on a
  per-call clone whose `baseUrl` is pinned to `http://ai/v1` (resulting in
  `POST http://ai/v1/decisions`). Inherited model and provider headers are
  dropped, `apiKey: "not-required"` is passed explicitly so ambient
  `OPENAI_API_KEY` or `auth.json` credentials are not used, `maxRetries` is
  `0`, and an explicit 10-second `AbortController` deadline combined with
  `ctx.signal` aborts stalled requests. Actual observed route pinning is proved
  by the real Pi 1.10 loopback stub tests (the `onPayload` callback is
  defence-in-depth and its invocation inside Pi is not claimed as proved).
- **Fixed text-only payload**: sends only `{ summary }` with two fixed advisory
  questions: a `choice` over `scout`, `planner`, `worker`, `reviewer`, and a
  companion `bool` (`delegation_useful`). It never reads or uploads session
  transcripts, files, history, images, or environment state.
- **Fail closed, no fallback**: rejects missing consent flags, `--work`,
  unknown or duplicate flags, empty/oversized summaries, missing or mismatched
  catalog models, provider errors, timeouts/aborts, and invalid response
  contracts with fixed sanitized error messages (never echoing raw unknown
  flags or upstream error bodies) and without retrying or falling back to a
  second model or direct OpenAI.
- **Advisory only**: output explicitly names the Aperture route alongside Pi's
  `openai/gpt-6-luna` adapter identity. Probabilities are advisory scores, **not
  calibrated accuracy guarantees**. The command never launches agents or
  changes CI, permissions, review, or merge gates/actions.
- **No ZDR claim**: this extension makes **no Zero Data Retention (ZDR)** claim.

## Personal-Only Opt-In Boundary (No Work Support; Not a Security Boundary)

Work profiles are **not supported**. Each invocation requires explicit
`--personal` and `--send` flags, and positively rejects:

- `--work` (and `--work=...` / `--profile=work`) command flags,
- non-personal profile environment variables (`PI_PROFILE`, `DOTFILES_PROFILE`,
  `AI_PROFILE`, `PI_WORK_PROFILE`),
- known work Pi directory segments (`work`, `pi-work`, `.pi-work`), and
- `$HOME/.pi/profiles/selection.json` when present with
  `selectedProfile: "work"` or with a malformed, symlinked, unreadable, or
  unknown marker schema (`schemaVersion !== 1` or `selectedProfile !== "personal"`).

Explicit `--personal` represents user intent only. Because profiles (#589) are
not finalized/merged here, these checks are a **best-effort personal-only
opt-in guard**, **not** an authority, OS, sandbox, or DLP security boundary.

**Ambient trusted extensions are not a security boundary**: loading this
extension alongside other extensions (without `--no-extensions`) runs them in
the same Pi process, where another extension can inspect the summary, register
or alter providers, or intercept requests via lifecycle hooks. Per-call
`baseUrl` pinning, header stripping, and the `onPayload` check defend against
accidental rerouting, not a hostile or compromised extension in the same
process. Prefer `pi --no-extensions -e ai-tools/decisions/aperture.ts`.

**Plain HTTP short hostname (`http://ai/v1`)**: Aperture is addressed by the
short hostname `ai` over plain HTTP. Off the intended tailnet or under a
different DNS search domain, `ai` could resolve to another host and transmit
the summary in cleartext. Verify your tailnet and DNS resolution before using
`--send`.

## Tests

Unit tests (fake Pi harness; verifies registration surface, consent/work
guards, non-echoing unknown-flag errors, loopback-only deadline test seam,
explicit `AbortController` + `ctx.signal` combination, per-call cloning, header
stripping, and atomic result validation):

```sh
node --test ai-tools/decisions/aperture.test.ts
```

Native Pi 1.10 loopback integration tests (runs the installed `pi` binary in
isolated RPC mode with fresh `HOME`/`agent` directories, `--offline`,
`--no-mcp`, `--no-tools`, `--no-extensions`, no ambient keys, and a loopback
stub + local `HTTP(S)_PROXY` spy to verify exact `POST /v1/decisions` traffic
on the loopback stub, zero requests to the stub on startup or refused calls,
zero LLM chat turns, zero error retries, native `AbortController` deadline
abort against a stalled loopback stub, and zero hits on the local proxy spy—the
proxy spy only observes proxy-aware HTTP(S) traffic and is not an OS-level
network or DLP proof):

```sh
node --test ai-tools/decisions/aperture-loopback.test.ts
```
