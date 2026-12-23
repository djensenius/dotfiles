# OpenCode SDK Manual Advisory Decisions Helper

Standalone, manual-only CLI helper using the published `@opencode/ai` SDK pinned to exact version `2.6.6` (`openai({ baseURL: "http://ai/v1", apiKey: false }).decision("gpt-6-luna")` via `decision.generate`).

## Scope and Non-Goals

- **SDK helper only — not an OpenCode host plugin:** This package does not install an OpenCode engine, register an OpenCode provider/model, add a host plugin/tool, or claim OpenCode host-plugin compatibility. Registering a decision model in the OpenCode host can enable its built-in model-callable `classify` tool, which this standalone CLI avoids.
- **Manual and advisory only:** Outputs sanitized structured JSON for two fixed advisory questions (`route` choice over `scout`/`planner`/`worker`/`reviewer`, plus `delegation_useful` predicate). It never launches agents, mutates sessions, or acts as a permission, CI, review, or merge gate.
- **No work support:** Intended strictly for personal, explicitly opted-in, non-sensitive short task summaries.
- **Not an OS or DLP boundary:** `--personal` records explicit user intent only. Best-effort work-context checks (flags, known work environment/directory variables, exact case-insensitive known work directory segments `work`, `workspaces`, `pi-work`, and `.pi-work` while retaining non-work controls such as `dotfiles-worktree` and `worker-repo`, and optional `$HOME/.pi/profiles/selection.json` metadata when explicit `HOME` is set — canonicalizing `HOME` once so legitimate OS/`HOME` ancestor symlinks still work, then `lstat`-checking owned `.pi`, `.pi/profiles`, and `selection.json` components while still allowing absent metadata without creating directories) refuse known work signals and fail closed on malformed, unknown, unreadable, non-directory/non-file, or symlinked selection metadata or parent components, but they are **best-effort blocking only — not** network inference, operating-system isolation, sandbox, or data-loss-prevention guarantees.

## Safety and Transport Contract

- **Plain HTTP to bare hostname `http://ai`:** Fixed production route is `POST http://ai/v1/decisions` with model `gpt-6-luna` (no CLI or environment override). Because this uses plain unencrypted HTTP to the bare hostname `ai`, the currently active network/tailnet, DNS search domains, and proxy settings determine which gateway receives the request. Every tailnet exposes its own `http://ai/v1`; if you are connected to a work tailnet, a `--personal --send` request will be sent to that work gateway.
- **No tailnet selection or network auto-detection:** `--personal` does **not** select a tailnet, detect a work network, or perform any tailnet/network auto-detection (none is added by this helper). Before running with `--send`, the operator must verify that `ai` resolves to the intended personal endpoint/gateway and review DNS and proxy settings; never use this helper on an untrusted network.
- **No TLS, authentication, ZDR, or retention guarantees:** This configuration itself does **not** add TLS encryption, authentication, zero-data-retention (ZDR), or data-retention guarantees. Transport protection exists only when traffic actually traverses the intended personal Tailscale tailnet.
- `apiKey: false` suppresses ambient `OPENAI_API_KEY` and sends no `Authorization` header.
- Never reads credential stores, OpenCode host config, MCP config, chat history, session files, or stdin.
- **Single time-bounded request (no response-body byte cap):** Enforces a 10-second deadline (`10_000` ms), `redirect: "error"`, zero automatic retries, exact upstream model-identity verification (`response.native.openai.model === "gpt-6-luna"` with fail-closed rejection on mismatch, suffix/alias variants, or missing/invalid native OpenAI metadata), fail-closed validation on malformed responses or HTTP/provider errors, and zero fallback to direct cloud OpenAI, Jev, chat completions, or other models. The SDK buffers the response body with **no response-body size cap** other than the 10-second deadline bound (assuming a trusted personal gateway); this helper does **not** claim responses are byte-bounded.
- Output never echoes the raw summary or raw provider error diagnostics.

## Usage

Requires Node.js >= 22.19.0 (aligned with the repository AI stack baseline) and local dependencies installed inside this directory only:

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
