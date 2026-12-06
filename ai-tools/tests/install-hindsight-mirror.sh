#!/usr/bin/env bash
# Tests install_hindsight_mirror in ai-tools/install.sh (Copilot CLI hook file,
# Claude Code settings.json merge, launcher link) and the Pi extension link,
# plus the hindsight-mirror helper and Pi extension unit tests, using only
# temporary directories (never the real HOME or a real Hindsight server).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AI_TOOLS="$(cd "$DIR/.." && pwd)"
INSTALLER="$AI_TOOLS/install.sh"
LAUNCHER_SRC="$AI_TOOLS/bin/hindsight-mirror"
KEY="test-mirror-key-0123456789-do-not-leak"
URL="https://memory.example.test/mcp/personal/"

tmp="$(mktemp -d "${TMPDIR:-/tmp}/install-hindsight-mirror.XXXXXX")"
cleanup() {
  rm -rf -- "$tmp"
}
trap cleanup EXIT

fail() {
  printf 'hindsight mirror installer test failed: %s\n' "$*" >&2
  exit 1
}

assert_contains() {
  local needle="$1" file="$2"
  grep -Fq -- "$needle" "$file" || fail "expected '$needle' in $file"
}

assert_not_contains() {
  local needle="$1" file="$2"
  if grep -Fq -- "$needle" "$file"; then
    fail "did not expect '$needle' in $file"
  fi
}

assert_json() {
  local file="$1" expression="$2" message="$3"
  # shellcheck disable=SC2016
  node -e '
    const fs = require("fs");
    const value = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
    if (!Function("value", `return (${process.argv[2]});`)(value)) process.exit(1);
  ' "$file" "$expression" || fail "$message"
}

file_mode() {
  node -e 'console.log((require("fs").statSync(process.argv[1]).mode & 0o777).toString(8))' "$1"
}

# A minimal mise stand-in: `mise -C <root> exec -- cmd ...` runs cmd directly
# and `mise -C <root> which --tool node node` prints the test's node.
mkdir -p "$tmp/bin"
cat > "$tmp/bin/mise" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
[ "$1" = "-C" ] || exit 64
if [ "$3" = which ] && [ "$4" = --tool ] && [ "$5" = node ] && [ "$6" = node ]; then
  command -v node
  exit 0
fi
[ "$3" = "exec" ] && [ "$4" = "--" ] || exit 64
shift 4
exec "$@"
EOF
chmod 755 "$tmp/bin/mise"

# Runs the named installer functions for one scenario root; output goes to
# $root/out (stdout and stderr combined). HINDSIGHT_CONFIG_DIR is unset (the
# default $HOME/.config/hindsight) unless CUSTOM_HINDSIGHT_DIR is set.
run_functions() {
  local root="$1"
  shift
  mkdir -p "$root/home"
  # shellcheck disable=SC2016
  env \
    HOME="$root/home" \
    BIN_DIR="$root/bin" \
    COPILOT_HOME="$root/copilot" \
    CLAUDE_CONFIG_DIR="$root/claude" \
    PI_CODING_AGENT_DIR="$root/pi" \
    HINDSIGHT_CONFIG_DIR="${CUSTOM_HINDSIGHT_DIR:-}" \
    MOCK_MISE="$tmp/bin/mise" \
    bash -c '
      installer="$1"
      shift
      [ -n "$HINDSIGHT_CONFIG_DIR" ] || unset HINDSIGHT_CONFIG_DIR
      # shellcheck disable=SC1090
      source "$installer"
      MISE_BIN="$MOCK_MISE"
      [ -z "${UNSET_CLAUDE_CONFIG_DIR:-}" ] || unset CLAUDE_CONFIG_DIR
      for function_name in "$@"; do
        "$function_name"
      done
      printf "status: %s\n" "$HINDSIGHT_MIRROR_STATUS"
      printf "mcp: Copilot %s; Claude %s\n" "$COPILOT_HINDSIGHT_STATUS" "$CLAUDE_HINDSIGHT_STATUS"
    ' bash "$INSTALLER" "$@" > "$root/out" 2>&1
}

# Writes the files in the default config directory, reachable as $root/hindsight.
write_hindsight_files() {
  local root="$1" name
  shift
  mkdir -p "$root/home/.config/hindsight"
  [ -L "$root/hindsight" ] || ln -s "$root/home/.config/hindsight" "$root/hindsight"
  printf '%s\n' "$URL" > "$root/hindsight/mcp-url"
  chmod 600 "$root/hindsight/mcp-url"
  for name in "$@"; do
    printf '%s\n' "$KEY" > "$root/hindsight/$name.key"
    chmod 600 "$root/hindsight/$name.key"
  done
}

