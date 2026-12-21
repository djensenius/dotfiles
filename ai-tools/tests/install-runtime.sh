#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALLER="$DIR/../install.sh"
REPO_ROOT="$(cd "$DIR/../.." && pwd)"
SUBAGENTS_SOURCE="npm:pi-subagents"
LEGACY_SOURCE="git:github.com/maxedapps/pi-subagents-herdr@3af3865a58ea4c551c3ea7b099fe8a9ea42cba83"
MCP_ADAPTER_SOURCE="npm:pi-mcp-adapter"
MEMCTX_SOURCE="npm:pi-memctx"
PI_MEMORY_SOURCE="npm:pi-memory"
PI_HERDR_SOURCE="npm:@narumitw/pi-herdr"
QMD_SOURCE="npm:@tobilu/qmd"
MANAGED_PACKAGE_SOURCES=(
  "npm:pi-catppuccin-footer"
  "npm:@plannotator/pi-extension"
  "npm:pi-web-access"
  "npm:pi-browser-harness"
  "$PI_MEMORY_SOURCE"
  "$PI_HERDR_SOURCE"
)
PREINSTALLED_MANAGED_PACKAGE="npm:pi-web-access"
UNMANAGED_PACKAGE_SOURCE="npm:some-local-tool"

if [ "${RUNTIME_TEST_ONLY_APERTURE:-0}" = 1 ]; then
  tmp_base="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
  tmp="$(mktemp -d "$tmp_base/install-runtime-aperture.XXXXXX")"
else
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/install-runtime.XXXXXX")"
fi
cleanup() {
  rm -rf -- "$tmp"
}
trap cleanup EXIT

fail() {
  printf 'installer runtime test failed: %s\n' "$*" >&2
  exit 1
}

assert_count() {
  local expected="$1" needle="$2" file="$3" actual
  actual="$(grep -Fxc -- "$needle" "$file" || true)"
  [ "$actual" = "$expected" ] ||
    fail "expected $expected occurrences of '$needle' in $file, found $actual"
}

assert_contains() {
  local needle="$1" file="$2"
  grep -Fq -- "$needle" "$file" ||
    fail "expected '$needle' in $file"
}

assert_not_contains() {
  local needle="$1" file="$2"
  if grep -Fq -- "$needle" "$file"; then
    fail "did not expect '$needle' in $file"
  fi
}

assert_not_exists() {
  local path="$1"
  [ ! -e "$path" ] && [ ! -L "$path" ] ||
    fail "expected path to be absent: $path"
}

assert_symlink_to() {
  local expected="$1" path="$2"
  [ -L "$path" ] || fail "expected symlink: $path"
  [ "$(readlink "$path")" = "$expected" ] ||
    fail "expected $path to link to $expected, found $(readlink "$path")"
}

sanitize_source() {
  printf '%s' "$1" | sed 's/[^A-Za-z0-9_.-]/_/g'
}

mark_package_installed() {
  local root="$1" source="$2"
  : > "$root/state/package-$(sanitize_source "$source")"
}

assert_json() {
  local file="$1" expression="$2" message="$3"
  # shellcheck disable=SC2016
  node -e '
    const fs = require("fs");
    const file = process.argv[1];
    const expression = process.argv[2];
    const value = JSON.parse(fs.readFileSync(file, "utf8"));
    if (!Function("value", `return (${expression});`)(value)) process.exit(1);
  ' "$file" "$expression" || fail "$message"
}

link_installer_utilities() {
  local destination="$1" utility source
  mkdir -p "$destination"
  for utility in awk basename cat chmod cmp cp dirname grep head install ln mkdir mktemp mv readlink rm rmdir sed; do
    source="$(command -v "$utility")"
    ln -s "$source" "$destination/$utility"
  done
}

write_mise_mock() {
  local destination="$1"
  cat > "$destination" <<'EOF'
#!/bin/bash
set -euo pipefail

fail() {
  printf 'mock mise failed: %s\n' "$*" >&2
  exit 1
}

sanitize_source() {
  printf '%s' "$1" | sed 's/[^A-Za-z0-9_.-]/_/g'
}

is_managed_package_source() {
  grep -Fxq "$1" <<<"${RUNTIME_TEST_MANAGED_PACKAGE_SOURCES:?}"
}

[ "${1:-}" = "-C" ] || fail "missing -C: $*"
[ "${2:-}" = "${RUNTIME_TEST_REPO_ROOT:?}" ] ||
  fail "unexpected repository: ${2:-missing}"
shift 2

action="${1:-}"
shift || true
if [ "${DOTFILES_AI_TOOLS_SKIP_APERTURE:-0}" = "1" ]; then
  [ "${MISE_AUTO_INSTALL:-}" = false ] &&
    [ "${MISE_NOT_FOUND_AUTO_INSTALL:-}" = false ] &&
    [ "${MISE_EXEC_AUTO_INSTALL:-}" = false ] ||
    fail "automatic mise installation must remain disabled for $action"
fi
case "$action" in
  trust)
    [ "$#" -eq 1 ] &&
      [ "$1" = "$RUNTIME_TEST_REPO_ROOT/mise/config.toml" ] ||
      fail "unexpected trust arguments: $*"
    printf 'trust:%s\n' "$1" >> "$RUNTIME_TEST_LOG"
    ;;
  install)
    if [ "${DOTFILES_AI_TOOLS_SKIP_APERTURE:-0}" = "1" ]; then
      [ "$*" = "node npm pi herdr ${RUNTIME_TEST_QMD_SOURCE:?}" ] &&
        [ "${MISE_AUTO_INSTALL:-}" = false ] &&
        [ "${MISE_NOT_FOUND_AUTO_INSTALL:-}" = false ] &&
        [ "${MISE_EXEC_AUTO_INSTALL:-}" = false ] ||
        fail "expected runtime install without Aperture and auto-install, got: $*"
    else
      [ "$*" = "node npm pi herdr ${RUNTIME_TEST_QMD_SOURCE:?} go go:github.com/tailscale/aperture-cli/cmd/aperture" ] ||
        fail "expected unified runtime install, got: $*"
    fi
    : > "$RUNTIME_TEST_STATE/qmd-installed"
    printf 'install:%s\n' "$*" >> "$RUNTIME_TEST_LOG"
    ;;
  reshim)
    [ "$#" -eq 0 ] || fail "unexpected reshim arguments: $*"
    printf 'reshim\n' >> "$RUNTIME_TEST_LOG"
    ;;
  which)
    if [ "$*" = "--tool node node" ]; then
      [ "${MISE_AUTO_INSTALL:-}" = "false" ] &&
        [ "${MISE_EXEC_AUTO_INSTALL:-}" = "false" ] &&
        [ "${MISE_OFFLINE:-}" = "true" ] ||
        fail "Node resolution must disable auto-install and network access"
      if [ "${RUNTIME_TEST_MANAGED_NODE_MISSING:-0}" = "1" ]; then
        printf 'which:node:missing\n' >> "$RUNTIME_TEST_LOG"
        exit 1
      fi
      printf 'which:node:installed\n' >> "$RUNTIME_TEST_LOG"
      printf '%s\n' "$RUNTIME_TEST_REAL_NODE"
      exit 0
    fi
    [ "$#" -eq 1 ] && [ "$1" = "qmd" ] ||
      fail "unexpected which arguments: $*"
    [ -f "$RUNTIME_TEST_STATE/qmd-installed" ] ||
      fail "qmd availability checked before install"
    printf 'which:qmd\n' >> "$RUNTIME_TEST_LOG"
    printf '/mock/mise/shims/qmd\n'
    ;;
  exec)
    [ "${1:-}" = "--" ] || fail "missing exec separator: $*"
    shift
    runtime="${1:-}"
    [ -n "$runtime" ] || fail "missing exec runtime"
    shift
    case "$runtime" in
      node)
        case "${1:-}" in
          -p)
            [ "$#" -eq 2 ] && [ "$2" = "process.versions.node" ] ||
              fail "unexpected node -p arguments: $*"
            printf 'exec:node -p\n' >> "$RUNTIME_TEST_LOG"
            printf '22.19.0\n'
            ;;
          -e)
            [ "$#" -eq 3 ] || fail "unexpected node -e arguments"
            if [ "$3" = "22.19.0" ]; then
              printf 'exec:node -e\n' >> "$RUNTIME_TEST_LOG"
            elif [ "$3" = "${COPILOT_HOME:-$HOME/.copilot}/settings.json" ]; then
              printf 'exec:node validate-copilot-settings\n' >> "$RUNTIME_TEST_LOG"
              "$RUNTIME_TEST_REAL_NODE" "$@"
            else
              fail "unexpected node -e arguments"
            fi
            ;;
          "$RUNTIME_TEST_REPO_ROOT/ai-tools/bin/merge-json.mjs")
            [ -x "${RUNTIME_TEST_REAL_NODE:?}" ] ||
              fail "real node is unavailable for merge-json helper"
            [ "$#" -ge 3 ] || fail "unexpected merge-json arguments: $*"
            printf 'exec:node merge-json:%s\n' "$(basename "$2")" >> "$RUNTIME_TEST_LOG"
            "$RUNTIME_TEST_REAL_NODE" "$@"
            ;;
          "$RUNTIME_TEST_REPO_ROOT/ai-tools/bin/aperture-config.mjs")
            printf 'exec:node aperture-config:%s\n' "$2" >> "$RUNTIME_TEST_LOG"
            "$RUNTIME_TEST_REAL_NODE" "$@"
            ;;
          "$RUNTIME_TEST_REPO_ROOT/ai-tools/bin/migrate-mcp-adapter.mjs")
            [ -x "${RUNTIME_TEST_REAL_NODE:?}" ] ||
              fail "real node is unavailable for MCP adapter migration helper"
            [ "$#" -eq 3 ] || fail "unexpected MCP adapter migration arguments: $*"
            printf 'exec:node migrate-mcp-adapter:%s\n' "$(basename "$2")" >> "$RUNTIME_TEST_LOG"
            "$RUNTIME_TEST_REAL_NODE" "$@"
            ;;
          *)
            fail "unexpected node arguments: $*"
            ;;
        esac
        ;;
      npx)
        if [ "$#" -eq 1 ] && [ "$1" = "--version" ]; then
          printf 'exec:npx --version\n' >> "$RUNTIME_TEST_LOG"
          printf '10.0.0\n'
        else
          case "$*" in
            "-y skills add herdrdev/herdr --skill herdr --agent pi github-copilot -g -y")
              printf 'exec:npx skills add\n' >> "$RUNTIME_TEST_LOG"
              ;;
            "-y skills remove herdr -g -y")
              rm -rf \
                "$HOME/.agents/skills/herdr" \
                "$HOME/.pi/agent/skills/herdr" \
                "$HOME/.copilot/skills/herdr"
              printf 'exec:npx skills remove\n' >> "$RUNTIME_TEST_LOG"
              ;;
            *)
              fail "unexpected npx arguments: $*"
              ;;
          esac
        fi
        ;;
      pi)
        subcommand="${1:-}"
        shift || true
        case "$subcommand" in
          --version)
            [ "$#" -eq 0 ] || fail "unexpected pi --version arguments: $*"
            printf 'exec:pi --version\n' >> "$RUNTIME_TEST_LOG"
            printf '0.87.1\n'
            ;;
          list)
            [ "$#" -eq 0 ] || fail "unexpected pi list arguments: $*"
            printf 'exec:pi list\n' >> "$RUNTIME_TEST_LOG"
            if [ "${RUNTIME_TEST_PI_LIST_FAILURE:-0}" = "1" ]; then
              printf 'mock pi list stderr\n' >&2
              exit 73
            fi
            # Mirror real `pi list` output: styled section headers, a
            # " (filtered)" display suffix, and a project scope the installer
            # must ignore.
            printf '\033[1mUser packages:\033[22m\n'
            printf '  %s\n    /mock/unmanaged\n' "$RUNTIME_TEST_UNMANAGED_PACKAGE_SOURCE"
            if [ -n "${RUNTIME_TEST_PI_LIST_SOURCE:-}" ] &&
              [ ! -f "$RUNTIME_TEST_STATE/listed-source-removed" ]; then
              printf '  %s\n    /mock/listed\n' "$RUNTIME_TEST_PI_LIST_SOURCE"
            fi
            while IFS= read -r managed_source; do
              [ -n "$managed_source" ] || continue
              marker="$RUNTIME_TEST_STATE/package-$(sanitize_source "$managed_source")"
              if [ -s "$marker" ]; then
                # A version-pinned entry must count as already installed.
                printf '  %s@%s\n    /mock/managed\n' "$managed_source" "$(cat "$marker")"
              elif [ -f "$marker" ]; then
                printf '  %s\n    /mock/managed\n' "$managed_source"
              fi
            done <<<"$RUNTIME_TEST_MANAGED_PACKAGE_SOURCES"
            if [ -f "$RUNTIME_TEST_STATE/pi-installed" ]; then
              printf '  %s%s\n    /mock/installed\n' \
                "$RUNTIME_TEST_SOURCE" "${RUNTIME_TEST_PI_LIST_SUFFIX:-}"
            fi
            printf '\n\033[1mProject packages:\033[22m\n'
            printf '  npm:pi-subagents@0.1.0\n    /mock/project-pinned\n'
            printf '  git:github.com/maxedapps/pi-subagents-herdr@2222222222222222222222222222222222222222\n'
            printf '    /mock/project-legacy\n'
            ;;
          update)
            [ "$#" -eq 2 ] && [ "$1" = "--extension" ] &&
              [ "$2" = "$RUNTIME_TEST_SOURCE" ] ||
              fail "unexpected pi update arguments: $*"
            [ -f "$RUNTIME_TEST_STATE/pi-installed" ] ||
              fail "pi update ran before pi install"
            printf 'exec:pi update:%s\n' "$2" >> "$RUNTIME_TEST_LOG"
            ;;
          remove)
            [ "$#" -eq 1 ] && [ -n "${RUNTIME_TEST_PI_LIST_SOURCE:-}" ] &&
              [ "$1" = "$RUNTIME_TEST_PI_LIST_SOURCE" ] ||
              fail "unexpected pi remove arguments: $*"
            printf 'exec:pi remove:%s\n' "$1" >> "$RUNTIME_TEST_LOG"
            : > "$RUNTIME_TEST_STATE/listed-source-removed"
            ;;
          install)
            [ "$#" -eq 1 ] || fail "unexpected pi install arguments: $*"
            if [ "$1" = "$RUNTIME_TEST_SOURCE" ]; then
              : > "$RUNTIME_TEST_STATE/pi-installed"
            elif is_managed_package_source "$1"; then
              : > "$RUNTIME_TEST_STATE/package-$(sanitize_source "$1")"
            else
              fail "unexpected pi install arguments: $*"
            fi
            printf 'exec:pi install:%s\n' "$1" >> "$RUNTIME_TEST_LOG"
            ;;
          *)
            fail "unexpected pi arguments: $subcommand $*"
            ;;
        esac
        ;;
      herdr)
        if [ "$#" -eq 1 ] && [ "$1" = "--version" ]; then
          printf 'exec:herdr --version\n' >> "$RUNTIME_TEST_LOG"
          printf 'herdr 0.9.1\n'
        elif [ "$#" -eq 1 ] && [ "$1" = "--skill" ]; then
          printf 'exec:herdr --skill\n' >> "$RUNTIME_TEST_LOG"
          if [ "${RUNTIME_TEST_HERDR_SKILL_FAILURE:-0}" = "1" ]; then
            printf 'mock herdr skill failure\n' >&2
            exit 74
          fi
          cat <<'SKILL'
