#!/usr/bin/env bash
# Exercise linux/nvim-plugins.sh and linux/herdr-plugins.sh with mock tools.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
tmp="$(cd -- "$(mktemp -d)" && pwd -P)"
trap 'rm -rf -- "$tmp"' EXIT

fail() {
    printf 'not ok: %s\n' "$*" >&2
    if [[ -n ${output:-} ]]; then
        printf 'Helper output:\n%s\n' "$output" >&2
    fi
    exit 1
}

pass() { printf 'ok: %s\n' "$*"; }

# A disposable repository so the Herdr helper's repo-owned check is isolated.
repo="$tmp/repo"
mkdir -p "$repo/linux" "$repo/herdr" "$tmp/bin"
cp "$ROOT/linux/nvim-plugins.sh" "$ROOT/linux/nvim-plugins.lua" "$ROOT/linux/herdr-plugins.sh" "$repo/linux/"
printf '# disposable\n' >"$repo/herdr/config.toml"
log="$tmp/log"
export FIXTURE_LOG="$log" FIXTURE_REPO="$repo"
export PATH="$tmp/bin:$PATH"
# The Herdr helper honours XDG_CONFIG_HOME; tests set it explicitly.
unset XDG_CONFIG_HOME

# Real headless nvim exits 0 when a +command fails, so the helper must run
# nvim-plugins.lua (which exits with cq on failure) and end with +cq. This mock
# accepts only that payload and exits nonzero as the Lua would for a failure.
cat >"$tmp/bin/nvim" <<'EOF'
#!/usr/bin/env bash
step="${DOTFILES_NVIM_STEP:-}"
if [ "$*" != "--headless +lua dofile(vim.env.DOTFILES_NVIM_LUA) +cq" ] ||
    [ "${DOTFILES_NVIM_LUA:-}" != "$FIXTURE_REPO/linux/nvim-plugins.lua" ] ||
    [ ! -f "$DOTFILES_NVIM_LUA" ]; then
    step="unexpected:$step:$*"
fi
printf 'nvim:%s\n' "$step" >>"$FIXTURE_LOG"
case ",${FIXTURE_NVIM_FAIL:-}," in *",$step,"*) exit 1 ;; esac
EOF
chmod +x "$tmp/bin/nvim"

cat >"$tmp/bin/herdr" <<'EOF'
#!/usr/bin/env bash
if [ "$*" = --version ]; then
    [ -z "${FIXTURE_HERDR_UNUSABLE:-}" ] || exit 127
    printf 'herdr 0.7.0\n'
    exit 0
fi
printf 'herdr:%s\n' "$*" >>"$FIXTURE_LOG"
if [ "$*" = "plugin list" ]; then
    printf '%s' "${FIXTURE_HERDR_LIST:-}"
    exit 0
fi
case "$*" in *"${FIXTURE_HERDR_FAIL:-no-failure-configured}"*) exit 9 ;; esac
EOF
chmod +x "$tmp/bin/herdr"

run() {
    : >"$log"
    set +e
    output="$("$@" 2>&1)"
    status=$?
    set -e
}

# --- Neovim helper ---------------------------------------------------------

test_nvim_runs_steps_in_order() {
    run "$repo/linux/nvim-plugins.sh"
    [ "$status" -eq 0 ] || fail "nvim helper exited $status"
    [ "$(cat "$log")" = $'nvim:lazy\nnvim:treesitter\nnvim:mason' ] || fail "unexpected order: $(cat "$log")"
    [[ $output == *"==> Neovim: Lazy plugin sync"* && $output == *"==> Neovim: Tree-sitter parsers"* &&
       $output == *"==> Neovim: Mason tools"* && $output == *"Neovim plugin setup complete."* ]] ||
        fail 'missing step lines'
    pass 'nvim helper runs Lazy sync, Tree-sitter and Mason in order'
}

test_nvim_failure_runs_all_steps() {
    local failing
    for failing in lazy treesitter mason lazy,mason; do
        FIXTURE_NVIM_FAIL="$failing" run "$repo/linux/nvim-plugins.sh"
        [ "$status" -ne 0 ] || fail "nvim helper succeeded although $failing failed"
        [ "$(cat "$log")" = $'nvim:lazy\nnvim:treesitter\nnvim:mason' ] ||
            fail "not every step ran when $failing failed: $(cat "$log")"
        [[ $output == *"Neovim plugin setup failed:"* ]] || fail 'missing failure summary'
    done
    [[ $output == *"[Lazy plugin sync] [Mason tools]"* ]] || fail 'failure summary does not list both steps'
    pass 'nvim helper runs every step and exits nonzero listing failures'
}