assert_no_secrets() {
  local file="$1"
  assert_not_contains "$KEY" "$file"
  assert_not_contains "$URL" "$file"
  assert_not_contains "memory.example.test" "$file"
}

write_claude_settings() {
  local root="$1"
  mkdir -p "$root/claude"
  cat > "$root/claude/settings.json" <<'EOF'
{
  "model": "opus",
  "env": { "KEEP": "1" },
  "hooks": {
    "PreToolUse": [
      { "matcher": "Bash", "hooks": [{ "type": "command", "command": "personal-pre" }] }
    ],
    "PostToolUse": [
      { "matcher": "Write", "hooks": [{ "type": "command", "command": "personal-format" }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "personal-stop" }] }
    ]
  }
}
EOF
  chmod 640 "$root/claude/settings.json"
}

# Without Hindsight files: launcher linked, no hooks written, nothing created.
root="$tmp/unconfigured"
run_functions "$root" install_hindsight_mirror
[ -L "$root/bin/hindsight-mirror" ] && [ "$root/bin/hindsight-mirror" -ef "$LAUNCHER_SRC" ] ||
  fail "launcher must be linked into BIN_DIR"
assert_contains "Hindsight mirroring was not configured for Copilot CLI" "$root/out"
assert_contains "Hindsight mirroring was not configured for Claude Code" "$root/out"
assert_contains "status: Copilot CLI not configured; Claude Code not configured; Pi not configured" "$root/out"
[ ! -e "$root/copilot/hooks/hindsight-mirror.json" ] || fail "Copilot hook must not be created"
[ ! -e "$root/claude/settings.json" ] || fail "Claude settings.json must not be created"

# A key without mcp-url is still not configured.
root="$tmp/key-only"
mkdir -p "$root/hindsight"
printf '%s\n' "$KEY" > "$root/hindsight/copilot.key"
chmod 600 "$root/hindsight/copilot.key"
run_functions "$root" install_hindsight_mirror
assert_contains "status: Copilot CLI not configured" "$root/out"
[ ! -e "$root/copilot/hooks/hindsight-mirror.json" ] || fail "Copilot hook needs mcp-url"

# The linked launcher runs the helper through mise's node and stays quiet for
# irrelevant tool calls (it follows the BIN_DIR symlink to this checkout).
[ -x "$root/bin/hindsight-mirror" ] || fail "launcher must be executable"
printf '{"toolName":"bash","toolArgs":{}}' |
  env PATH="$tmp/bin:$PATH" HOME="$root/home" HINDSIGHT_CONFIG_DIR="$root/hindsight" \
    "$root/bin/hindsight-mirror" copilot-hook > "$root/launcher.out" 2>&1 ||
  fail "launcher must exit 0"
[ ! -s "$root/launcher.out" ] || fail "launcher must be silent for irrelevant tool calls"

# Configured: Copilot hook file created, Claude settings merged, then idempotent.
root="$tmp/configured"
write_hindsight_files "$root" copilot claude pi
write_claude_settings "$root"
run_functions "$root" install_hindsight_mirror
assert_contains "status: Copilot CLI installed; Claude Code installed; Pi configured" "$root/out"
assert_no_secrets "$root/out"
hook="$root/copilot/hooks/hindsight-mirror.json"
expected_command="'$root/bin/hindsight-mirror' copilot-hook"
assert_json "$hook" "value.version === 1 && Object.keys(value.hooks).join() === 'postToolUse' &&
  value.hooks.postToolUse.length === 1 &&
  value.hooks.postToolUse[0].type === 'command' &&
  value.hooks.postToolUse[0].matcher === 'store_memory' &&
  value.hooks.postToolUse[0].timeoutSec === 15 &&
  value.hooks.postToolUse[0].bash === $(node -p 'JSON.stringify(process.argv[1])' "$expected_command")" \
  "unexpected Copilot hook file"
settings="$root/claude/settings.json"
claude_command="'$root/bin/hindsight-mirror' claude-hook"
assert_json "$settings" "value.model === 'opus' && value.env.KEEP === '1' &&
  value.hooks.PreToolUse[0].hooks[0].command === 'personal-pre' &&
  value.hooks.Stop[0].hooks[0].command === 'personal-stop' &&
  value.hooks.PostToolUse.length === 2 &&
  value.hooks.PostToolUse[0].hooks[0].command === 'personal-format' &&
  value.hooks.PostToolUse[1].matcher === 'Write|Edit|MultiEdit' &&
  value.hooks.PostToolUse[1].hooks.length === 1 &&
  value.hooks.PostToolUse[1].hooks[0].type === 'command' &&
  value.hooks.PostToolUse[1].hooks[0].timeout === 15 &&
  value.hooks.PostToolUse[1].hooks[0].command === $(node -p 'JSON.stringify(process.argv[1])' "$claude_command")" \
  "Claude settings must keep every key and hook and add one managed entry"
