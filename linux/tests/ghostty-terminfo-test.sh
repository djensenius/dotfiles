#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# shellcheck source=install.sh disable=SC1091
source "$ROOT/install.sh"
export HOME=/dev/null

state="$(mktemp -d "${TMPDIR:-/tmp}/ghostty-terminfo.XXXXXX")"
trap 'rm -rf -- "$state"' EXIT

is_codespaces() { [ "$codespaces" = yes ]; }
# Scenarios: present (xterm-ghostty installed), alias (only ncurses' ghostty;
# tic succeeds), alias-fails (only ghostty; tic fails), missing (neither).
infocmp() {
    printf 'CALL infocmp %s\n' "$*" >&3
    case "$1" in
        xterm-ghostty) [ "$scenario" = present ] || [ -e "$state/aliased" ] ;;
        ghostty) [ "$scenario" != missing ] ;;
        *) return 1 ;;
    esac
}
tic() { printf 'CALL tic %s\n' "$*" >&3; }
sudo() {
    printf 'CALL sudo %s\n' "$*" >&3
    if [ "${2:-}" = tic ]; then
        cat >"$state/tic-input"
        [ "$scenario" = alias ] || return 1
        : >"$state/aliased"
    fi
}
start_operation() { printf 'START %s\n' "$1" >&3; printf '0\n'; }
log_with_timing() { printf 'LOG %s\n' "$1" >&3; }
fail() { printf 'not ok: %s\n' "$*" >&2; exit 1; }
run_setup() {
    rm -f -- "$state/aliased" "$state/tic-input"
    setup_software
}

tic_call='CALL sudo -n tic -x -o /etc/terminfo -'
expected_alias=$'xterm-ghostty|Ghostty terminal emulator (alias),\n\tuse=ghostty,'

for codespaces in no yes; do
    for scenario in present alias alias-fails missing; do
        output="$(run_setup 3>&1 2>&1)" ||
            fail "setup failed: codespaces=$codespaces scenario=$scenario"
        stderr="$(run_setup 3>/dev/null 2>&1 >/dev/null)" ||
            fail "stderr check failed: codespaces=$codespaces scenario=$scenario"
        stdout="$(run_setup 3>/dev/null 2>/dev/null)" ||
            fail "stdout check failed: codespaces=$codespaces scenario=$scenario"

        case "$scenario" in
            present) expected_calls='CALL infocmp xterm-ghostty' ;;
            missing) expected_calls=$'CALL infocmp xterm-ghostty\nCALL infocmp ghostty' ;;
            alias) expected_calls=$'CALL infocmp xterm-ghostty\nCALL infocmp ghostty\n'"$tic_call"$'\nCALL infocmp xterm-ghostty' ;;
            alias-fails) expected_calls=$'CALL infocmp xterm-ghostty\nCALL infocmp ghostty\n'"$tic_call" ;;
        esac
        if [ "$codespaces" = yes ]; then
            expected_calls=$'CALL sudo chsh -s /usr/bin/fish vscode\n'"$expected_calls"
            [[ "$output" == *'LOG Changing default shell to fish'* ]] ||
                fail 'Codespaces shell setup was not logged'
        fi
        calls="$(printf '%s\n' "$output" | grep '^CALL ')"
        [ "$calls" = "$expected_calls" ] || fail "unexpected commands: $calls"
        if printf '%s\n' "$output" | grep -Ei '^(START|LOG) .*ghostty' >/dev/null; then
            fail 'logged a Ghostty operation that did not occur'
        fi
        case "$scenario" in
            alias|alias-fails)
                [ "$(cat "$state/tic-input")" = "$expected_alias" ] ||
                    fail "unexpected tic input: $(cat "$state/tic-input")" ;;
            *) [ ! -e "$state/tic-input" ] || fail 'tic ran without an ncurses ghostty entry' ;;
        esac

        case "$scenario" in
            present)
                [ "$stdout" = '✅ Ghostty terminfo already installed' ] ||
                    fail 'missing already-installed message'
                [ -z "$stderr" ] || fail 'warning emitted for installed terminfo' ;;
            alias)
                [ "$stdout" = "✅ Added xterm-ghostty terminfo alias of ncurses' ghostty in /etc/terminfo" ] ||
                    fail "missing alias message: $stdout"
                [ -z "$stderr" ] || fail 'warning emitted after adding the alias' ;;
            alias-fails|missing)
                [ -z "$stdout" ] ||
                    fail 'unexpected success output for missing terminfo'
                if [ "$scenario" = alias-fails ]; then
                    [[ "$stderr" == *'Could not add the xterm-ghostty terminfo alias in /etc/terminfo'* ]] ||
                        fail 'missing alias failure warning'
                else
                    [[ "$stderr" != *'Could not add'* ]] || fail 'alias failure reported without an attempt'
                fi
                [[ "$stderr" == *'Ghostty terminfo (xterm-ghostty) is missing'* ]] ||
                    fail 'missing terminfo warning'
                [[ "$stderr" == *'local Ghostty client'* ]] || fail 'missing local execution context'
                [[ "$stderr" == *'needs tic'* ]] || fail 'missing remote tic prerequisite'
                [[ "$stderr" == *'infocmp -x xterm-ghostty | ssh YOUR-SERVER -- tic -x -'* ]] ||
                    fail 'missing installation command'
                [[ "$stderr" == *'https://ghostty.org/docs/help/terminfo'* ]] ||
                    fail 'missing documentation link' ;;
        esac
        printf 'ok: codespaces=%s terminfo=%s\n' "$codespaces" "$scenario"
    done
done
