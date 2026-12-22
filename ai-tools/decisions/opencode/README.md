# OpenCode SDK Manual Advisory Decisions Helper

Standalone, manual-only CLI helper using the published `@opencode/ai` SDK pinned to exact version `2.6.6` (`openai({ baseURL: "http://ai/v1", apiKey: false }).decision("gpt-6-luna")` via `decision.generate`).

## Scope and Non-Goals

- **SDK helper only — not an OpenCode host plugin:** This package does not install an OpenCode engine, register an OpenCode provider/model, add a host plugin/tool, or claim OpenCode host-plugin compatibility. Registering a decision model in the OpenCode host can enable its built-in model-callable `classify` tool, which this standalone CLI avoids.
- **Manual and advisory only:** Outputs sanitized structured JSON for two fixed advisory questions (`route` choice over `scout`/`planner`/`worker`/`reviewer`, plus `delegation_useful` predicate). It never launches agents, mutates sessions, or acts as a permission, CI, review, or merge gate.
- **No work support:** Intended strictly for personal, explicitly opted-in, non-sensitive short task summaries.
- **Not an OS or DLP boundary:** `--personal` records explicit user intent only. Best-effort work-context checks (flags, known work environment/directory variables, and optional `$HOME/.pi/profiles/selection.json` metadata when present) refuse known work signals and fail closed on malformed/unknown/symlinked selection metadata, but they are **not** an operating-system isolation, sandbox, or data-loss-prevention guarantee.

## Safety and Transport Contract

- Fixed production route: `POST http://ai/v1/decisions` with model `gpt-6-luna` (no CLI or environment override).
- `apiKey: false` suppresses ambient `OPENAI_API_KEY` and sends no `Authorization` header.
- Never reads credential stores, OpenCode host config, MCP config, chat history, session files, or stdin.
- Single bounded request: 10-second deadline (`10_000` ms), `redirect: "error"`, zero automatic retries, fail-closed on malformed responses or HTTP/provider errors, and zero fallback to direct cloud OpenAI, Jev, chat completions, or other models.
- Output never echoes the raw summary or raw provider error diagnostics.

## Usage

Requires Node.js >= 20 and local dependencies installed inside this directory only:

```sh
cd ai-tools/decisions/opencode
CACHE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/opencode-decisions-npm-cache.XXXXXX")"
npm ci --ignore-scripts --cache "$CACHE_DIR"
rm -rf "$CACHE_DIR"
```

Run explicitly (both `--personal` and `--send` are required; `--summary` must be non-empty and at most 4096 UTF-8 bytes):

```sh
./cli.mjs --personal --send --summary "Short non-sensitive task summary"
```

Any missing consent flag, `--work` flag, unknown option, work-context signal, or invalid summary exits with code `1` and sanitized failure JSON before touching the SDK or network.

## Offline Verification

All tests run completely offline using synthetic data only (injected `fetch` and an ephemeral `127.0.0.1` loopback stub server; no live Aperture or external network calls):

```sh
cd ai-tools/decisions/opencode
node --check ./cli.mjs
node --test --test-reporter=spec ./tests/opencode-decisions.test.mjs
npm audit
```