[ "$(file_mode "$settings")" = 640 ] || fail "Claude settings.json mode must be preserved"
cp "$settings" "$root/settings.first"
cp "$hook" "$root/hook.first"
run_functions "$root" install_hindsight_mirror
assert_contains "hindsight-mirror is linked" "$root/out"
assert_contains "installed Copilot CLI hindsight-mirror hook (is up to date)" "$root/out"
assert_contains "installed Claude Code hindsight-mirror hook (is up to date)" "$root/out"
cmp -s "$settings" "$root/settings.first" || fail "rerun must not change Claude settings.json"
cmp -s "$hook" "$root/hook.first" || fail "rerun must not change the Copilot hook file"
grep -q . < <(find "$root" -name '*.backup*' -o -name '*.tmp') && fail "unexpected backup or temp files"

# A changed launcher path updates the managed Claude entry in place.
node -e '
  const fs = require("fs");
  const value = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
  value.hooks.PostToolUse[1].hooks[0].command = "/old/path/hindsight-mirror claude-hook";
  value.hooks.PostToolUse[1].matcher = "Write";
  fs.writeFileSync(process.argv[1], JSON.stringify(value));
' "$settings"
run_functions "$root" install_hindsight_mirror
assert_contains "installed Claude Code hindsight-mirror hook (updated)" "$root/out"
cmp -s "$settings" "$root/settings.first" || fail "managed Claude entry must be updated in place"

# Unsafe Claude settings are left unchanged with a warning.
for kind in symlink invalid hooks-array; do
  root="$tmp/claude-$kind"
  write_hindsight_files "$root" claude
  mkdir -p "$root/claude"
  case "$kind" in
    symlink)
      write_claude_settings "$root"
      mv "$root/claude/settings.json" "$root/real-settings.json"
      ln -s "$root/real-settings.json" "$root/claude/settings.json"
      ;;
    invalid) printf '{ "model": "opus", \n' > "$root/claude/settings.json" ;;
    hooks-array) printf '{ "hooks": [] }\n' > "$root/claude/settings.json" ;;
  esac
  cp -P "$root/claude/settings.json" "$root/before"
  run_functions "$root" install_hindsight_mirror
  assert_contains "skipped Claude Code hindsight-mirror hook" "$root/out"
  assert_contains "Claude Code skipped (see warning)" "$root/out"
  assert_no_secrets "$root/out"
  if [ "$kind" = symlink ]; then
    [ -L "$root/claude/settings.json" ] || fail "symlinked settings.json must stay a symlink"
    assert_not_contains "hindsight-mirror" "$root/real-settings.json"
  else
    cmp -s "$root/claude/settings.json" "$root/before" || fail "$kind settings.json must be unchanged"
  fi
done

# A symlinked Copilot hook file is left unchanged.
root="$tmp/copilot-symlink"
write_hindsight_files "$root" copilot
mkdir -p "$root/copilot/hooks"
printf '{}\n' > "$root/personal-hook.json"
ln -s "$root/personal-hook.json" "$root/copilot/hooks/hindsight-mirror.json"
run_functions "$root" install_hindsight_mirror
assert_contains "skipped Copilot CLI hindsight-mirror hook" "$root/out"
[ -L "$root/copilot/hooks/hindsight-mirror.json" ] || fail "symlinked hook must stay a symlink"
[ "$(cat "$root/personal-hook.json")" = "{}" ] || fail "symlink target must be unchanged"

# A key file readable by others (or an invalid URL) skips the hook with a
# fixed warning and writes nothing.
root="$tmp/bad-key-mode"
write_hindsight_files "$root" copilot claude
chmod 644 "$root/hindsight/copilot.key"
run_functions "$root" install_hindsight_mirror
assert_contains "Hindsight key file must be a non-empty regular file owned by you with mode 600; skipped Copilot CLI hindsight-mirror hook" "$root/out"
assert_contains "Copilot CLI skipped (see warning); Claude Code installed" "$root/out"
[ ! -e "$root/copilot/hooks/hindsight-mirror.json" ] || fail "hook must not be written for a bad key file"
assert_no_secrets "$root/out"
root="$tmp/bad-url"
write_hindsight_files "$root" claude
printf '%s\n' 'http://memory.example.test/mcp/personal/' > "$root/hindsight/mcp-url"
run_functions "$root" install_hindsight_mirror
assert_contains "Hindsight URL is invalid" "$root/out"
assert_contains "Claude Code skipped (see warning)" "$root/out"
[ ! -e "$root/claude/settings.json" ] || fail "settings.json must not be written for an invalid URL"
assert_not_contains "memory.example.test" "$root/out"