---
name: herdr
description: Generated Herdr skill
---
SKILL
        elif [ "$#" -eq 3 ] && [ "$1" = "integration" ] &&
          [ "$2" = "install" ] &&
          { [ "$3" = "pi" ] || [ "$3" = "copilot" ]; }; then
          printf 'exec:herdr integration %s\n' "$3" >> "$RUNTIME_TEST_LOG"
          if [ "$3" = "copilot" ]; then
            # A real settings reader/writer: preflight rejection must happen
            # before this could expose invalid input or follow a local symlink.
            "$RUNTIME_TEST_REAL_NODE" -e "
              const fs = require('node:fs');
              const path = process.argv[1];
              const value = fs.existsSync(path)
                ? JSON.parse(fs.readFileSync(path, 'utf8')) : {};
              value.mockHerdrIntegration = { enabled: true };
              fs.writeFileSync(path, JSON.stringify(value));
            " "${COPILOT_HOME:-$HOME/.copilot}/settings.json"
            : > "$RUNTIME_TEST_STATE/herdr-settings-write"
          fi
        else
          fail "unexpected herdr arguments: $*"
        fi
        ;;
      qmd)
        [ "$#" -eq 1 ] && [ "$1" = "--version" ] ||
          fail "unexpected qmd arguments: $*"
        [ -f "$RUNTIME_TEST_STATE/qmd-installed" ] ||
          fail "qmd version checked before install"
        printf 'exec:qmd --version\n' >> "$RUNTIME_TEST_LOG"
        if [ "${RUNTIME_TEST_QMD_VERSION_FAILURE:-0}" = "1" ]; then
          printf 'mock qmd version failure\n' >&2
          exit 76
        fi
        printf 'qmd 0.1.0\n'
        ;;
      *)
        fail "unexpected runtime: $runtime"
        ;;
    esac
    ;;
  *)
    fail "unexpected action: $action"
    ;;
esac
EOF
  chmod 755 "$destination"
}

write_prerequisite_mocks() {
  local destination="$1"
  cat > "$destination/git" <<'EOF'
#!/bin/bash
set -euo pipefail
[ "$#" -eq 1 ] && [ "$1" = "--version" ] || exit 1
printf 'git version 2.55.0\n'
EOF
  cat > "$destination/curl" <<'EOF'
#!/bin/bash
exit 0
EOF
  cat > "$destination/uname" <<'EOF'
#!/bin/bash
set -euo pipefail
printf '%s\n' "${RUNTIME_TEST_UNAME:?}"
EOF
  cat > "$destination/copilot" <<'EOF'
#!/bin/bash
set -euo pipefail
: > "${RUNTIME_TEST_MARKERS:?}/system-copilot"
exit 99
EOF
  chmod 755 \
    "$destination/git" \
    "$destination/curl" \
    "$destination/uname" \
    "$destination/copilot"
}

write_lockf_mock() {
  local destination="$1"
  cat > "$destination/lockf" <<'EOF'
#!/bin/bash
set -euo pipefail
: > "${RUNTIME_TEST_MARKERS:?}/invoked-lockf"
exit 99
EOF
  chmod 755 "$destination/lockf"
}

write_brew_mock() {
  local destination="$1"
  cat > "$destination/brew" <<'EOF'
#!/bin/bash
set -euo pipefail
printf 'exec:brew:%s\n' "$*" >> "${RUNTIME_TEST_LOG:?}"
EOF
  chmod 755 "$destination/brew"
}

write_failing_brew_mock() {
  local destination="$1"
  cat > "$destination/brew" <<'EOF'
#!/bin/bash
set -euo pipefail
printf 'exec:brew:%s\n' "$*" >> "${RUNTIME_TEST_LOG:?}"
exit 66
EOF
  chmod 755 "$destination/brew"
}

write_system_runtime_mocks() {
  local destination="$1" runtime
  for runtime in node npx pi herdr qmd; do
    cat > "$destination/$runtime" <<'EOF'
#!/bin/bash
set -euo pipefail
runtime="${0##*/}"
: > "${RUNTIME_TEST_MARKERS:?}/system-$runtime"
case "$runtime:${1:-}" in
  node:-p) printf '99.0.0\n' ;;
  node:-e) ;;
  npx:--version) printf '99.0.0\n' ;;
  pi:--version) printf '99.0.0\n' ;;
  herdr:--version) printf 'herdr 99.0.0\n' ;;
esac
EOF
    chmod 755 "$destination/$runtime"
  done
}

write_stale_shims() {
  local destination="$1" runtime
  mkdir -p "$destination"
  for runtime in mise node npx pi herdr qmd; do
    cat > "$destination/$runtime" <<'EOF'
#!/bin/bash
set -euo pipefail
runtime="${0##*/}"
: > "${RUNTIME_TEST_MARKERS:?}/stale-$runtime"
exit 99
EOF
    chmod 755 "$destination/$runtime"
  done
}

setup_fixture() {
  local root="$1" system_runtimes="$2" with_lockf="$3"

  mkdir -p \
    "$root/system-bin" \
    "$root/home" \
    "$root/state" \
    "$root/markers"
  : > "$root/mise.log"
  mark_package_installed "$root" "$PREINSTALLED_MANAGED_PACKAGE"
  printf '0.32.0' > "$root/state/package-$(sanitize_source "$PREINSTALLED_MANAGED_PACKAGE")"
  link_installer_utilities "$root/common-bin"
  write_prerequisite_mocks "$root/system-bin"
  write_mise_mock "$root/system-bin/mise"
  write_stale_shims "$root/home/.local/share/mise/shims"
  if [ "$system_runtimes" = "yes" ]; then
    write_system_runtime_mocks "$root/system-bin"
  fi
  if [ "$with_lockf" = "yes" ]; then
    write_lockf_mock "$root/system-bin"
  fi
}

run_installer() {
  local root="$1" system_name="$2" pi_list_failure="$3" pi_list_source="${4:-}"
  local pi_agent_dir="${RUNTIME_TEST_PI_AGENT_DIR:-$root/pi-agent}"
  # An explicit empty override exercises the installer's default personal home.
  local copilot_home="${RUNTIME_TEST_COPILOT_HOME-$root/copilot-home}"
  local managed_package_sources real_node

  managed_package_sources="$(printf '%s\n' "${MANAGED_PACKAGE_SOURCES[@]}")"
  real_node="$(command -v node || true)"

  env -i \
    HOME="$root/home" \
    PATH="$root/system-bin:$root/common-bin" \
    COPILOT_HOME="$copilot_home" \
    PI_CODING_AGENT_DIR="$pi_agent_dir" \
    CLAUDE_CONFIG_DIR="${RUNTIME_TEST_CLAUDE_CONFIG_DIR:-}" \
    BIN_DIR="$root/local-bin" \
    DOTFILES_AI_TOOLS_SKIP_APERTURE="${RUNTIME_TEST_SKIP_APERTURE:-0}" \
    SKIP_HERDR_SKILL="${RUNTIME_TEST_SKIP_HERDR_SKILL:-0}" \
    ANTHROPIC_AUTH_TOKEN="${RUNTIME_TEST_ANTHROPIC_AUTH_TOKEN:-}" \
    RUNTIME_TEST_LOG="$root/mise.log" \
    RUNTIME_TEST_MANAGED_PACKAGE_SOURCES="$managed_package_sources" \
    RUNTIME_TEST_QMD_SOURCE="$QMD_SOURCE" \
    RUNTIME_TEST_QMD_VERSION_FAILURE="${RUNTIME_TEST_QMD_VERSION_FAILURE:-0}" \
    RUNTIME_TEST_MARKERS="$root/markers" \
    RUNTIME_TEST_HERDR_SKILL_FAILURE="${RUNTIME_TEST_HERDR_SKILL_FAILURE:-0}" \
    RUNTIME_TEST_PI_LIST_FAILURE="$pi_list_failure" \
    RUNTIME_TEST_PI_LIST_SOURCE="$pi_list_source" \
    RUNTIME_TEST_PI_LIST_SUFFIX="${RUNTIME_TEST_PI_LIST_SUFFIX:-}" \
    RUNTIME_TEST_REAL_NODE="$real_node" \
    RUNTIME_TEST_REPO_ROOT="$REPO_ROOT" \
    RUNTIME_TEST_SOURCE="$SUBAGENTS_SOURCE" \
    RUNTIME_TEST_UNMANAGED_PACKAGE_SOURCE="$UNMANAGED_PACKAGE_SOURCE" \
    RUNTIME_TEST_STATE="$root/state" \
    RUNTIME_TEST_UNAME="$system_name" \
    /bin/bash "$INSTALLER" ${RUNTIME_TEST_INSTALLER_ARG:+"$RUNTIME_TEST_INSTALLER_ARG"}
}

