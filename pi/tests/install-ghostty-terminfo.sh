#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INSTALLER="$ROOT/pi/install.sh"

fail() {
    printf 'not ok: %s\n' "$*" >&2
    exit 1
}

# The terminfo packages are installed and the alias step runs after them.
packages="$(sed -n '/^APT_PACKAGES=(/,/^)/p' "$INSTALLER")"
grep -qw kitty-terminfo <<<"$packages" || fail 'APT_PACKAGES omits kitty-terminfo'
grep -qw ncurses-term <<<"$packages" || fail 'APT_PACKAGES omits ncurses-term'
grep -qx '    install_ghostty_terminfo_alias' <<<"$(sed -n '/^install_apt_packages() {/,/^}/p' "$INSTALLER")" ||
    fail 'install_apt_packages does not add the xterm-ghostty alias'
printf 'ok: pi installs kitty-terminfo and ncurses-term, then aliases xterm-ghostty\n'

state="$(mktemp -d "${TMPDIR:-/tmp}/pi-ghostty-terminfo.XXXXXX")"
trap 'rm -rf -- "$state"' EXIT
export state
{
    printf '. %q\n' "$ROOT/scripts/lib/terminfo.sh"
    sed -n '/^install_ghostty_terminfo_alias() {/,/^}/p' "$INSTALLER"
    cat <<'TEST'
set -euo pipefail

C_DIM='' C_RESET=''
log() { printf '%s\n' "$*"; }
ok() { printf 'ok: %s\n' "$*"; }
skip() { printf 'skip: %s\n' "$*"; }
warn() { printf 'warn: %s\n' "$*"; }
as_root() {
    if $DRY_RUN; then
        printf '[dry-run] %s\n' "$*"
        return 0
    fi
    printf 'root: %s\n' "$*"
    cat >"$state/tic-input"
    [ "$scenario" != alias-fails ] || return 1
    : >"$state/aliased"
}
infocmp() {
    case "$1" in
        xterm-ghostty) [ "$scenario" = present ] || [ -e "$state/aliased" ] ;;
        ghostty) [ "$scenario" != missing ] ;;
        *) return 1 ;;
    esac
}
check() {
    local label="$1" expected="$2" output
    rm -f -- "$state/aliased" "$state/tic-input"
    output="$(install_ghostty_terminfo_alias)"
    [ "$output" = "$expected" ] || {
        printf 'not ok: %s\nexpected: %s\nactual:   %s\n' "$label" "$expected" "$output" >&2
        exit 1
    }
    printf 'ok: %s\n' "$label"
}

remedy='from your local Ghostty client run: infocmp -x xterm-ghostty | ssh THIS-HOST -- tic -x -'
DRY_RUN=false
scenario=present
check present 'skip: Ghostty terminfo (xterm-ghostty) already installed'
scenario=alias
check alias $'root: tic -x -o /etc/terminfo -\nok: Added xterm-ghostty terminfo alias of ncurses\' ghostty in /etc/terminfo'
[ "$(cat "$state/tic-input")" = $'xterm-ghostty|Ghostty terminal emulator (alias),\n\tuse=ghostty,' ] || {
    printf 'not ok: unexpected alias source\n' >&2
    exit 1
}
scenario=alias-fails
check alias-fails $'root: tic -x -o /etc/terminfo -\nwarn: Could not add the xterm-ghostty terminfo alias in /etc/terminfo; '"$remedy"
scenario=missing
check missing "warn: No Ghostty terminfo on this host; $remedy"
DRY_RUN=true
scenario=alias
check dry-run "[dry-run] Alias xterm-ghostty to ncurses' ghostty terminfo in /etc/terminfo if packages provide only ghostty"
[ ! -e "$state/tic-input" ] || { printf 'not ok: dry run ran tic\n' >&2; exit 1; }
TEST
} | bash
