# OpenCode 2.x Personal Workstation Guide

Manual, **explicitly personal** (non-sandbox, non-work) workstation reference for
OpenCode **v2.6.7** (`e78283a2217c8c7501c5b45a4687ab1781f8e8c2`), combining a
personal Aperture Anthropic-compatible default with manually connected native
GitHub Copilot.

- **Separate from the Linux corporate sandbox**: `linux/install.sh` and
  `linux/sandbox-config.py` manage the corporate sandbox (`https://ai.corp.ts.net/v1`,
  Qwen default, Aperture-only catalog). Nothing here changes that endpoint,
  catalog, default, or policy boundary.
- **Outside auto-discovery**: [`workstation.example.json`](./workstation.example.json)
  is intentionally not named `opencode.json(c)` and does not live in `.opencode/`
  or `~/.config/opencode/`. Copy it manually only to an unused private path.

## 1. Install or Update (Manual, One Owner per Platform)

Latest verified stable release: **v2.6.7**. Official docs
(`https://opencode.ai/docs/.md`) recommend `brew install anomalyco/tap/opencode-v2`.
The tap formula (`https://raw.githubusercontent.com/anomalyco/homebrew-tap/master/opencode-v2.rb`)
ships `2.6.7` and declares `conflicts_with "opencode"`; the core Homebrew
`opencode` formula (`2.5.1`) is not latest.

**Inspect existing binaries before changing anything.** Never blindly delete an
unknown binary or install a second copy:

```bash
which -a opencode
opencode --version
brew list --formula | grep -i opencode || true
mise ls 2>/dev/null | grep -i opencode || true
```

- Keep one explicit package-manager owner per platform and preserve unknown or
  user-owned binaries until you resolve ownership manually.
- On macOS, only after confirming no conflicting manual/core/mise install (or
  resolving a core `opencode` conflict intentionally yourself):

```bash
brew install anomalyco/tap/opencode-v2
# Later updates when already owned by this tap:
brew upgrade anomalyco/tap/opencode-v2
```

- On Linux, reuse your existing canonical `opencode` binary; do not overwrite or
  duplicate an existing installation.

## 2. Isolated Personal Profile (All XDG Roots + `--standalone`)

Reuse the same canonical `opencode` executable with **all four XDG roots** set to
an unused private personal directory (avoid naming any parent `.opencode`):

```bash
PERSONAL_ROOT="$HOME/.local/opencode-personal"
test ! -e "$PERSONAL_ROOT" || { echo "Stop: inspect existing $PERSONAL_ROOT manually"; exit 1; }
mkdir -p -m 700 "$PERSONAL_ROOT"/{config/opencode,data,state,cache}
cp ai-tools/opencode/workstation.example.json \
  "$PERSONAL_ROOT/config/opencode/opencode.json"

env -u OPENCODE_CONFIG -u OPENCODE_CONFIG_DIR -u OPENCODE_CONFIG_CONTENT \
  XDG_CONFIG_HOME="$PERSONAL_ROOT/config" \
  XDG_DATA_HOME="$PERSONAL_ROOT/data" \
  XDG_STATE_HOME="$PERSONAL_ROOT/state" \
  XDG_CACHE_HOME="$PERSONAL_ROOT/cache" \
  opencode --standalone
```

Important isolation and runtime boundaries:

- **`OPENCODE_CONFIG_DIR` alone does not isolate auth or history**: it changes
  only the config directory while credentials, session DB/history, state, and
  cache remain in the default global XDG paths. Set all four `XDG_*_HOME`
  variables together.
- **`--standalone` still runs a local server**: when you launch it, OpenCode
  spawns a private per-process local backend (`opencode serve --stdio --port 0`)
  with a random per-process password and pipe lease instead of connecting to or
  starting a persistent shared background service. Do not treat `--standalone` as
  "no server", and never pass `--auto`, `--yolo`, or
  `--dangerously-skip-permissions`.
- **Legacy, project, system, and env overrides still apply**: OpenCode's upward
  discovery can still read legacy `$HOME/.opencode`, `$HOME/opencode.json(c)`,
  `$HOME/.claude`, `$HOME/.agents`, project `opencode.json(c)` / `.opencode/` /
  `AGENTS.md`, system/MDM paths (`/Library/Application Support/opencode`,
  `/Library/Managed Preferences/ai.opencode.managed.plist`, `/etc/opencode`),
  and environment overrides (`OPENCODE_CONFIG`, `OPENCODE_CONFIG_DIR`,
  `OPENCODE_CONFIG_CONTENT`, `OPENCODE_FLAGS`, `COPILOT_GITHUB_TOKEN`). If you
  find unknown settings, **stop and inspect them manually** instead of copying
  or deleting them.
