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

## 2. Isolated Personal Profile (All XDG Roots + Private `TMPDIR` + `--standalone`)

Reuse the same canonical `opencode` executable with **all four XDG roots** and a
**separate private `TMPDIR`** under an unused directory (avoid naming any parent
`.opencode`). Replace `/absolute/path/to/dotfiles` with your real checkout path
(or export `DOTFILES_DIR` first). Both blocks run inside a subshell so failures
stop immediately without exiting your interactive shell.

### One-time profile setup

```bash
(
  set -eu
  umask 077
  DOTFILES_DIR="${DOTFILES_DIR:-/absolute/path/to/dotfiles}"
  LOCAL_DIR="$HOME/.local"
  PERSONAL_ROOT="$LOCAL_DIR/opencode-personal"
  SRC="$DOTFILES_DIR/ai-tools/opencode/workstation.example.json"
  DEST="$PERSONAL_ROOT/config/opencode/opencode.json"

  case "$DOTFILES_DIR" in /*) ;; *) echo "Stop: set DOTFILES_DIR to an absolute checkout path" >&2; exit 1 ;; esac
  [ -f "$SRC" ] && [ ! -L "$SRC" ] || { echo "Stop: missing starter example $SRC" >&2; exit 1; }
  if [ -L "$LOCAL_DIR" ] || { [ -e "$LOCAL_DIR" ] && [ ! -d "$LOCAL_DIR" ]; }; then
    echo "Stop: inspect $LOCAL_DIR manually" >&2; exit 1
  fi
  [ ! -e "$PERSONAL_ROOT" ] && [ ! -L "$PERSONAL_ROOT" ] || { echo "Stop: inspect existing $PERSONAL_ROOT manually" >&2; exit 1; }
  mkdir -p "$PERSONAL_ROOT/config/opencode" "$PERSONAL_ROOT/data" "$PERSONAL_ROOT/state" "$PERSONAL_ROOT/cache" "$PERSONAL_ROOT/tmp"
  install -m 600 "$SRC" "$DEST"
  cmp -s "$SRC" "$DEST"
)
```

### Launch isolated session

```bash
(
  set -eu
  umask 077
  DOTFILES_DIR="${DOTFILES_DIR:-/absolute/path/to/dotfiles}"
  LOCAL_DIR="$HOME/.local"
  PERSONAL_ROOT="$LOCAL_DIR/opencode-personal"
  SRC="$DOTFILES_DIR/ai-tools/opencode/workstation.example.json"
  CFG="$PERSONAL_ROOT/config/opencode/opencode.json"

  case "$DOTFILES_DIR" in /*) ;; *) echo "Stop: set DOTFILES_DIR to an absolute checkout path" >&2; exit 1 ;; esac
  [ -d "$LOCAL_DIR" ] && [ ! -L "$LOCAL_DIR" ] || { echo "Stop: inspect $LOCAL_DIR manually" >&2; exit 1; }
  [ -d "$PERSONAL_ROOT" ] && [ ! -L "$PERSONAL_ROOT" ] || { echo "Stop: inspect $PERSONAL_ROOT manually" >&2; exit 1; }
  for dir in config config/opencode data state cache tmp; do
    [ -d "$PERSONAL_ROOT/$dir" ] && [ ! -L "$PERSONAL_ROOT/$dir" ] || { echo "Stop: missing profile dir $PERSONAL_ROOT/$dir" >&2; exit 1; }
  done
  [ -f "$SRC" ] && [ ! -L "$SRC" ] || { echo "Stop: missing starter example $SRC" >&2; exit 1; }
  [ -f "$CFG" ] && [ ! -L "$CFG" ] && [ -s "$CFG" ] || { echo "Stop: missing or non-regular config $CFG" >&2; exit 1; }
  cmp -s "$SRC" "$CFG" || { echo "Stop: $CFG differs from $SRC; review deliberate edits before launching" >&2; exit 1; }

  env -u OPENCODE_CONFIG -u OPENCODE_CONFIG_DIR -u OPENCODE_CONFIG_CONTENT \
    -u OPENCODE_FLAGS -u COPILOT_GITHUB_TOKEN \
    XDG_CONFIG_HOME="$PERSONAL_ROOT/config" \
    XDG_DATA_HOME="$PERSONAL_ROOT/data" \
    XDG_STATE_HOME="$PERSONAL_ROOT/state" \
    XDG_CACHE_HOME="$PERSONAL_ROOT/cache" \
    TMPDIR="$PERSONAL_ROOT/tmp" \
    opencode --standalone
)
```

