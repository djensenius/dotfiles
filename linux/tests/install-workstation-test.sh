#!/usr/bin/env bash
# Check that linux/install-workstation forwards to install.sh beside it with
# --agents --aperture followed by the caller's arguments, from any cwd.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
tmp="$(cd -- "$(mktemp -d)" && pwd -P)"
trap 'rm -rf -- "$tmp"' EXIT

fail() {
    printf 'not ok: %s\n' "$*" >&2
    exit 1
}

pass() { printf 'ok: %s\n' "$*"; }

mkdir -p "$tmp/linux" "$tmp/elsewhere"
cp "$ROOT/linux/install-workstation" "$tmp/linux/"
cat >"$tmp/linux/install.sh" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*"
EOF
chmod +x "$tmp/linux/install.sh"

[ -x "$ROOT/linux/install-workstation" ] || fail "linux/install-workstation is not executable"
pass "wrapper is executable"

output="$(cd "$tmp/elsewhere" && ../linux/install-workstation --dry-run --skip-plugins)"
expected="--agents --aperture --dry-run --skip-plugins"
[ "$output" = "$expected" ] || fail "expected '$expected', got '$output'"
pass "forwards --agents --aperture plus extra args from another cwd"

output="$(cd / && "$tmp/linux/install-workstation")"
[ "$output" = "--agents --aperture" ] || fail "expected '--agents --aperture', got '$output'"
pass "runs with no extra args via absolute path"
