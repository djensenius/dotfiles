#!/usr/bin/env bash
# Install Neovim plugins, Tree-sitter parsers and Mason tools synchronously.
# Mirrors setup_neovim_background in install.sh, but waits for each step and
# exits nonzero if any step fails. Every step runs so one failure does not
# hide another.
set -euo pipefail

dry_run=false
case "$#" in
    0) ;;
    1) if [ "$1" = --dry-run ]; then
        dry_run=true
    else
        printf 'Usage: %s [--dry-run]\n' "$0" >&2
        exit 2
    fi ;;
    *) printf 'Usage: %s [--dry-run]\n' "$0" >&2; exit 2 ;;
esac

# Headless `nvim +cmd +qa` exits 0 even when the command fails, so each step
# runs nvim-plugins.lua, which verifies its result and exits nonzero on failure.
# The trailing +cq exits nonzero if the Lua file itself cannot run.
DOTFILES_NVIM_LUA="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)/nvim-plugins.lua"
export DOTFILES_NVIM_LUA
nvim_step=(nvim --headless "+lua dofile(vim.env.DOTFILES_NVIM_LUA)" +cq)

# Each step runs under `timeout` when available so a stuck step cannot hang
# setup; exit 124 is reported as a timeout.
have_timeout=false
if command -v timeout >/dev/null 2>&1; then
    have_timeout=true
fi

failed=()
run_step() {
    local name="$1" step="$2" seconds="$3"
    local -a cmd=("${nvim_step[@]}")
    if "$have_timeout"; then
        cmd=(timeout "$seconds" "${cmd[@]}")
    fi
    printf '==> Neovim: %s\n' "$name"
    if "$dry_run"; then
        printf '[dry-run] Would run: DOTFILES_NVIM_STEP=%s %s\n' "$step" "${cmd[*]}"
        return
    fi
    if DOTFILES_NVIM_STEP="$step" "${cmd[@]}" </dev/null; then
        printf 'Neovim: %s completed.\n' "$name"
    else
        local status=$?
        if "$have_timeout" && [ "$status" -eq 124 ]; then
            printf 'Neovim: %s timed out after %ss.\n' "$name" "$seconds" >&2
        else
            printf 'Neovim: %s failed (exit %s).\n' "$name" "$status" >&2
        fi
        failed+=("$name")
    fi
}

run_step "Lazy plugin sync" lazy 1800
if ! command -v node >/dev/null 2>&1; then
    printf 'Warning: node is not on PATH; the latex Tree-sitter parser needs it and will fail to build.\n' >&2
fi
run_step "Tree-sitter parsers" treesitter 900
run_step "Mason tools" mason 1800

if [ "${#failed[@]}" -gt 0 ]; then
    printf 'Neovim plugin setup failed:' >&2
    printf ' [%s]' "${failed[@]}" >&2
    printf '\n' >&2
    exit 1
fi
printf 'Neovim plugin setup complete.\n'