- **Strict starter check**: the launch block runs `cmp -s` against the starter
  example so missing, empty, non-regular, or partial configs never launch
  OpenCode. If you later make deliberate personal edits to `opencode.json`,
  review them carefully and adapt or drop the `cmp -s` guard yourself.
- **Profile-path symlink guards**: setup refuses a symlinked or non-directory
  `$HOME/.local` and any existing or symlinked `$PERSONAL_ROOT` before creating
  files; launch verifies `$HOME/.local`, `$PERSONAL_ROOT`, `config`,
  `config/opencode`, `data`, `state`, `cache`, `tmp`, and `opencode.json` are
  real non-symlink entries before starting OpenCode (without walking OS symlink
  ancestors above `$HOME`).
- **All four XDG roots + private `TMPDIR`**: `OPENCODE_CONFIG_DIR` alone changes
  only the config directory while auth/history stay global, and setting only the
  four `XDG_*_HOME` vars still shares `os.tmpdir()/opencode` with the default
  profile. Setting `TMPDIR="$PERSONAL_ROOT/tmp"` separates temp files too.
- **Explicit `env -u` suppression**: the launch recipe unsets `OPENCODE_CONFIG`,
  `OPENCODE_CONFIG_DIR`, `OPENCODE_CONFIG_CONTENT`, `OPENCODE_FLAGS`, and
  `COPILOT_GITHUB_TOKEN` in the child process so ambient flags or tokens do not
  silently alter the session (without ever reading or printing token values).
- **`--standalone` still runs a local server**: OpenCode spawns a private
  per-process local backend (`opencode serve --stdio --port 0`) with a random
  per-process password and pipe lease instead of a shared background service.
  Never pass `--auto`, `--yolo`, or `--dangerously-skip-permissions`.
- **Upward/system discovery still applies**: OpenCode can still read legacy
  `$HOME/.opencode`, `$HOME/opencode.json(c)`, `$HOME/.claude`, `$HOME/.agents`,
  project `opencode.json(c)` / `.opencode/` / `AGENTS.md`, and system/MDM paths
  (`/Library/Application Support/opencode`,
  `/Library/Managed Preferences/ai.opencode.managed.plist`, `/etc/opencode`).
  Stop and inspect unknown settings manually; never blindly copy or delete them.
- **No OS, DLP, or ZDR isolation**: separate XDG/`TMPDIR` roots isolate profile
  files only; they do not sandbox processes, network access, or data retention.

## 3. Configuration Summary and Network Verification

[`workstation.example.json`](./workstation.example.json) uses the native V2
schema (`providers` / `package` / `settings` / `models`):

- **Unique personal Aperture provider (`aperture-personal-anthropic`)**: uses a
  distinct provider ID (not `aperture-anthropic`) so corporate or project configs
  defining `aperture-anthropic` cannot merge settings such as `baseURL` into this
  personal provider. Uses `@opencode/ai/providers/anthropic-compatible` at
  `http://ai/v1` with public placeholder `"apiKey": "not-required"` (not a
  secret). Local key `claude-sonnet-5.6` maps to upstream `modelID`
  `anthropic/claude-sonnet-5.6`, `type: "chat"`, `capabilities` for `tools: true`
  and `reasoning.supported: true`, and `limit` of `1000000` context / `128000`
  output only (no invented pricing/cache fields). Default `"model"` is
  `"aperture-personal-anthropic/claude-sonnet-5.6"`.
