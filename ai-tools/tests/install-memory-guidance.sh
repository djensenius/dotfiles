#!/usr/bin/env bash
# Tests the shared Hindsight memory guidance links and the conditional Pi
# hindsight MCP registration in ai-tools/install.sh, using only temporary
# directories (never the real HOME).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALLER="$DIR/../install.sh"
GUIDANCE="$(cd "$DIR/.." && pwd)/memory/hindsight-memory.md"
KEY="test-key-0123456789-do-not-leak"
URL="https://memory.example.test/mcp/personal/"

tmp="$(mktemp -d "${TMPDIR:-/tmp}/install-memory-guidance.XXXXXX")"
cleanup() {
  rm -rf -- "$tmp"
}
trap cleanup EXIT

fail() {
  printf 'memory guidance installer test failed: %s\n' "$*" >&2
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

assert_symlink_to() {
  local expected="$1" path="$2"
  [ -L "$path" ] || fail "expected symlink: $path"
  [ "$(readlink "$path")" = "$expected" ] ||
    fail "expected $path to link to $expected, found $(readlink "$path")"
}

assert_no_backups() {
  local root="$1" found
  found="$(find "$root" -name '*.backup*' -print)"
  [ -z "$found" ] || fail "unexpected backups: $found"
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

# A minimal mise stand-in: `mise -C <root> exec -- cmd ...` runs cmd directly.
mkdir -p "$tmp/bin"
cat > "$tmp/bin/mise" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
[ "$1" = "-C" ] && [ "$3" = "exec" ] && [ "$4" = "--" ] || exit 64
shift 4
exec "$@"
EOF
chmod 755 "$tmp/bin/mise"

# Runs the named installer functions for one scenario root; output goes to
# $root/out (stdout and stderr combined).
run_functions() {
  local root="$1"
  shift
  mkdir -p "$root/home"
  # shellcheck disable=SC2016
  env \
    HOME="$root/home" \
    COPILOT_HOME="$root/copilot" \
    CLAUDE_CONFIG_DIR="$root/claude" \
    PI_CODING_AGENT_DIR="$root/pi" \
    HINDSIGHT_CONFIG_DIR="${TEST_HINDSIGHT_DIR:-$root/home/.config/hindsight}" \
    MOCK_MISE="$tmp/bin/mise" \
    bash -c '
      installer="$1"
      shift
      # shellcheck disable=SC1090
      source "$installer"
      MISE_BIN="$MOCK_MISE"
      for function_name in "$@"; do
        "$function_name"
      done
    ' bash "$INSTALLER" "$@" > "$root/out" 2>&1
}

write_hindsight_files() {
  local root="$1" key_mode="$2" url_mode="$3" url="${4:-$URL}"
  local config="${TEST_HINDSIGHT_DIR:-$root/home/.config/hindsight}"
  mkdir -p "$config"
  printf '%s\n' "$KEY" > "$config/pi.key"
  printf '%s\n' "$url" > "$config/mcp-url"
  chmod "$key_mode" "$config/pi.key"
  chmod "$url_mode" "$config/mcp-url"
}

write_existing_mcp() {
  local root="$1"
  mkdir -p "$root/pi"
  cat > "$root/pi/mcp.json" <<'EOF'
{
  "mcpServers": {
    "personal": {
      "command": "personal-mcp",
      "env": { "TOKEN": "${PERSONAL_TOKEN}" }
    },
    "hindsight": {
      "command": "stale-hindsight",
      "args": ["--old"]
    }
  },
  "settings": { "keep": true }
}
EOF
  chmod 644 "$root/pi/mcp.json"
}

# Links are created for all three harnesses and a repeat run is idempotent.
root="$tmp/fresh"
run_functions "$root" install_copilot_defaults install_claude_memory_guidance \
  install_pi_memory_guidance install_pi_hindsight_mcp
assert_symlink_to "$GUIDANCE" "$root/copilot/instructions/hindsight-memory.instructions.md"
assert_symlink_to "$GUIDANCE" "$root/claude/rules/hindsight-memory.md"
assert_symlink_to "$GUIDANCE" "$root/pi/AGENTS.md"
assert_contains "Hindsight was not configured for Pi" "$root/out"
[ ! -e "$root/pi/mcp.json" ] || fail "mcp.json must not be created without Hindsight files"
[ ! -e "$root/claude/CLAUDE.md" ] && [ ! -e "$root/claude/settings.json" ] ||
  fail "Claude Code CLAUDE.md/settings must not be created"
run_functions "$root" install_copilot_defaults install_claude_memory_guidance \
  install_pi_memory_guidance install_pi_hindsight_mcp
assert_contains "hindsight-memory.instructions.md is linked" "$root/out"
assert_contains "hindsight-memory.md is linked" "$root/out"
assert_contains "AGENTS.md is linked" "$root/out"
assert_not_contains "!!" "$root/out"
assert_no_backups "$root"

# Unrelated Pi instruction files are preserved with a warning, never moved.
for name in AGENTS.md CLAUDE.md AGENTS.override.md; do
  root="$tmp/pi-$name"
  mkdir -p "$root/pi"
  printf 'personal %s\n' "$name" > "$root/pi/$name"
  run_functions "$root" install_pi_memory_guidance
  [ -f "$root/pi/$name" ] && [ ! -L "$root/pi/$name" ] ||
    fail "personal Pi $name must stay a regular file"
  assert_contains "personal $name" "$root/pi/$name"
  assert_contains "Pi already has personal instructions ($name" "$root/out"
  assert_contains "Add the shared memory guidance manually" "$root/out"
  if [ "$name" != AGENTS.md ] && { [ -e "$root/pi/AGENTS.md" ] || [ -L "$root/pi/AGENTS.md" ]; }; then
    fail "AGENTS.md must not be added next to personal $name"
  fi
  assert_no_backups "$root"
done

# Both private files: hindsight is merged, other servers and keys preserved,
# and neither the key nor the URL is printed.
root="$tmp/mcp"
write_existing_mcp "$root"
write_hindsight_files "$root" 600 600
run_functions "$root" install_pi_hindsight_mcp
assert_contains "configured Pi hindsight MCP server" "$root/out"
assert_not_contains "$KEY" "$root/out"
assert_not_contains "$URL" "$root/out"
assert_not_contains "memory.example.test" "$root/out"
assert_not_contains "$KEY" "$root/pi/mcp.json"
# shellcheck disable=SC2016
assert_json "$root/pi/mcp.json" 'value.mcpServers.personal.command === "personal-mcp" && value.mcpServers.personal.env.TOKEN === "${PERSONAL_TOKEN}" && value.settings.keep === true' \
  "unrelated MCP config must be preserved"
assert_json "$root/pi/mcp.json" "JSON.stringify(Object.keys(value.mcpServers.hindsight).sort()) === '[\"description\",\"headers\",\"url\"]' && value.mcpServers.hindsight.url === '$URL' && value.mcpServers.hindsight.headers.Authorization.startsWith('!')" \
  "stale hindsight entry must be replaced by the managed shape"
[ "$(file_mode "$root/pi/mcp.json")" = 600 ] || fail "mcp.json must be mode 600"
# The header command must yield the bearer token when Pi runs it with /bin/sh.
# shellcheck disable=SC2016
header="$(HOME="$root/home" node -e '
  const command = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"))
    .mcpServers.hindsight.headers.Authorization.slice(1);
  const output = require("child_process").execSync(command, { encoding: "utf-8", stdio: ["ignore", "pipe", "ignore"] });
  process.stdout.write(output.trim() === `Bearer ${process.argv[2]}` ? "ok" : "mismatch");
' "$root/pi/mcp.json" "$KEY")"
[ "$header" = ok ] || fail "Authorization command did not produce the bearer header"
cp "$root/pi/mcp.json" "$root/mcp-before"
run_functions "$root" install_pi_hindsight_mcp
assert_contains "mcp.json is up to date" "$root/out"
cmp -s "$root/mcp-before" "$root/pi/mcp.json" || fail "second merge changed mcp.json"

# A symlinked mcp.json is refused and left pointing at its unchanged target.
root="$tmp/mcp-symlink"
write_existing_mcp "$root"
mv "$root/pi/mcp.json" "$root/custom-mcp.json"
ln -s "$root/custom-mcp.json" "$root/pi/mcp.json"
cp "$root/custom-mcp.json" "$root/mcp-before"
write_hindsight_files "$root" 600 600
run_functions "$root" install_pi_hindsight_mcp
assert_contains "Pi mcp.json is a symlink or not a regular file; left unchanged" "$root/out"
assert_symlink_to "$root/custom-mcp.json" "$root/pi/mcp.json"
cmp -s "$root/mcp-before" "$root/custom-mcp.json" || fail "symlinked mcp.json target changed"
assert_not_contains "$KEY" "$root/out"
assert_not_contains "$URL" "$root/out"

# The main-path Pi MCP step also leaves a symlinked mcp.json untouched, skipping
# every writer, and still installs into a regular mcp.json.
root="$tmp/main-mcp-symlink"
write_existing_mcp "$root"
mv "$root/pi/mcp.json" "$root/custom-mcp.json"
ln -s "$root/custom-mcp.json" "$root/pi/mcp.json"
cp "$root/custom-mcp.json" "$root/mcp-before"
write_hindsight_files "$root" 600 600
run_functions "$root" install_pi_mcp_config
assert_contains "Pi mcp.json is a symlink or not a regular file; left unchanged. Skipped" "$root/out"
assert_not_contains "mcp.json created" "$root/out"
assert_not_contains "mcp.json updated" "$root/out"
assert_not_contains "configured Pi hindsight MCP server" "$root/out"
assert_symlink_to "$root/custom-mcp.json" "$root/pi/mcp.json"
cmp -s "$root/mcp-before" "$root/custom-mcp.json" || fail "main-path mcp.json target changed"
assert_not_contains "$KEY" "$root/out"
assert_not_contains "$URL" "$root/out"

root="$tmp/main-mcp-regular"
write_existing_mcp "$root"
write_hindsight_files "$root" 600 600
run_functions "$root" install_pi_mcp_config
assert_contains "configured Pi hindsight MCP server" "$root/out"
assert_json "$root/pi/mcp.json" 'value.mcpServers.personal.command === "personal-mcp" && value.mcpServers.playwright.command === "npx" && value.mcpServers.context7.command === "npx" && value.mcpServers.hindsight.url === "'"$URL"'"' \
  "main-path Pi MCP step must merge shared and hindsight servers"

# A key path outside HOME with shell metacharacters is quoted literally: the
# header yields the bearer token and runs nothing embedded in the path.
root="$tmp/hostile"
TEST_HINDSIGHT_DIR="$root/outside dir/it's \$(touch pwned) \`touch pwned\` \"q\""
write_hindsight_files "$root" 600 600
run_functions "$root" install_pi_hindsight_mcp
assert_contains "configured Pi hindsight MCP server" "$root/out"
assert_not_contains "$KEY" "$root/pi/mcp.json"
# shellcheck disable=SC2016
header="$(cd "$root" && HOME="$root/home" node -e '
  const command = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"))
    .mcpServers.hindsight.headers.Authorization.slice(1);
  const output = require("child_process").execSync(command, { encoding: "utf-8", stdio: ["ignore", "pipe", "ignore"] });
  process.stdout.write(output.trim() === `Bearer ${process.argv[2]}` ? "ok" : "mismatch");
' "$root/pi/mcp.json" "$KEY")"
[ "$header" = ok ] || fail "hostile key path did not produce the bearer header"
[ ! -e "$root/pwned" ] || fail "hostile key path executed an embedded command"
unset TEST_HINDSIGHT_DIR

# Loopback http is accepted.
root="$tmp/loopback"
write_hindsight_files "$root" 600 600 "http://localhost:8888/mcp/personal/"
run_functions "$root" install_pi_hindsight_mcp
assert_contains "configured Pi hindsight MCP server" "$root/out"

# Insecure, missing or invalid inputs are skipped without touching mcp.json or
# printing the URL.
expect_skip() {
  local label="$1" key_mode="$2" url_mode="$3" url="$4" message="$5"
  root="$tmp/skip-$label"
  write_existing_mcp "$root"
  cp "$root/pi/mcp.json" "$root/mcp-before"
  write_hindsight_files "$root" "$key_mode" "$url_mode" "$url"
  run_functions "$root" install_pi_hindsight_mcp ||
    fail "$label: installer must not fail"
  assert_contains "$message" "$root/out"
  assert_not_contains "$KEY" "$root/out"
  assert_not_contains "$url" "$root/out"
  cmp -s "$root/mcp-before" "$root/pi/mcp.json" || fail "$label: mcp.json changed"
}

expect_skip key-0644 644 600 "$URL" "must not be accessible by group or others"
expect_skip url-0644 600 644 "$URL" "must not be accessible by group or others"
expect_skip remote-http 600 600 "http://memory.example.test/mcp/personal/" "Hindsight URL is invalid"
expect_skip credentials 600 600 "https://user:pass@memory.example.test/mcp/personal/" "Hindsight URL is invalid"
expect_skip query 600 600 "https://memory.example.test/mcp/personal/?x=1" "Hindsight URL is invalid"
expect_skip fragment 600 600 "https://memory.example.test/mcp/personal/#x" "Hindsight URL is invalid"
expect_skip no-bank 600 600 "https://memory.example.test/mcp/" "Hindsight URL is invalid"
expect_skip wrong-path 600 600 "https://memory.example.test/api/personal/" "Hindsight URL is invalid"

root="$tmp/skip-symlink"
write_hindsight_files "$root" 600 600
mv "$root/home/.config/hindsight/pi.key" "$root/real.key"
ln -s "$root/real.key" "$root/home/.config/hindsight/pi.key"
run_functions "$root" install_pi_hindsight_mcp
assert_contains "must be a regular file" "$root/out"
[ ! -e "$root/pi/mcp.json" ] || fail "symlinked key must not configure mcp.json"

root="$tmp/only-key"
write_hindsight_files "$root" 600 600
rm "$root/home/.config/hindsight/mcp-url"
run_functions "$root" install_pi_hindsight_mcp
assert_contains "Hindsight was not configured for Pi" "$root/out"
[ ! -e "$root/pi/mcp.json" ] || fail "a single Hindsight file must not configure mcp.json"

printf 'memory guidance installer tests passed\n'