# Hook modes always exit 0, even with HOME unset.
printf '{}' | env -u HOME PATH="$tmp/bin:$PATH" "$LAUNCHER_SRC" claude-hook > "$tmp/nohome.out" 2>&1 ||
  fail "launcher must exit 0 with HOME unset"

# --- Hindsight MCP registration for Copilot CLI and Claude Code ---
expected_server="{\"type\":\"http\",\"url\":\"$URL\",\"headers\":{\"Authorization\":\"Bearer $KEY\"}}"
assert_server() {
  local file="$1" message="$2"
  assert_json "$file" "JSON.stringify(value.mcpServers.hindsight) === $(node -p 'JSON.stringify(process.argv[1])' "$expected_server")" "$message"
  [ "$(file_mode "$file")" = 600 ] || fail "$file must be mode 600"
}

# Not configured: nothing created or changed.
root="$tmp/mcp-unconfigured"
mkdir -p "$root/claude"
printf '{"numStartups": 3}\n' > "$root/claude/.claude.json"
cp "$root/claude/.claude.json" "$root/claude.before"
run_functions "$root" install_clients_hindsight_mcp
assert_contains "Hindsight MCP was not configured for Copilot CLI" "$root/out"
assert_contains "Hindsight MCP was not configured for Claude Code" "$root/out"
assert_contains "mcp: Copilot not configured; Claude not configured" "$root/out"
[ ! -e "$root/copilot/mcp-config.json" ] || fail "Copilot mcp-config.json must not be created"
cmp -s "$root/claude/.claude.json" "$root/claude.before" || fail ".claude.json must be unchanged"

# Added: Copilot file created, Claude entry added with every other key kept.
root="$tmp/mcp-add"
write_hindsight_files "$root" copilot claude
mkdir -p "$root/claude"
cat > "$root/claude/.claude.json" <<'JSON'
{
  "numStartups": 42,
  "projects": { "/synthetic/project": { "allowedTools": ["Bash"], "mcpServers": {} } },
  "mcpServers": { "personal": { "type": "stdio", "command": "personal-mcp", "env": { "TOKEN": "${PERSONAL}" } } },
  "oauthAccount": { "emailAddress": "user@example.test" }
}
JSON
chmod 644 "$root/claude/.claude.json"
run_functions "$root" install_clients_hindsight_mcp
assert_contains "registered Copilot CLI hindsight MCP server (added)" "$root/out"
assert_contains "registered Claude Code hindsight MCP server (added)" "$root/out"
assert_contains "Restart any running Copilot CLI or Claude Code sessions" "$root/out"
assert_contains "mcp: Copilot configured (added); Claude configured (added)" "$root/out"
assert_no_secrets "$root/out"
assert_server "$root/copilot/mcp-config.json" "Copilot hindsight entry"
assert_json "$root/copilot/mcp-config.json" "Object.keys(value).join() === 'mcpServers' && Object.keys(value.mcpServers).join() === 'hindsight'" \
  "new Copilot mcp-config.json must hold only the hindsight server"
assert_server "$root/claude/.claude.json" "Claude hindsight entry"
assert_json "$root/claude/.claude.json" "value.numStartups === 42 &&
  value.projects['/synthetic/project'].allowedTools[0] === 'Bash' &&
  value.mcpServers.personal.env.TOKEN === '\${PERSONAL}' &&
  value.oauthAccount.emailAddress === 'user@example.test' &&
  Object.keys(value.mcpServers).join() === 'personal,hindsight'" \
  "Claude .claude.json must keep every unrelated key"
grep -q . < <(find "$root" -name '*.tmp') && fail "temporary files must be removed"

# Identical: up to date, no write, no restart note.
cp "$root/claude/.claude.json" "$root/claude.first"
cp "$root/copilot/mcp-config.json" "$root/copilot.first"
run_functions "$root" install_clients_hindsight_mcp
assert_contains "registered Copilot CLI hindsight MCP server (is up to date)" "$root/out"
assert_contains "registered Claude Code hindsight MCP server (is up to date)" "$root/out"
assert_not_contains "Restart any running" "$root/out"
cmp -s "$root/claude/.claude.json" "$root/claude.first" || fail "identical entry must not rewrite .claude.json"
cmp -s "$root/copilot/mcp-config.json" "$root/copilot.first" || fail "identical entry must not rewrite mcp-config.json"