- **No OS, DLP, or ZDR isolation**: separate XDG roots separate OpenCode profile
  files only; they do not sandbox processes, network access, or data retention.

## 3. Configuration Summary and Network Caveats

[`workstation.example.json`](./workstation.example.json) uses the native V2
schema (`providers` / `package` / `settings` / `models`):

- **Default personal Aperture provider (`aperture-anthropic`)**: uses
  `@opencode/ai/providers/anthropic-compatible` at `http://ai/v1` with literal
  `"apiKey": "not-required"` (public unauthenticated placeholder, not a secret).
  Local key `claude-sonnet-5.6` maps to upstream `modelID`
  `anthropic/claude-sonnet-5.6`, `type: "chat"`, `capabilities` for `tools: true`
  and `reasoning.supported: true`, and `limit` of `1000000` context / `128000`
  output only (no invented pricing or cache fields). Default `"model"` is
  `"aperture-anthropic/claude-sonnet-5.6"`.
- **Plain HTTP / bare `ai` hostname warning**: `http://ai/v1` uses plain HTTP on
  an unqualified hostname that resolves differently by tailnet, DNS, or proxy.
  Personal config and XDG paths do **not** select a network. Verify you are
  reaching your intended personal gateway before use; this example adds no
  authentication, TLS, retention, or ZDR guarantee. Never send work data.
- **Policies (last-match-wins) and conservative defaults**:
  - `provider.use` denies `*`, then allows exact `aperture-anthropic` and
    `github-copilot` only (blocking built-in free/other catalog providers).
  - `experimental.server.pair` denies `*` (blocks remote pairing/tunnels).
  - `automations: false`, `share: "disabled"`, `warming: false`,
    `update: "notify"`, and `permissions` sets `external_directory` `*` to `ask`
    (V2 otherwise allows external directories by default). No auto-permissions.
  - `tool.use` denies `classify:*` alongside configuring zero `type: "decision"`
    models to avoid automatic native `classify` tool exposure while keeping
    separate manual decision SDK helpers (#595) distinct. Policies are **not** a
    guarantee against arbitrary tools, shell/API calls, or OS access.

## 4. Manual GitHub Copilot Setup

`github-copilot` is bundled natively in OpenCode v2.6.7; do **not** reimplement
it under `providers`.

1. Start your isolated personal `--standalone` session.
2. Run `/connect`, select **GitHub Copilot**, and complete the interactive
   device OAuth flow yourself.
3. Run `/models` and choose a Copilot model manually whenever you want Copilot.

Do **not** copy Copilot CLI auth files, commit credentials/auth scripts, or guess
Copilot model IDs in config. OpenCode does not silently fail over between
Aperture and GitHub Copilot. (If set in your shell, `COPILOT_GITHUB_TOKEN` is
OpenCode's Copilot env fallback; `GITHUB_TOKEN` is not used.)

## 5. V1 Compatibility, Manual `/goal`, and Native 2.x Features

- **V1 incompatibility**: V1 plugin implementations and V1 server API clients do
  not run on V2. Preserving legacy config or plugin bytes on disk does **not**
  port runtime behavior; port plugins and API clients manually before use.
- **Manual `/goal` only**: `/goal <objective> | pause | resume | clear` is built
  in and manual-only (never auto-started; server restarts pause active goals;
  native permissions still apply). Built-in limits from v2.6.7 source: **50
  rounds**, **3 consecutive stalls**, and **30 minutes** idle background wait.
  There is **no dollar or token cap**—monitor runs and pause or clear manually.
- **Other native 2.x features (not enabled here)**: built-in `plan`/`build` and
  subagents, Git worktrees and `/undo`/`/redo` snapshots (stored in OpenCode's
  data dir), Code Mode `execute` / remote MCP connection pooling, and `/btw`.

## 6. Static Verification

Run the stdlib-only static test suite:

```bash
python3 ai-tools/opencode/workstation.test.py
```

[`workstation.test.py`](./workstation.test.py) performs **static, source-backed
checks** on the example JSON, relative links, and documented safety boundaries
against pinned OpenCode v2.6.7 source. It is **not** full upstream JSON Schema
validator execution, native `opencode` CLI runtime qualification, OAuth login,
or live gateway testing.
