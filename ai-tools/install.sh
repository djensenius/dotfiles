#!/usr/bin/env bash
# Installs the generalized AI/coding-agent tooling stack.
#
# Re-run after pulling dotfiles changes to refresh profiles, extensions, and wrappers.
#
# Env:
#   SKIP_HERDR_SKILL=1          Skip Herdr skill installation and migration.
#   DOTFILES_AI_TOOLS_SKIP_APERTURE=1  Do not install the Aperture CLI.
#   PI_CODING_AGENT_DIR=path    Override Pi's agent directory.
#   COPILOT_HOME=path           Override Copilot's personal directory (~/.copilot).
#   CLAUDE_CONFIG_DIR=path      Override Claude Code's user directory (~/.claude).
#   HINDSIGHT_CONFIG_DIR=path   Directory holding the Hindsight mcp-url and
#                               pi.key, copilot.key and claude.key files
#                               (~/.config/hindsight). They register the
#                               hindsight MCP server for Pi, Copilot CLI
#                               (mcp-config.json) and Claude Code
#                               (~/.claude.json, or $CLAUDE_CONFIG_DIR/.claude.json)
#                               and enable native memory mirroring.
#   BIN_DIR=path                Override the wrapper installation directory.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$DIR/.." && pwd)"
PI_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
AGENTS_DIR="$PI_AGENT_DIR/agents"
LEGACY_PROFILE_DIR="$PI_AGENT_DIR/herdr-subagents/agents"
SUBAGENT_CONFIG_DIR="$PI_AGENT_DIR/extensions/subagent"
SUBAGENT_CONFIG_PATH="$SUBAGENT_CONFIG_DIR/config.json"
MCP_CONFIG_PATH="$PI_AGENT_DIR/mcp.json"
LEGACY_MCP_ADAPTER_CONFIG_PATH="$PI_AGENT_DIR/mcp-adapter.json"
BIN_DIR="${BIN_DIR:-$HOME/.local/bin}"
PACKAGES_FILE="$DIR/packages.txt"
SETTINGS_FILE="$DIR/settings.json"
SUBAGENT_CONFIG_FILE="$DIR/subagent-config.json"
MCP_CONFIG_FILE="$DIR/mcp.json"
FOOTER_FILE="$DIR/catppuccin-footer.json"
MEMORY_GUIDANCE_FILE="$DIR/memory/hindsight-memory.md"
PI_MEMORY_GUIDANCE_STATUS="not installed"
PI_HINDSIGHT_STATUS="not configured"
PI_MCP_CONFIG_SKIPPED=false
HINDSIGHT_MIRROR_STATUS="not installed"
HINDSIGHT_MIRROR_HOOK_STATUS=""
COPILOT_HINDSIGHT_STATUS="not installed"
CLAUDE_HINDSIGHT_STATUS="not installed"
HINDSIGHT_MCP_CLIENT_STATUS=""
HINDSIGHT_MCP_ADDED=false
# nicobailon/pi-subagents, deliberately unpinned: Pi and Herdr float at latest
# through mise, so the extension tracks latest too and is updated on every run.
SUBAGENTS_PACKAGE="pi-subagents"
SUBAGENTS_SOURCE="npm:$SUBAGENTS_PACKAGE"
MCP_ADAPTER_SOURCE="npm:pi-mcp-adapter"
MEMCTX_SOURCE="npm:pi-memctx"
PI_HERDR_SOURCE="npm:@narumitw/pi-herdr"
QMD_SOURCE="npm:@tobilu/qmd"
APERTURE_SOURCE="go:github.com/tailscale/aperture-cli/cmd/aperture"
# The previous stack used maxedapps/pi-subagents-herdr, which is incompatible
# with Herdr 0.9.1 (agent.start requires kind + pane). It is removed on upgrade.
LEGACY_SOURCE_PATTERN='^(npm:@maxedapps/pi-subagents-herdr|git:github\.com/maxedapps/pi-subagents-herdr)(@|$)'
MIN_GIT="2.45.0"
MIN_NODE="22.19.0"
GIT_VERSION=""
MISE_BIN=""

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m OK\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m !!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m XX\033[0m %s\n' "$*" >&2; exit 1; }
has()  { command -v "$1" >/dev/null 2>&1; }
is_mac() { [ "$(uname -s)" = "Darwin" ]; }

# Prints one user-scope package source per line from `pi list` output. Only the
# "User packages:" section is read (the installer manages global packages), ANSI
# styling is stripped, and display suffixes such as " (filtered)" are dropped.
package_sources() {
  awk '
    { gsub(/\033\[[0-9;]*m/, "") }
    /^User packages:/ { user = 1; next }
    /^[^[:space:]]/ { user = 0; next }
    user && /^  [^[:space:]]/ { print $1 }
  ' <<<"$1"
}

managed_package_sources() {
  awk '
    /^[[:space:]]*#/ { next }
    {
      sub(/[[:space:]]+#.*$/, "")
      sub(/^[[:space:]]+/, "")
      sub(/[[:space:]]+$/, "")
    }
    $0 != "" { print }
  ' "$PACKAGES_FILE"
}

# True when $2 (pi list sources, one per line) already has $1, either
# unpinned or pinned to a version (npm:foo or npm:foo@1.2.3).
has_package_source() {
  local wanted="$1" source
  while IFS= read -r source; do
    if [ "$source" = "$wanted" ] || [[ "$source" == "$wanted@"* ]]; then
      return 0
    fi
  done <<<"$2"
  return 1
}

mise_exec() {
  "$MISE_BIN" -C "$REPO_ROOT" exec -- "$@"
}

require_git_version() {
  local output pattern major minor patch

  has git || die "Git >= $MIN_GIT is required. Install or upgrade Git with Homebrew (brew install git) on macOS or your OS package manager, then ensure the upgraded binary is first on PATH."
  if ! output="$(git --version 2>&1)"; then
    die "Git >= $MIN_GIT is required, but git --version failed. Upgrade Git with Homebrew (brew install git) on macOS or your OS package manager, then ensure the upgraded binary is first on PATH."
  fi

  pattern='^git[[:space:]]+version[[:space:]]+([0-9]+)\.([0-9]+)\.([0-9]+)(\.windows\.[0-9]+)?([[:space:]]+\(Apple[[:space:]]Git-[^)]+\))?$'
  if [[ "$output" == *$'\n'* || "$output" == *$'\r'* || ! "$output" =~ $pattern ]]; then
    die "could not parse git --version output '$output'. Git >= $MIN_GIT is required; upgrade Git with Homebrew (brew install git) on macOS or your OS package manager, then ensure the upgraded binary is first on PATH."
  fi

  major=$((10#${BASH_REMATCH[1]}))
  minor=$((10#${BASH_REMATCH[2]}))
  patch=$((10#${BASH_REMATCH[3]}))

  if (( major < 2 || (major == 2 && minor < 45) )); then
    die "Git >= $MIN_GIT is required (found $major.$minor.$patch). Upgrade Git with Homebrew (brew install git) on macOS or your OS package manager, then ensure the upgraded binary is first on PATH."
  fi

  GIT_VERSION="$major.$minor.$patch"
}

node_ok() {
  mise_exec node -e '
    const actual = process.versions.node.split(".").map(Number);
    const minimum = process.argv[1].split(".").map(Number);
    for (let index = 0; index < 3; index++) {
      if (actual[index] > minimum[index]) process.exit(0);
      if (actual[index] < minimum[index]) process.exit(1);
    }
  ' "$MIN_NODE"
}

sync_file() {
  local src="$1" dst="$2" mode="${3:-644}"
  if [ -f "$dst" ] && [ ! -L "$dst" ] && cmp -s "$src" "$dst"; then
    chmod "$mode" "$dst"
    ok "$(basename "$dst") is up to date"
    return
  fi

  rm -f "$dst"
  install -m "$mode" "$src" "$dst"
  ok "installed $(basename "$dst") -> $dst"
}

backup_path_for() {
  local dst="$1" backup_path suffix

  backup_path="$dst.backup"
  suffix=1
  while [ -e "$backup_path" ] || [ -L "$backup_path" ]; do
    backup_path="$dst.backup.$suffix"
    suffix=$((suffix + 1))
  done
  printf '%s\n' "$backup_path"
}

link_file() {
  local src="$1" dst="$2" backup_path

  # A symlinked parent can make even a regular destination the source itself.
  # Check identity before removing or backing up anything.
  if [ "$dst" -ef "$src" ]; then
    ok "$(basename "$dst") is linked"
    return
  fi

  if [ -e "$dst" ] || [ -L "$dst" ]; then
    if [ -f "$dst" ] && [ ! -L "$dst" ] && cmp -s "$src" "$dst"; then
      rm -f "$dst"
    else
      backup_path="$(backup_path_for "$dst")"
      if ! mv "$dst" "$backup_path"; then
        die "failed to back up existing $(basename "$dst")"
      fi
      warn "moved existing $(basename "$dst") aside -> $backup_path"
    fi
  fi

  if ! ln -s "$src" "$dst"; then
    die "failed to link $(basename "$dst")"
  fi
  ok "linked $(basename "$dst") -> $dst"
}

validate_copilot_settings() {
  local home="${COPILOT_HOME:-$HOME/.copilot}"

  # The atomic helper replaces its destination, so do not pass it a symlink
  # (including a dangling one) or another non-regular settings path.
  if [ -L "$home/settings.json" ] ||
    { [ -e "$home/settings.json" ] && [ ! -f "$home/settings.json" ]; }; then
    die "Copilot settings.json must be a regular file; existing path left unchanged"
  fi
  if [ -f "$home/settings.json" ]; then
    # Read-only preflight: integration tools must never see invalid personal
    # JSON, and parser diagnostics must not expose personal input.
    mise_exec node -e "
      const fs = require('node:fs');
      const value = JSON.parse(fs.readFileSync(process.argv[1], 'utf8'));
      if (value === null || typeof value !== 'object' || Array.isArray(value)) {
        process.exit(1);
      }
    " "$home/settings.json" 2>/dev/null ||
      die "invalid Copilot settings.json; existing settings left unchanged"
  fi
}

# Merge personal settings and link additive instructions from the stable
# canonical checkout; never replace unrelated personal values or instructions.
install_copilot_defaults() {
  local home="${COPILOT_HOME:-$HOME/.copilot}"

  validate_copilot_settings
  # JSON parser diagnostics can contain personal input. Report only the label.
  (merge_json_file "$DIR/copilot/settings.json" "$home/settings.json" \
    "Copilot settings.json") 2>/dev/null ||
    die "failed to merge Copilot settings.json; existing settings left unchanged"

  mkdir -p "$home/instructions" "$home/prompts"
  link_file "$DIR/copilot/instructions/dotfiles-coordinator.instructions.md" \
    "$home/instructions/dotfiles-coordinator.instructions.md"
  link_file "$DIR/copilot/prompts/coordinator-tick.md" \
    "$home/prompts/coordinator-tick.md"
  link_file "$MEMORY_GUIDANCE_FILE" \
    "$home/instructions/hindsight-memory.instructions.md"
}

# Claude Code loads every user-level rules/*.md file; CLAUDE.md, ~/.claude.json
# and settings are left alone (install_hindsight_mirror merges one hook).
install_claude_memory_guidance() {
  local home="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"

  mkdir -p "$home/rules"
  link_file "$MEMORY_GUIDANCE_FILE" "$home/rules/hindsight-memory.md"
}

# Pi loads only the first of these context files in its agent directory, so
# linking AGENTS.md is safe only when no personal instruction file exists that
# it would replace or that would replace it. Personal files are never moved.
install_pi_memory_guidance() {
  local dst="$PI_AGENT_DIR/AGENTS.md" name path conflicts=""

  for name in AGENTS.override.md AGENTS.md AGENTS.MD CLAUDE.md CLAUDE.MD; do
    path="$PI_AGENT_DIR/$name"
    if { [ -e "$path" ] || [ -L "$path" ]; } && ! [ "$path" -ef "$MEMORY_GUIDANCE_FILE" ]; then
      # Case-insensitive file systems report AGENTS.MD for AGENTS.md.
      [ "$name" = AGENTS.MD ] && [ "$path" -ef "$dst" ] && continue
      conflicts="${conflicts:+$conflicts, }$name"
    fi
  done

  if [ -n "$conflicts" ]; then
    PI_MEMORY_GUIDANCE_STATUS="not linked: personal instructions kept ($conflicts)"
    warn "Pi already has personal instructions ($conflicts) in $PI_AGENT_DIR; left unchanged. Add the shared memory guidance manually from $MEMORY_GUIDANCE_FILE"
    return 0
  fi

  mkdir -p "$PI_AGENT_DIR"
  link_file "$MEMORY_GUIDANCE_FILE" "$dst"
  PI_MEMORY_GUIDANCE_STATUS="linked"
}

# Registers the managed `hindsight` server in Pi's mcp.json only when both
# owner-only local files exist. The URL and key are never printed; the key is
# read by Pi at connect time and never written to mcp.json.
install_pi_hindsight_mcp() {
  local config_dir="${HINDSIGHT_CONFIG_DIR:-$HOME/.config/hindsight}"
  local key_file url_file result status

  key_file="$config_dir/pi.key"
  url_file="$config_dir/mcp-url"
  if { [ ! -e "$key_file" ] && [ ! -L "$key_file" ]; } ||
    { [ ! -e "$url_file" ] && [ ! -L "$url_file" ]; }; then
    PI_HINDSIGHT_STATUS="not configured"
    log "Hindsight was not configured for Pi; to enable it, create $key_file and $url_file (mode 600) and re-run"
    return 0
  fi
  case "$config_dir" in
    /*) ;;
    *)
      PI_HINDSIGHT_STATUS="skipped (HINDSIGHT_CONFIG_DIR must be absolute)"
      warn "HINDSIGHT_CONFIG_DIR must be an absolute path; skipped Pi hindsight MCP server"
      return 0
      ;;
  esac

  if result="$(mise_exec node "$DIR/bin/merge-hindsight-mcp.mjs" \
    "$MCP_CONFIG_PATH" "$key_file" "$url_file" 2>&1)"; then
    PI_HINDSIGHT_STATUS="configured"
    ok "configured Pi hindsight MCP server (mcp.json ${result##*$'\n'})"
    return 0
  else
    status=$?
  fi
  # The helper's last line is a fixed message without the URL or key; exit
  # status 3 means the inputs or mcp.json path were refused and left unchanged.
  result="${result##*$'\n'}"
  if [ "$status" -eq 3 ]; then
    PI_HINDSIGHT_STATUS="skipped (see warning)"
    warn "$result; skipped Pi hindsight MCP server"
    return 0
  fi
  die "failed to configure Pi hindsight MCP server: $result"
}

# Installs one harness's hindsight-mirror hook with the node helper and sets
# HINDSIGHT_MIRROR_HOOK_STATUS; the helper's messages never contain keys, URLs
# or file contents. Exit status 3 means the target was refused and unchanged.
install_hindsight_mirror_hook() {
  local harness="$1" key_file="$2" target="$3" launcher="$4" label="$5"
  local persisted_dir="${6:-}" url_file result status
  local -a args

  url_file="$(dirname "$key_file")/mcp-url"
  if { [ ! -e "$key_file" ] && [ ! -L "$key_file" ]; } ||
    { [ ! -e "$url_file" ] && [ ! -L "$url_file" ]; }; then
    HINDSIGHT_MIRROR_HOOK_STATUS="not configured"
    log "Hindsight mirroring was not configured for $label; to enable it, create $key_file and $url_file (mode 600) and re-run"
    repoint_hindsight_mirror_hook "$@"
    return 0
  fi
  args=("$harness" "$target" "$launcher" "$key_file" "$url_file")
  [ -z "$persisted_dir" ] || args+=("$persisted_dir")
  if result="$(mise_exec node "$DIR/bin/install-hindsight-hooks.mjs" "${args[@]}" 2>&1)"; then
    HINDSIGHT_MIRROR_HOOK_STATUS="installed"
    ok "installed $label hindsight-mirror hook (${result##*$'\n'})"
    return 0
  else
    status=$?
  fi
  result="${result##*$'\n'}"
  if [ "$status" -eq 3 ]; then
    HINDSIGHT_MIRROR_HOOK_STATUS="skipped (see warning)"
    warn "$result; skipped $label hindsight-mirror hook"
    repoint_hindsight_mirror_hook "$@"
    return 0
  fi
  die "failed to install $label hindsight-mirror hook: $result"
}

# With a custom directory selected whose files are missing or unusable, an
# existing Copilot CLI or Claude Code hook (and Pi's record) is repointed at
# it without validation, so no harness falls back to the default directory's
# bank; mirroring stays off until usable files exist. Takes the same
# arguments as install_hindsight_mirror_hook.
repoint_hindsight_mirror_hook() {
  local harness="$1" key_file="$2" target="$3" launcher="$4" label="$5"
  local persisted_dir="${6:-}" url_file result

  [ -n "$persisted_dir" ] || return 0
  url_file="$(dirname "$key_file")/mcp-url"
  if result="$(mise_exec node "$DIR/bin/install-hindsight-hooks.mjs" --unvalidated "$harness" \
    "$target" "$launcher" "$key_file" "$url_file" "$persisted_dir" 2>&1)"; then
    result="${result##*$'\n'}"
    [ "$result" = "not present" ] ||
      ok "$label hindsight-mirror set to HINDSIGHT_CONFIG_DIR ($result); mirroring stays off until its files are usable"
  else
    warn "${result##*$'\n'}; left the $label hindsight-mirror configuration"
  fi
}

# One-way mirroring of native memory saves into Hindsight: links the launcher
# and installs the Copilot CLI and Claude Code hooks when their owner-only key
# and mcp-url files exist. Pi's extension (extensions/hindsight-mirror.ts) is
# linked with the other repository extensions and is inactive without pi.key.
# A non-default HINDSIGHT_CONFIG_DIR is persisted so later sessions use it: in
# the Copilot and Claude hook commands and in Pi's hindsight-mirror.json. The
# default directory needs neither (a stale Pi record is removed).
install_hindsight_mirror() {
  local config_dir="${HINDSIGHT_CONFIG_DIR:-$HOME/.config/hindsight}"
  local copilot_home="${COPILOT_HOME:-$HOME/.copilot}"
  local claude_home="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
  local launcher="$BIN_DIR/hindsight-mirror"
  local pi_record="$PI_AGENT_DIR/hindsight-mirror.json"
  local copilot_status claude_status pi_status persisted_dir="" result

  mkdir -p "$BIN_DIR"
  link_file "$DIR/bin/hindsight-mirror" "$launcher"
  case "$config_dir:$launcher:$copilot_home:$claude_home" in
    /*:/*:/*:/*) ;;
    *)
      HINDSIGHT_MIRROR_STATUS="skipped (HINDSIGHT_CONFIG_DIR, BIN_DIR, COPILOT_HOME and CLAUDE_CONFIG_DIR must be absolute)"
      warn "Hindsight mirroring needs absolute HINDSIGHT_CONFIG_DIR, BIN_DIR, COPILOT_HOME and CLAUDE_CONFIG_DIR paths; skipped its hooks"
      return 0
      ;;
  esac

  if [ "${config_dir%/}" != "$HOME/.config/hindsight" ]; then
    persisted_dir="$config_dir"
  fi

  install_hindsight_mirror_hook copilot "$config_dir/copilot.key" \
    "$copilot_home/hooks/hindsight-mirror.json" "$launcher" "Copilot CLI" "$persisted_dir"
  copilot_status="$HINDSIGHT_MIRROR_HOOK_STATUS"
  install_hindsight_mirror_hook claude "$config_dir/claude.key" \
    "$claude_home/settings.json" "$launcher" "Claude Code" "$persisted_dir"
  claude_status="$HINDSIGHT_MIRROR_HOOK_STATUS"
  if { [ -e "$config_dir/pi.key" ] || [ -L "$config_dir/pi.key" ]; } &&
    { [ -e "$config_dir/mcp-url" ] || [ -L "$config_dir/mcp-url" ]; }; then
    pi_status="configured"
  else
    pi_status="not configured"
  fi
  if [ "${pi_record#/}" = "$pi_record" ]; then
    : # A relative PI_CODING_AGENT_DIR cannot hold the record.
  elif [ -n "$persisted_dir" ]; then
    # Without pi.key or mcp-url the record is still written (unvalidated), so
    # Pi never falls back to the default directory.
    install_hindsight_mirror_hook pi "$config_dir/pi.key" "$pi_record" \
      "$launcher" "Pi" "$persisted_dir"
    [ "$HINDSIGHT_MIRROR_HOOK_STATUS" = installed ] || pi_status="$HINDSIGHT_MIRROR_HOOK_STATUS"
  elif [ -e "$pi_record" ] || [ -L "$pi_record" ]; then
    # Back on the default directory: removing the stale record needs no key.
    if result="$(mise_exec node "$DIR/bin/install-hindsight-hooks.mjs" pi \
      "$pi_record" "$launcher" "$config_dir/pi.key" "$config_dir/mcp-url" 2>&1)"; then
      ok "Pi hindsight-mirror config directory record ${result##*$'\n'}"
    else
      warn "${result##*$'\n'}; left the Pi hindsight-mirror config directory record"
    fi
  fi
  HINDSIGHT_MIRROR_STATUS="Copilot CLI $copilot_status; Claude Code $claude_status; Pi $pi_status"
}

# Registers the shared `hindsight` MCP server for Copilot CLI or Claude Code
# and sets HINDSIGHT_MCP_CLIENT_STATUS. The helper reads the key from its file
# (never argv) and prints only fixed words; an existing different entry, an
# uninitialised Claude Code or an unsafe config file is skipped unchanged.
install_client_hindsight_mcp() {
  local client="$1" target="$2" label="$3"
  local config_dir="${HINDSIGHT_CONFIG_DIR:-$HOME/.config/hindsight}"
  local key_file url_file result status

  key_file="$config_dir/$client.key"
  url_file="$config_dir/mcp-url"
  if { [ ! -e "$key_file" ] && [ ! -L "$key_file" ]; } ||
    { [ ! -e "$url_file" ] && [ ! -L "$url_file" ]; }; then
    HINDSIGHT_MCP_CLIENT_STATUS="not configured"
    log "Hindsight MCP was not configured for $label; to enable it, create $key_file and $url_file (mode 600) and re-run"
    return 0
  fi
  case "$config_dir:$target" in
    /*:/*) ;;
    *)
      HINDSIGHT_MCP_CLIENT_STATUS="skipped (paths must be absolute)"
      warn "HINDSIGHT_CONFIG_DIR and the $label config path must be absolute; skipped its hindsight MCP server"
      return 0
      ;;
  esac
  if result="$(mise_exec node "$DIR/bin/register-hindsight-mcp.mjs" \
    "$client" "$target" "$key_file" "$url_file" 2>&1)"; then
    result="${result##*$'\n'}"
    if [ "$result" = added ]; then
      HINDSIGHT_MCP_CLIENT_STATUS="configured (added)"
      HINDSIGHT_MCP_ADDED=true
    else
      HINDSIGHT_MCP_CLIENT_STATUS="configured"
    fi
    ok "registered $label hindsight MCP server ($result)"
    return 0
  else
    status=$?
  fi
  result="${result##*$'\n'}"
  if [ "$status" -eq 3 ]; then
    HINDSIGHT_MCP_CLIENT_STATUS="skipped (see warning)"
    warn "$result; skipped $label hindsight MCP server"
    return 0
  fi
  die "failed to register $label hindsight MCP server: $result"
}

install_clients_hindsight_mcp() {
  local claude_config="$HOME/.claude.json"

  [ -z "${CLAUDE_CONFIG_DIR:-}" ] || claude_config="$CLAUDE_CONFIG_DIR/.claude.json"
  HINDSIGHT_MCP_ADDED=false
  install_client_hindsight_mcp copilot \
    "${COPILOT_HOME:-$HOME/.copilot}/mcp-config.json" "Copilot CLI"
  COPILOT_HINDSIGHT_STATUS="$HINDSIGHT_MCP_CLIENT_STATUS"
  install_client_hindsight_mcp claude "$claude_config" "Claude Code"
  CLAUDE_HINDSIGHT_STATUS="$HINDSIGHT_MCP_CLIENT_STATUS"
  if $HINDSIGHT_MCP_ADDED; then
    log "Restart any running Copilot CLI or Claude Code sessions to load the hindsight MCP server. A running client may rewrite its config; re-run this installer to add it again."
  fi
}

# Every writer below replaces mcp.json with a regular file, so a symlinked
# (possibly dangling) or other non-regular Pi mcp.json is left untouched and
# all of them are skipped.
install_pi_mcp_config() {
  if [ -L "$MCP_CONFIG_PATH" ] ||
    { [ -e "$MCP_CONFIG_PATH" ] && [ ! -f "$MCP_CONFIG_PATH" ]; }; then
    PI_MCP_CONFIG_SKIPPED=true
    PI_HINDSIGHT_STATUS="skipped (Pi mcp.json is a symlink or not a regular file)"
    warn "Pi mcp.json is a symlink or not a regular file; left unchanged. Skipped legacy MCP adapter migration, shared MCP servers and the hindsight MCP server"
    return 0
  fi

  migrate_legacy_mcp_adapter_config
  merge_json_file "$MCP_CONFIG_FILE" "$MCP_CONFIG_PATH" "mcp.json"
  install_pi_hindsight_mcp
}

# Links the whole repository agents directory so new profiles are picked up
# automatically. Per-file links from earlier installs are removed; any other
# existing content is moved aside to a backup, never deleted.
install_copilot_agents() {
  local src="$DIR/copilot/agents"
  local dst="${COPILOT_HOME:-$HOME/.copilot}/agents"
  local entry target backup_path keep=0

  if [ -L "$dst" ] && [ "$dst" -ef "$src" ]; then
    ok "Copilot agents directory is linked"
    return
  fi

  if [ -d "$dst" ] && [ ! -L "$dst" ]; then
    for entry in "$dst"/* "$dst"/.[!.]* "$dst"/..?*; do
      [ -e "$entry" ] || [ -L "$entry" ] || continue
      if [ -L "$entry" ]; then
        target="$(readlink "$entry")"
        case "$target" in
          "$DIR/${entry##*/}" | "$src/${entry##*/}")
            case "${entry##*/}" in
              *.agent.md)
                rm -f "$entry"
                ok "removed legacy Copilot agent link ${entry##*/}"
                continue
                ;;
            esac
            ;;
        esac
      fi
      keep=1
    done
    if [ "$keep" -eq 0 ]; then
      rmdir "$dst" || die "failed to remove empty $dst"
    fi
  fi

  if [ -e "$dst" ] || [ -L "$dst" ]; then
    backup_path="$(backup_path_for "$dst")"
    if ! mv "$dst" "$backup_path"; then
      die "failed to back up existing $dst"
    fi
    warn "moved existing Copilot agents aside -> $backup_path; copy profiles to keep into $src"
  fi

  mkdir -p "$(dirname "$dst")"
  if ! ln -s "$src" "$dst"; then
    die "failed to link $dst"
  fi
  ok "linked Copilot agents directory -> $dst"
}

merge_json_file() {
  local src="$1" dst="$2" label="$3" result

  if ! result="$(mise_exec node "$DIR/bin/merge-json.mjs" "$dst" "$src")"; then
    die "failed to merge $label"
  fi
  ok "$label $result"
}

migrate_legacy_mcp_adapter_config() {
  local backup_path result suffix

  if [ ! -e "$LEGACY_MCP_ADAPTER_CONFIG_PATH" ] &&
    [ ! -L "$LEGACY_MCP_ADAPTER_CONFIG_PATH" ]; then
    return 0
  fi

  log "Migrating legacy MCP adapter config"
  if [ -f "$LEGACY_MCP_ADAPTER_CONFIG_PATH" ] &&
    [ ! -L "$LEGACY_MCP_ADAPTER_CONFIG_PATH" ]; then
    if ! result="$(mise_exec node "$DIR/bin/migrate-mcp-adapter.mjs" "$LEGACY_MCP_ADAPTER_CONFIG_PATH" "$MCP_CONFIG_PATH")"; then
      die "failed to migrate legacy MCP adapter config"
    fi
    ok "legacy mcp-adapter.json $result"
  else
    warn "legacy mcp-adapter.json is not a regular file; moving it aside without migration"
  fi

  backup_path="$LEGACY_MCP_ADAPTER_CONFIG_PATH.migrated"
  suffix=1
  while [ -e "$backup_path" ] || [ -L "$backup_path" ]; do
    backup_path="$LEGACY_MCP_ADAPTER_CONFIG_PATH.migrated.$suffix"
    suffix=$((suffix + 1))
  done
  if ! mv "$LEGACY_MCP_ADAPTER_CONFIG_PATH" "$backup_path"; then
    die "failed to retire legacy MCP adapter config"
  fi
  ok "retired legacy mcp-adapter.json -> $backup_path"
}

prepare_copilot_herdr_skill() {
  local skills_dir="${COPILOT_HOME:-$HOME/.copilot}/skills"
  local generated_skill

  mkdir -p "$skills_dir" || return 1
  if ! generated_skill="$(mktemp "$skills_dir/.herdr-skill.XXXXXX")"; then
    return 1
  fi
  if ! mise_exec herdr --skill >"$generated_skill"; then
    rm -f "$generated_skill"
    return 1
  fi
  if [ "$(head -n1 "$generated_skill")" != "---" ] ||
    ! grep -Fxq "name: herdr" "$generated_skill"; then
    rm -f "$generated_skill"
    return 1
  fi
  if ! chmod 644 "$generated_skill"; then
    rm -f "$generated_skill"
    return 1
  fi
  printf '%s\n' "$generated_skill"
}

preserve_copilot_herdr_skill() {
  local skills_dir="${COPILOT_HOME:-$HOME/.copilot}/skills"
  local skill_dir="$skills_dir/herdr"
  local canonical_dir="$HOME/.agents/skills/herdr"
  local source_dir="" preserved_dir

  if [ -f "$skill_dir/SKILL.md" ]; then
    source_dir="$skill_dir"
  elif [ -f "$canonical_dir/SKILL.md" ]; then
    source_dir="$canonical_dir"
  else
    return 0
  fi

  mkdir -p "$skills_dir" || return 1
  if ! preserved_dir="$(mktemp -d "$skills_dir/.herdr-previous.XXXXXX")"; then
    return 1
  fi
  if ! cp -R -L "$source_dir/." "$preserved_dir/"; then
    rm -rf -- "$preserved_dir" || warn "failed to clean incomplete Herdr skill backup $preserved_dir"
    return 1
  fi
  if [ ! -f "$preserved_dir/SKILL.md" ]; then
    rm -rf -- "$preserved_dir" || warn "failed to clean invalid Herdr skill backup $preserved_dir"
    return 1
  fi
  printf '%s\n' "$preserved_dir"
}

publish_copilot_herdr_skill() {
  local generated_skill="$1"
  local preserved_skill="${2:-}"
  local skills_dir="${COPILOT_HOME:-$HOME/.copilot}/skills"
  local skill_dir="$skills_dir/herdr"
  local staged_dir backup_dir=""
  local restored=false

  mkdir -p "$skills_dir" || return 1
  if ! staged_dir="$(mktemp -d "$skills_dir/.herdr-publish.XXXXXX")"; then
    return 1
  fi
  if ! mv "$generated_skill" "$staged_dir/SKILL.md"; then
    rmdir "$staged_dir" || warn "failed to clean unused Herdr skill staging directory $staged_dir"
    return 1
  fi

  if [ -e "$skill_dir" ] || [ -L "$skill_dir" ]; then
    if ! backup_dir="$(mktemp -d "$skills_dir/.herdr-backup.XXXXXX")"; then
      rm -rf -- "$staged_dir" || warn "failed to clean Herdr skill staging directory $staged_dir"
      return 1
    fi
    if ! rmdir "$backup_dir"; then
      rm -rf -- "$staged_dir" || warn "failed to clean Herdr skill staging directory $staged_dir"
      rm -rf -- "$backup_dir" || warn "failed to clean unused Herdr skill backup directory $backup_dir"
      return 1
    fi
    if ! mv "$skill_dir" "$backup_dir"; then
      rm -rf -- "$staged_dir" || warn "failed to clean Herdr skill staging directory $staged_dir"
      return 1
    fi
  fi

  if ! mv "$staged_dir" "$skill_dir"; then
    if [ -n "$backup_dir" ] && mv "$backup_dir" "$skill_dir"; then
      restored=true
    elif [ -n "$preserved_skill" ] && mv "$preserved_skill" "$skill_dir"; then
      restored=true
      preserved_skill=""
    fi
    if ! $restored; then
      warn "failed to restore the previous Copilot Herdr skill; preserved copies remain under $skills_dir"
    fi
    rm -rf -- "$staged_dir" || warn "failed to clean Herdr skill staging directory $staged_dir"
    if $restored && [ -n "$preserved_skill" ]; then
      rm -rf -- "$preserved_skill" || warn "failed to clean preserved Herdr skill backup $preserved_skill"
    fi
    if [ -n "$backup_dir" ] && { [ -e "$backup_dir" ] || [ -L "$backup_dir" ]; }; then
      warn "a previous Copilot Herdr skill backup remains at $backup_dir"
    fi
    return 1
  fi

  if [ -n "$backup_dir" ] && ! rm -rf -- "$backup_dir"; then
    warn "installed the Copilot Herdr skill but could not remove backup $backup_dir"
  fi
  if [ -n "$preserved_skill" ] && ! rm -rf -- "$preserved_skill"; then
    warn "installed the Copilot Herdr skill but could not remove preserved backup $preserved_skill"
  fi
  ok "installed Copilot Herdr skill -> $skill_dir/SKILL.md"
}

main() {
  local node_version pi_version herdr_version qmd_path qmd_version packages sources managed_sources
  local current_subagents stale_sources stale_source profile package_source extension
  local generated_copilot_skill="" preserved_copilot_skill="" legacy_pi_skill
  local manages_pi_herdr=false
  local aperture=false aperture_active

  while [ "$#" -gt 0 ]; do
    case "$1" in
      --aperture) aperture=true ;;
      *) die "unknown argument: $1" ;;
    esac
    shift
  done

  log "Checking prerequisites"
  require_git_version
  has curl || die "curl is required"
  has mise || die "mise is required; install it first from https://mise.jdx.dev"
  MISE_BIN="$(command -v mise)"
  if is_mac; then
    has lockf || die "macOS lockf is required by xbuild"
  fi

  local -a mise_tools=(node npm pi herdr "$QMD_SOURCE")
  if [ "${DOTFILES_AI_TOOLS_SKIP_APERTURE:-0}" = "1" ]; then
    export MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false MISE_EXEC_AUTO_INSTALL=false
    log "Installing mise-managed Node, Pi, Herdr, and qmd (skipping Aperture CLI)"
  else
    mise_tools+=(go "$APERTURE_SOURCE")
    log "Installing mise-managed Node, Go, Pi, Herdr, qmd, and Aperture CLI"
  fi
  "$MISE_BIN" -C "$REPO_ROOT" trust "$REPO_ROOT/mise/config.toml" >/dev/null
  "$MISE_BIN" -C "$REPO_ROOT" install "${mise_tools[@]}"
  "$MISE_BIN" -C "$REPO_ROOT" reshim
  export PATH="$HOME/.local/share/mise/shims:$PATH"
  hash -r

  node_version="$(mise_exec node -p 'process.versions.node')" ||
    die "mise-managed node is unavailable after installation"
  node_ok || die "mise-managed node >= $MIN_NODE is required (current: $node_version)"
  # Preflight before any agent settings writer, including Herdr integration.
  # Standalone defaults activation repeats this check.
  validate_copilot_settings
  if $aperture; then
    mise_exec node "$DIR/bin/aperture-config.mjs" check ||
      die "Aperture configuration conflict; no routing settings were changed"
  fi
  mise_exec npx --version >/dev/null || die "mise-managed npx is unavailable after installation"
  pi_version="$(mise_exec pi --version | head -n1)" ||
    die "mise-managed pi is unavailable after installation"
  herdr_version="$(mise_exec herdr --version | head -n1)" ||
    die "mise-managed herdr is unavailable after installation"
  qmd_path="$("$MISE_BIN" -C "$REPO_ROOT" which qmd)" ||
    die "mise-managed qmd is unavailable after installing $QMD_SOURCE"
  qmd_version="$(mise_exec qmd --version | head -n1)" ||
    die "mise-managed qmd is unavailable after installing $QMD_SOURCE"
  ok "git $GIT_VERSION, node v$node_version, pi $pi_version, $herdr_version, qmd ($qmd_version) at $qmd_path"

  [ -r "$PACKAGES_FILE" ] || die "missing package list: $PACKAGES_FILE"
  managed_sources="$(managed_package_sources)"
  if has_package_source "$PI_HERDR_SOURCE" "$managed_sources"; then
    manages_pi_herdr=true
  fi

  log "Inspecting installed Pi packages"
  if ! packages="$(mise_exec pi list)"; then
    die "failed to inspect installed Pi packages"
  fi
  sources="$(package_sources "$packages")"
  current_subagents="$(grep -Fx "$SUBAGENTS_SOURCE" <<<"$sources" || true)"
  # Version-pinned pi-subagents entries, the legacy maxedapps extension, and
  # superseded packages are removed after their replacements are installed.
  stale_sources="$(grep -E "^npm:$SUBAGENTS_PACKAGE@|$LEGACY_SOURCE_PATTERN|^$MCP_ADAPTER_SOURCE(@|$)|^$MEMCTX_SOURCE(@|$)" <<<"$sources" || true)"

  log "Installing shared Pi configuration"
  if $aperture; then
    mise_exec node "$DIR/bin/aperture-config.mjs" apply ||
      die "failed to configure Aperture"
    aperture_active=yes
  else
    aperture_active="$(mise_exec node "$DIR/bin/aperture-config.mjs" active)"
    if [ "$aperture_active" = yes ]; then
      mise_exec node "$DIR/bin/aperture-config.mjs" refresh ||
        die "failed to refresh Aperture Pi settings"
    else
      merge_json_file "$SETTINGS_FILE" "$PI_AGENT_DIR/settings.json" "settings.json"
    fi
  fi
  merge_json_file "$SUBAGENT_CONFIG_FILE" "$SUBAGENT_CONFIG_PATH" "subagent config.json"
  install_pi_mcp_config
  # Legacy-only servers still load through the adapter until its config can be
  # migrated, so keep the adapter while that migration was skipped.
  if $PI_MCP_CONFIG_SKIPPED &&
    { [ -e "$LEGACY_MCP_ADAPTER_CONFIG_PATH" ] || [ -L "$LEGACY_MCP_ADAPTER_CONFIG_PATH" ]; } &&
    grep -Eq "^$MCP_ADAPTER_SOURCE(@|$)" <<<"$stale_sources"; then
    stale_sources="$(grep -Ev "^$MCP_ADAPTER_SOURCE(@|$)" <<<"$stale_sources" || true)"
    warn "keeping $MCP_ADAPTER_SOURCE because legacy mcp-adapter.json was not migrated; make Pi mcp.json a regular file and re-run to migrate"
  fi
  link_file "$FOOTER_FILE" "$PI_AGENT_DIR/catppuccin-footer.json"
  log "Installing shared memory guidance for Pi"
  install_pi_memory_guidance

  log "Installing repository-managed Pi packages"
  while IFS= read -r package_source; do
    [ "$package_source" = "$PI_HERDR_SOURCE" ] && continue
    if has_package_source "$package_source" "$sources"; then
      ok "$package_source is already installed"
    else
      if ! mise_exec pi install "$package_source"; then
        [ -z "$generated_copilot_skill" ] || rm -f "$generated_copilot_skill"
        die "failed to install $package_source"
      fi
      ok "installed $package_source"
    fi
  done <<<"$managed_sources"

  if $manages_pi_herdr &&
    [ "${SKIP_HERDR_SKILL:-0}" != "1" ] &&
    has copilot; then
    log "Preparing the Copilot Herdr skill"
    if ! generated_copilot_skill="$(prepare_copilot_herdr_skill)"; then
      die "failed to generate valid Copilot Herdr guidance; existing skills were left unchanged"
    fi
    if ! preserved_copilot_skill="$(preserve_copilot_herdr_skill)"; then
      rm -f "$generated_copilot_skill"
      die "failed to preserve the existing Copilot Herdr skill"
    fi
  fi

  if $manages_pi_herdr; then
    if has_package_source "$PI_HERDR_SOURCE" "$sources"; then
      ok "$PI_HERDR_SOURCE is already installed"
    else
      if ! mise_exec pi install "$PI_HERDR_SOURCE"; then
        [ -z "$generated_copilot_skill" ] || rm -f "$generated_copilot_skill"
        [ -z "$preserved_copilot_skill" ] || rm -rf -- "$preserved_copilot_skill"
        die "failed to install $PI_HERDR_SOURCE"
      fi
      ok "installed $PI_HERDR_SOURCE"
    fi
  fi

  if [ "${SKIP_HERDR_SKILL:-0}" != "1" ]; then
    if $manages_pi_herdr; then
      log "Removing superseded standalone Herdr skill"
      if ! mise_exec npx -y skills remove herdr -g -y; then
        if [ -n "$generated_copilot_skill" ]; then
          if ! publish_copilot_herdr_skill "$generated_copilot_skill" "$preserved_copilot_skill"; then
            rm -f "$generated_copilot_skill"
            die "failed to remove the standalone global Herdr skill and failed to restore Copilot guidance"
          fi
          generated_copilot_skill=""
          preserved_copilot_skill=""
        fi
        die "failed to remove the standalone global Herdr skill"
      fi
      ok "removed standalone global Herdr skill; @narumitw/pi-herdr provides Pi's Herdr skill"
      if [ -n "$generated_copilot_skill" ]; then
        if ! publish_copilot_herdr_skill "$generated_copilot_skill" "$preserved_copilot_skill"; then
          rm -f "$generated_copilot_skill"
          die "failed to install the prepared Copilot Herdr skill"
        fi
        generated_copilot_skill=""
        preserved_copilot_skill=""
      fi

      legacy_pi_skill="$PI_AGENT_DIR/skills/herdr"
      if [ -e "$legacy_pi_skill" ] || [ -L "$legacy_pi_skill" ]; then
        if ! rm -rf -- "$legacy_pi_skill"; then
          die "failed to remove the legacy Pi Herdr skill link"
        fi
        ok "removed legacy Pi Herdr skill link"
      else
        ok "legacy Pi Herdr skill link is absent"
      fi
    else
      log "Installing the official Herdr skill"
      mise_exec npx -y skills add herdrdev/herdr --skill herdr --agent pi github-copilot -g -y
    fi
  fi

  log "Installing Herdr agent integrations"
  if $manages_pi_herdr; then
    if [ -f "$PI_AGENT_DIR/extensions/herdr-agent-state.ts" ]; then
      rm -f "$PI_AGENT_DIR/extensions/herdr-agent-state.ts"
      ok "removed standalone Herdr Pi lifecycle integration"
    else
      ok "standalone Herdr Pi lifecycle integration is absent"
    fi
  else
    mise_exec herdr integration install pi
  fi
  if has copilot; then
    mkdir -p "${COPILOT_HOME:-$HOME/.copilot}"
    mise_exec herdr integration install copilot
  else
    warn "copilot CLI is not installed; skipping its Herdr integration"
  fi

  log "Installing Copilot CLI custom agents"
  install_copilot_agents
  log "Installing Copilot CLI personal defaults (schedule remains opt-in)"
  install_copilot_defaults
  log "Installing shared memory guidance for Claude Code"
  install_claude_memory_guidance
  log "Registering the Hindsight MCP server for Copilot CLI and Claude Code"
  install_clients_hindsight_mcp
  log "Installing automatic native memory mirroring to Hindsight"
  install_hindsight_mirror

  log "Installing repository-owned Pi extensions"
  mkdir -p "$PI_AGENT_DIR/extensions"
  for extension in "$DIR"/extensions/*.ts; do
    link_file "$extension" "$PI_AGENT_DIR/extensions/$(basename "$extension")"
  done

  if [ -n "$stale_sources" ]; then
    log "Removing superseded Pi packages"
    while IFS= read -r stale_source; do
      mise_exec pi remove "$stale_source"
      ok "removed $stale_source"
    done <<<"$stale_sources"
  fi

  log "Installing the latest Pi subagents extension"
  if [ -n "$current_subagents" ]; then
    mise_exec pi update --extension "$SUBAGENTS_SOURCE"
    ok "updated $SUBAGENTS_SOURCE"
  else
    mise_exec pi install "$SUBAGENTS_SOURCE"
    ok "installed $SUBAGENTS_SOURCE"
  fi

  log "Installing Pi subagent profiles"
  # Profiles reference extensions relative to the agent file
  # (../extensions/...), which pi-subagents resolves after splitting its
  # comma-separated lists, so any PI_CODING_AGENT_DIR works unmodified.
  if [ "$AGENTS_DIR" -ef "$DIR/profiles" ] || [ "$AGENTS_DIR" -ef "$DIR/profiles-aperture" ]; then
    die "Pi agents directory must not alias repository profile directories"
  fi
  mkdir -p "$AGENTS_DIR"
  for profile in "$DIR"/profiles/*.md; do
    case "$(basename "$profile")" in
      council-claude.md|council-gemini.md|council-gpt.md)
        local alternate destination
        alternate="$DIR/profiles-aperture/$(basename "$profile")"
        destination="$AGENTS_DIR/$(basename "$profile")"
        if [ "$aperture_active" = yes ]; then
          if [ -L "$destination" ] && [ "$destination" -ef "$profile" ]; then
            rm "$destination"
          fi
          profile="$alternate"
        elif [ -L "$destination" ] && [ "$destination" -ef "$alternate" ]; then
          rm "$destination"
        fi
        ;;
    esac
    link_file "$profile" "$AGENTS_DIR/$(basename "$profile")"
  done
  for profile in reviewer.md worker.md; do
    if [ -f "$LEGACY_PROFILE_DIR/$profile" ]; then
      rm -f "$LEGACY_PROFILE_DIR/$profile"
      ok "removed legacy profile $LEGACY_PROFILE_DIR/$profile"
    fi
  done
  rmdir "$LEGACY_PROFILE_DIR" "$PI_AGENT_DIR/herdr-subagents" 2>/dev/null || true

  mkdir -p "$BIN_DIR"
  link_file "$DIR/bin/jev-route" "$BIN_DIR/jev-route"

  if is_mac; then
    log "Installing xbuild"
    mkdir -p "$BIN_DIR"
    link_file "$DIR/bin/xbuild" "$BIN_DIR/xbuild"
    case ":$PATH:" in
      *":$BIN_DIR:"*) ;;
      *) warn "$BIN_DIR is not on PATH" ;;
    esac
    has xcodebuild || warn "xcodebuild is unavailable; install Xcode before using xbuild"
  fi

  cat <<EOF

AI/coding-agent tools installed.

Subagents extension (latest):
  $SUBAGENTS_SOURCE

Copilot personal defaults are symlinked under:
  ${COPILOT_HOME:-$HOME/.copilot}/instructions/dotfiles-coordinator.instructions.md
  ${COPILOT_HOME:-$HOME/.copilot}/prompts/coordinator-tick.md
Existing copilot-instructions.md and unrelated personal instructions are preserved.
Copilot settings.json is merged, not symlinked: new interactive sessions default to allow-all.
Organization policy and deny/ask rules still apply; outside-sandbox operations prompt.
Install from your stable canonical dotfiles checkout, never a temporary worktree.
Verify automatic discovery with: copilot instruction list --json
Scheduling is opt-in: enable --experimental or /settings experimental on, then:
  /every 10m Read ${COPILOT_HOME:-$HOME/.copilot}/prompts/coordinator-tick.md and execute one tick for the authorized repositories and objective recorded in this session.
The tick file is explicitly read prompt text, not a native prompt command.
No schedule was started.

Shared Hindsight memory guidance ($MEMORY_GUIDANCE_FILE):
  Copilot:     ${COPILOT_HOME:-$HOME/.copilot}/instructions/hindsight-memory.instructions.md
  Claude Code: ${CLAUDE_CONFIG_DIR:-$HOME/.claude}/rules/hindsight-memory.md
  Pi:          $PI_AGENT_DIR/AGENTS.md ($PI_MEMORY_GUIDANCE_STATUS)
Claude web/desktop: paste $DIR/claude/claude-app-instructions.md into
  Settings > Your Claude > Instructions (account setting; not installed).
Pi hindsight MCP server: $PI_HINDSIGHT_STATUS
  (enable with owner-only ${HINDSIGHT_CONFIG_DIR:-$HOME/.config/hindsight}/pi.key and mcp-url files).
Copilot CLI hindsight MCP server: $COPILOT_HINDSIGHT_STATUS
Claude Code hindsight MCP server: $CLAUDE_HINDSIGHT_STATUS
  (enable with owner-only copilot.key or claude.key plus mcp-url files).
Native memory mirroring to Hindsight: $HINDSIGHT_MIRROR_STATUS
  (enable with owner-only copilot.key, claude.key or pi.key plus mcp-url files).

Enable the coordinator workflow in a repository (land this setup through a PR,
because Copilot reads instructions from the base branch):
  cp "$DIR/templates/AGENTS.md" ./AGENTS.md
  # GitHub Issues are the only authoritative work-tracking source.
  # Search existing open issues before creating work; reuse issues without duplicates.
  # Record why, testable acceptance criteria, a researched plan and explicit dependencies.
  # Use sub-issues and fully qualified links for cross-repository dependencies.
  # Comment progress, actual check results and blockers; keep issues open until delivery.
  # Use issue-N branches and PR bodies with Closes #N; the coordinator owns finalization.
  # Do not maintain a parallel local task file/database or mirrored task store.
  # Then enable automatic Copilot code review and a ruleset requiring CI before merge.

Smoke test from Pi (ideally in a Herdr pane):
  Use a scout subagent to map how this project is structured.
EOF
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