# Different: left unchanged with a fixed warning.
printf '%s\n' "other-key-do-not-leak" > "$root/hindsight/claude.key"
chmod 600 "$root/hindsight/claude.key"
run_functions "$root" install_clients_hindsight_mcp
assert_contains "Claude Code .claude.json already has a different hindsight registration; left unchanged; skipped Claude Code hindsight MCP server" "$root/out"
assert_contains "mcp: Copilot configured; Claude skipped (see warning)" "$root/out"
cmp -s "$root/claude/.claude.json" "$root/claude.first" || fail "different entry must be left unchanged"
assert_no_secrets "$root/out"
assert_not_contains "other-key-do-not-leak" "$root/out"

# The default Claude path is $HOME/.claude.json when CLAUDE_CONFIG_DIR is unset.
root="$tmp/mcp-home"
write_hindsight_files "$root" claude
mkdir -p "$root/home"
printf '{"keep": true}\n' > "$root/home/.claude.json"
UNSET_CLAUDE_CONFIG_DIR=1 run_functions "$root" install_clients_hindsight_mcp
assert_contains "registered Claude Code hindsight MCP server (added)" "$root/out"
assert_server "$root/home/.claude.json" "default Claude path entry"
assert_json "$root/home/.claude.json" "value.keep === true" "default Claude path must keep keys"

# Missing .claude.json, symlinks, invalid JSON, a bad mcpServers and a missing
# key are skipped and leave the files unchanged.
for kind in missing symlink invalid servers-array missing-key; do
  root="$tmp/mcp-$kind"
  write_hindsight_files "$root" copilot claude
  mkdir -p "$root/claude" "$root/copilot"
  printf '{"keep": true}\n' > "$root/claude/.claude.json"
  case "$kind" in
    missing) rm "$root/claude/.claude.json" ;;
    symlink)
      mv "$root/claude/.claude.json" "$root/real.json"
      ln -s "$root/real.json" "$root/claude/.claude.json"
      printf '{}\n' > "$root/real-copilot.json"
      ln -s "$root/real-copilot.json" "$root/copilot/mcp-config.json"
      ;;
    invalid) printf '{ "keep": \n' > "$root/claude/.claude.json" ;;
    servers-array) printf '{ "mcpServers": [] }\n' > "$root/claude/.claude.json" ;;
    missing-key) rm "$root/hindsight/claude.key" ;;
  esac
  if [ -e "$root/claude/.claude.json" ]; then
    cp -P "$root/claude/.claude.json" "$root/before"
  fi
  run_functions "$root" install_clients_hindsight_mcp
  assert_no_secrets "$root/out"
  case "$kind" in
    missing)
      assert_contains "Claude Code is not initialised (no .claude.json)" "$root/out"
      [ ! -e "$root/claude/.claude.json" ] || fail ".claude.json must not be created"
      ;;
    symlink)
      assert_contains "Claude Code .claude.json is a symlink or not a regular file; left unchanged" "$root/out"
      assert_contains "Copilot CLI mcp-config.json is a symlink or not a regular file; left unchanged" "$root/out"
      [ -L "$root/claude/.claude.json" ] && [ -L "$root/copilot/mcp-config.json" ] || fail "symlinks must stay"
      assert_not_contains "hindsight" "$root/real.json"
      assert_not_contains "hindsight" "$root/real-copilot.json"
      ;;
    invalid) assert_contains "Claude Code .claude.json is not valid JSON; left unchanged" "$root/out" ;;
    servers-array) assert_contains "Claude Code .claude.json mcpServers is not an object; left unchanged" "$root/out" ;;
    missing-key)
      assert_contains "Hindsight MCP was not configured for Claude Code" "$root/out"
      assert_contains "mcp: Copilot configured (added); Claude not configured" "$root/out"
      ;;
  esac
  if [ "$kind" != missing ] && [ "$kind" != symlink ]; then
    cmp -s "$root/claude/.claude.json" "$root/before" || fail "$kind .claude.json must be unchanged"
  fi
done

# A one-shot non-default HINDSIGHT_CONFIG_DIR is persisted for later sessions:
# in the Copilot and Claude hook commands (shell-quoted) and Pi's record.
hook_command() {
  local harness="$1" root="$2"
  if [ "$harness" = copilot ]; then
    node -p 'JSON.parse(require("fs").readFileSync(process.argv[1], "utf8")).hooks.postToolUse[0].bash' \
      "$root/copilot/hooks/hindsight-mirror.json"
  else
    node -p 'JSON.parse(require("fs").readFileSync(process.argv[1], "utf8")).hooks.PostToolUse[1].hooks[0].command' \
      "$root/claude/settings.json"
  fi
}

