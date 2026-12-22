# Pi Aperture Decision Extension (Opt-In, Personal-Only)

`ai-tools/decisions/aperture.ts` is an opt-in, manually loaded Pi extension that
provides a single human-invoked slash command for advisory delegation triage
using Pi's native OpenAI Decisions classifier adapter (`openai/gpt-6-luna`,
`api: "openai-decisions"`) routed to Aperture (`http://ai/v1/decisions`).

It lives under `ai-tools/decisions/` rather than `ai-tools/extensions/` so the
repository installer does not auto-link or auto-enable it.

## Usage

Load the extension explicitly when starting Pi:

```sh
pi -e ai-tools/decisions/aperture.ts
```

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
  `OPENAI_API_KEY` or `auth.json` credentials are not used, and `maxRetries` is
  `0`.
- **Fixed text-only payload**: sends only `{ summary }` with two fixed advisory
  questions: a `choice` over `scout`, `planner`, `worker`, `reviewer`, and a
  companion `bool` (`delegation_useful`). It never reads or uploads session
  transcripts, files, history, images, or environment state.
- **Fail closed, no fallback**: rejects missing consent flags, `--work`,
  unknown or duplicate flags, empty/oversized summaries, missing or mismatched
  catalog models, provider errors, aborts, and invalid response contracts
  without retrying or falling back to a second model or direct OpenAI.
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

## Tests

Unit tests (fake Pi harness; verifies registration surface, consent/work
guards, per-call cloning, header stripping, and atomic result validation):

```sh
node --test ai-tools/decisions/aperture.test.ts
```

Native Pi 1.10 loopback integration tests (runs the installed `pi` binary in
isolated RPC mode with fresh `HOME`/`agent` directories, `--offline`,
`--no-mcp`, `--no-tools`, `--no-extensions`, no ambient keys, and a loopback
stub + proxy spy to verify exact `POST /v1/decisions` traffic, zero startup
requests, zero LLM chat turns, zero error retries, and zero external traffic):

```sh
node --test ai-tools/decisions/aperture-loopback.test.ts
```