test_nvim_dry_run_and_arguments() {
    run "$repo/linux/nvim-plugins.sh" --dry-run
    [ "$status" -eq 0 ] || fail "dry-run exited $status"
    [ ! -s "$log" ] || fail 'dry-run executed nvim'
    [[ $output == *"[dry-run] Would run: DOTFILES_NVIM_STEP=mason "*"nvim --headless +lua dofile(vim.env.DOTFILES_NVIM_LUA) +cq"* ]] ||
        fail 'dry-run output missing'
    run "$repo/linux/nvim-plugins.sh" --bogus
    [ "$status" -eq 2 ] || fail "bad argument exited $status"
    pass 'nvim helper dry-run executes nothing; bad arguments rejected'
}

test_nvim_warns_without_node() {
    # A PATH with only the tools the helper and mock need, so node is absent.
    local nonode="$tmp/bin-nonode" tool
    mkdir -p "$nonode"
    for tool in bash dirname env timeout; do
        if command -v "$tool" >/dev/null 2>&1; then
            ln -sf "$(command -v "$tool")" "$nonode/$tool"
        fi
    done
    ln -sf "$tmp/bin/nvim" "$nonode/nvim"
    PATH="$nonode" run "$repo/linux/nvim-plugins.sh"
    [ "$status" -eq 0 ] || fail "nvim helper exited $status without node"
    [[ $output == *"Warning: node is not on PATH; the latex Tree-sitter parser needs it"* ]] ||
        fail 'missing node warning'
    [ "$(cat "$log")" = $'nvim:lazy\nnvim:treesitter\nnvim:mason' ] || fail "steps skipped without node: $(cat "$log")"

    printf '#!/bin/sh\n' >"$nonode/node"
    chmod +x "$nonode/node"
    PATH="$nonode" run "$repo/linux/nvim-plugins.sh"
    [[ $output != *"node is not on PATH"* ]] || fail 'warned although node is on PATH'
    pass 'nvim helper warns, but still runs every step, when node is missing'
}

test_nvim_steps_time_out() {
    # A mock timeout records each limit and reports exit 124 for one step.
    local tbin="$tmp/bin-timeout"
    mkdir -p "$tbin"
    cat >"$tbin/timeout" <<'EOF'
#!/usr/bin/env bash
seconds="$1"
shift
printf 'timeout:%s:%s\n' "$DOTFILES_NVIM_STEP" "$seconds" >>"$FIXTURE_LOG"
[ "$DOTFILES_NVIM_STEP" != "${FIXTURE_TIMEOUT_STEP:-}" ] || exit 124
exec "$@"
EOF
    chmod +x "$tbin/timeout"
    PATH="$tbin:$PATH" FIXTURE_TIMEOUT_STEP=mason run "$repo/linux/nvim-plugins.sh"
    [ "$status" -ne 0 ] || fail 'nvim helper succeeded although Mason timed out'
    [ "$(cat "$log")" = $'timeout:lazy:1800\nnvim:lazy\ntimeout:treesitter:900\nnvim:treesitter\ntimeout:mason:1800' ] ||
        fail "unexpected timeout limits: $(cat "$log")"
    [[ $output == *"Neovim: Mason tools timed out after 1800s."* && $output == *"[Mason tools]"* ]] ||
        fail 'missing timeout report'
    PATH="$tbin:$PATH" run "$repo/linux/nvim-plugins.sh" --dry-run
    [[ $output == *"[dry-run] Would run: DOTFILES_NVIM_STEP=lazy timeout 1800 nvim --headless"* ]] ||
        fail 'dry-run does not show the Lazy timeout'
    pass 'nvim helper bounds every step with timeout and reports a timed-out step'
}

# --- Herdr helper ----------------------------------------------------------

new_home() {
    HOME="$tmp/home-$1"
    export HOME
    mkdir -p "$HOME/.config/herdr"
    ln -s "$repo/herdr/config.toml" "$HOME/.config/herdr/config.toml"
}

test_herdr_installs_plugins() {
    new_home install
    run "$repo/linux/herdr-plugins.sh"
    [ "$status" -eq 0 ] || fail "herdr helper exited $status"
    [ "$(grep -c '^herdr:plugin install .* --yes$' "$log")" -eq 6 ] || fail "expected 6 installs: $(cat "$log")"
    [ "$(head -n 1 "$log")" = 'herdr:plugin list' ] || fail 'plugin list not checked first'
    ! grep -q uninstall "$log" || fail 'uninstalled without a legacy plugin'
    pass 'herdr helper installs every plugin'
}

test_herdr_removes_legacy_plugin() {
    new_home legacy
    FIXTURE_HERDR_LIST=$'- herdr-picker-plus abc\n' run "$repo/linux/herdr-plugins.sh"
    [ "$status" -eq 0 ] || fail "herdr helper exited $status"
    grep -qx 'herdr:plugin uninstall herdr-picker-plus' "$log" || fail 'legacy plugin not removed'
    pass 'herdr helper removes legacy herdr-picker-plus'
}