# Runs a hook command with a fake launcher that prints the config dir it sees.
hook_config_dir() {
  local harness="$1" root="$2" real
  real="$(readlink "$root/bin/hindsight-mirror")"
  rm "$root/bin/hindsight-mirror"
  # shellcheck disable=SC2016
  printf '#!/bin/sh\nprintf "%%s|%%s" "${HINDSIGHT_CONFIG_DIR:-default}" "$1"\n' > "$root/bin/hindsight-mirror"
  chmod 755 "$root/bin/hindsight-mirror"
  env -u HINDSIGHT_CONFIG_DIR bash -c "$(hook_command "$harness" "$root")"
  rm "$root/bin/hindsight-mirror"
  ln -s "$real" "$root/bin/hindsight-mirror"
}

root="$tmp/custom-dir"
custom="$root/it's hindsight"
other="$root/other hindsight"
write_hindsight_files "$root" copilot claude pi
write_claude_settings "$root"
rm "$root/hindsight"
mv "$root/home/.config/hindsight" "$custom"
CUSTOM_HINDSIGHT_DIR="$custom" run_functions "$root" install_hindsight_mirror
assert_contains "installed Copilot CLI hindsight-mirror hook (created)" "$root/out"
assert_contains "installed Claude Code hindsight-mirror hook (updated)" "$root/out"
assert_contains "installed Pi hindsight-mirror hook (created)" "$root/out"
assert_contains "status: Copilot CLI installed; Claude Code installed; Pi configured" "$root/out"
assert_no_secrets "$root/out"
quoted_custom="$(printf '%s' "$custom" | sed "s/'/'\\\\''/g")"
[ "$(hook_command copilot "$root")" = "HINDSIGHT_CONFIG_DIR='$quoted_custom' '$root/bin/hindsight-mirror' copilot-hook" ] ||
  fail "Copilot hook command must persist the custom config dir"
[ "$(hook_command claude "$root")" = "HINDSIGHT_CONFIG_DIR='$quoted_custom' '$root/bin/hindsight-mirror' claude-hook" ] ||
  fail "Claude hook command must persist the custom config dir"
[ "$(hook_config_dir copilot "$root")" = "$custom|copilot-hook" ] ||
  fail "Copilot hook command must pass the custom config dir to the launcher"
[ "$(hook_config_dir claude "$root")" = "$custom|claude-hook" ] ||
  fail "Claude hook command must pass the custom config dir to the launcher"
assert_json "$root/pi/hindsight-mirror.json" "value.hindsightConfigDir === $(node -p 'JSON.stringify(process.argv[1])' "$custom") &&
  Object.keys(value).length === 1" "Pi record must hold the custom config dir"
[ "$(file_mode "$root/pi/hindsight-mirror.json")" = 600 ] || fail "Pi record must be mode 600"
assert_not_contains "$KEY" "$root/pi/hindsight-mirror.json"

# Same directory again: nothing changes.
cp "$root/copilot/hooks/hindsight-mirror.json" "$root/copilot.first"
cp "$root/claude/settings.json" "$root/settings.first"
cp "$root/pi/hindsight-mirror.json" "$root/pi.first"
CUSTOM_HINDSIGHT_DIR="$custom" run_functions "$root" install_hindsight_mirror
assert_contains "installed Copilot CLI hindsight-mirror hook (is up to date)" "$root/out"
assert_contains "installed Claude Code hindsight-mirror hook (is up to date)" "$root/out"
assert_contains "installed Pi hindsight-mirror hook (is up to date)" "$root/out"
cmp -s "$root/copilot/hooks/hindsight-mirror.json" "$root/copilot.first" || fail "rerun must not change the Copilot hook"
cmp -s "$root/claude/settings.json" "$root/settings.first" || fail "rerun must not change Claude settings"
cmp -s "$root/pi/hindsight-mirror.json" "$root/pi.first" || fail "rerun must not change the Pi record"

# A different directory updates the managed entries in place.
cp -Rp "$custom" "$other"
CUSTOM_HINDSIGHT_DIR="$other" run_functions "$root" install_hindsight_mirror
assert_contains "installed Copilot CLI hindsight-mirror hook (updated)" "$root/out"
assert_contains "installed Claude Code hindsight-mirror hook (updated)" "$root/out"
assert_contains "installed Pi hindsight-mirror hook (updated)" "$root/out"
assert_json "$root/claude/settings.json" "value.hooks.PostToolUse.length === 2 &&
  value.hooks.PostToolUse[0].hooks[0].command === 'personal-format' &&
  value.hooks.PostToolUse.filter((group) => JSON.stringify(group).includes('claude-hook')).length === 1" \
  "a changed config dir must update the one managed Claude entry in place"
