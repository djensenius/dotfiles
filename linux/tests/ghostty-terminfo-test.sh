#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# shellcheck source=install.sh disable=SC1091
source "$ROOT/install.sh"
export HOME=/dev/null

is_codespaces() { [ "$codespaces" = yes ]; }
infocmp() {
    printf 'CALL infocmp %s\n' "$*" >&3
    [ "$present" = yes ]
}
tic() { printf 'CALL tic %s\n' "$*" >&3; }
sudo() { printf 'CALL sudo %s\n' "$*" >&3; }
start_operation() { printf 'START %s\n' "$1" >&3; printf '0\n'; }
log_with_timing() { printf 'LOG %s\n' "$1" >&3; }
fail() { printf 'not ok: %s\n' "$*" >&2; exit 1; }

for codespaces in no yes; do
    for present in no yes; do
        output="$(setup_software 3>&1 2>&1)" ||
            fail "setup failed: codespaces=$codespaces present=$present"
        stderr="$(setup_software 3>/dev/null 2>&1 >/dev/null)" ||
            fail "stderr check failed: codespaces=$codespaces present=$present"
        stdout="$(setup_software 3>/dev/null 2>/dev/null)" ||
            fail "stdout check failed: codespaces=$codespaces present=$present"

        expected_calls='CALL infocmp xterm-ghostty'
        if [ "$codespaces" = yes ]; then
            expected_calls=$'CALL sudo chsh -s /usr/bin/fish vscode\nCALL infocmp xterm-ghostty'
            [[ "$output" == *'LOG Changing default shell to fish'* ]] ||
                fail 'Codespaces shell setup was not logged'
        fi
        calls="$(printf '%s\n' "$output" | grep '^CALL ')"
        [ "$calls" = "$expected_calls" ] || fail "unexpected commands: $calls"
        if printf '%s\n' "$output" | grep -Ei '^(START|LOG) .*ghostty' >/dev/null; then
            fail 'logged a Ghostty operation that did not occur'
        fi

        if [ "$present" = yes ]; then
            [ "$stdout" = '✅ Ghostty terminfo already installed' ] ||
                fail 'missing already-installed message'
            [ -z "$stderr" ] || fail 'warning emitted for installed terminfo'
        else
            [ -z "$stdout" ] ||
                fail 'unexpected success output for missing terminfo'
            [[ "$stderr" == *'Ghostty terminfo (xterm-ghostty) is missing'* ]] ||
                fail 'missing terminfo warning'
            [[ "$stderr" == *'local Ghostty client'* ]] || fail 'missing local execution context'
            [[ "$stderr" == *'needs tic'* ]] || fail 'missing remote tic prerequisite'
            [[ "$stderr" == *'infocmp -x xterm-ghostty | ssh YOUR-SERVER -- tic -x -'* ]] ||
                fail 'missing installation command'
            [[ "$stderr" == *'https://ghostty.org/docs/help/terminfo'* ]] ||
                fail 'missing documentation link'
        fi
        printf 'ok: codespaces=%s terminfo-present=%s\n' "$codespaces" "$present"
    done
done
