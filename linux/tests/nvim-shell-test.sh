#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/nvim-shell-test.XXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT

umask 077
export HOME="$tmp/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_CONFIG_DIRS="$tmp/config-dirs"
export XDG_DATA_DIRS="$tmp/data-dirs"
export XDG_RUNTIME_DIR="$tmp/runtime"
export NVIM_LOG_FILE="$tmp/nvim.log"

# No clone is needed: provide a Lazy stub while loading the real init.lua.
mkdir -p "$XDG_CONFIG_HOME" "$XDG_DATA_HOME/nvim/lazy/lazy.nvim" "$XDG_RUNTIME_DIR"
ln -s "$ROOT/nvim" "$XDG_CONFIG_HOME/nvim"

if [ -x /bin/zsh ]; then
    expected_shell=/bin/zsh
else
    expected_shell=/bin/sh
fi
if [ ! -x "$expected_shell" ]; then
    printf 'not ok: expected shell %s is not executable\n' "$expected_shell"
    exit 1
fi
export NVIM_SHELL_TEST_EXPECTED="$expected_shell"

export NVIM_SHELL_TEST_LAZY='
package.preload["lazy"] = function()
    return {
        setup = function()
            vim.g.shell_test_lazy_shell = vim.o.shell
            vim.g.shell_test_lazy_output = vim.fn.system("printf ok")
            vim.g.shell_test_lazy_error = vim.v.shell_error
        end,
    }
end
'
export NVIM_SHELL_TEST_ASSERT='
local function check(actual, expected, description)
    if actual ~= expected then
        error(("%s: expected %q, got %q"):format(description, tostring(expected), tostring(actual)))
    end
end
local expected = vim.env.NVIM_SHELL_TEST_EXPECTED
check(vim.g.shell_test_lazy_shell, expected, "shell during Lazy setup")
check(vim.g.shell_test_lazy_output, "ok", "command during Lazy setup")
check(vim.g.shell_test_lazy_error, 0, "shell_error during Lazy setup")
check(vim.v.errmsg, "", "startup errors")
check(vim.o.shell, expected, "shell after startup")
check(vim.fn.system("printf ok"), "ok", "command after startup")
check(vim.v.shell_error, 0, "successful command shell_error")
check(vim.fn.system("printf failed; exit 7"), "failed", "failed command output")
check(vim.v.shell_error, 7, "failed command shell_error")
'

for case_name in invalid invalid-fish zsh posix; do
    case "$case_name" in
        invalid) inherited_shell="$tmp/missing-shell" ;;
        invalid-fish) inherited_shell="$tmp/fish" ;;
        zsh) inherited_shell=/bin/zsh ;;
        posix) inherited_shell=/bin/sh ;;
    esac
    env -i HOME="$HOME" PATH="$PATH" SHELL="$inherited_shell" \
        XDG_CONFIG_HOME="$XDG_CONFIG_HOME" XDG_DATA_HOME="$XDG_DATA_HOME" \
        XDG_STATE_HOME="$XDG_STATE_HOME" XDG_CACHE_HOME="$XDG_CACHE_HOME" \
        XDG_CONFIG_DIRS="$XDG_CONFIG_DIRS" XDG_DATA_DIRS="$XDG_DATA_DIRS" \
        XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" NVIM_LOG_FILE="$NVIM_LOG_FILE" \
        GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null \
        GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0= \
        GIT_TERMINAL_PROMPT=0 NVIM_SHELL_TEST_EXPECTED="$NVIM_SHELL_TEST_EXPECTED" \
        NVIM_SHELL_TEST_LAZY="$NVIM_SHELL_TEST_LAZY" NVIM_SHELL_TEST_ASSERT="$NVIM_SHELL_TEST_ASSERT" \
        nvim --headless -i NONE -n \
        --cmd 'lua assert(loadstring(vim.env.NVIM_SHELL_TEST_LAZY))()' \
        -c 'lua local run, err = loadstring(vim.env.NVIM_SHELL_TEST_ASSERT); if not run then vim.api.nvim_err_writeln(err); vim.cmd("cquit 1") end; local ok, failure = pcall(run); if not ok then vim.api.nvim_err_writeln(failure); vim.cmd("cquit 1") end' \
        -c 'qa!'
    printf 'ok: inherited=%s selected=%s, Lazy/startup commands and exit statuses\n' \
        "$case_name" "$expected_shell"
done