[ "$(hook_config_dir copilot "$root")" = "$other|copilot-hook" ] || fail "Copilot hook must use the new dir"
[ "$(hook_config_dir claude "$root")" = "$other|claude-hook" ] || fail "Claude hook must use the new dir"
assert_json "$root/pi/hindsight-mirror.json" "value.hindsightConfigDir.endsWith('/other hindsight')" \
  "Pi record must hold the new dir"

# A selected custom directory without its Pi files is still recorded for Pi,
# so Pi never falls back to the default directory (a different bank).
cp "$root/pi/hindsight-mirror.json" "$root/pi.other"
mv "$other/pi.key" "$root/pi.key.saved"
CUSTOM_HINDSIGHT_DIR="$other" run_functions "$root" install_hindsight_mirror
assert_contains "Pi hindsight-mirror set to HINDSIGHT_CONFIG_DIR (is up to date)" "$root/out"
assert_contains "Pi not configured" "$root/out"
cmp -s "$root/pi/hindsight-mirror.json" "$root/pi.other" || fail "unavailable custom Pi files must keep the Pi record"
mv "$root/pi.key.saved" "$other/pi.key"

# First install into a custom directory with no Pi files writes the record.
fresh="$tmp/custom-no-pi"
write_hindsight_files "$fresh" copilot claude
write_claude_settings "$fresh"
rm "$fresh/hindsight"
mv "$fresh/home/.config/hindsight" "$fresh/custom"
write_hindsight_files "$fresh" pi
CUSTOM_HINDSIGHT_DIR="$fresh/custom" run_functions "$fresh" install_hindsight_mirror
assert_contains "Pi hindsight-mirror set to HINDSIGHT_CONFIG_DIR (created)" "$fresh/out"
assert_json "$fresh/pi/hindsight-mirror.json" "value.hindsightConfigDir === $(node -p 'JSON.stringify(process.argv[1])' "$fresh/custom")" \
  "an unconfigured custom directory must still be recorded for Pi"
[ "$(file_mode "$fresh/pi/hindsight-mirror.json")" = 600 ] || fail "Pi record must be mode 600"
assert_no_secrets "$fresh/out"

# Copilot CLI and Claude Code hooks from a default-directory install are
# repointed at a newly selected custom directory that lacks their keys, so
# they do not keep mirroring into the default directory's bank. No hook is
# added where none existed.
switch="$tmp/custom-switch"
write_hindsight_files "$switch" copilot claude
write_claude_settings "$switch"
run_functions "$switch" install_hindsight_mirror
assert_contains "status: Copilot CLI installed; Claude Code installed" "$switch/out"
mkdir -p "$switch/custom"
cp "$switch/hindsight/mcp-url" "$switch/custom/mcp-url"
CUSTOM_HINDSIGHT_DIR="$switch/custom" run_functions "$switch" install_hindsight_mirror
assert_contains "Copilot CLI hindsight-mirror set to HINDSIGHT_CONFIG_DIR (updated)" "$switch/out"
assert_contains "Claude Code hindsight-mirror set to HINDSIGHT_CONFIG_DIR (updated)" "$switch/out"
assert_contains "status: Copilot CLI not configured; Claude Code not configured" "$switch/out"
[ "$(hook_config_dir copilot "$switch")" = "$switch/custom|copilot-hook" ] ||
  fail "an existing Copilot hook must be repointed at the custom dir"
[ "$(hook_config_dir claude "$switch")" = "$switch/custom|claude-hook" ] ||
  fail "an existing Claude hook must be repointed at the custom dir"
assert_no_secrets "$switch/out"

# An unusable key in the selected custom directory (mode 644) also repoints.
switch2="$tmp/custom-switch-unusable"
write_hindsight_files "$switch2" copilot
run_functions "$switch2" install_hindsight_mirror
mkdir -p "$switch2/custom"
cp -p "$switch2/hindsight/mcp-url" "$switch2/hindsight/copilot.key" "$switch2/custom/"
chmod 644 "$switch2/custom/copilot.key"
CUSTOM_HINDSIGHT_DIR="$switch2/custom" run_functions "$switch2" install_hindsight_mirror
assert_contains "Copilot CLI hindsight-mirror set to HINDSIGHT_CONFIG_DIR (updated)" "$switch2/out"
[ "$(hook_config_dir copilot "$switch2")" = "$switch2/custom|copilot-hook" ] ||
  fail "an unusable custom key must still repoint the Copilot hook"
assert_no_secrets "$switch2/out"

