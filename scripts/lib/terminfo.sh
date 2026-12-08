#!/usr/bin/env bash
# Terminfo helpers shared by install-linux, Codespaces install.sh and
# install-pi. Sourcing this file performs no I/O.

# Admin-local entries live here on Debian/Ubuntu; ncurses searches it first.
GHOSTTY_TERMINFO_DIR=/etc/terminfo

# Ghostty sends TERM=xterm-ghostty, but Debian 13 / Ubuntu 26.04 ncurses-term
# only names its entry `ghostty`. When just that name exists, compile a
# system-wide xterm-ghostty alias of it. The alias is a compiled snapshot in
# /etc/terminfo (searched first), so it does not track later ncurses-term
# changes; to refresh it, `sudo rm /etc/terminfo/x/xterm-ghostty` and rerun.
# Argument: root-command runner (for example as_root or sudo).
# Sets GHOSTTY_TERMINFO_STATUS to present, aliased, missing or failed and
# always returns 0, so callers warn rather than abort.
ensure_ghostty_terminfo_alias() {
    local runner="${1:-command}"
    # shellcheck disable=SC2034 # GHOSTTY_TERMINFO_STATUS is read by callers
    if infocmp xterm-ghostty >/dev/null 2>&1; then
        GHOSTTY_TERMINFO_STATUS=present
    elif ! infocmp ghostty >/dev/null 2>&1; then
        GHOSTTY_TERMINFO_STATUS=missing
    elif printf 'xterm-ghostty|Ghostty terminal emulator (alias),\n\tuse=ghostty,\n' |
        "$runner" tic -x -o "$GHOSTTY_TERMINFO_DIR" - &&
        infocmp xterm-ghostty >/dev/null 2>&1; then
        GHOSTTY_TERMINFO_STATUS=aliased
    else
        GHOSTTY_TERMINFO_STATUS=failed
    fi
    return 0
}