assert_no_runtime_markers() {
  local name="$1" root="$2" runtime_marker

  for runtime_marker in "$root/markers"/*; do
    [ ! -e "$runtime_marker" ] ||
      fail "$name invoked unconfigured runtime marker $runtime_marker"
  done
}

run_installed_jev() {
  local root="$1" caller_path="$2"
  shift 2
  local real_node
  real_node="$(command -v node)"
  (
    cd "$root/outside"
    env -i HOME="$root/home" PATH="$caller_path" \
      RUNTIME_TEST_REPO_ROOT="$REPO_ROOT" \
      RUNTIME_TEST_REAL_NODE="$real_node" \
      RUNTIME_TEST_LOG="$root/mise.log" \
      RUNTIME_TEST_MARKERS="$root/markers" \
      RUNTIME_TEST_MANAGED_NODE_MISSING="${RUNTIME_TEST_MANAGED_NODE_MISSING:-0}" \
      "$root/local-bin/jev-route" "$@"
  )
}

assert_no_agent_stack_mutations() {
  local name="$1" root="$2" package_source

  assert_count 0 "exec:pi install:$SUBAGENTS_SOURCE" "$root/mise.log"
  assert_count 0 "exec:pi update:$SUBAGENTS_SOURCE" "$root/mise.log"
  for package_source in "${MANAGED_PACKAGE_SOURCES[@]}"; do
    assert_count 0 "exec:pi install:$package_source" "$root/mise.log"
  done
  if grep -q '^exec:pi remove:' "$root/mise.log"; then
    fail "$name removed Pi packages before validating package state"
  fi
  assert_count 0 "exec:npx skills add" "$root/mise.log"
  assert_count 0 "exec:npx skills remove" "$root/mise.log"
  assert_count 0 "exec:herdr integration pi" "$root/mise.log"
  assert_count 0 "exec:herdr integration copilot" "$root/mise.log"
  assert_count 0 "exec:herdr --skill" "$root/mise.log"
  [ ! -e "$root/pi-agent/settings.json" ] ||
    fail "$name installed shared settings before validating package state"
  [ ! -e "$root/pi-agent/mcp.json" ] ||
    fail "$name installed MCP config before validating package state"
  [ ! -e "$root/pi-agent/catppuccin-footer.json" ] ||
    fail "$name installed footer config before validating package state"
  [ ! -e "$root/pi-agent/extensions/reviewer-git.ts" ] ||
    fail "$name installed the repository-owned extension before validating package state"
  [ ! -e "$root/pi-agent/extensions/subagent-status.ts" ] ||
    fail "$name installed the subagent status extension before validating package state"
  [ ! -e "$root/pi-agent/agents/reviewer.md" ] ||
    fail "$name installed profiles before validating package state"
  [ ! -e "$root/copilot-home" ] ||
    fail "$name installed the Copilot integration before validating package state"
  [ ! -e "$root/local-bin" ] ||
    fail "$name installed wrappers before validating package state"
}

assert_reviewer_profile() {
  local name="$1" agent_dir="$2"

  assert_symlink_to \
    "$REPO_ROOT/ai-tools/profiles/reviewer.md" \
    "$agent_dir/agents/reviewer.md"
  grep -Fxq "extensions: ../extensions/reviewer-git.ts" \
    "$agent_dir/agents/reviewer.md" ||
    fail "$name reviewer profile does not load reviewer-git.ts relatively"
  # pi-subagents resolves ../ entries from the agent file's directory.
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/extensions/reviewer-git.ts" \
    "$agent_dir/agents/../extensions/reviewer-git.ts"
}

assert_shared_config() {
  local name="$1" agent_dir="$2" profile

  assert_json "$agent_dir/settings.json" \
    "value.\$schema === \"https://pi.dev/schemas/settings.schema.json\"" \
    "$name settings merge did not apply the shared schema annotation"
  assert_json "$agent_dir/settings.json" \
    'value.localOnly === true && value.lastChangelogVersion === "0.1.0" && value.packages[0] === "keep"' \
    "$name settings merge dropped local keys"
  assert_json "$agent_dir/settings.json" \
    'value.defaultProvider === "github-copilot" && value.defaultModel === "gpt-6.1-sol" && value.defaultThinkingLevel === "medium" && value.theme === "system" && value.tuiMode === "fullscreen" && value.quietStartup === "header"' \
    "$name settings merge did not apply shared top-level values"
  assert_json "$agent_dir/settings.json" \
    'value.subagents.localSetting === "preserved" && value.subagents.agentOverrides.worker.model === "github-copilot/claude-sonnet-5.5" && value.subagents.agentOverrides.scout.model === "github-copilot/gpt-6-luna" && value.subagents.agentOverrides.researcher.model === "github-copilot/gemini-4-argon" && value.subagents.agentOverrides.reviewer.model === "github-copilot/claude-opus-5.5" && value.subagents.agentOverrides.oracle.model === "github-copilot/gpt-6.2-astra" && value.subagents.agentOverrides.localOnly.description === "preserved"' \
    "$name settings merge did not preserve or override nested subagent values"
  assert_json "$agent_dir/extensions/subagent/config.json" \
    'value.fleetView === true && value.asyncWidget === false && value.authorityPolicy.inspectorOpen === "auto" && value.authorityPolicy.projectOpen === "confirm"' \
    "$name subagent config merge did not preserve local policy and apply shared rich-view defaults"
  assert_json "$agent_dir/mcp.json" \
    'value.mcpServers.other.command === "other" && value.mcpServers.playwright.description.includes("Playwright") && value.mcpServers.playwright.command === "npx" && value.mcpServers.playwright.args.join(" ") === "-y @playwright/mcp@latest --browser firefox" && value.mcpServers.context7.description.includes("Context7") && value.mcpServers.context7.command === "npx" && value.mcpServers.context7.args.join(" ") === "-y @upstash/context7-mcp@latest"' \
    "$name MCP merge did not preserve other servers and configure shared servers"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/catppuccin-footer.json" \
    "$agent_dir/catppuccin-footer.json"
  for profile in council-gpt.md council-claude.md council-gemini.md; do
    assert_symlink_to \
      "$REPO_ROOT/ai-tools/profiles/$profile" \
      "$agent_dir/agents/$profile"
  done
}

run_success_scenario() {
  local name="$1" system_runtimes="$2" system_name="$3" with_lockf="$4"
  local RUNTIME_TEST_PI_LIST_SUFFIX="${5:-}"
  local root="$tmp/$name"
  local log="$root/mise.log"
  local first_output="$root/first.out"
  local second_output="$root/second.out"
  local package_source missing_output

  setup_fixture "$root" "$system_runtimes" "$with_lockf"
  mkdir -p \
    "$root/home/.agents/skills/herdr" \
    "$root/pi-agent/agents" \
    "$root/pi-agent/extensions/subagent" \
    "$root/pi-agent/skills"
  printf 'standalone herdr skill\n' > "$root/home/.agents/skills/herdr/SKILL.md"
  ln -s "$root/home/.agents/skills/herdr" "$root/pi-agent/skills/herdr"
  printf 'standalone herdr integration\n' > "$root/pi-agent/extensions/herdr-agent-state.ts"
  cat > "$root/pi-agent/settings.json" <<'JSON'
{
  "lastChangelogVersion": "0.1.0",
  "defaultProvider": "old-provider",
  "packages": ["keep"],
  "localOnly": true,
  "subagents": {
    "localSetting": "preserved",
    "agentOverrides": {
      "worker": { "model": "old-provider/old-model" },
      "localOnly": { "description": "preserved" }
    }
  }
}
JSON
  cat > "$root/pi-agent/extensions/subagent/config.json" <<'JSON'
{
  "fleetView": false,
  "asyncWidget": true,
  "authorityPolicy": {
    "projectOpen": "confirm"
  }
}
JSON
  cat > "$root/pi-agent/mcp.json" <<'JSON'
{
  "mcpServers": {
    "other": {
      "command": "other"
    },
    "playwright": {
      "command": "old-playwright"
    }
  }
}
JSON
  cp "$REPO_ROOT/ai-tools/catppuccin-footer.json" \
    "$root/pi-agent/catppuccin-footer.json"
  cp "$REPO_ROOT/ai-tools/extensions/reviewer-git.ts" \
    "$root/pi-agent/extensions/reviewer-git.ts"
  cp "$REPO_ROOT/ai-tools/profiles/reviewer.md" \
    "$root/pi-agent/agents/reviewer.md"

  if ! run_installer "$root" "$system_name" 0 >"$first_output" 2>&1; then
    cat "$first_output" >&2
    fail "$name first installer run failed"
  fi

  if ! run_installer "$root" "$system_name" 0 >"$second_output" 2>&1; then
    cat "$second_output" >&2
    fail "$name second installer run failed"
  fi

  assert_count 2 "trust:$REPO_ROOT/mise/config.toml" "$log"
  assert_count 2 "install:node npm pi herdr $QMD_SOURCE go go:github.com/tailscale/aperture-cli/cmd/aperture" "$log"
  assert_count 2 "reshim" "$log"
  assert_count 2 "which:qmd" "$log"
  assert_count 2 "exec:qmd --version" "$log"
  assert_count 2 "exec:node -p" "$log"
  assert_count 2 "exec:node -e" "$log"
  assert_count 2 "exec:npx --version" "$log"
  assert_count 0 "exec:npx skills add" "$log"
  assert_count 2 "exec:npx skills remove" "$log"
  assert_count 2 "exec:pi --version" "$log"
  assert_count 2 "exec:pi list" "$log"
  assert_count 1 "exec:pi install:$SUBAGENTS_SOURCE" "$log"
  assert_count 1 "exec:pi update:$SUBAGENTS_SOURCE" "$log"
  for package_source in "${MANAGED_PACKAGE_SOURCES[@]}"; do
    if [ "$package_source" = "$PREINSTALLED_MANAGED_PACKAGE" ]; then
      assert_count 0 "exec:pi install:$package_source" "$log"
      assert_contains "$package_source is already installed" "$first_output"
    else
      assert_count 1 "exec:pi install:$package_source" "$log"
      assert_contains "$package_source is already installed" "$second_output"
    fi
  done
  assert_count 0 "exec:pi remove:$UNMANAGED_PACKAGE_SOURCE" "$log"
  assert_contains "updated $SUBAGENTS_SOURCE" "$second_output"
  if grep -q '^exec:pi remove:' "$log"; then
    fail "$name removed a Pi package without a superseded source"
  fi
  assert_count 2 "exec:herdr --version" "$log"
  assert_count 2 "exec:herdr --skill" "$log"
  assert_count 0 "exec:herdr integration pi" "$log"
  assert_count 2 "exec:herdr integration copilot" "$log"

  assert_no_runtime_markers "$name" "$root"

  assert_symlink_to \
    "$REPO_ROOT/ai-tools/extensions/reviewer-git.ts" \
    "$root/pi-agent/extensions/reviewer-git.ts"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/extensions/subagent-status.ts" \
    "$root/pi-agent/extensions/subagent-status.ts"
  [ ! -e "$root/pi-agent/extensions/herdr-agent-state.ts" ] ||
    fail "$name did not remove the standalone Herdr Pi lifecycle integration"
  assert_not_exists "$root/home/.agents/skills/herdr"
  assert_not_exists "$root/pi-agent/skills/herdr"
  assert_contains "description: Generated Herdr skill" "$root/copilot-home/skills/herdr/SKILL.md"
  [ ! -L "$root/copilot-home/skills/herdr" ] ||
    fail "$name left Copilot's Herdr skill linked to the removed canonical skill"
  assert_reviewer_profile "$name" "$root/pi-agent"
  assert_shared_config "$name" "$root/pi-agent"
  [ -d "$root/copilot-home" ] ||
    fail "$name did not honor COPILOT_HOME"
  assert_symlink_to "$REPO_ROOT/ai-tools/copilot/agents" "$root/copilot-home/agents"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/copilot/instructions/dotfiles-coordinator.instructions.md" \
    "$root/copilot-home/instructions/dotfiles-coordinator.instructions.md"
  assert_symlink_to "$REPO_ROOT/ai-tools/copilot/prompts/coordinator-tick.md" \
    "$root/copilot-home/prompts/coordinator-tick.md"
  assert_not_exists "$root/home/.copilot"
  assert_not_exists "$root/home/.config/copilot"
  for agent in docs-sync planner reviewer scout shell-linter worker; do
    [ -f "$root/copilot-home/agents/$agent.agent.md" ] ||
      fail "$name did not expose the $agent Copilot agent under COPILOT_HOME"
  done
  assert_contains "linked Copilot agents directory" "$first_output"
  assert_contains "Copilot agents directory is linked" "$second_output"
  assert_contains "dotfiles-coordinator.instructions.md is linked" "$second_output"
  assert_contains "coordinator-tick.md is linked" "$second_output"
  assert_contains "copilot instruction list --json" "$first_output"
  assert_contains "/every 10m Read $root/copilot-home/prompts/coordinator-tick.md" "$first_output"
  assert_contains "Existing copilot-instructions.md and unrelated personal instructions are preserved." "$first_output"
  assert_contains "No schedule was started." "$first_output"
  assert_contains "linked reviewer-git.ts" "$first_output"
  assert_contains "reviewer-git.ts is linked" "$second_output"
  assert_contains "linked subagent-status.ts" "$first_output"
  assert_contains "subagent-status.ts is linked" "$second_output"
  assert_contains "settings.json is up to date" "$second_output"
  assert_contains "mcp.json is up to date" "$second_output"
  assert_contains "catppuccin-footer.json is linked" "$second_output"
  assert_contains "reviewer.md is linked" "$second_output"
  assert_contains "council-gpt.md is linked" "$second_output"
  assert_contains "council-claude.md is linked" "$second_output"
  assert_contains "council-gemini.md is linked" "$second_output"
  assert_contains "cp \"$REPO_ROOT/ai-tools/templates/AGENTS.md\" ./AGENTS.md" "$first_output"
  assert_contains "GitHub Issues are the only authoritative work-tracking source." "$first_output"
  assert_contains "Search existing open issues before creating work" "$first_output"
  assert_contains "Record why, testable acceptance criteria, a researched plan and explicit dependencies." "$first_output"
  assert_contains "Use sub-issues and fully qualified links for cross-repository dependencies." "$first_output"
  assert_contains "Comment progress, actual check results and blockers; keep issues open until delivery." "$first_output"
  assert_contains "Use issue-N branches and PR bodies with Closes #N; the coordinator owns finalization." "$first_output"
  assert_contains "Do not maintain a parallel local task file/database or mirrored task store." "$first_output"
  assert_no_backlog_tracking "$first_output" "$root/mise.log"
  assert_no_backlog_tracking "$second_output" "$root/mise.log"
  assert_contains "ruleset requiring CI before merge" "$first_output"

  assert_symlink_to "$REPO_ROOT/ai-tools/bin/jev-route" "$root/local-bin/jev-route"
  assert_contains "linked jev-route" "$first_output"
  assert_contains "jev-route is linked" "$second_output"
  assert_not_exists "$root/local-bin/jev-route.backup"
  mkdir -p "$root/outside" "$root/old-bin" "$root/home/.local/bin"
  ln -s "$root/system-bin/mise" "$root/home/.local/bin/mise"
  cp "$root/home/.local/share/mise/shims/node" "$root/old-bin/node"
  [ "$(run_installed_jev "$root" "$root/common-bin" \
    --summary 'Review an existing synthetic change')" = '{"agent":null,"reason":"dry_run"}' ] ||
    fail "$name outside-checkout dry run failed without caller Node or mise on PATH"
  [ "$(run_installed_jev "$root" "$root/old-bin:$root/system-bin:$root/common-bin" \
    --dry-run --summary 'Review an existing synthetic change')" = '{"agent":null,"reason":"dry_run"}' ] ||
    fail "$name outside-checkout dry run selected old caller Node"
  [ "$(printf 'Synthetic review task' | run_installed_jev "$root" "$root/common-bin" \
    --dry-run)" = '{"agent":null,"reason":"dry_run"}' ] ||
    fail "$name launcher did not preserve stdin"
  assert_count 3 "which:node:installed" "$log"
  if missing_output="$(RUNTIME_TEST_MANAGED_NODE_MISSING=1 run_installed_jev \
    "$root" "$root/old-bin:$root/system-bin:$root/common-bin" \
    --dry-run --summary 'Review an existing synthetic change')"; then
    fail "$name launcher accepted missing managed Node"
  fi
  [ "$missing_output" = '{"agent":null,"reason":"runtime_unavailable"}' ] ||
    fail "$name launcher did not fail closed for missing managed Node"
  assert_count 1 "which:node:missing" "$log"
  assert_no_runtime_markers "$name" "$root"
  printf '%s installed-jev offline Node-only outside-checkout/no-node/old-node/stdin/missing-runtime passed\n' "$name"

  if [ "$system_name" = "Darwin" ]; then
    assert_symlink_to "$REPO_ROOT/ai-tools/bin/xbuild" "$root/local-bin/xbuild"
    [ -x "$root/local-bin/xbuild" ] || fail "$name installed a non-executable xbuild"
    assert_contains "linked xbuild" "$first_output"
    assert_contains "xbuild is linked" "$second_output"
    printf 'PASS: xbuild symlink install and rerun\n'
  else
    [ ! -e "$root/local-bin/xbuild" ] ||
      fail "$name unexpectedly installed xbuild on $system_name"
  fi
}

run_xbuild_symlink_migration() {
  local kind root dst output
  for kind in matching-copy local-file directory wrong-link dangling-link; do
    # Spaces exercise BIN_DIR quoting as well as the existing safe-link helper.
    root="$tmp/xbuild migration $kind"
    dst="$root/local-bin/xbuild"
    output="$root/install.out"
    setup_fixture "$root" "no" "yes"
    mkdir -p "$root/local-bin" "$dst.backup.2"
    printf 'existing backup\n' > "$dst.backup"
    ln -s "$root/missing-backup-target" "$dst.backup.1"
    printf 'existing directory backup\n' > "$dst.backup.2/keep"
    case "$kind" in
      matching-copy) cp "$REPO_ROOT/ai-tools/bin/xbuild" "$dst" ;;
      local-file) printf 'local xbuild\n' > "$dst" ;;
      directory)
        mkdir "$dst"
        printf 'local directory\n' > "$dst/keep"
        ;;
      wrong-link)
        printf 'unrelated command\n' > "$root/other-command"
        ln -s "$root/other-command" "$dst"
        ;;
      dangling-link) ln -s "$root/missing-command" "$dst" ;;
    esac

    if ! run_installer "$root" "Darwin" 0 >"$output" 2>&1; then
      cat "$output" >&2
      fail "xbuild $kind migration failed"
    fi
    assert_symlink_to "$REPO_ROOT/ai-tools/bin/xbuild" "$dst"
    [ -x "$dst" ] || fail "xbuild $kind migration lost executable mode"
    case "$kind" in
      matching-copy) assert_not_exists "$dst.backup.3" ;;
      local-file) assert_contains 'local xbuild' "$dst.backup.3" ;;
      directory) assert_contains 'local directory' "$dst.backup.3/keep" ;;
      wrong-link)
        assert_symlink_to "$root/other-command" "$dst.backup.3"
        assert_contains 'unrelated command' "$root/other-command"
        ;;
      dangling-link) assert_symlink_to "$root/missing-command" "$dst.backup.3" ;;
    esac

    if ! run_installer "$root" "Darwin" 0 >"$output" 2>&1; then
      cat "$output" >&2
      fail "xbuild $kind rerun failed"
    fi
    assert_symlink_to "$REPO_ROOT/ai-tools/bin/xbuild" "$dst"
    assert_contains 'xbuild is linked' "$output"
    assert_contains 'existing backup' "$dst.backup"
    assert_symlink_to "$root/missing-backup-target" "$dst.backup.1"
    assert_contains 'existing directory backup' "$dst.backup.2/keep"
    assert_not_exists "$dst.backup.4"
    assert_no_runtime_markers "xbuild $kind" "$root"
    printf 'PASS: xbuild symlink migration (%s)\n' "$kind"
  done
}

assert_no_backlog_tracking() {
  local output="$1" log_file="$2" forbidden
  for forbidden in Backlog backlog BACKLOG_CWD; do
    assert_not_contains "$forbidden" "$output"
    assert_not_contains "$forbidden" "$log_file"
  done
  assert_not_contains "exec:brew:" "$log_file"
}

run_darwin_with_brew_does_not_install_tracking_tools() {
  local name="darwin-with-brew-does-not-install-tracking-tools"
  local root="$tmp/$name"
  local output="$root/install.out"

  setup_fixture "$root" "no" "yes"
  write_brew_mock "$root/system-bin"
  if ! run_installer "$root" "Darwin" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name installer run failed"
  fi

  assert_no_backlog_tracking "$output" "$root/mise.log"
  printf 'PASS %s\n' "$name"
}

run_darwin_with_existing_backlog_tools_skips_brew() {
  local name="darwin-with-existing-tracking-tools-skips-brew"
  local root="$tmp/$name"
  local output="$root/install.out"
  local tool

  setup_fixture "$root" "no" "yes"
  write_brew_mock "$root/system-bin"
  for tool in backlog backlog-sync; do
    cat > "$root/system-bin/$tool" <<'EOF'
#!/bin/bash
set -euo pipefail
: > "${RUNTIME_TEST_MARKERS:?}/invoked-backlog-tool"
exit 99
EOF
    chmod 755 "$root/system-bin/$tool"
  done

  if ! run_installer "$root" "Darwin" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name installer run failed"
  fi

  assert_no_backlog_tracking "$output" "$root/mise.log"
  assert_not_exists "$root/markers/invoked-backlog-tool"
  printf 'PASS %s\n' "$name"
}

run_darwin_with_failing_brew_is_not_invoked() {
  local name="darwin-with-failing-brew-is-not-invoked"
  local root="$tmp/$name"
  local output="$root/install.out"
  local status

  setup_fixture "$root" "no" "yes"
  write_failing_brew_mock "$root/system-bin"

  set +e
  run_installer "$root" "Darwin" 0 >"$output" 2>&1
  status=$?
  set -e

  [ "$status" -eq 0 ] || {
    cat "$output" >&2
    fail "$name installer exited with $status"
  }
  assert_no_backlog_tracking "$output" "$root/mise.log"
  assert_contains "AI/coding-agent tools installed." "$output"
  printf 'PASS %s\n' "$name"
}

run_darwin_no_lockf() {
  local name="darwin-without-lockf"
  local root="$tmp/$name"
  local output="$root/install.out"
  local status

  setup_fixture "$root" "no" "no"

  set +e
  run_installer "$root" "Darwin" 0 >"$output" 2>&1
  status=$?
  set -e

  [ "$status" -ne 0 ] || fail "$name unexpectedly succeeded"
  assert_contains "macOS lockf is required by xbuild" "$output"
  assert_not_contains "Installing mise-managed Node, Pi, and Herdr" "$output"
  [ ! -s "$root/mise.log" ] ||
    fail "$name invoked mise before rejecting missing lockf"
  [ ! -e "$root/pi-agent" ] ||
    fail "$name modified the Pi agent directory before rejecting missing lockf"
  [ ! -e "$root/copilot-home" ] ||
    fail "$name modified COPILOT_HOME before rejecting missing lockf"
  [ ! -e "$root/local-bin" ] ||
    fail "$name modified BIN_DIR before rejecting missing lockf"
  [ ! -e "$root/state/pi-installed" ] ||
    fail "$name modified Pi package state before rejecting missing lockf"
  assert_no_runtime_markers "$name" "$root"
}

run_pi_list_failure() {
  local name="pi-list-failure"
  local root="$tmp/$name"
  local output="$root/install.out"
  local status

  setup_fixture "$root" "no" "no"

  set +e
  run_installer "$root" "Linux" 1 >"$output" 2>&1
  status=$?
  set -e

  [ "$status" -ne 0 ] || fail "$name unexpectedly succeeded"
  assert_contains "mock pi list stderr" "$output"
  assert_contains "failed to inspect installed Pi packages" "$output"
  assert_not_contains "installed $SUBAGENTS_SOURCE" "$output"
  assert_count 1 "exec:pi list" "$root/mise.log"
  assert_no_agent_stack_mutations "$name" "$root"
  [ ! -e "$root/state/pi-installed" ] ||
    fail "$name changed Pi package state after inspection failed"
  assert_no_runtime_markers "$name" "$root"
}

run_qmd_version_failure() {
  local name="qmd-version-failure"
  local root="$tmp/$name"
  local output="$root/install.out"
  local status

  setup_fixture "$root" "no" "no"

  set +e
  RUNTIME_TEST_QMD_VERSION_FAILURE=1 \
    run_installer "$root" "Linux" 0 >"$output" 2>&1
  status=$?
  set -e

  [ "$status" -ne 0 ] || fail "$name unexpectedly succeeded"
  assert_contains "mock qmd version failure" "$output"
  assert_contains "mise-managed qmd is unavailable after installing $QMD_SOURCE" "$output"
  assert_count 1 "install:node npm pi herdr $QMD_SOURCE go go:github.com/tailscale/aperture-cli/cmd/aperture" "$root/mise.log"
  assert_count 1 "which:qmd" "$root/mise.log"
  assert_count 1 "exec:qmd --version" "$root/mise.log"
  assert_no_agent_stack_mutations "$name" "$root"
  assert_no_runtime_markers "$name" "$root"
}

run_skip_aperture() {
  local root="$tmp/skip-aperture" output="$tmp/skip-aperture/install.out" status
  setup_fixture "$root" "no" "no"
  set +e
  RUNTIME_TEST_SKIP_APERTURE=1 RUNTIME_TEST_QMD_VERSION_FAILURE=1 \
    run_installer "$root" "Linux" 0 >"$output" 2>&1
  status=$?
  set -e
  [ "$status" -ne 0 ] || fail "skip-aperture unexpectedly succeeded"
  assert_contains "mise-managed qmd is unavailable after installing $QMD_SOURCE" "$output"
  assert_count 1 "install:node npm pi herdr $QMD_SOURCE" "$root/mise.log"
  assert_not_contains "go:github.com/tailscale/aperture-cli/cmd/aperture" "$root/mise.log"
  printf 'PASS: skip Aperture selection and automatic installation\n'
}

run_invalid_settings_json() {
  local name="invalid-settings-json"
  local root="$tmp/$name"
  local output="$root/install.out"
  local status

  setup_fixture "$root" "no" "no"
  mkdir -p "$root/pi-agent"
  printf '{ invalid settings json\n' > "$root/pi-agent/settings.json"

  set +e
  run_installer "$root" "Linux" 0 >"$output" 2>&1
  status=$?
  set -e

  [ "$status" -ne 0 ] || fail "$name unexpectedly succeeded"
  assert_contains "invalid JSON in $root/pi-agent/settings.json" "$output"
  assert_contains "failed to merge settings.json" "$output"
  grep -Fxq '{ invalid settings json' "$root/pi-agent/settings.json" ||
    fail "$name changed invalid settings before aborting"
  assert_count 1 "exec:node merge-json:settings.json" "$root/mise.log"
  assert_count 0 "exec:node merge-json:config.json" "$root/mise.log"
  assert_count 0 "exec:pi install:$SUBAGENTS_SOURCE" "$root/mise.log"
  assert_count 0 "exec:pi update:$SUBAGENTS_SOURCE" "$root/mise.log"
  [ ! -e "$root/pi-agent/mcp.json" ] ||
    fail "$name installed MCP config after invalid settings"
  [ ! -e "$root/pi-agent/catppuccin-footer.json" ] ||
    fail "$name installed footer config after invalid settings"
  [ ! -e "$root/pi-agent/extensions/reviewer-git.ts" ] ||
    fail "$name installed extension after invalid settings"
  [ ! -e "$root/pi-agent/agents/reviewer.md" ] ||
    fail "$name installed profiles after invalid settings"
  assert_no_runtime_markers "$name" "$root"
}

run_herdr_skill_generation_failure() {
  local name="herdr-skill-generation-failure"
  local root="$tmp/$name"
  local output="$root/install.out"
  local status

  setup_fixture "$root" "no" "no"
  mkdir -p \
    "$root/home/.agents/skills/herdr" \
    "$root/pi-agent/skills" \
    "$root/copilot-home/skills/herdr"
  printf 'working standalone herdr skill\n' > "$root/home/.agents/skills/herdr/SKILL.md"
  ln -s "$root/home/.agents/skills/herdr" "$root/pi-agent/skills/herdr"
  printf 'working Copilot herdr skill\n' > "$root/copilot-home/skills/herdr/SKILL.md"

  set +e
  RUNTIME_TEST_HERDR_SKILL_FAILURE=1 \
    run_installer "$root" "Linux" 0 >"$output" 2>&1
  status=$?
  set -e

  [ "$status" -ne 0 ] || fail "$name unexpectedly succeeded"
  assert_contains "mock herdr skill failure" "$output"
  assert_contains "existing skills were left unchanged" "$output"
  assert_contains "working standalone herdr skill" "$root/home/.agents/skills/herdr/SKILL.md"
  [ -L "$root/pi-agent/skills/herdr" ] ||
    fail "$name removed the legacy Pi skill link before preparing its replacement"
  assert_contains "working Copilot herdr skill" "$root/copilot-home/skills/herdr/SKILL.md"
  assert_count 0 "exec:pi install:$PI_HERDR_SOURCE" "$root/mise.log"
  assert_count 0 "exec:npx skills remove" "$root/mise.log"
}

run_copilot_skill_publish_failure() {
  local name="copilot-skill-publish-failure"
  local root="$tmp/$name"
  local output="$root/install.out"
  local real_mv status

  setup_fixture "$root" "no" "no"
  mkdir -p \
    "$root/home/.agents/skills/herdr" \
    "$root/home/.copilot/skills/herdr" \
    "$root/pi-agent/skills"
  printf 'working standalone herdr skill\n' > "$root/home/.agents/skills/herdr/SKILL.md"
  printf 'working Copilot herdr skill\n' > "$root/home/.copilot/skills/herdr/SKILL.md"
  ln -s "$root/home/.agents/skills/herdr" "$root/pi-agent/skills/herdr"
  real_mv="$(command -v mv)"
  cat > "$root/system-bin/mv" <<EOF
#!/bin/bash
set -euo pipefail
if [[ "\${1:-}" == *"/.herdr-publish."* &&
  "\${2:-}" = "$root/home/.copilot/skills/herdr" ]]; then
  exit 75
fi
exec "$real_mv" "\$@"
EOF
  chmod 755 "$root/system-bin/mv"

  set +e
  RUNTIME_TEST_COPILOT_HOME="$root/home/.copilot" \
    run_installer "$root" "Linux" 0 >"$output" 2>&1
  status=$?
  set -e

  [ "$status" -ne 0 ] || fail "$name unexpectedly succeeded"
  assert_contains "failed to install the prepared Copilot Herdr skill" "$output"
  assert_not_contains "installed Copilot Herdr skill" "$output"
  assert_contains "working Copilot herdr skill" "$root/home/.copilot/skills/herdr/SKILL.md"
  assert_not_exists "$root/home/.agents/skills/herdr"
  [ -L "$root/pi-agent/skills/herdr" ] ||
    fail "$name removed the configured Pi skill link before publication completed"
  assert_count 1 "exec:pi install:$PI_HERDR_SOURCE" "$root/mise.log"
  assert_count 1 "exec:npx skills remove" "$root/mise.log"
  if find "$root/home/.copilot/skills" -maxdepth 1 \
    \( -name '.herdr-skill.*' -o -name '.herdr-publish.*' -o \
      -name '.herdr-backup.*' -o -name '.herdr-previous.*' \) \
    -print -quit |
    grep . >/dev/null; then
    fail "$name left a staging or backup directory behind"
  fi
}

run_migration() {
  local name="$1" listed_source="$2"
  local root="$tmp/$name"
  local log="$root/mise.log"
  local first_output="$root/first.out"
  local second_output="$root/second.out"
  local legacy_dir="$root/pi-agent/herdr-subagents/agents"

  setup_fixture "$root" "no" "no"
  mkdir -p "$legacy_dir"
  printf 'legacy reviewer\n' > "$legacy_dir/reviewer.md"
  printf 'legacy worker\n' > "$legacy_dir/worker.md"

  if ! run_installer "$root" "Linux" 0 "$listed_source" >"$first_output" 2>&1; then
    cat "$first_output" >&2
    fail "$name first installer run failed"
  fi
  if ! run_installer "$root" "Linux" 0 "$listed_source" >"$second_output" 2>&1; then
    cat "$second_output" >&2
    fail "$name second installer run failed"
  fi

  assert_count 1 "exec:pi remove:$listed_source" "$log"
  assert_count 1 "exec:pi install:$SUBAGENTS_SOURCE" "$log"
  assert_count 1 "exec:pi update:$SUBAGENTS_SOURCE" "$log"
  assert_contains "removed $listed_source" "$first_output"
  assert_contains "removed legacy profile $legacy_dir/reviewer.md" "$first_output"
  assert_contains "updated $SUBAGENTS_SOURCE" "$second_output"
  [ ! -e "$root/pi-agent/herdr-subagents" ] ||
    fail "$name left the legacy profile directory behind"
  assert_reviewer_profile "$name" "$root/pi-agent"
  assert_no_runtime_markers "$name" "$root"
}

run_memctx_upgrade_migration() {
  local name="memctx-upgrade-migration"
  local root="$tmp/$name"
  local log="$root/mise.log"
  local first_output="$root/first.out"
  local second_output="$root/second.out"

  setup_fixture "$root" "no" "no"

  if ! run_installer "$root" "Linux" 0 "$MEMCTX_SOURCE" >"$first_output" 2>&1; then
    cat "$first_output" >&2
    fail "$name first installer run failed"
  fi
  if ! run_installer "$root" "Linux" 0 "$MEMCTX_SOURCE" >"$second_output" 2>&1; then
    cat "$second_output" >&2
    fail "$name second installer run failed"
  fi

  assert_count 1 "exec:pi remove:$MEMCTX_SOURCE" "$log"
  assert_count 1 "exec:pi install:$PI_MEMORY_SOURCE" "$log"
  assert_count 1 "exec:pi install:$SUBAGENTS_SOURCE" "$log"
  assert_count 1 "exec:pi update:$SUBAGENTS_SOURCE" "$log"
  assert_contains "installed $PI_MEMORY_SOURCE" "$first_output"
  assert_contains "$PI_MEMORY_SOURCE is already installed" "$second_output"
  assert_contains "removed $MEMCTX_SOURCE" "$first_output"
  assert_contains "updated $SUBAGENTS_SOURCE" "$second_output"
  assert_reviewer_profile "$name" "$root/pi-agent"
  assert_no_runtime_markers "$name" "$root"
}

run_mcp_adapter_upgrade_migration() {
  local name="mcp-adapter-upgrade-migration"
  local root="$tmp/$name"
  local log="$root/mise.log"
  local output="$root/install.out"

  setup_fixture "$root" "no" "no"
  mkdir -p "$root/pi-agent"
  cat > "$root/pi-agent/mcp.json" <<'JSON'
{
  "mcpServers": {
    "existing": {
      "command": "existing"
    }
  }
}
JSON
  cat > "$root/pi-agent/mcp-adapter.json" <<'JSON'
{
  "mcpServers": {
    "legacyOnly": {
      "command": "legacy-only"
    },
    "__proto__": {
      "command": "proto-server"
    },
    "playwright": {
      "command": "old-playwright"
    }
  },
  "settings": {
    "mcpFooterStatus": "off"
  }
}
JSON
  printf 'preserved migration backup\n' > "$root/pi-agent/mcp-adapter.json.migrated"
  printf 'preserved numbered migration backup\n' > "$root/pi-agent/mcp-adapter.json.migrated.1"

  if ! run_installer "$root" "Linux" 0 "$MCP_ADAPTER_SOURCE" >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name installer run failed"
  fi

  assert_count 1 "exec:node migrate-mcp-adapter:mcp-adapter.json" "$log"
  assert_count 1 "exec:pi remove:$MCP_ADAPTER_SOURCE" "$log"
  assert_contains "legacy mcp-adapter.json migrated 3 MCP server(s)" "$output"
  assert_contains "legacy MCP adapter key 'settings' is adapter-specific and was not copied" "$output"
  assert_contains "retired legacy mcp-adapter.json -> $root/pi-agent/mcp-adapter.json.migrated.2" "$output"
  assert_contains "removed $MCP_ADAPTER_SOURCE" "$output"
  assert_not_exists "$root/pi-agent/mcp-adapter.json"
  assert_json "$root/pi-agent/mcp-adapter.json.migrated.2" \
    'value.mcpServers.legacyOnly.command === "legacy-only" && Object.hasOwn(value.mcpServers, "__proto__") && value.mcpServers["__proto__"].command === "proto-server" && value.settings.mcpFooterStatus === "off"' \
    "$name did not preserve the legacy adapter config backup"
  grep -Fxq 'preserved migration backup' "$root/pi-agent/mcp-adapter.json.migrated" ||
    fail "$name overwrote the existing legacy MCP backup"
  grep -Fxq 'preserved numbered migration backup' "$root/pi-agent/mcp-adapter.json.migrated.1" ||
    fail "$name overwrote the existing numbered legacy MCP backup"
  assert_json "$root/pi-agent/mcp.json" \
    'value.mcpServers.existing.command === "existing" && value.mcpServers.legacyOnly.command === "legacy-only" && Object.hasOwn(value.mcpServers, "__proto__") && value.mcpServers["__proto__"].command === "proto-server" && value.mcpServers.playwright.command === "npx" && value.mcpServers.playwright.args.join(" ") === "-y @playwright/mcp@latest --browser firefox" && value.mcpServers.context7.command === "npx"' \
    "$name did not merge legacy and shared MCP servers into built-in mcp.json"
  assert_no_runtime_markers "$name" "$root"
}

run_mcp_adapter_kept_for_symlinked_mcp_config() {
  local name="mcp-adapter-kept-for-symlinked-mcp-config"
  local root="$tmp/$name"
  local log="$root/mise.log"
  local output="$root/install.out"

  setup_fixture "$root" "no" "no"
  mkdir -p "$root/pi-agent"
  cat > "$root/custom-mcp.json" <<'JSON'
{
  "mcpServers": {
    "existing": {
      "command": "existing"
    }
  }
}
JSON
  ln -s "$root/custom-mcp.json" "$root/pi-agent/mcp.json"
  cat > "$root/pi-agent/mcp-adapter.json" <<'JSON'
{
  "mcpServers": {
    "legacyOnly": {
      "command": "legacy-only"
    }
  }
}
JSON
  cp "$root/custom-mcp.json" "$root/custom-mcp.before"
  cp "$root/pi-agent/mcp-adapter.json" "$root/mcp-adapter.before"

  if ! run_installer "$root" "Linux" 0 "$MCP_ADAPTER_SOURCE" >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name installer run failed"
  fi

  assert_count 0 "exec:node migrate-mcp-adapter:mcp-adapter.json" "$log"
  assert_count 0 "exec:pi remove:$MCP_ADAPTER_SOURCE" "$log"
  assert_contains "Pi mcp.json is a symlink or not a regular file; left unchanged" "$output"
  assert_contains "keeping $MCP_ADAPTER_SOURCE because legacy mcp-adapter.json was not migrated" "$output"
  assert_contains "Pi hindsight MCP server: skipped (Pi mcp.json is a symlink or not a regular file)" "$output"
  assert_not_contains "removed $MCP_ADAPTER_SOURCE" "$output"
  assert_symlink_to "$root/custom-mcp.json" "$root/pi-agent/mcp.json"
  cmp -s "$root/custom-mcp.before" "$root/custom-mcp.json" ||
    fail "$name changed the symlinked mcp.json target"
  cmp -s "$root/mcp-adapter.before" "$root/pi-agent/mcp-adapter.json" ||
    fail "$name changed the unmigrated legacy adapter config"
  assert_no_runtime_markers "$name" "$root"
  printf '%s passed\n' "$name"
}

run_symlink_preserves_local_files() {
  local name="symlink-preserves-local-files"
  local root="$tmp/$name"
  local output="$root/install.out"

  setup_fixture "$root" "no" "no"
  mkdir -p \
    "$root/pi-agent/agents" \
    "$root/pi-agent/extensions/subagent"
  printf 'local reviewer extension\n' > "$root/pi-agent/extensions/reviewer-git.ts"
  printf 'existing reviewer backup\n' > "$root/pi-agent/extensions/reviewer-git.ts.backup"
  printf 'local status extension\n' > "$root/pi-agent/extensions/subagent-status.ts"
  printf 'local reviewer profile\n' > "$root/pi-agent/agents/reviewer.md"
  printf 'local footer config\n' > "$root/pi-agent/catppuccin-footer.json"
  mkdir -p "$root/local-bin"
  printf 'local routing helper\n' > "$root/local-bin/jev-route"
  printf 'existing routing backup\n' > "$root/local-bin/jev-route.backup"
  cat > "$root/pi-agent/settings.json" <<'JSON'
{
  "localOnly": true
}
JSON
  cat > "$root/pi-agent/mcp.json" <<'JSON'
{
  "mcpServers": {
    "local": {
      "command": "local"
    }
  }
}
JSON

  if ! run_installer "$root" "Linux" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name installer run failed"
  fi

  assert_symlink_to \
    "$REPO_ROOT/ai-tools/extensions/reviewer-git.ts" \
    "$root/pi-agent/extensions/reviewer-git.ts"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/extensions/subagent-status.ts" \
    "$root/pi-agent/extensions/subagent-status.ts"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/profiles/reviewer.md" \
    "$root/pi-agent/agents/reviewer.md"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/catppuccin-footer.json" \
    "$root/pi-agent/catppuccin-footer.json"
  grep -Fxq 'existing reviewer backup' \
    "$root/pi-agent/extensions/reviewer-git.ts.backup" ||
    fail "$name overwrote the existing reviewer backup"
  grep -Fxq 'local reviewer extension' \
    "$root/pi-agent/extensions/reviewer-git.ts.backup.1" ||
    fail "$name did not choose a unique backup for the local reviewer extension"
  grep -Fxq 'local status extension' \
    "$root/pi-agent/extensions/subagent-status.ts.backup" ||
    fail "$name did not back up the local status extension"
  grep -Fxq 'local reviewer profile' \
    "$root/pi-agent/agents/reviewer.md.backup" ||
    fail "$name did not back up the local reviewer profile"
  grep -Fxq 'local footer config' \
    "$root/pi-agent/catppuccin-footer.json.backup" ||
    fail "$name did not back up the local footer config"
  [ ! -L "$root/pi-agent/settings.json" ] ||
    fail "$name symlinked settings.json"
  [ ! -L "$root/pi-agent/mcp.json" ] ||
    fail "$name symlinked mcp.json"
  assert_json "$root/pi-agent/settings.json" \
    'value.localOnly === true && value.quietStartup === "header"' \
    "$name did not preserve local settings while merging shared settings"
  assert_json "$root/pi-agent/mcp.json" \
    'value.mcpServers.local.command === "local" && value.mcpServers.playwright.command === "npx"' \
    "$name did not preserve local MCP servers while merging shared MCP config"
  assert_contains "moved existing reviewer-git.ts aside -> $root/pi-agent/extensions/reviewer-git.ts.backup.1" "$output"
  assert_contains "moved existing subagent-status.ts aside -> $root/pi-agent/extensions/subagent-status.ts.backup" "$output"
  assert_contains "moved existing reviewer.md aside -> $root/pi-agent/agents/reviewer.md.backup" "$output"
  assert_contains "moved existing catppuccin-footer.json aside -> $root/pi-agent/catppuccin-footer.json.backup" "$output"
  assert_no_runtime_markers "$name" "$root"
  assert_symlink_to "$REPO_ROOT/ai-tools/bin/jev-route" "$root/local-bin/jev-route"
  assert_contains "local routing helper" "$root/local-bin/jev-route.backup.1"
  assert_contains "existing routing backup" "$root/local-bin/jev-route.backup"
  if ! run_installer "$root" "Linux" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name routing helper rerun failed"
  fi
  assert_symlink_to "$REPO_ROOT/ai-tools/bin/jev-route" "$root/local-bin/jev-route"
  assert_not_exists "$root/local-bin/jev-route.backup.2"
  assert_contains "jev-route is linked" "$output"
}

run_aperture_routing() {
  local root="$tmp/aperture" output="$tmp/aperture-output" case_root kind profile
  setup_fixture "$root" "no" "no"
  export RUNTIME_TEST_SKIP_HERDR_SKILL=1
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "non-opt-in"; }
  assert_json "$root/pi-agent/settings.json" 'value.defaultProvider === "github-copilot"' "normal default"
  for profile in council-claude council-gemini council-gpt; do
    assert_symlink_to "$REPO_ROOT/ai-tools/profiles/$profile.md" "$root/pi-agent/agents/$profile.md"
  done
  printf 'personal profile\n' > "$root/pi-agent/agents/personal.md"
  [ ! -e "$root/pi-agent/models.json" ] || fail "non-opt-in created models"
  [ ! -e "$root/home/.claude/settings.json" ] || fail "non-opt-in configured Claude routing"
  cp "$root/pi-agent/settings.json" "$root/normal-before"
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "repeat non-opt-in"; }
  cmp -s "$root/pi-agent/settings.json" "$root/normal-before" || fail "normal rerun changed Pi defaults"
  node -e 'const fs=require("fs"), p=process.argv[1], v=JSON.parse(fs.readFileSync(p)); v.local="keep"; v.theme="custom"; v.defaultThinkingLevel="high"; v.subagents.agentOverrides.worker.local="keep"; fs.writeFileSync(p, JSON.stringify(v));' "$root/pi-agent/settings.json"
  printf '%s\n' '{"providers":{"personal":{"baseUrl":"https://example.invalid","apiKey":"private"}}}' > "$root/pi-agent/models.json"
  mkdir -p "$root/home/.claude"
  printf '%s\n' '{"hooks":{"PreToolUse":[{"matcher":"Moshi","hooks":[]}],"Stop":[{"hooks":[{"type":"command","command":"hindsight"}]}]},"env":{"OTHER":"keep"},"local":"keep"}' > "$root/home/.claude/settings.json"
  export RUNTIME_TEST_INSTALLER_ARG=--aperture
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "opt-in"; }
  for profile in council-claude council-gemini council-gpt; do
    assert_symlink_to "$REPO_ROOT/ai-tools/profiles-aperture/$profile.md" "$root/pi-agent/agents/$profile.md"
    [ ! -e "$root/pi-agent/agents/$profile.md.backup" ] || fail "repo-owned profile backed up during opt-in"
  done
  node - "$REPO_ROOT/ai-tools" <<'NODE'
const fs = require("fs"), path = require("path"), root = process.argv[2];
for (const [name, oldModel, newModel] of [
  ["claude", "claude-opus-5.5", "anthropic/claude-opus-5.5"],
  ["gemini", "gemini-4-argon", "google/gemini-4-argon"],
  ["gpt", "gpt-6.1-sol", "openai/gpt-6.1-sol"],
]) {
  const file = `council-${name}.md`;
  const original = fs.readFileSync(path.join(root, "profiles", file), "utf8");
  const alternate = fs.readFileSync(path.join(root, "profiles-aperture", file), "utf8");
  if (alternate !== original.replaceAll(`github-copilot/${oldModel}`, `aperture-anthropic/${newModel}`)) process.exit(1);
}
NODE
  assert_contains 'model: aperture-anthropic/anthropic/claude-opus-5.5' "$root/pi-agent/agents/council-claude.md"
  assert_contains 'model: aperture-anthropic/google/gemini-4-argon' "$root/pi-agent/agents/council-gemini.md"
  assert_contains 'model: aperture-anthropic/openai/gpt-6.1-sol' "$root/pi-agent/agents/council-gpt.md"
  assert_contains 'personal profile' "$root/pi-agent/agents/personal.md"
  assert_json "$root/home/.claude/settings.json" \
    'value.model === "anthropic/claude-opus-5.5" && value.env.ANTHROPIC_BASE_URL === "http://ai" && value.env.ANTHROPIC_AUTH_TOKEN === "-" && value.env.ANTHROPIC_DEFAULT_OPUS_MODEL === "anthropic/claude-opus-5.5" && value.env.ANTHROPIC_DEFAULT_SONNET_MODEL === "anthropic/claude-sonnet-5.6" && !("ANTHROPIC_DEFAULT_HAIKU_MODEL" in value.env) && value.env.OTHER === "keep" && value.hooks.PreToolUse[0].matcher === "Moshi" && value.hooks.Stop[0].hooks[0].command === "hindsight" && value.local === "keep"' "Claude routing, aliases and hooks"
  assert_json "$root/pi-agent/settings.json" \
    'value.local === "keep" && value.subagents.agentOverrides.worker.local === "keep" && value.defaultProvider === "aperture-anthropic" && value.defaultModel === "openai/gpt-6.2-sol" && value.subagents.agentOverrides.scout.model === "aperture-anthropic/openai/gpt-6-luna" && value.subagents.agentOverrides.researcher.model === "aperture-anthropic/google/gemini-4-neon" && value.subagents.agentOverrides["council-claude"].model === "aperture-anthropic/anthropic/claude-opus-5.5" && value.subagents.agentOverrides["council-gemini"].model === "aperture-anthropic/google/gemini-4-argon" && value.subagents.agentOverrides["council-gpt"].model === "aperture-anthropic/openai/gpt-6.2-sol" && value.subagents.agentOverrides.worker.model === "aperture-anthropic/google/gemini-4-neon" && value.subagents.agentOverrides.reviewer.model === "aperture-anthropic/anthropic/claude-opus-5.5" && value.subagents.agentOverrides.oracle.model === "aperture-anthropic/openai/gpt-6.2-astra"' "Pi assignments"
  assert_json "$root/pi-agent/settings.json" \
    'value.theme === "custom" && value.defaultThinkingLevel === "high"' "preserved Pi preferences"
  assert_json "$root/pi-agent/models.json" \
    'value.providers.personal.apiKey === "private" && value.providers["aperture-anthropic"].baseUrl === "http://ai" && value.providers["aperture-anthropic"].api === "anthropic-messages" && value.providers["aperture-anthropic"].models.some(m => m.id === "anthropic/claude-opus-5.5")' "Pi catalog"
  assert_json "$root/pi-agent/models.json" \
    '(() => { const m = value.providers["aperture-anthropic"].models; return m.length === 9 && m.some(x => x.id === "google/gemini-4-neon" && x.maxTokens === 65536 && x.contextWindow === 1048576) && m.some(x => x.id === "openai/gpt-6.2-sol") && m.some(x => x.id === "anthropic/claude-sonnet-5.6" && x.contextWindow === 1000000 && x.maxTokens === 128000 && x.cost.input === 2 && x.cost.output === 10 && x.cost.cacheRead === 0.1 && x.cost.cacheWrite === 2.5) && m.some(x => x.id === "anthropic/claude-sonnet-5.5") && !m.some(x => x.id === "anthropic/claude-opus-5.6") && !m.some(x => x.id.endsWith("-fast")) && m.every(x => x.reasoning === true && x.thinkingLevelMap.minimal === null) && m.filter(x => x.id.startsWith("anthropic/")).every(x => x.thinkingLevelMap.off === null && x.thinkingLevelMap.xhigh === "xhigh" && x.thinkingLevelMap.max === "max" && x.compat.forceAdaptiveThinking === true && x.compat.supportsTemperature === false) && m.filter(x => !x.id.startsWith("anthropic/")).every(x => !x.compat && !("xhigh" in x.thinkingLevelMap)) && m.find(x => x.id === "openai/gpt-6-luna").thinkingLevelMap.off === undefined && m.filter(x => x.id !== "openai/gpt-6-luna").every(x => x.thinkingLevelMap.off === null); })()' "Pi reasoning metadata"
  cp "$root/pi-agent/settings.json" "$root/pi-before"
  cp "$root/pi-agent/models.json" "$root/models-before"
  cp "$root/home/.claude/settings.json" "$root/claude-before"
  # Previously generated six- and eight-model catalogs and routes upgrade exactly.
  for legacy_block in 0 1 2; do
    node -e 'const fs=require("fs"), [models, settings, legacy, index]=process.argv.slice(1); const m=JSON.parse(fs.readFileSync(models)); m.providers["aperture-anthropic"]=JSON.parse(fs.readFileSync(legacy)).providerBlocks[Number(index)]; fs.writeFileSync(models, JSON.stringify(m)); const s=JSON.parse(fs.readFileSync(settings)); s.defaultModel="openai/gpt-6.1-sol"; s.subagents.agentOverrides.researcher.model="aperture-anthropic/google/gemini-4-argon"; s.subagents.agentOverrides["council-gpt"].model="aperture-anthropic/openai/gpt-6.1-sol"; s.subagents.agentOverrides.worker.model="aperture-anthropic/anthropic/claude-sonnet-5.5"; fs.writeFileSync(settings, JSON.stringify(s));' "$root/pi-agent/models.json" "$root/pi-agent/settings.json" "$REPO_ROOT/ai-tools/aperture-legacy-pi-provider.json" "$legacy_block"
    run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "upgrade previous catalog $legacy_block"; }
    cmp -s "$root/pi-agent/models.json" "$root/models-before" || fail "previous catalog $legacy_block not upgraded"
    cmp -s "$root/pi-agent/settings.json" "$root/pi-before" || fail "previous routes $legacy_block not upgraded"
    cmp -s "$root/home/.claude/settings.json" "$root/claude-before" || fail "Claude changed during previous catalog upgrade $legacy_block"
  done
  # Exact prior Claude Sonnet 5.5 alias migrates to Sonnet 5.6 while preserving hooks and other env.
  node -e 'const fs=require("fs"), p=process.argv[1], c=JSON.parse(fs.readFileSync(p)); c.env.ANTHROPIC_DEFAULT_SONNET_MODEL="anthropic/claude-sonnet-5.5"; fs.writeFileSync(p, JSON.stringify(c));' "$root/home/.claude/settings.json"
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "upgrade prior Claude Sonnet 5.5 alias"; }
  cmp -s "$root/home/.claude/settings.json" "$root/claude-before" || fail "prior Claude Sonnet 5.5 alias not upgraded"
  # A provider-scoped pin to the previous Sonnet worker route migrates to Neon and keeps adjacent fields.
  node -e 'const fs=require("fs"), p=process.argv[1], s=JSON.parse(fs.readFileSync(p)); s.subagents.agentOverridesByProvider={"aperture-anthropic":{worker:{model:"aperture-anthropic/anthropic/claude-sonnet-5.5",thinking:"high"}}}; fs.writeFileSync(p, JSON.stringify(s));' "$root/pi-agent/settings.json"
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "scoped previous worker route"; }
  assert_json "$root/pi-agent/settings.json" \
    'value.subagents.agentOverridesByProvider["aperture-anthropic"].worker.model === "aperture-anthropic/google/gemini-4-neon" && value.subagents.agentOverridesByProvider["aperture-anthropic"].worker.thinking === "high" && value.subagents.agentOverrides.worker.model === "aperture-anthropic/google/gemini-4-neon"' "scoped previous worker route"
  cmp -s "$root/pi-agent/models.json" "$root/models-before" || fail "models changed during scoped worker migration"
  cp "$root/pi-before" "$root/pi-agent/settings.json"
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "repeat opt-in"; }
  cmp -s "$root/pi-agent/settings.json" "$root/pi-before" || fail "Pi rerun changed"
  cmp -s "$root/pi-agent/models.json" "$root/models-before" || fail "models rerun changed"
  cmp -s "$root/home/.claude/settings.json" "$root/claude-before" || fail "Claude rerun changed"
  node -e 'const fs=require("fs"), p=process.argv[1], v=JSON.parse(fs.readFileSync(p)); v.providers["aperture-anthropic"].models[0].reasoning=false; fs.writeFileSync(p, JSON.stringify(v));' "$root/pi-agent/models.json"
  cp "$root/pi-agent/models.json" "$root/models-custom"
  if run_installer "$root" "Linux" 0 >"$output" 2>&1; then fail "modified reasoning metadata accepted"; fi
  assert_contains "Conflicting Pi provider" "$output"
  cmp -s "$root/pi-agent/models.json" "$root/models-custom" || fail "modified reasoning metadata overwritten"
  cp "$root/models-before" "$root/pi-agent/models.json"
  unset RUNTIME_TEST_INSTALLER_ARG
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "post-opt-in normal"; }
  assert_symlink_to "$REPO_ROOT/ai-tools/profiles-aperture/council-claude.md" "$root/pi-agent/agents/council-claude.md"
  cmp -s "$root/pi-agent/settings.json" "$root/pi-before" || fail "normal run changed Pi routing"
  cmp -s "$root/home/.claude/settings.json" "$root/claude-before" || fail "normal run changed Claude routing"
  for kind in credential claude-model claude-default claude-opus-default claude-haiku-default provider symlink auth environment model scope role-override council-override subagent-scope duplicate invalid helper; do
    case_root="$tmp/conflict-$kind"
    setup_fixture "$case_root" "no" "no"
    mkdir -p "$case_root/pi-agent" "$case_root/home/.claude"
    case "$kind" in
      credential) printf '%s\n' '{"env":{"ANTHROPIC_AUTH_TOKEN":"secret"}}' > "$case_root/home/.claude/settings.json" ;;
      claude-model) printf '%s\n' '{"env":{"ANTHROPIC_MODEL":"secret"}}' > "$case_root/home/.claude/settings.json" ;;
      claude-default) printf '%s\n' '{"env":{"ANTHROPIC_DEFAULT_SONNET_MODEL":"secret"}}' > "$case_root/home/.claude/settings.json" ;;
      claude-opus-default) printf '%s\n' '{"env":{"ANTHROPIC_DEFAULT_OPUS_MODEL":"secret"}}' > "$case_root/home/.claude/settings.json" ;;
      claude-haiku-default) printf '%s\n' '{"env":{"ANTHROPIC_DEFAULT_HAIKU_MODEL":"secret"}}' > "$case_root/home/.claude/settings.json" ;;
      provider) printf '%s\n' '{"providers":{"aperture-anthropic":{"baseUrl":"https://other"}}}' > "$case_root/pi-agent/models.json" ;;
      symlink) printf '%s\n' '{}' > "$case_root/target"; ln -s "$case_root/target" "$case_root/pi-agent/models.json" ;;
      auth) printf '%s\n' '{"aperture-anthropic":{"type":"api_key","key":"secret"}}' > "$case_root/pi-agent/auth.json" ;;
      environment) export RUNTIME_TEST_ANTHROPIC_AUTH_TOKEN=secret ;;
      model) printf '%s\n' '{"defaultProvider":"personal"}' > "$case_root/pi-agent/settings.json" ;;
      scope) printf '%s\n' '{"enabledModels":["github-copilot/*"]}' > "$case_root/pi-agent/settings.json" ;;
      role-override) printf '%s\n' '{"subagents":{"agentOverridesByProvider":{"aperture-anthropic":{"worker":{"model":"github-copilot/example"}}}}}' > "$case_root/pi-agent/settings.json" ;;
      council-override) printf '%s\n' '{"subagents":{"agentOverrides":{"council-gpt":{"model":"github-copilot/example"}}}}' > "$case_root/pi-agent/settings.json" ;;
      subagent-scope) printf '%s\n' '{"subagents":{"modelScope":{"enforce":true,"strict":true,"allow":["github-copilot/*"]}}}' > "$case_root/pi-agent/settings.json" ;;
      duplicate) printf '%s\n' '{"local":"secret","local":"other"}' > "$case_root/pi-agent/settings.json" ;;
      invalid) printf '%s\n' '{"secret":' > "$case_root/pi-agent/settings.json" ;;
      helper) printf '%s\n' '{"apiKeyHelper":"secret"}' > "$case_root/home/.claude/settings.json" ;;
    esac
    if [ -e "$case_root/pi-agent/settings.json" ]; then
      cp "$case_root/pi-agent/settings.json" "$case_root/pi-before"
    fi
    if [ -e "$case_root/home/.claude/settings.json" ]; then
      cp "$case_root/home/.claude/settings.json" "$case_root/claude-before"
    fi
    [ ! -e "$case_root/pi-agent/models.json" ] || cp -L "$case_root/pi-agent/models.json" "$case_root/models-before"
    export RUNTIME_TEST_INSTALLER_ARG=--aperture
    if run_installer "$case_root" "Linux" 0 >"$output" 2>&1; then fail "$kind conflict accepted"; fi
    assert_contains "Aperture" "$output"
    assert_not_contains "secret" "$output"
    case "$kind" in credential|claude-model|claude-default|claude-opus-default|claude-haiku-default|helper)
      assert_contains "back up and remove" "$output" ;;
    esac
    if [ -e "$case_root/pi-before" ]; then
      cmp -s "$case_root/pi-agent/settings.json" "$case_root/pi-before" || fail "$kind conflict changed Pi settings"
    else
      [ ! -e "$case_root/pi-agent/settings.json" ] || fail "$kind conflict changed Pi settings"
    fi
    if [ -e "$case_root/claude-before" ]; then
      cmp -s "$case_root/home/.claude/settings.json" "$case_root/claude-before" || fail "$kind conflict changed Claude settings"
    else
      [ ! -e "$case_root/home/.claude/settings.json" ] || fail "$kind conflict created Claude settings"
    fi
    if [ -e "$case_root/models-before" ]; then
      cmp -s "$case_root/pi-agent/models.json" "$case_root/models-before" || fail "$kind conflict changed Pi models"
    else
      [ ! -e "$case_root/pi-agent/models.json" ] || fail "$kind conflict created Pi models"
    fi
    [ ! -e "$case_root/pi-agent/agents" ] || fail "$kind conflict installed agent profiles"
    unset RUNTIME_TEST_ANTHROPIC_AUTH_TOKEN
  done
  node -e 'const fs=require("fs"), p=process.argv[1], v=JSON.parse(fs.readFileSync(p)); delete v.defaultProvider; fs.writeFileSync(p, JSON.stringify(v));' "$root/pi-agent/settings.json"
  unset RUNTIME_TEST_INSTALLER_ARG
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "revert profile routing"; }
  for profile in council-claude council-gemini council-gpt; do
    assert_symlink_to "$REPO_ROOT/ai-tools/profiles/$profile.md" "$root/pi-agent/agents/$profile.md"
    [ ! -e "$root/pi-agent/agents/$profile.md.backup" ] || fail "repo-owned profile backed up during revert"
  done
  assert_contains 'personal profile' "$root/pi-agent/agents/personal.md"
  rm "$root/pi-agent/agents/council-gpt.md"
  printf 'custom council profile\n' > "$root/pi-agent/agents/council-gpt.md"
  run_installer "$root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "custom profile backup"; }
  assert_contains 'custom council profile' "$root/pi-agent/agents/council-gpt.md.backup"
  case_root="$tmp/custom-claude"
  setup_fixture "$case_root" "no" "no"
  export RUNTIME_TEST_INSTALLER_ARG=--aperture
  export RUNTIME_TEST_CLAUDE_CONFIG_DIR="$case_root/custom-claude"
  run_installer "$case_root" "Linux" 0 >"$output" 2>&1 || { cat "$output"; fail "custom Claude directory"; }
  assert_json "$case_root/custom-claude/settings.json" \
    'value.env.ANTHROPIC_BASE_URL === "http://ai"' "custom Claude directory routing"
  [ ! -e "$case_root/home/.claude/settings.json" ] || fail "custom Claude wrote default directory"
  unset RUNTIME_TEST_CLAUDE_CONFIG_DIR
  unset RUNTIME_TEST_INSTALLER_ARG RUNTIME_TEST_SKIP_HERDR_SKILL
  printf 'aperture routing passed\n'
}

if [ "${RUNTIME_TEST_ONLY_APERTURE:-0}" = 1 ]; then
  run_aperture_routing
  exit 0
fi

RUNTIME_TEST_ONLY_APERTURE=1 bash "$DIR/install-runtime.sh"

run_success_scenario "qualifying-system-runtimes" "yes" "Linux" "no"
run_success_scenario "absent-system-runtimes" "no" "Linux" "no"
run_success_scenario "darwin-with-lockf" "no" "Darwin" "yes"
run_xbuild_symlink_migration
run_darwin_with_brew_does_not_install_tracking_tools
run_darwin_with_existing_backlog_tools_skips_brew
run_darwin_with_failing_brew_is_not_invoked
run_darwin_no_lockf
run_pi_list_failure
run_qmd_version_failure
run_skip_aperture
run_invalid_settings_json
run_herdr_skill_generation_failure
run_copilot_skill_publish_failure

run_special_agent_dir() {
  local name="special-agent-dir"
  local root="$tmp/$name"
  local output="$root/install.out"
  local agent_dir="$root/pi&agent|x,y\\z"

  setup_fixture "$root" "no" "no"
  if ! RUNTIME_TEST_PI_AGENT_DIR="$agent_dir" \
    run_installer "$root" "Linux" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name installer run failed"
  fi
  assert_reviewer_profile "$name" "$agent_dir"
}

run_copilot_agents_directory_migration() {
  local name="copilot-agents-directory-migration"
  local root="$tmp/$name"
  local output="$root/install.out"
  local agents_src="$REPO_ROOT/ai-tools/copilot/agents"
  local agents_dst="$root/copilot-home/agents"

  setup_fixture "$root" "no" "no"
  mkdir -p "$agents_dst"
  ln -s "$REPO_ROOT/ai-tools/scout.agent.md" "$agents_dst/scout.agent.md"
  ln -s "$agents_src/planner.agent.md" "$agents_dst/planner.agent.md"
  printf 'local agent\n' > "$agents_dst/mine.agent.md"
  printf 'dotdot agent\n' > "$agents_dst/..dotdot.agent.md"
  mkdir -p "$root/local-profiles"
  printf 'linked agent\n' > "$root/local-profiles/custom.agent.md"
  ln -s "$REPO_ROOT/ai-tools/local-profiles/custom.agent.md" "$agents_dst/custom.agent.md"
  ln -s "$root/local-profiles/custom.agent.md" "$agents_dst/user-link.agent.md"

  if ! run_installer "$root" "Linux" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name installer run failed"
  fi
  assert_symlink_to "$agents_src" "$agents_dst"
  grep -Fxq 'local agent' "$agents_dst.backup/mine.agent.md" ||
    fail "$name did not preserve the user's agent in the backup"
  grep -Fxq 'dotdot agent' "$agents_dst.backup/..dotdot.agent.md" ||
    fail "$name did not preserve the double-dot agent in the backup"
  [ -L "$agents_dst.backup/custom.agent.md" ] ||
    fail "$name deleted a link to a nested repository path instead of backing it up"
  [ -L "$agents_dst.backup/user-link.agent.md" ] ||
    fail "$name deleted a user link outside the repository agents directory"
  assert_not_exists "$agents_dst.backup/scout.agent.md"
  assert_not_exists "$agents_dst.backup/planner.agent.md"
  assert_contains "moved existing Copilot agents aside -> $agents_dst.backup" "$output"

  if ! run_installer "$root" "Linux" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name second installer run failed"
  fi
  assert_symlink_to "$agents_src" "$agents_dst"
  assert_contains "Copilot agents directory is linked" "$output"
  assert_not_exists "$agents_dst.backup.1"

  rm -f "$agents_dst"
  mkdir -p "$agents_dst"
  ln -s "$agents_src/scout.agent.md" "$agents_dst/scout.agent.md"
  if ! run_installer "$root" "Linux" 0 >"$output" 2>&1; then
    cat "$output" >&2
    fail "$name legacy-only installer run failed"
  fi
  assert_symlink_to "$agents_src" "$agents_dst"
  assert_not_exists "$agents_dst.backup.1"
}

run_copilot_defaults_preservation() {
  local name="copilot-defaults-preservation"
  local root="$tmp/$name" output
  local home="$root/copilot-home"
  local instruction="$home/instructions/dotfiles-coordinator.instructions.md"
  local prompt="$home/prompts/coordinator-tick.md"

  setup_fixture "$root" "no" "no"
  mkdir -p "$home/instructions" "$home/prompts"
  printf 'personal top-level\n' > "$home/copilot-instructions.md"
  printf 'unrelated instruction\n' > "$home/instructions/mine.instructions.md"
  printf 'linked personal instruction\n' > "$root/personal.instructions.md"
  ln -s "$root/personal.instructions.md" "$home/instructions/personal.instructions.md"
  printf 'unrelated prompt\n' > "$home/prompts/mine.md"
  printf 'prior instruction backup\n' > "$instruction.backup"
  printf 'local instruction\n' > "$instruction"
  printf 'local prompt\n' > "$root/local-prompt.md"
  ln -s "$root/local-prompt.md" "$prompt"

  output="$(run_installer "$root" "Linux" 0 2>&1)" ||
    fail "$name installer run failed"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/copilot/instructions/dotfiles-coordinator.instructions.md" \
    "$instruction"
  assert_symlink_to "$REPO_ROOT/ai-tools/copilot/prompts/coordinator-tick.md" "$prompt"
  assert_contains "local instruction" "$instruction.backup.1"
  assert_contains "prior instruction backup" "$instruction.backup"
  assert_symlink_to "$root/local-prompt.md" "$prompt.backup"
  assert_contains "local prompt" "$root/local-prompt.md"
  case "$output" in
    *"moved existing dotfiles-coordinator.instructions.md aside -> $instruction.backup.1"*) ;;
    *) fail "$name did not report numbered instruction backup" ;;
  esac

  output="$(run_installer "$root" "Linux" 0)" ||
    fail "$name repeat installer run failed"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/copilot/instructions/dotfiles-coordinator.instructions.md" \
    "$instruction"
  assert_symlink_to "$REPO_ROOT/ai-tools/copilot/prompts/coordinator-tick.md" "$prompt"
  assert_not_exists "$instruction.backup.2"
  assert_not_exists "$prompt.backup.1"
  [ ! -L "$home/copilot-instructions.md" ] ||
    fail "$name replaced top-level personal instructions"
  assert_count 1 "personal top-level" "$home/copilot-instructions.md"
  assert_count 1 "unrelated instruction" "$home/instructions/mine.instructions.md"
  assert_count 1 "unrelated prompt" "$home/prompts/mine.md"
  assert_symlink_to "$root/personal.instructions.md" \
    "$home/instructions/personal.instructions.md"
  assert_count 1 "linked personal instruction" "$root/personal.instructions.md"
  assert_not_exists "$root/home/.copilot"
  printf '%s passed\n' "$name"
}

# Exercise the real JSON helper through a disposable runtime, without running
# the rest of the installer or requiring a configured personal mise environment.
run_copilot_defaults_fixture() {
  local root="$1" source_dir="$2" home="${3:-}"
  local runtime="$root/defaults-mise"

  cat > "$runtime" <<'EOF'
#!/bin/bash
set -euo pipefail
[ "$1" = "-C" ] && [ "$3" = "exec" ] &&
  [ "$4" = "--" ] && [ "$5" = "node" ]
shift 5
exec "$RUNTIME_TEST_REAL_NODE" "$@"
EOF
  chmod 755 "$runtime"
  env -i HOME="$root/home" PATH="$PATH" \
    RUNTIME_TEST_REAL_NODE="$(command -v node)" \
    /bin/bash -c "
      source \"\$1\"
      MISE_BIN=\"\$2\"
      DIR=\"\$3\"
      if [ -n \"\$4\" ]; then export COPILOT_HOME=\"\$4\"; fi
      install_copilot_defaults
    " bash "$INSTALLER" "$runtime" "$source_dir" "$home"
}

run_copilot_settings_merge() {
  local name="copilot-settings-merge"
  local root="$tmp/$name" output before
  local home="$root/custom-copilot"
  local settings="$home/settings.json"
  local invalid

  mkdir -p "$root/home"
  output="$(run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools" "$home" 2>&1)" ||
    fail "$name missing settings activation failed: $output"
  [ -f "$settings" ] && [ ! -L "$settings" ] ||
    fail "$name did not create regular settings"
  assert_json "$settings" \
    'Object.keys(value).length === 3 && value.defaultPermissionMode === "allow-all" && value.model === "auto" && value.fusionTier === "high"' \
    "$name missing settings did not apply only the shared defaults"
  node -e 'if ((require("fs").statSync(process.argv[1]).mode & 0o777) !== 0o600) process.exit(1)' \
    "$settings" || fail "$name new settings permissions were not 0600"

  cat > "$settings" <<'EOF'
{
  "defaultPermissionMode": "manual",
  "model": "gpt-5",
  "fusionTier": "standard",
  "localOnly": true,
  "nested": {"keep": {"enabled": true}},
  "hooks": {"preToolUse": [{"command": "synthetic-local-hook"}]},
  "permissions": {"deny": ["shell(rm)"], "ask": ["shell(git push)"]},
  "integration": {"herdr": {"enabled": true}}
}
EOF
  chmod 640 "$settings"
  output="$(umask 077; run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools" "$home" 2>&1)" ||
    fail "$name existing settings activation failed: $output"
  assert_json "$settings" \
    'value.defaultPermissionMode === "allow-all" && value.model === "auto" && value.fusionTier === "high" && value.localOnly === true && value.nested.keep.enabled === true && value.hooks.preToolUse[0].command === "synthetic-local-hook" && value.permissions.deny[0] === "shell(rm)" && value.permissions.ask[0] === "shell(git push)" && value.integration.herdr.enabled === true' \
    "$name merge dropped personal values or did not overwrite the shared defaults"
  node -e 'if ((require("fs").statSync(process.argv[1]).mode & 0o777) !== 0o640) process.exit(1)' \
    "$settings" || fail "$name existing settings permissions changed"
  cp "$settings" "$root/settings-before.json"
  before="$(node -p 'require("fs").statSync(process.argv[1]).ino' "$settings")"
  output="$(run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools" "$home" 2>&1)" ||
    fail "$name repeat activation failed: $output"
  case "$output" in
    *"Copilot settings.json is up to date"*) ;;
    *) fail "$name repeat activation did not report up to date" ;;
  esac
  cmp -s "$settings" "$root/settings-before.json" ||
    fail "$name repeat activation changed settings"
  [ "$before" = "$(node -p 'require("fs").statSync(process.argv[1]).ino' "$settings")" ] ||
    fail "$name repeat activation replaced an up-to-date settings file"

  for invalid in '{"synthetic-sensitive-value":' '[]' 'null' '"text"' '42'; do
    printf '%s\n' "$invalid" > "$settings"
    cp "$settings" "$root/settings-before.json"
    if output="$(run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools" "$home" 2>&1)"; then
      fail "$name accepted invalid or nonobject settings"
    fi
    cmp -s "$settings" "$root/settings-before.json" ||
      fail "$name mutated invalid settings"
    case "$output" in
      *"invalid Copilot settings.json; existing settings left unchanged"*) ;;
      *) fail "$name did not report a safe settings error" ;;
    esac
    case "$output" in
      *synthetic-sensitive-value*) fail "$name exposed parser input" ;;
    esac
  done

  rm "$settings"
  printf '{"localOnly":true}\n' > "$root/linked-settings.json"
  ln -s "$root/linked-settings.json" "$settings"
  if output="$(run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools" "$home" 2>&1)"; then
    fail "$name accepted symlinked settings"
  fi
  assert_symlink_to "$root/linked-settings.json" "$settings"
  assert_count 1 '{"localOnly":true}' "$root/linked-settings.json"
  rm "$root/linked-settings.json"
  if output="$(run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools" "$home" 2>&1)"; then
    fail "$name accepted dangling settings symlink"
  fi
  assert_symlink_to "$root/linked-settings.json" "$settings"
  assert_not_exists "$root/linked-settings.json"
  rm "$settings"
  mkdir "$settings"
  if output="$(run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools" "$home" 2>&1)"; then
    fail "$name accepted settings directory"
  fi
  [ -d "$settings" ] || fail "$name replaced settings directory"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/copilot/instructions/dotfiles-coordinator.instructions.md" \
    "$home/instructions/dotfiles-coordinator.instructions.md"
  assert_symlink_to "$REPO_ROOT/ai-tools/copilot/prompts/coordinator-tick.md" \
    "$home/prompts/coordinator-tick.md"
  assert_not_exists "$root/home/.copilot"
  printf '%s passed\n' "$name"
}

run_copilot_settings_full_installer_rejection() {
  local name="copilot-settings-full-installer"
  local root="$tmp/$name-control" output
  local kind home settings

  setup_fixture "$root" "no" "no"
  output="$(run_installer "$root" "Linux" 0 2>&1)" ||
    fail "$name writer control failed: $output"
  [ -f "$root/state/herdr-settings-write" ] ||
    fail "$name Herdr mock did not write settings in the successful control"
  assert_json "$root/copilot-home/settings.json" \
    'value.mockHerdrIntegration.enabled === true && value.defaultPermissionMode === "allow-all" && value.model === "auto" && value.fusionTier === "high"' \
    "$name did not preserve the Herdr integration settings or apply the shared defaults"
  printf '%s writer-control passed\n' "$name"

  for kind in malformed array null string number symlink dangling directory; do
    root="$tmp/$name-$kind"
    home="$root/copilot-home"
    settings="$home/settings.json"
    setup_fixture "$root" "no" "no"
    mkdir -p "$home"
    case "$kind" in
      malformed) printf '{"synthetic-sensitive-value":\n' > "$settings" ;;
      array) printf '[]\n' > "$settings" ;;
      null) printf 'null\n' > "$settings" ;;
      string) printf '"synthetic-sensitive-value"\n' > "$settings" ;;
      number) printf '42\n' > "$settings" ;;
      symlink)
        printf '{"synthetic-sensitive-value":true}\n' > "$root/personal-settings.json"
        cp "$root/personal-settings.json" "$root/settings-before.json"
        ln -s "$root/personal-settings.json" "$settings"
        ;;
      dangling) ln -s "$root/personal-settings.json" "$settings" ;;
      directory)
        mkdir "$settings"
        printf 'synthetic-sensitive-value\n' > "$settings/keep"
        ;;
    esac
    if [ -f "$settings" ] && [ ! -L "$settings" ]; then
      cp "$settings" "$root/settings-before.json"
    fi
    if output="$(run_installer "$root" "Linux" 0 2>&1)"; then
      fail "$name accepted $kind settings"
    fi
    case "$output" in
      *"Copilot settings.json"*"existing"*"left unchanged"*) ;;
      *) fail "$name $kind did not report a safe settings error" ;;
    esac
    case "$output" in
      *synthetic-sensitive-value*) fail "$name $kind exposed personal input" ;;
    esac
    assert_count 0 "exec:herdr integration copilot" "$root/mise.log"
    assert_count 0 "exec:herdr integration pi" "$root/mise.log"
    assert_not_exists "$root/state/herdr-settings-write"
    assert_not_exists "$root/pi-agent"
    assert_not_exists "$home/agents"
    assert_not_exists "$home/instructions"
    assert_not_exists "$home/prompts"
    case "$kind" in
      symlink | dangling)
        assert_symlink_to "$root/personal-settings.json" "$settings"
        if [ "$kind" = "symlink" ]; then
          cmp -s "$root/personal-settings.json" "$root/settings-before.json" ||
            fail "$name modified the settings symlink target"
        else
          assert_not_exists "$root/personal-settings.json"
        fi
        ;;
      directory)
        [ -d "$settings" ] && [ ! -L "$settings" ] ||
          fail "$name replaced the settings directory"
        assert_count 1 "synthetic-sensitive-value" "$settings/keep"
        ;;
      *)
        [ -f "$settings" ] && [ ! -L "$settings" ] ||
          fail "$name replaced $kind settings"
        cmp -s "$settings" "$root/settings-before.json" ||
          fail "$name mutated $kind settings"
        ;;
    esac
    printf '%s %s rejection passed\n' "$name" "$kind"
  done
}

run_copilot_default_home() {
  local name="copilot-default-home"
  local root="$tmp/$name" output
  local home="$root/home/.copilot"

  setup_fixture "$root" "no" "no"
  output="$(RUNTIME_TEST_COPILOT_HOME="" run_installer "$root" "Linux" 0)" ||
    fail "$name installer run failed"
  assert_symlink_to "$REPO_ROOT/ai-tools/copilot/agents" "$home/agents"
  assert_symlink_to \
    "$REPO_ROOT/ai-tools/copilot/instructions/dotfiles-coordinator.instructions.md" \
    "$home/instructions/dotfiles-coordinator.instructions.md"
  assert_symlink_to "$REPO_ROOT/ai-tools/copilot/prompts/coordinator-tick.md" \
    "$home/prompts/coordinator-tick.md"
  assert_not_exists "$root/copilot-home"
  assert_not_exists "$root/home/.config/copilot"
  # Source only the additive function with COPILOT_HOME genuinely unset. This
  # also verifies its usable isolated activation path without Pi installation.
  output="$(run_copilot_defaults_fixture "$root" "$REPO_ROOT/ai-tools")" ||
    fail "$name unset COPILOT_HOME activation failed"
  case "$output" in
    *"dotfiles-coordinator.instructions.md is linked"*) ;;
    *) fail "$name unset COPILOT_HOME did not retain the default link" ;;
  esac
  assert_json "$home/settings.json" 'value.defaultPermissionMode === "allow-all"' \
    "$name unset COPILOT_HOME did not merge into the default home"
  assert_not_exists "$home/instructions/dotfiles-coordinator.instructions.md.backup"
  printf '%s passed\n' "$name"
}

run_copilot_defaults_linked_parents() {
  local name="copilot-defaults-linked-parents"
  local root="$tmp/$name"
  local home="$root/copilot-home"
  local assets="$root/repo/ai-tools/copilot"
  local instruction="instructions/dotfiles-coordinator.instructions.md"
  local prompt="prompts/coordinator-tick.md"
  local asset attempt output

  mkdir -p "$root/home" "$home" "$assets/instructions" "$assets/prompts" \
    "$root/repo/ai-tools/bin"
  cp "$REPO_ROOT/ai-tools/copilot/settings.json" "$assets/settings.json"
  cp "$REPO_ROOT/ai-tools/bin/merge-json.mjs" "$root/repo/ai-tools/bin/merge-json.mjs"
  # Disposable repository sources: never point a destructive regression at
  # the real checkout's instruction assets.
  for asset in "$instruction" "$prompt"; do
    cp "$REPO_ROOT/ai-tools/copilot/$asset" "$assets/$asset"
  done
  ln -s "$assets/instructions" "$home/instructions"
  ln -s "../repo/ai-tools/copilot/prompts" "$home/prompts"

  for attempt in 1 2; do
    output="$(run_copilot_defaults_fixture "$root" "$root/repo/ai-tools" "$home" 2>&1)" ||
      fail "$name installation $attempt failed: $output"
    for asset in "$instruction" "$prompt"; do
      [ -f "$assets/$asset" ] && [ -r "$assets/$asset" ] && [ ! -L "$assets/$asset" ] ||
        fail "$name installation $attempt replaced the source with a self-link"
      cmp -s "$REPO_ROOT/ai-tools/copilot/$asset" "$assets/$asset" ||
        fail "$name installation $attempt changed source contents"
      cmp -s "$REPO_ROOT/ai-tools/copilot/$asset" "$home/$asset" ||
        fail "$name installation $attempt left unreadable personal instructions"
      assert_not_exists "$assets/$asset.backup"
      assert_not_exists "$assets/$asset.backup.1"
      assert_not_exists "$home/$asset.backup"
      assert_not_exists "$home/$asset.backup.1"
    done
    assert_symlink_to "$assets/instructions" "$home/instructions"
    assert_symlink_to "../repo/ai-tools/copilot/prompts" "$home/prompts"
    assert_json "$home/settings.json" 'value.defaultPermissionMode === "allow-all"' \
      "$name did not merge settings with linked instruction parents"
  done
  printf '%s passed\n' "$name"
}

run_special_agent_dir
run_success_scenario "filtered-user-package" "no" "Linux" "no" " (filtered)"
run_migration "legacy-maxedapps-migration" "$LEGACY_SOURCE"
run_migration "pinned-version-migration" "npm:pi-subagents@0.73.1"
run_memctx_upgrade_migration
run_mcp_adapter_upgrade_migration
run_mcp_adapter_kept_for_symlinked_mcp_config
run_symlink_preserves_local_files
run_copilot_agents_directory_migration
run_copilot_defaults_preservation
run_copilot_settings_merge
run_copilot_settings_full_installer_rejection
run_copilot_default_home
run_copilot_defaults_linked_parents

printf 'installer mise runtime tests passed\n'