empty="$tmp/custom-empty"
write_claude_settings "$empty"
cp "$empty/claude/settings.json" "$empty/settings.before"
mkdir -p "$empty/custom"
printf '%s\n' "$URL" > "$empty/custom/mcp-url"
chmod 600 "$empty/custom/mcp-url"
CUSTOM_HINDSIGHT_DIR="$empty/custom" run_functions "$empty" install_hindsight_mirror
[ ! -e "$empty/copilot/hooks/hindsight-mirror.json" ] || fail "a custom dir without keys must not add a Copilot hook"
cmp -s "$empty/claude/settings.json" "$empty/settings.before" || fail "a custom dir without keys must not add a Claude hook"
assert_not_contains "hook set to HINDSIGHT_CONFIG_DIR (not present)" "$empty/out"

# Back to the default directory: plain commands and no Pi record.
mkdir -p "$root/home/.config"
cp -Rp "$other" "$root/home/.config/hindsight"
run_functions "$root" install_hindsight_mirror
assert_contains "installed Copilot CLI hindsight-mirror hook (updated)" "$root/out"
assert_contains "installed Claude Code hindsight-mirror hook (updated)" "$root/out"
assert_contains "Pi hindsight-mirror config directory record removed" "$root/out"
[ "$(hook_command copilot "$root")" = "'$root/bin/hindsight-mirror' copilot-hook" ] ||
  fail "default Copilot hook command must not set HINDSIGHT_CONFIG_DIR"
[ "$(hook_command claude "$root")" = "'$root/bin/hindsight-mirror' claude-hook" ] ||
  fail "default Claude hook command must not set HINDSIGHT_CONFIG_DIR"
[ ! -e "$root/pi/hindsight-mirror.json" ] || fail "default config dir must remove the Pi record"
run_functions "$root" install_hindsight_mirror
assert_not_contains "config directory record" "$root/out"
[ ! -e "$root/pi/hindsight-mirror.json" ] || fail "default config dir must not create a Pi record"
assert_no_secrets "$root/out"

# The Pi extension is linked like the other repository extensions, which stay.
root="$tmp/pi"
mkdir -p "$root/pi/extensions"
printf 'personal\n' > "$root/pi/extensions/personal.ts"
# shellcheck disable=SC2016
env HOME="$root/home" PI_CODING_AGENT_DIR="$root/pi" bash -c '
  # shellcheck disable=SC1090
  source "$1"
  for extension in "$DIR"/extensions/*.ts; do
    link_file "$extension" "$PI_AGENT_DIR/extensions/$(basename "$extension")"
  done
' bash "$INSTALLER" > "$root/out" 2>&1
[ "$root/pi/extensions/hindsight-mirror.ts" -ef "$AI_TOOLS/extensions/hindsight-mirror.ts" ] ||
  fail "Pi hindsight-mirror extension must be linked"
[ "$(cat "$root/pi/extensions/personal.ts")" = personal ] || fail "personal Pi extension must be preserved"

# A settings.json edited between read and replace (for example by a running
# client) is left with that edit, not overwritten (exit 3).
root="$tmp/race"
mkdir -p "$root/claude" "$root/hindsight"
printf '%s\n' "$KEY" > "$root/hindsight/claude.key"
printf '%s\n' "$URL" > "$root/hindsight/mcp-url"
chmod 600 "$root/hindsight/claude.key" "$root/hindsight/mcp-url"
printf '{"theme": "dark"}\n' > "$root/claude/settings.json"
cat > "$root/race.mjs" <<'RACE'
import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
const fsync = fs.fsyncSync;
let raced = false;
fs.fsyncSync = (fd) => {
  fsync(fd);
  if (!raced) {
    raced = true;
    fs.writeFileSync(process.env.RACE_TARGET, '{"theme": "light"}\n');
  }
};
syncBuiltinESMExports();
RACE
status=0
RACE_TARGET="$root/claude/settings.json" node --import "$root/race.mjs" "$AI_TOOLS/bin/install-hindsight-hooks.mjs" claude \
  "$root/claude/settings.json" "$root/bin/hindsight-mirror" "$root/hindsight/claude.key" "$root/hindsight/mcp-url" \
  > "$root/out" 2>&1 || status=$?
[ "$status" = 3 ] || fail "concurrent settings change must skip with exit 3 (got $status)"
assert_contains "changed during installation" "$root/out"
[ "$(cat "$root/claude/settings.json")" = '{"theme": "light"}' ] || fail "concurrent settings edit must be kept"
[ -z "$(find "$root/claude" -name '.*.tmp')" ] || fail "temporary file must be removed"

node --test "$DIR/hindsight-mirror.test.mjs"
node "$DIR/hindsight-mirror-extension.test.ts"

printf 'hindsight mirror installer tests passed\n'
