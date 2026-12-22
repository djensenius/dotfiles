# Opt-In Aperture Decision Integrations (Personal-Only, Advisory)

`ai-tools/decisions/` contains two opt-in, manually invoked advisory delegation
helpers targeting Aperture (`POST http://ai/v1/decisions`, model `gpt-6-luna`).
They live under `ai-tools/decisions/` rather than `ai-tools/extensions/` or
`ai-tools/bin/` so the repository installer does **not** auto-link, auto-enable,
or install an engine for them.

## Components

1. **Pi Aperture Decision Extension** ([`aperture.ts`](./aperture.ts)): manually
   loaded Pi slash command (`/aperture-decision`) using Pi's native OpenAI
   Decisions classifier adapter (`openai/gpt-6-luna`, `api: "openai-decisions"`).
2. **OpenCode SDK Manual Decision CLI** ([`opencode/README.md`](./opencode/README.md),
   [`opencode/cli.mjs`](./opencode/cli.mjs)): standalone manual CLI using the
   published `@opencode/ai` SDK pinned to `2.6.6`
   (`openai({ baseURL: "http://ai/v1", apiKey: false }).decision("gpt-6-luna")`).
   - **SDK helper only — not an OpenCode host plugin:** this package does not
     install an OpenCode engine, register an OpenCode provider or model, add a
     host plugin or tool, or claim OpenCode host-plugin compatibility.
     Registering a decision model in the OpenCode host can enable its built-in
     model-callable `classify` tool, which this standalone CLI intentionally
     avoids.

## Combined Usage

Before sending anything with either helper, verify that plain HTTP
`http://ai/v1` resolves to your intended personal tailnet Aperture host (see the
boundary and transport caveats below). Both helpers require **both**
`--personal` and `--send` on every invocation and accept only a short,
non-sensitive text summary (at most 4096 UTF-8 bytes).

### 1. Pi Extension (`/aperture-decision`)

Load the extension explicitly with `--no-extensions` (recommended default) so
no ambient extensions run in the same Pi process:

```sh
pi --no-extensions -e ai-tools/decisions/aperture.ts
```

Run the manual slash command:

```text
/aperture-decision --personal --send Locate existing tests for feature X before planning
```

Use `--` before summaries that begin with a hyphen:

```text
/aperture-decision --personal --send -- Investigate -v flag parsing in CLI tests
```

### 2. OpenCode SDK CLI (`ai-tools/decisions/opencode/cli.mjs`)

Install local dependencies inside `ai-tools/decisions/opencode/` only (requires
Node.js `>= 22.19.0`, aligned with the repository AI stack baseline):

```sh
cd ai-tools/decisions/opencode
CACHE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/opencode-decisions-npm-cache.XXXXXX")"
npm ci --ignore-scripts --cache "$CACHE_DIR"
rm -rf "$CACHE_DIR"
```

Run the standalone CLI explicitly (see [`opencode/README.md`](./opencode/README.md)
for full output schema and details):

```sh
./cli.mjs --personal --send --summary "Locate existing tests for feature X before planning"
```

## Shared Safety Contract and Behavior

- **Manual invocation only**:
  - Pi extension registers only `/aperture-decision` — no model-callable tools,
    providers, virtual models, lifecycle hooks, or `codemode`.
  - OpenCode SDK helper is a standalone CLI only — not an OpenCode host plugin,
    provider, model registration, or model-callable tool.
- **Pinned route and credential suppression**:
  - Both pin `POST http://ai/v1/decisions` with model `gpt-6-luna` and never
    use ambient `OPENAI_API_KEY`, `auth.json`, credential stores, chat history,
    session transcripts, files, images, or stdin.
  - Pi extension looks up `classifier/openai/gpt-6-luna` (`api: "openai-decisions"`)
    and calls `ctx.modelRegistry.classify()` on a per-call clone with `baseUrl`
    pinned to `http://ai/v1`, inherited headers stripped, placeholder
    `apiKey: "not-required"`, and a per-call `fetch` wrapper that enforces
    `redirect: "error"` and, on 2xx responses, inspects a clone of the JSON body
    before Pi's native decoder runs to require an own top-level
    `model === "gpt-6-luna"` and the exact two-question wire contract (unique
    `route` choice with each of the four allowed role probability values once
    and unique `delegation_useful` predicate, rejecting extra, duplicate, or
    refusal-plus-valid same-name entries and duplicate probability values before
    last-wins collapse) before returning the original unmodified `Response` to
    Pi (missing, mismatched, aliased, duplicate, or invalid JSON fails closed
    with fixed sanitized errors while non-2xx responses preserve generic
    failure/no-retry behavior and post-header body inspection remains abortable
    under the 10-second deadline; post-decode scalar/range/sum/threshold checks
    still run on the decoded result; actual observed route pinning, `307`/`308`
    redirect refusal with zero requests to the redirect target, and raw response
    model and duplicate-answer/probability validation are proved by the native
    Pi 1.10 loopback tests; `onPayload` is defence-in-depth only and does not
    protect against HTTP redirects).
  - OpenCode SDK CLI uses `openai({ baseURL: "http://ai/v1", apiKey: false })`
    so no `Authorization` header is sent, enforces `redirect: "error"`, and
    verifies exact native SDK upstream model identity
    (`response.native.openai.model === "gpt-6-luna"`, failing closed on any
    mismatch, suffix/alias variant, or missing/invalid native OpenAI metadata).
