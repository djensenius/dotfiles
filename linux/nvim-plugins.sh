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

# Wait until every configured parser is loadable; report any that are not.
treesitter_lua="lua local p=require('config.treesitter-parsers')
local function missing() local m={} for _,l in ipairs(p) do if not pcall(vim.treesitter.language.inspect,l) then m[#m+1]=l end end return m end
local ok=vim.wait(890000, function() return #missing()==0 end, 2000)
if not ok then io.stderr:write('Missing Tree-sitter parsers: '..table.concat(missing(),' ')..'\n') end
vim.cmd(ok and 'qa!' or 'cq!')"

treesitter_cmd=(nvim --headless "+$treesitter_lua")
if command -v timeout >/dev/null 2>&1; then
    treesitter_cmd=(timeout 900 "${treesitter_cmd[@]}")
fi

failed=()
run_step() {
    local name="$1"
    shift
    printf '==> Neovim: %s\n' "$name"
    if "$dry_run"; then
        printf '[dry-run] Would run: %s\n' "$*"
        return
    fi
    if "$@" </dev/null; then
        printf 'Neovim: %s completed.\n' "$name"
    else
        local status=$?
        printf 'Neovim: %s failed (exit %s).\n' "$name" "$status" >&2
        failed+=("$name")
    fi
}

run_step "Lazy plugin sync" nvim --headless "+Lazy! sync" +qa
run_step "Tree-sitter parsers" "${treesitter_cmd[@]}"
run_step "Mason tools" nvim --headless "+MasonToolsInstallSync" +qa

if [ "${#failed[@]}" -gt 0 ]; then
    printf 'Neovim plugin setup failed:' >&2
    printf ' [%s]' "${failed[@]}" >&2
    printf '\n' >&2
    exit 1
fi
printf 'Neovim plugin setup complete.\n'