- **Policies, permissions, and conservative defaults**:
  - `policies` are last-match-wins **within one file**, but **across files the
    earlier-loaded policy wins** (system/MDM -> Console -> user -> project), so a
    system or MDM policy overrides this file. `provider.use` denies `*`, then
    allows exact `aperture-personal-anthropic` and `github-copilot` only;
    `experimental.server.pair` denies `*` (blocks remote pairing/tunnels).
  - `automations: false`, `share: "disabled"`, `warming: false`, and
    `update: "notify"` (`notify` still contacts the network to check for updates).
  - `permissions` sets `external_directory` `*` to `ask` (V2 otherwise allows
    external directories) and denies `classify` (`*` -> `deny`), with no
    auto-permissions or privilege grants.
  - **Source-backed `classify` guard**: in tagged v2.6.7 source (`tool.ts` /
    `PermissionPolicy.isActionDenied`), a universal `permissions` deny for
    `classify` hides the normal native `classify` tool (direct and Code Mode),
    keeping separate manual decision SDK helpers (#595) distinct. GitHub Copilot
    can advertise decision models after `/connect` login, so omitting
    `type: "decision"` models in our JSON alone does not guarantee none exist.
    Later project/agent/session `permissions` can override this rule; this
    behavior is **source-backed from v2.6.7, not empirically qualified against a
    live native runtime**, and it does **not** make arbitrary API, plugin, or
    shell classifications impossible.

### Read-only network checks (before sending any prompt)

Personal config, `XDG_*_HOME`, and `--standalone` do **not** select a network.
On a work machine, bare `ai` may resolve to a corporate gateway. Run these
read-only checks locally (never publish tailnet inventory or proxy credentials):

```bash
# 1. Selected Tailscale account/tailnet locally (keep output private)
tailscale switch --list 2>/dev/null || tailscale status

# 2. Native DNS resolution for bare `ai` and search domains
# macOS:
dscacheutil -q host -a name ai
scutil --dns | grep -E 'search domain|nameserver'
# Linux:
getent hosts ai
resolvectl domain 2>/dev/null || grep -E '^(search|domain|nameserver)' /etc/resolv.conf

# 3. Proxy variable presence only (does not print values or embedded credentials)
env | awk -F= '/^(HTTP|HTTPS|NO|ALL)_PROXY=/ || /^(http|https|no|all)_proxy=/ { if (length($0) > length($1) + 1) print $1 " is set (review privately)" }'

# 4. Prompt-free reachability probe (HTTP status + remote_ip only; body discarded)
curl -sS -o /dev/null -w '%{http_code} %{remote_ip}\n' http://ai/v1/models
```

Verify the active tailnet and resolved IP against your **independently known
personal gateway**. An `HTTP 200`, private IP, or model name is **not** proof of
gateway identity, ownership, or data retention/ZDR, and when a proxy is active
`curl`'s `remote_ip` can be the proxy's IP. Plain HTTP (`http://ai/v1`) adds no
authentication, TLS, retention, or ZDR guarantee. Never send work data.

## 4. Manual GitHub Copilot Setup

`github-copilot` is bundled natively in OpenCode v2.6.7; do **not** reimplement
it under `providers`.

1. Start your isolated personal `--standalone` session.
2. Run `/connect`, select **GitHub Copilot**, and complete the interactive
   device OAuth flow yourself.
3. Run `/models` and choose a Copilot model manually whenever you want Copilot.

Do **not** copy Copilot CLI auth files, commit credentials/auth scripts, or guess
Copilot model IDs in config. OpenCode does not silently fail over between
Aperture and GitHub Copilot. (`COPILOT_GITHUB_TOKEN`, not `GITHUB_TOKEN`, is
OpenCode's Copilot env fallback; the launch recipe unsets it via `env -u` so
authentication stays manual.)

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

## 6. Offline Verification

Run the stdlib-only test suite:

```bash
python3 ai-tools/opencode/workstation.test.py
```

[`workstation.test.py`](./workstation.test.py) runs two offline suites: static
checks comparing the example JSON and docs against **expected values transcribed
manually from tagged OpenCode v2.6.7 source** (it does **not** load upstream
source, run upstream JSON Schema validation, or evaluate the native OpenCode
runtime), plus functional tests executing the extracted setup and launch shell
recipes in temporary directories with a fake `opencode` stub (never invoking
real `opencode`, `brew`, OAuth/login, or network diagnostics).