- **Fixed text-only advisory questions**: both send only the short text summary
  with two fixed advisory questions: a `route` choice over `scout`, `planner`,
  `worker`, `reviewer`, and a companion `delegation_useful` boolean/predicate.
- **Fail closed, zero retries, no automatic fallback**:
  - Both enforce a single 10-second `AbortController` deadline, zero automatic
    retries, and atomic response validation.
  - Any missing consent flag, `--work` flag, unknown/duplicate flag,
    empty/oversized summary, work-context signal, provider/HTTP error,
    timeout/abort, mismatched/missing upstream model identity, or malformed
    response fails closed with sanitized messages (never echoing raw unknown
    flags, summaries, or upstream error bodies) and **never falls back** to
    direct cloud OpenAI, Jev, chat completions, or another model.
  - Note: both adapters (Pi's per-call response-clone validation and the
    `@opencode/ai` SDK) buffer trusted gateway JSON response bodies with no
    response-byte cap other than the 10-second deadline (see
    [`opencode/README.md`](./opencode/README.md)).
- **Advisory only**: output explicitly identifies Aperture as the route (and
  for Pi, also discloses Pi's `openai/gpt-6-luna` adapter identity).
  Probabilities are advisory scores, **not calibrated accuracy guarantees**.
  Neither helper launches agents, mutates sessions, or changes CI, permissions,
  review, or merge gates/actions.
- **No ZDR claim**: neither integration makes a **Zero Data Retention (ZDR)**
  claim, nor adds TLS, authentication, or retention guarantees beyond the
  operator's verified personal Tailscale tailnet.

## Personal-Only Opt-In Boundary (No Work Support; Not a Security Boundary)

Work profiles are **not supported**. Each invocation requires explicit
`--personal` and `--send` flags, and positively rejects known work signals,
including:

- `--work` (and `--work=...`; Pi also rejects `--profile=work`),
- non-personal profile and explicit work-signal environment variables
  (`PI_PROFILE`, `DOTFILES_PROFILE`, `AI_PROFILE`, `WORK_CONTEXT`, `IS_WORK`,
  `CODESPACES` with truthy values `1`/`true`/`yes`, plus Pi's
  `PI_WORK_PROFILE` and SDK's `OPENCODE_PROFILE`),
- known work directory segments (`work`, `workspaces`, `pi-work`, `.pi-work`,
  matched case-insensitively on exact path segments across `/` and `\`
  separators while retaining non-work names such as `dotfiles-worktree` and
  `worker-repo` across Pi's `PI_CODING_AGENT_DIR`, session storage directory,
  and `ctx.cwd`, and across the SDK's `cwd` and work-named config path
  environment variables), and
- `$HOME/.pi/profiles/selection.json` when explicit `HOME` is set: both
  helpers canonicalize `HOME` once (so legitimate OS/`HOME` ancestor symlinks
  such as macOS `/var` -> `/private/var` still work), then `lstat` the owned
  `.pi`, `.pi/profiles`, and `selection.json` components before reading
  metadata, looking up models, or making network calls — refusing symlinked,
  non-directory/non-file, unreadable, malformed, oversized, `selectedProfile: "work"`,
  or unknown marker states (`schemaVersion !== 1` or
  `selectedProfile !== "personal"`), while continuing to allow absent metadata
  (without creating directories) and missing `HOME`.

Explicit `--personal` represents user intent only. Because profiles (#589) are
not finalized/merged here, these checks are a **best-effort personal-only
opt-in guard**, **not** an authority, OS, sandbox, or DLP security boundary.

**Plain HTTP short hostname (`http://ai/v1`)**: Aperture is addressed by the
short hostname `ai` over plain unencrypted HTTP. `--personal` does **not**
select a tailnet or detect a work network. On a work tailnet, off your intended
personal tailnet, or under a different DNS search domain or proxy, `ai` could
resolve to a work gateway or another host and transmit the summary in
cleartext. Verify tailnet, DNS, and proxy settings before using `--send`.

**Pi ambient trusted extensions are not a security boundary**: loading
`aperture.ts` alongside other extensions (without `--no-extensions`) runs them
in the same Pi process, where another extension can inspect the summary,
register or alter providers, or intercept requests via lifecycle hooks. Prefer
`pi --no-extensions -e ai-tools/decisions/aperture.ts`.

## Combined Offline Testing and CI

All 42 tests run completely offline against synthetic data and local loopback
stubs only (zero live Aperture or external gateway requests).

### 1. Pi Unit + Native Pi 1.10 RPC Loopback Tests (29 tests)

- Unit tests ([`aperture.test.ts`](./aperture.test.ts), 17 tests): fake Pi
  harness covering registration surface, consent/work guards (including
  `WORK_CONTEXT`/`IS_WORK`/`CODESPACES` truthy refusals with false/unset
  controls, aligned `work`/`workspaces`/`pi-work`/`.pi-work` exact segment
  refusals with `worker-repo`/`dotfiles-worktree` controls, `ctx.cwd` with
  separate non-work session storage, and canonicalized-`HOME` + `lstat` parent
  checks refusing symlinked/non-directory/unreadable `.pi`, `.pi/profiles`, and
  `selection.json` states while allowing symlinked `HOME` ancestors with real
  owned subdirectories and absent/valid-personal controls), non-echoing errors,
  loopback-only deadline seam, `AbortController` + `ctx.signal`, per-call
  cloning, header stripping, per-call `fetch` wrapper (`redirect: "error"`, 2xx
  clone `model === "gpt-6-luna"` and pre-decode two-question wire contract
  validation rejecting duplicate/extra/refusal-plus-valid answer names and
  duplicate probability values while returning the original unmodified
  `Response`, non-2xx passthrough, and stalled-body abort), and atomic result
  validation.
- Native Pi 1.10 loopback tests
  ([`aperture-loopback.test.ts`](./aperture-loopback.test.ts), 12 tests): runs
  the `pi` binary in isolated RPC mode (`--offline`, `--no-mcp`, `--no-tools`,
  `--no-extensions`, fresh `HOME`/`agent` directories, loopback stubs + local
  `HTTP(S)_PROXY` spy) verifying exact `POST /v1/decisions` traffic, zero
  startup/refusal traffic, zero LLM chat turns, zero retries, `307`/`308`
  redirect refusal with zero requests to the redirect target,
  `WORK_CONTEXT`/`IS_WORK`/`CODESPACES` refusal with false/unset controls,
  aligned `work`/`workspaces`/`pi-work`/`.pi-work` `ctx.cwd` work refusal with
  `worker-repo`/`dotfiles-worktree` controls and separate non-work session
  storage, symlinked/non-directory/unreadable `.pi`, `.pi/profiles`, and
  `selection.json` zero-request refusals with symlinked-`HOME`-ancestor, valid
  real metadata, and absent-metadata controls, wrong/missing/aliased/invalid-JSON
  raw response model fail-closed handling and pre-decode duplicate answer-name,
  refusal-plus-valid, extra answer, and duplicate probability rejection (in both
  orderings) with a single POST and sanitized errors, native pre-header and
  post-header stalled-body deadline abort, deterministic child-closer cleanup
  after early exit/paused streams/SIGKILL fallback, and zero proxy-spy hits
  (note: the proxy spy observes proxy-aware HTTP(S) traffic only and is not an
  OS-level network or DLP proof).

```sh
PI_OFFLINE=1 PI_TELEMETRY=0 node --test --test-reporter=spec \
  ai-tools/decisions/aperture.test.ts \
  ai-tools/decisions/aperture-loopback.test.ts
```

### 2. OpenCode SDK Offline Tests (13 tests)

- Real `@opencode/ai@2.6.6` SDK tests
  ([`opencode/tests/opencode-decisions.test.mjs`](./opencode/tests/opencode-decisions.test.mjs),
  13 tests): injected `fetch` and ephemeral `127.0.0.1` loopback stub covering
  exact pin, consent/work guards (including aligned
  `work`/`workspaces`/`pi-work`/`.pi-work` exact cwd segment refusals with zero
  requests and `dotfiles-worktree`/`worker-repo` controls, plus
  canonicalized-`HOME` + `lstat` parent checks refusing symlinked/non-directory/unreadable
  `.pi`, `.pi/profiles`, and `selection.json` states with zero requests while
  allowing symlinked `HOME` ancestors with real owned subdirectories, valid real
  metadata, and absent-metadata controls), `POST /v1/decisions` request shape,
  absent `Authorization` header, zero retries, redirect/timeout fail-closed
  handling, exact native SDK `response.native.openai.model === "gpt-6-luna"`
  validation (failing closed on mismatched, suffixed/aliased, or missing/invalid
  native OpenAI model metadata with sanitized output), atomic validation, and
  side-effect-free CLI/module behavior.

```sh
cd ai-tools/decisions/opencode
node --check ./cli.mjs
node --test --test-reporter=spec ./tests/opencode-decisions.test.mjs
```

### 3. CI Workflow

[`.github/workflows/decision-models.yml`](../../.github/workflows/decision-models.yml)
runs on `pull_request` for `ai-tools/decisions/**` and its own workflow file
(plus `workflow_dispatch`) on `ubuntu-latest` with Node 24, downloads and
SHA-256-verifies the official Pi `1.10.0` `linux-x64` release archive into
`RUNNER_TEMP`, prepends the verified archive's `pi/` directory to `PATH` and
asserts `which pi` resolves to it, runs isolated `npm ci --ignore-scripts` in
`ai-tools/decisions/opencode`, and executes all 29 Pi tests and all 13 OpenCode
SDK tests (42 combined) with zero skips.
