#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
{
    sed -n '/^install_herdr_plugins() {/,/^}/p' "$ROOT/pi/install.sh"
    cat <<'TEST'
set -euo pipefail

DO_HERDR=true
DRY_RUN=false
LOG_FILE=unused
have() { return 0; }
step() { :; }
ok() { :; }
warn() { printf 'warning: %s\n' "$*"; }
as_user_quiet() { printf '%s\n' "$*"; }

run_as_user() {
    local i
    if [ "$scenario" != absent ]; then
        printf '%s\n' '- herdr-picker-plus old'
    fi
    for ((i = 0; i < 20000; i++)); do
        printf '%s\n' '- another-plugin long-enough-to-fill-the-pipe'
    done
    [ "$scenario" != failed ]
}

for scenario in present absent failed; do
    output="$(install_herdr_plugins)"
    if [ "$scenario" = present ]; then
        printf '%s\n' "$output" | grep -Fx 'herdr plugin uninstall herdr-picker-plus' >/dev/null ||
            { printf 'not ok %s: legacy plugin not removed\n' "$scenario" >&2; exit 1; }
    elif printf '%s\n' "$output" | grep -Fx 'herdr plugin uninstall herdr-picker-plus' >/dev/null; then
        printf 'not ok %s: legacy plugin unexpectedly removed\n' "$scenario" >&2
        exit 1
    fi
    [ "$(printf '%s\n' "$output" | grep -c '^herdr plugin install ')" -eq 6 ] ||
        { printf 'not ok %s: expected six installs\n' "$scenario" >&2; exit 1; }
    printf 'ok herdr plugin list %s\n' "$scenario"
done
TEST
} | bash
