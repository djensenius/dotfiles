#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INSTALLER="$ROOT/pi/install.sh"

if [ "$(id -u)" -eq 0 ]; then
    printf 'install-pi mise bootstrap tests skipped: must not run as root\n'
    exit 0
fi

tmp="$(mktemp -d)"
cleanup() {
    rm -rf -- "$tmp"
}
trap cleanup EXIT

fail() {
    printf 'install-pi mise bootstrap test failed: %s\n' "$*" >&2
    exit 1
}

assert_contains() {
    grep -Fq -- "$1" "$2" || fail "expected '$1' in $2"
}

write_mise() {
    local path="$1"
    mkdir -p "$(dirname "$path")"
    cat >"$path" <<'MISE'
#!/usr/bin/env bash
set -euo pipefail
printf 'mise %s\n' "$*" >>"$PI_TEST_LOG"
if [ "${1:-}" = --version ]; then
    printf 'mise test version\n'
fi
MISE
    chmod 755 "$path"
}

write_mocks() {
    local bin="$1"
    mkdir -p "$bin"
    cat >"$bin/uname" <<'UNAME'
#!/usr/bin/env bash
case "${1:-}" in
    -s) printf 'Linux\n' ;;
    -m) printf 'aarch64\n' ;;
    *) printf 'Linux\n' ;;
esac
UNAME
    cat >"$bin/curl" <<'CURL'
#!/usr/bin/env bash
printf 'curl %s\n' "$*" >>"$PI_TEST_LOG"
[ "${PI_CURL_FAIL:-0}" != 1 ] || exit 22
cat "$PI_MISE_INSTALLER"
CURL
    chmod 755 "$bin/uname" "$bin/curl"
}

run_installer() {
    local home="$1" bin="$2" log="$3" installer_script="$4"
    shift 4
    HOME="$home" \
    PATH="$bin:/usr/bin:/bin:/usr/sbin:/sbin" \
    PI_TEST_LOG="$log" \
    PI_MISE_INSTALLER="$installer_script" \
        bash "$INSTALLER" --skip-apt --skip-links --skip-tmux --skip-nvim --skip-herdr --yes "$@"
}

bin="$tmp/bin"
home="$tmp/home"
log="$tmp/commands.log"
installer_script="$tmp/official-installer.sh"
write_mocks "$bin"
mkdir -p "$home"
cat >"$installer_script" <<'SCRIPT'
#!/usr/bin/env bash
set -eu
mkdir -p "$HOME/.local/bin"
cat >"$HOME/.local/bin/mise" <<'MISE'
#!/usr/bin/env bash
set -euo pipefail
printf 'mise %s\n' "$*" >>"$PI_TEST_LOG"
if [ "${1:-}" = --version ]; then printf 'mise test version\n'; fi
MISE
chmod +x "$HOME/.local/bin/mise"
SCRIPT

run_installer "$home" "$bin" "$log" "$installer_script" >"$tmp/install.out" 2>&1 ||
    fail 'official mise bootstrap failed'
assert_contains 'curl -fsSL https://mise.run' "$log"
assert_contains 'mise -C ' "$log"
[ -x "$home/.local/bin/mise" ] || fail 'official installer did not create ~/.local/bin/mise'

rm -rf "$home/.local" "$home/.config" "$log"
run_installer "$home" "$bin" "$log" "$installer_script" --dry-run >"$tmp/dry-run.out" 2>&1 ||
    fail '--dry-run failed without mise'
assert_contains '[dry-run] curl -fsSL https://mise.run | sh' "$tmp/dry-run.out"
assert_contains '[dry-run] mise -C ' "$tmp/dry-run.out"
[ ! -e "$home/.local/bin/mise" ] || fail '--dry-run installed mise'
[ ! -e "$log" ] || fail '--dry-run invoked curl or mise'

write_mise "$home/.local/bin/mise"
rm -f "$log"
run_installer "$home" "$bin" "$log" "$installer_script" >"$tmp/existing.out" 2>&1 ||
    fail 'existing local mise was not reused'
assert_contains 'mise already installed' "$tmp/existing.out"
assert_contains 'mise -C ' "$log"
! grep -Fq 'curl ' "$log" || fail 'existing local mise triggered a download'

rm -rf "$home/.local" "$home/.config" "$log"
set +e
PI_CURL_FAIL=1 run_installer "$home" "$bin" "$log" "$installer_script" >"$tmp/curl-fail.out" 2>&1
status=$?
set -e
[ "$status" -eq 1 ] || fail "curl failure should exit 1, got $status"
assert_contains 'mise install failed' "$tmp/curl-fail.out"

printf 'exit 1\n' >"$installer_script"
rm -f "$log"
set +e
run_installer "$home" "$bin" "$log" "$installer_script" >"$tmp/script-fail.out" 2>&1
status=$?
set -e
[ "$status" -eq 1 ] || fail "installer script failure should exit 1, got $status"
assert_contains 'mise install failed' "$tmp/script-fail.out"

# Fish sources conf.d/10-paths.fish during startup, where ~/.local/bin is
# added for interactive sessions on both macOS and Pi.
assert_contains "fish_add_path -g \$HOME/.local/bin" "$ROOT/fish/conf.d/10-paths.fish"
if command -v fish >/dev/null 2>&1; then
    fish_home="$tmp/fish-home"
    mkdir -p "$fish_home/.local/bin"
    HOME="$fish_home" XDG_CONFIG_HOME="$ROOT" fish -i -c "contains -- \"\$HOME/.local/bin\" \$PATH" ||
        fail 'Fish config did not add ~/.local/bin to interactive PATH'
    printf 'Fish local-bin PATH runtime check passed\n'
else
    printf 'Fish local-bin PATH runtime check skipped: fish is unavailable\n'
fi

printf 'install-pi mise bootstrap tests passed\n'