test_herdr_failure_reported() {
    new_home failure
    FIXTURE_HERDR_FAIL=rmarganti/herdr-pluck run "$repo/linux/herdr-plugins.sh"
    [ "$status" -ne 0 ] || fail 'herdr helper succeeded despite a failed install'
    [ "$(grep -c '^herdr:plugin install' "$log")" -eq 6 ] || fail 'later plugins were not attempted'
    [[ $output == *"Failed to install Herdr plugin rmarganti/herdr-pluck"* &&
       $output == *"Herdr plugin setup failed: [rmarganti/herdr-pluck]"* ]] || fail 'failure not reported'
    pass 'herdr helper reports failures, attempts the rest and exits nonzero'
}

test_herdr_missing_fails_or_not_repo_config_skips() {
    new_home missing
    # Only the tools the helper needs, so no host herdr can be found.
    mkdir -p "$tmp/minbin"
    local tool
    for tool in bash dirname; do
        ln -sf "$(command -v "$tool")" "$tmp/minbin/$tool"
    done
    PATH="$tmp/minbin" run "$repo/linux/herdr-plugins.sh"
    [ "$status" -eq 1 ] || fail "missing herdr exited $status"
    [[ $output == *"requires a usable herdr executable"*"install it or use --skip-plugins"* ]] ||
        fail 'missing herdr not reported'
    [ ! -s "$log" ] || fail 'herdr ran although missing'

    new_home unusable
    FIXTURE_HERDR_UNUSABLE=1 run "$repo/linux/herdr-plugins.sh"
    [ "$status" -eq 1 ] || fail "unusable herdr exited $status"
    [[ $output == *"requires a usable herdr executable"* ]] || fail 'unusable herdr not reported'
    [ ! -s "$log" ] || fail 'plugins installed with an unusable herdr'

    new_home custom
    rm "$HOME/.config/herdr/config.toml"
    printf 'personal\n' >"$HOME/.config/herdr/config.toml"
    run "$repo/linux/herdr-plugins.sh"
    [ "$status" -eq 0 ] || fail "custom config exited $status"
    [[ $output == *"Skipping Herdr plugins: active config is not the repository config"* ]] ||
        fail 'custom config not skipped'
    [ ! -s "$log" ] || fail 'herdr ran for a custom config'
    [ "$(cat "$HOME/.config/herdr/config.toml")" = personal ] || fail 'custom config changed'
    pass 'herdr helper fails without a usable herdr and skips a non-repo config'
}

test_herdr_respects_xdg_config_home() {
    # The default path is linked, but Herdr would read a custom XDG config.
    new_home xdg-custom
    mkdir -p "$HOME/xdg/herdr"
    printf 'personal\n' >"$HOME/xdg/herdr/config.toml"
    XDG_CONFIG_HOME="$HOME/xdg" run "$repo/linux/herdr-plugins.sh"
    [ "$status" -eq 0 ] || fail "custom XDG config exited $status"
    [[ $output == *"Skipping Herdr plugins: active config is not the repository config: $HOME/xdg/herdr/config.toml"* ]] ||
        fail 'custom XDG config not skipped'
    [ ! -s "$log" ] || fail 'herdr ran for a custom XDG config'

    # The repo config linked under XDG_CONFIG_HOME is active.
    HOME="$tmp/home-xdg-linked"
    mkdir -p "$HOME/xdg/herdr"
    ln -s "$repo/herdr/config.toml" "$HOME/xdg/herdr/config.toml"
    XDG_CONFIG_HOME="$HOME/xdg" run "$repo/linux/herdr-plugins.sh"
    [ "$status" -eq 0 ] || fail "linked XDG config exited $status"
    [ "$(grep -c '^herdr:plugin install .* --yes$' "$log")" -eq 6 ] || fail "expected 6 installs: $(cat "$log")"
    pass 'herdr helper checks the config under XDG_CONFIG_HOME'
}

test_herdr_dry_run() {
    new_home dry
    run "$repo/linux/herdr-plugins.sh" --dry-run
    [ "$status" -eq 0 ] || fail "dry-run exited $status"
    [ ! -s "$log" ] || fail 'dry-run executed herdr'
    [[ $output == *"[dry-run] Would run: herdr plugin install iurysza/termscope --yes"* ]] ||
        fail 'dry-run output missing'
    pass 'herdr helper dry-run executes nothing'
}

test_nvim_runs_steps_in_order
test_nvim_failure_runs_all_steps
test_nvim_dry_run_and_arguments
test_nvim_warns_without_node
test_nvim_steps_time_out
test_herdr_installs_plugins
test_herdr_removes_legacy_plugin
test_herdr_failure_reported
test_herdr_missing_fails_or_not_repo_config_skips
test_herdr_respects_xdg_config_home
test_herdr_dry_run
printf 'plugin helper tests passed\n'
