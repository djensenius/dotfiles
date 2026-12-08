#!/usr/bin/env bash

# TPM selects an existing XDG config first, otherwise the legacy config.
mock_tpm_config() {
    local xdg_config="${XDG_CONFIG_HOME:-$HOME/.config}/tmux/tmux.conf"
    if [[ -f $xdg_config ]]; then
        printf '%s\n' "$xdg_config"
    else
        printf '%s\n' "$HOME/.tmux.conf"
    fi
}

# The fake TPM checkout sources this file as its plugin-list helper.
if [[ ${BASH_SOURCE[0]} != "$0" ]]; then
    tpm_path() {
        local path="$HOME/.config/tmux/plugins"
        # Current TPM truncates this value at the first "=".
        printf '%s/\n' "${path%%=*}"
    }

    tpm_plugins_list_helper() {
        if [[ -n ${TMUX+x} || -n ${TMUX_PANE+x} || ! -d ${TMUX_TMPDIR:-} ]]; then
            printf 'mock TPM inherited a tmux session or lacks a private socket directory\n' >&2
            return 1
        fi
        # TPM emits an empty line when the legacy @tpm_plugins option is unset.
        printf '\n'
        awk '/^[ \t]*set(-option)? +-g +@plugin/ {
            gsub(/["\047]/, "", $4); print $4
        }' "$(mock_tpm_config)"
    }
else
set -euo pipefail

fail() {
    printf 'not ok: %s\n' "$*" >&2
    if [[ -n ${output:-} ]]; then
        printf 'Helper output:\n%s\n' "$output" >&2
    fi
    exit 1
}

assert_noninteractive() {
    [[ ${GIT_TERMINAL_PROMPT:-} = 0 && ${GIT_ASKPASS:-} = /bin/false &&
       ${SSH_ASKPASS:-} = /bin/false && ${SSH_ASKPASS_REQUIRE:-} = force &&
       ${GCM_INTERACTIVE:-} = Never ]] || fail 'Git was not made non-interactive'
    [[ ${GIT_CONFIG_NOSYSTEM:-} = 1 && ${GIT_CONFIG_GLOBAL:-} = /dev/null &&
       ${GIT_CONFIG_COUNT:-} = 1 && ${GIT_CONFIG_KEY_0:-} = credential.helper &&
       -n ${GIT_CONFIG_VALUE_0+x} && -z $GIT_CONFIG_VALUE_0 ]] ||
        fail 'test Git credential helpers were not disabled'
    [[ ${MISE_AUTO_INSTALL:-} = false && ${MISE_NOT_FOUND_AUTO_INSTALL:-} = false &&
       ${MISE_EXEC_AUTO_INSTALL:-} = false ]] || fail 'mise auto-install was not disabled'
}

make_mock_tpm() {
    local target="$1"
    mkdir -p "$target/.git" "$target/bin" "$target/scripts/helpers"
    ln -s "$MOCK_TEST_SCRIPT" "$target/tpm"
    ln -s "$MOCK_TEST_SCRIPT" "$target/bin/install_plugins"
    ln -s "$MOCK_TEST_SCRIPT" "$target/scripts/install_plugins.sh"
    ln -s "$MOCK_TEST_SCRIPT" "$target/scripts/source_plugins.sh"
    ln -s "$MOCK_TEST_SCRIPT" "$target/scripts/helpers/plugin_functions.sh"
    touch "$target/scripts/helpers/utility.sh" "$target/scripts/helpers/shell_echo_functions.sh"
}

mock_git_root() {
    local root
    root="$(cd -P -- "$1" && pwd -P)" || return 1
    while :; do
        if [[ -d $root/.git || -f $root/.git ]]; then
            printf '%s\n' "$root"
            return 0
        fi
        [[ $root != / ]] || return 1
        root="${root%/*}"
        [[ -n $root ]] || root=/
    done
}

mock_git() {
    assert_noninteractive
    [[ -z ${TMUX+x} ]] || fail 'Git inherited TMUX'
    if [[ ${1:-} = --version ]]; then
        [[ ${MOCK_MISSING_GIT:-false} = false ]] || return 1
        printf 'git version fixture\n'
        return 0
    fi
    if [[ ${MOCK_GIT_MODE:-fake} = real ]]; then
        exec "$REAL_GIT" "$@"
    fi
    if [[ ${1:-} = clone ]]; then
        [[ $# = 3 && $2 = https://github.com/tmux-plugins/tpm &&
           $3 = "$HOME/.config/tmux/plugins/tpm" ]] || fail 'unexpected TPM clone'
        printf 'mock-git:clone\n'
        if [[ ${MOCK_CLONE_STATUS:-0} != 0 ]]; then
            mkdir -p "$3"
            touch "$3/incomplete-clone"
            return "$MOCK_CLONE_STATUS"
        fi
        make_mock_tpm "$3"
    elif [[ ${1:-} = -C ]]; then
        local root
        root="$(mock_git_root "$2")" || return 1
        case "${3:-}:${4:-}" in
            rev-parse:--show-toplevel) printf '%s\n' "$root" ;;
            rev-parse:--verify)
                [[ $# = 5 && $5 = 'HEAD^{commit}' ]] || fail 'unexpected Git revision query'
                [[ ! -e $root/.git/no-head ]] || return 1
                printf 'mock-commit\n'
                ;;
            ls-files:--error-unmatch)
                [[ $# = 6 && $5 = -- ]] || fail 'unexpected Git file query'
                [[ ! -e $root/.git/untracked-entrypoint && -e $root/$6 ]] || return 1
                printf '%s\n' "$6"
                ;;
            *) fail "unexpected Git command: $*" ;;
        esac
    else
        fail "unexpected Git command: $*"
    fi
}

mock_tmux() {
    assert_noninteractive
    [[ -z ${TMUX+x} && -z ${TMUX_PANE+x} ]] || fail 'tmux inherited a live session'
    if [[ ${1:-} = -V ]]; then
        [[ ${MOCK_MISSING_TMUX:-false} = false ]] || return 1
        printf 'tmux fixture\n'
        return 0
    fi
    [[ -d ${TMUX_TMPDIR:-} && $TMUX_TMPDIR = "$MOCK_TMP_ROOT/"* ]] ||
        fail 'tmux did not receive its own socket directory'
    local mode
    mode="$(stat -c %a "$TMUX_TMPDIR" 2>/dev/null || stat -f %Lp "$TMUX_TMPDIR")"
    [[ $mode = 700 ]] || fail "private tmux directory has mode $mode"

    case "${1:-}" in
        -f)
            [[ $# = 13 && $2 = /dev/null && $3 = start-server && $4 = ';' &&
               $5 = set-option && $6 = -s && $7 = exit-empty && $8 = off &&
               $9 = ';' && ${10} = set-environment && ${11} = -g &&
               ${12} = TMUX_PLUGIN_MANAGER_PATH && ${13} = "$HOME/.config/tmux/plugins" ]] ||
                fail 'private server was started with unexpected arguments'
            printf 'mock-tmux:start:%s\n' "$TMUX_TMPDIR" >&2
            ln -s "$TMUX_TMPDIR" "$MOCK_CASE/socket"
            if [[ ${MOCK_TMUX_MODE:-fake} = real ]]; then
                exec "$REAL_TMUX" "$@"
            fi
            touch "$TMUX_TMPDIR/server"
            ;;
        show-environment)
            [[ $# = 3 && $2 = -g && $3 = TMUX_PLUGIN_MANAGER_PATH ]] ||
                fail 'unexpected tmux environment query'
            if [[ ${MOCK_TMUX_MODE:-fake} = real ]]; then
                exec "$REAL_TMUX" "$@"
            fi
            [[ -f $TMUX_TMPDIR/server ]] || fail 'private mock server is not running'
            printf 'TMUX_PLUGIN_MANAGER_PATH=%s/.config/tmux/plugins\n' "$HOME"
            ;;
        display-message)
            [[ ${MOCK_TMUX_MODE:-fake} = real && $# = 3 && $2 = -p &&
               ( $3 = '#{pid}' || $3 = '#{config_files}' ) ]] ||
                fail 'unexpected tmux display query'
            exec "$REAL_TMUX" "$@"
            ;;
        kill-server)
            touch "$MOCK_CASE/killed"
            if [[ -f $MOCK_CASE/tpm-started && ! -f $MOCK_CASE/tpm-finished ]]; then
                touch "$MOCK_CASE/killed-before-tpm-finished"
            fi
            if [[ ${MOCK_TMUX_MODE:-fake} = real ]]; then
                exec "$REAL_TMUX" "$@"
            fi
            rm -f "$TMUX_TMPDIR/server"
            ;;
        *) fail "unexpected tmux command: $*" ;;
    esac
}

mock_install_plugins() {
    assert_noninteractive
    [[ -z ${TMUX+x} && -z ${TMUX_PANE+x} ]] || fail 'TPM inherited a live tmux session'
    [[ $(tmux show-environment -g TMUX_PLUGIN_MANAGER_PATH) = \
        "TMUX_PLUGIN_MANAGER_PATH=$HOME/.config/tmux/plugins" ]] ||
        fail 'TPM saw the wrong plugin directory'
    if [[ ${MOCK_TMUX_MODE:-fake} = real ]]; then
        [[ $(tmux display-message -p '#{config_files}') = /dev/null ]] ||
            fail 'private server loaded a user config'
        local server_pid
        server_pid="$(tmux display-message -p '#{pid}')"
        [[ $server_pid =~ ^[0-9]+$ ]] || fail 'private server PID was not available'
        touch "$MOCK_CASE/private-server-$server_pid"
    fi
    printf 'mock-tpm:start\n'
    touch "$MOCK_CASE/tpm-started"
    sleep 0.1
    if [[ ${MOCK_INSTALL_STATUS:-0} != 0 ]]; then
        mkdir -p "$HOME/.config/tmux/plugins/tmux-thumbs"
        touch "$HOME/.config/tmux/plugins/tmux-thumbs/partial"
        touch "$MOCK_CASE/tpm-finished"
        printf 'mock-tpm:failed\n'
        return "$MOCK_INSTALL_STATUS"
    fi

    local plugin name destination
    while IFS= read -r plugin; do
        name="${plugin%%#*}"
        name="${name##*/}"
        name="${name%.git}"
        destination="$HOME/.config/tmux/plugins/$name"
        if [[ ${MOCK_BROKEN_PLUGIN:-} = "$name" && ! -e $destination && ! -L $destination ]]; then
            mkdir -p "$destination"
            touch "$destination/partial"
            printf 'mock-plugin:incomplete:%s\n' "$name"
        elif [[ -d $destination/.git ]]; then
            printf 'mock-plugin:already:%s\n' "$name"
        else
            mkdir -p "$destination/.git"
            ln -s "$MOCK_TEST_SCRIPT" "$destination/$name.tmux"
            touch "$destination/installed"
            printf 'mock-plugin:installed:%s\n' "$name"
        fi
    done < <(awk '/^[ \t]*set(-option)? +-g +@plugin/ {
        gsub(/["\047]/, "", $4); print $4
    }' "$(mock_tpm_config)")
    touch "$MOCK_CASE/tpm-finished"
    printf 'mock-tpm:finished\n'
}

case "${0##*/}" in
    git) mock_git "$@"; exit ;;
    tmux) mock_tmux "$@"; exit ;;
    install_plugins) mock_install_plugins "$@"; exit ;;
    tmux-load-plugins.sh|tpm|source_plugins.sh) touch "$MOCK_CASE/unexpected-loader"; exit ;;
esac

# Test subprocesses never inherit the host's session, Herdr, or Git credentials.
unset TMUX TMUX_PANE TMUX_TMPDIR
while IFS= read -r name; do
    case "$name" in HERDR*|TMUX*) unset "$name" ;; esac
done < <(compgen -e)
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0=
export GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false SSH_ASKPASS=/bin/false

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
TEST_SCRIPT="$ROOT/linux/tests/tmux-plugins-test.sh"
MOCK_TEST_SCRIPT="$TEST_SCRIPT"
REAL_TMUX="$(command -v tmux)" || fail 'real tmux is required for the socket isolation test'
REAL_GIT="$(command -v git)" || fail 'real Git is required for the parent checkout test'
tmp="$(mktemp -d /tmp/tmux-plugins-test.XXXXXX)"
active_live_dir=
active_live_home=

cleanup() {
    if [[ -n $active_live_dir ]]; then
        env -i HOME="$active_live_home" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
            GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
            GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0= \
            TMUX_TMPDIR="$active_live_dir" "$REAL_TMUX" kill-server >/dev/null 2>&1 || true
    fi
    rm -rf -- "$tmp"
}
trap cleanup EXIT

setup_case() {
    case_dir="$tmp/$1 with space"
    repo="$case_dir/repo"
    home="$case_dir/home"
    bin="$case_dir/bin"
    scratch="$tmp/s/$1"
    mkdir -p "$repo/.git" "$repo/linux" "$repo/tmux" "$repo/scripts" "$home/.config" "$bin" "$scratch"
    cp "$ROOT/linux/tmux-plugins.sh" "$repo/linux/tmux-plugins.sh"
    cp "$ROOT/tmux/tmux.conf" "$repo/tmux/tmux.conf"
    ln -s "$repo/tmux" "$home/.config/tmux"
    ln -s "$TEST_SCRIPT" "$repo/scripts/tmux-load-plugins.sh"
    ln -s "$TEST_SCRIPT" "$bin/git"
    ln -s "$TEST_SCRIPT" "$bin/tmux"
    unset case_xdg incoming_tmux incoming_tmpdir incoming_pane path_override socket_root_override
    mock_clone_status=0
    mock_install_status=0
    mock_broken_plugin=
    mock_tmux_mode=fake
    mock_git_mode=fake
    mock_missing_tmux=false
    mock_missing_git=false
    output=
}

run_helper() {
    local socket_root
    socket_root="${socket_root_override:-$(cd -P "$scratch" && pwd -P)}"
    local -a test_env=(
        "HOME=$home" "TMPDIR=$scratch" "PATH=${path_override:-$bin:/usr/bin:/bin:/usr/sbin:/sbin}"
        "GIT_CONFIG_NOSYSTEM=1" "GIT_CONFIG_GLOBAL=/dev/null"
        "GIT_CONFIG_COUNT=1" "GIT_CONFIG_KEY_0=credential.helper" "GIT_CONFIG_VALUE_0="
        "MOCK_TEST_SCRIPT=$TEST_SCRIPT" "MOCK_CASE=$case_dir" "MOCK_TMP_ROOT=$socket_root"
        "MOCK_CLONE_STATUS=$mock_clone_status" "MOCK_INSTALL_STATUS=$mock_install_status"
        "MOCK_BROKEN_PLUGIN=$mock_broken_plugin"
        "MOCK_TMUX_MODE=$mock_tmux_mode" "MOCK_GIT_MODE=$mock_git_mode"
        "MOCK_MISSING_TMUX=$mock_missing_tmux" "MOCK_MISSING_GIT=$mock_missing_git"
        "REAL_TMUX=$REAL_TMUX" "REAL_GIT=$REAL_GIT"
    )
    [[ -z ${case_xdg+x} ]] || test_env+=("XDG_CONFIG_HOME=$case_xdg")
    [[ -z ${incoming_tmux+x} ]] || test_env+=("TMUX=$incoming_tmux")
    [[ -z ${incoming_tmpdir+x} ]] || test_env+=("TMUX_TMPDIR=$incoming_tmpdir")
    [[ -z ${incoming_pane+x} ]] || test_env+=("TMUX_PANE=$incoming_pane")
    env -i "${test_env[@]}" "$repo/linux/tmux-plugins.sh" "$@"
}

run_ok() {
    output="$(run_helper "$@" 2>&1)" || fail 'helper unexpectedly failed'
}

expect_status() {
    local expected="$1" status=0
    shift
    output="$(run_helper "$@" 2>&1)" || status=$?
    [[ $status = "$expected" ]] || fail "expected exit $expected, got $status"
}

assert_contains() {
    [[ $output = *"$1"* ]] || fail "missing output: $1"
}

assert_not_contains() {
    [[ $output != *"$1"* ]] || fail "unexpected output: $1"
}

assert_socket_cleaned() {
    [[ -z $(ls -A "$scratch") ]] || fail 'private tmux socket directory was not removed'
    [[ -f $case_dir/killed ]] || fail 'private tmux server was not stopped'
    [[ -L $case_dir/socket && ! -e $case_dir/socket ]] || fail 'private socket path was not removed'
}

test_first_install_and_rerun() {
    setup_case first
    run_ok
    assert_contains 'mock-git:clone'
    assert_contains 'mock-plugin:installed:tmux-thumbs'
    assert_contains 'mock-tpm:finished'
    [[ -f $case_dir/tpm-finished && ! -e $case_dir/killed-before-tpm-finished ]] ||
        fail 'TPM was not awaited before the server was stopped'
    assert_socket_cleaned
    touch "$repo/tmux/plugins/tmux-yank/keep"
    rm "$case_dir/tpm-started" "$case_dir/tpm-finished" "$case_dir/killed" "$case_dir/socket"

    run_ok
    assert_not_contains 'mock-git:clone'
    assert_contains 'mock-plugin:already:tmux-yank'
    [[ -f $repo/tmux/plugins/tmux-yank/keep ]] || fail 'rerun changed an installed plugin'
    [[ ! -e $case_dir/killed-before-tpm-finished ]] || fail 'rerun did not wait for TPM'
    assert_socket_cleaned
    printf 'ok: first install and synchronous rerun\n'
}

test_already_present() {
    setup_case present
    make_mock_tpm "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank/.git" "$repo/tmux/plugins/unlisted"
    ln -s "$TEST_SCRIPT" "$repo/tmux/plugins/tmux-yank/yank.tmux"
    touch "$repo/tmux/plugins/tmux-yank/keep" "$repo/tmux/plugins/unlisted/keep"
    run_ok
    assert_not_contains 'mock-git:clone'
    assert_contains 'mock-plugin:already:tmux-yank'
    [[ -f $repo/tmux/plugins/tmux-yank/keep && -f $repo/tmux/plugins/unlisted/keep ]] ||
        fail 'an existing plugin was altered or removed'
    assert_socket_cleaned
    printf 'ok: existing TPM and plugins are preserved\n'
}

test_dry_run_and_arguments() {
    setup_case dry
    run_ok --dry-run
    assert_contains '[dry-run] Would clone official TPM'
    assert_not_contains 'mock-git:clone'
    assert_not_contains 'mock-tmux:'
    [[ ! -e $repo/tmux/plugins && -z $(ls -A "$scratch") ]] || fail 'dry run mutated the fixture'

    make_mock_tpm "$repo/tmux/plugins/tpm"
    touch "$repo/tmux/plugins/tpm/keep"
    run_ok --dry-run
    assert_contains '[dry-run] Would keep existing TPM'
    assert_not_contains 'mock-tpm:'
    [[ -f $repo/tmux/plugins/tpm/keep && -z $(ls -A "$scratch") ]] || fail 'existing TPM changed in dry run'
    expect_status 2 --unknown
    assert_contains 'Usage:'
    expect_status 2 --dry-run --dry-run
    assert_contains 'Usage:'
    printf 'ok: dry run and argument validation\n'
}

test_missing_dependencies() {
    setup_case no-tmux
    mkdir -p "$case_dir/limited"
    ln -s "$(command -v bash)" "$case_dir/limited/bash"
    ln -s "$(command -v dirname)" "$case_dir/limited/dirname"
    ln -s "$TEST_SCRIPT" "$case_dir/limited/git"
    path_override="$case_dir/limited"
    expect_status 1
    assert_contains 'Tmux plugin setup requires a usable tmux executable'
    [[ ! -e $repo/tmux/plugins ]] || fail 'missing tmux changed plugin state'

    setup_case no-git
    mkdir -p "$case_dir/limited"
    ln -s "$(command -v bash)" "$case_dir/limited/bash"
    ln -s "$(command -v dirname)" "$case_dir/limited/dirname"
    ln -s "$TEST_SCRIPT" "$case_dir/limited/tmux"
    path_override="$case_dir/limited"
    expect_status 1
    assert_contains 'Tmux plugin setup requires a usable Git executable'
    assert_not_contains 'mock-tmux:'
    [[ ! -e $repo/tmux/plugins ]] || fail 'missing Git changed plugin state'
    expect_status 1 --dry-run
    assert_contains 'Tmux plugin setup requires a usable Git executable'
    [[ ! -e $repo/tmux/plugins && -z $(ls -A "$scratch") ]] || fail 'missing Git dry run changed state'

    setup_case missing-tmux-shim
    mock_missing_tmux=true
    expect_status 1
    assert_contains 'Tmux plugin setup requires a usable tmux executable'
    expect_status 1 --dry-run
    assert_contains 'Tmux plugin setup requires a usable tmux executable'
    [[ ! -e $repo/tmux/plugins && -z $(ls -A "$scratch") ]] || fail 'missing tmux shim changed state'

    setup_case missing-git-shim
    mock_missing_git=true
    expect_status 1
    assert_contains 'Tmux plugin setup requires a usable Git executable'
    expect_status 1 --dry-run
    assert_contains 'Tmux plugin setup requires a usable Git executable'
    [[ ! -e $repo/tmux/plugins && -z $(ls -A "$scratch") ]] || fail 'missing Git shim changed state'

    setup_case legacy-no-tmux
    case_xdg="$case_dir/missing-config"
    ln -s "$repo/tmux/tmux.conf" "$home/.tmux.conf"
    mkdir -p "$case_dir/limited"
    ln -s "$(command -v bash)" "$case_dir/limited/bash"
    ln -s "$(command -v dirname)" "$case_dir/limited/dirname"
    path_override="$case_dir/limited"
    expect_status 1
    assert_contains 'Tmux plugin setup requires a usable tmux executable'
    [[ ! -e $repo/tmux/plugins ]] || fail 'missing tmux changed legacy plugin state'
    printf 'ok: missing tmux, Git, and unusable shims fail without installation\n'
}

test_custom_configs() {
    setup_case custom-xdg
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    cp "$ROOT/tmux/post-tpm.conf" "$case_xdg/tmux/tmux.conf"
    run_ok
    assert_contains 'active XDG config is not the repository config'
    assert_not_contains 'mock-git:clone'
    assert_not_contains 'mock-tmux:'
    cmp -s "$case_xdg/tmux/tmux.conf" "$ROOT/tmux/post-tpm.conf" || fail 'custom XDG config changed'
    [[ ! -e $repo/tmux/plugins ]] || fail 'custom XDG config caused installation'

    setup_case xdg-missing
    case_xdg="$case_dir/missing-config"
    run_ok
    assert_contains 'active XDG config is not the repository config'
    [[ ! -e $repo/tmux/plugins ]] || fail 'missing XDG config caused installation'

    setup_case custom-default
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    ln -s "$repo/tmux/tmux.conf" "$case_xdg/tmux/tmux.conf"
    rm "$home/.config/tmux"
    mkdir -p "$home/.config/tmux"
    cp "$ROOT/tmux/post-tpm.conf" "$home/.config/tmux/tmux.conf"
    run_ok
    assert_contains 'preserving other tmux config'
    assert_not_contains 'mock-git:clone'
    assert_not_contains 'mock-tmux:'
    [[ -f $home/.config/tmux/tmux.conf && ! -e $home/.config/tmux/plugins ]] ||
        fail 'retained default config was modified'
    cmp -s "$home/.config/tmux/tmux.conf" "$ROOT/tmux/post-tpm.conf" || fail 'default config changed'

    setup_case custom-legacy
    cp "$ROOT/tmux/post-tpm.conf" "$home/.tmux.conf"
    run_ok
    assert_contains 'preserving other tmux config'
    assert_not_contains 'mock-git:clone'
    assert_not_contains 'mock-tmux:'
    [[ -f $home/.tmux.conf && ! -e $repo/tmux/plugins ]] || fail 'legacy config was modified'
    cmp -s "$home/.tmux.conf" "$ROOT/tmux/post-tpm.conf" || fail 'legacy config changed'

    setup_case legacy-with-custom-xdg
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    cp "$ROOT/tmux/post-tpm.conf" "$case_xdg/tmux/tmux.conf"
    ln -s "$repo/tmux/tmux.conf" "$home/.tmux.conf"
    rm "$bin/git" "$bin/tmux"
    run_ok
    assert_contains 'active XDG config is not the repository config'
    cmp -s "$case_xdg/tmux/tmux.conf" "$ROOT/tmux/post-tpm.conf" || fail 'custom XDG config changed'
    [[ -L $home/.tmux.conf && ! -e $repo/tmux/plugins ]] || fail 'custom XDG config caused installation'

    setup_case legacy-with-dangling-xdg
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    ln -s "$case_dir/missing" "$case_xdg/tmux/tmux.conf"
    ln -s "$repo/tmux/tmux.conf" "$home/.tmux.conf"
    rm "$bin/git" "$bin/tmux"
    run_ok
    assert_contains 'active XDG config is not the repository config'
    [[ -L $case_xdg/tmux/tmux.conf && ! -e $repo/tmux/plugins ]] ||
        fail 'dangling XDG config was replaced or caused installation'

    setup_case missing-xdg-with-custom-legacy
    case_xdg="$case_dir/missing-config"
    cp "$ROOT/tmux/post-tpm.conf" "$home/.tmux.conf"
    rm "$bin/git" "$bin/tmux"
    run_ok
    assert_contains 'preserving other tmux config'
    cmp -s "$home/.tmux.conf" "$ROOT/tmux/post-tpm.conf" || fail 'custom legacy config changed'
    [[ ! -e $repo/tmux/plugins ]] || fail 'custom legacy config caused installation'

    setup_case legacy-with-custom-default
    case_xdg="$case_dir/missing-config"
    ln -s "$repo/tmux/tmux.conf" "$home/.tmux.conf"
    rm "$home/.config/tmux"
    mkdir -p "$home/.config/tmux"
    cp "$ROOT/tmux/post-tpm.conf" "$home/.config/tmux/tmux.conf"
    rm "$bin/git" "$bin/tmux"
    run_ok
    assert_contains 'preserving other tmux config'
    cmp -s "$home/.config/tmux/tmux.conf" "$ROOT/tmux/post-tpm.conf" || fail 'custom default config changed'
    [[ ! -e $repo/tmux/plugins && ! -e $home/.config/tmux/plugins ]] ||
        fail 'custom default config caused installation'
    printf 'ok: active custom XDG, default and legacy configurations are preserved\n'
}

test_default_runtime_path() {
    setup_case runtime-absent
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    ln -s "$repo/tmux/tmux.conf" "$case_xdg/tmux/tmux.conf"
    rm "$home/.config/tmux"
    run_ok
    assert_contains 'default tmux runtime directory is not the repository directory'
    assert_not_contains 'mock-git:clone'
    assert_not_contains 'mock-tmux:'
    [[ ! -e $home/.config/tmux && ! -L $home/.config/tmux && ! -e $repo/tmux/plugins ]] ||
        fail 'missing default runtime directory was created'
    run_ok --dry-run
    assert_contains 'default tmux runtime directory is not the repository directory'
    [[ ! -e $home/.config/tmux && ! -L $home/.config/tmux && -z $(ls -A "$scratch") ]] ||
        fail 'missing default runtime directory changed in dry run'

    setup_case runtime-custom
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    ln -s "$repo/tmux/tmux.conf" "$case_xdg/tmux/tmux.conf"
    rm "$home/.config/tmux"
    mkdir -p "$home/.config/tmux"
    touch "$home/.config/tmux/keep"
    run_ok
    assert_contains 'default tmux runtime directory is not the repository directory'
    assert_not_contains 'mock-git:clone'
    assert_not_contains 'mock-tmux:'
    [[ -f $home/.config/tmux/keep && ! -e $home/.config/tmux/tmux.conf &&
       ! -e $home/.config/tmux/plugins && ! -e $repo/tmux/plugins ]] ||
        fail 'retained default runtime directory was modified'

    setup_case runtime-file-link
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    ln -s "$repo/tmux/tmux.conf" "$case_xdg/tmux/tmux.conf"
    rm "$home/.config/tmux"
    mkdir -p "$home/.config/tmux"
    ln -s "$repo/tmux/tmux.conf" "$home/.config/tmux/tmux.conf"
    touch "$home/.config/tmux/keep"
    run_ok
    assert_contains 'default tmux runtime directory is not the repository directory'
    [[ -L $home/.config/tmux/tmux.conf && -f $home/.config/tmux/keep &&
       ! -e $home/.config/tmux/plugins && ! -e $repo/tmux/plugins ]] ||
        fail 'default directory containing only a config symlink was modified'
    printf 'ok: absent and retained default runtime directories are preserved\n'
}

test_linked_xdg_config() {
    setup_case linked-xdg
    case_xdg="$case_dir/other-config"
    mkdir -p "$case_xdg/tmux"
    ln -s "$repo/tmux/tmux.conf" "$case_xdg/tmux/tmux.conf"
    run_ok
    assert_contains 'mock-git:clone'
    [[ -d $repo/tmux/plugins/tmux-yank/.git ]] || fail 'linked XDG config was not installed'
    assert_socket_cleaned
    printf 'ok: repo-owned XDG config symlink\n'
}

test_linked_legacy_config() {
    setup_case linked-legacy
    case_xdg="$case_dir/missing-config"
    ln -s "$repo/tmux/tmux.conf" "$home/.tmux.conf"
    run_ok --dry-run
    assert_contains '[dry-run] Would clone official TPM'
    assert_not_contains 'mock-git:clone'
    assert_not_contains 'mock-tmux:'
    [[ ! -e $repo/tmux/plugins && -z $(ls -A "$scratch") ]] || fail 'legacy dry run changed plugin state'

    run_ok
    assert_contains 'mock-git:clone'
    assert_contains 'mock-plugin:installed:tmux-yank'
    assert_contains 'Tmux plugin installation complete.'
    [[ -d $repo/tmux/plugins/tmux-yank/.git && ! -e $case_xdg ]] ||
        fail 'TPM did not discover plugins through the legacy config'
    assert_socket_cleaned
    rm "$case_dir/tpm-started" "$case_dir/tpm-finished" "$case_dir/killed" "$case_dir/socket"

    run_ok
    assert_not_contains 'mock-git:clone'
    assert_contains 'mock-plugin:already:tmux-yank'
    assert_socket_cleaned
    printf 'ok: repo-owned legacy config discovers plugins with absent XDG config and reruns\n'
}

test_failed_clone() {
    setup_case clone-fail
    mock_clone_status=23
    expect_status 23
    assert_contains 'TPM clone failed (exit 23)'
    [[ -f $repo/tmux/plugins/tpm/incomplete-clone ]] || fail 'failed clone state was removed'
    [[ -z $(ls -A "$scratch") ]] || fail 'failed clone created a server'
    mock_clone_status=0
    expect_status 1
    assert_contains 'TPM path is incomplete or conflicting'
    assert_not_contains 'mock-git:clone'
    [[ -f $repo/tmux/plugins/tpm/incomplete-clone ]] || fail 'rerun replaced the incomplete clone'
    printf 'ok: failed TPM clone and safe rerun\n'
}

test_failed_plugin_install() {
    setup_case install-fail
    make_mock_tpm "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank/.git"
    ln -s "$TEST_SCRIPT" "$repo/tmux/plugins/tmux-yank/yank.tmux"
    touch "$repo/tmux/plugins/tmux-yank/keep"
    mock_install_status=37
    expect_status 37
    assert_contains 'Tmux plugin installation failed (exit 37)'
    [[ -f $repo/tmux/plugins/tmux-thumbs/partial && -f $repo/tmux/plugins/tmux-yank/keep ]] ||
        fail 'failed plugin installation removed existing state'
    [[ -f $case_dir/tpm-finished && ! -e $case_dir/killed-before-tpm-finished ]] ||
        fail 'failed TPM installation was not awaited'
    assert_socket_cleaned
    printf 'ok: plugin installation failure is propagated\n'
}

test_conflicting_tpm_paths() {
    setup_case tpm-file
    mkdir -p "$repo/tmux/plugins"
    touch "$repo/tmux/plugins/tpm"
    expect_status 1
    assert_contains 'TPM path is incomplete or conflicting'
    [[ -f $repo/tmux/plugins/tpm && ! -L $repo/tmux/plugins/tpm ]] || fail 'TPM file was replaced'
    assert_not_contains 'mock-git:clone'

    setup_case tpm-incomplete
    mkdir -p "$repo/tmux/plugins/tpm/.git"
    touch "$repo/tmux/plugins/tpm/keep"
    expect_status 1
    assert_contains 'TPM path is incomplete or conflicting'
    [[ -f $repo/tmux/plugins/tpm/keep ]] || fail 'incomplete TPM was removed'
    assert_not_contains 'mock-git:clone'

    setup_case tpm-link
    mkdir -p "$repo/tmux/plugins"
    ln -s "$case_dir/missing" "$repo/tmux/plugins/tpm"
    expect_status 1
    assert_contains 'TPM path is incomplete or conflicting'
    [[ -L $repo/tmux/plugins/tpm && $(readlink "$repo/tmux/plugins/tpm") = "$case_dir/missing" ]] ||
        fail 'dangling TPM symlink was replaced'
    assert_not_contains 'mock-git:clone'
    printf 'ok: conflicting and incomplete TPM paths are preserved\n'
}

test_conflicting_plugin_path() {
    setup_case plugin-conflict
    make_mock_tpm "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank"
    local parent_root
    parent_root="$(mock_git_root "$repo/tmux/plugins/tmux-yank")"
    [[ $parent_root -ef $repo ]] || fail 'empty plugin fixture did not inherit the parent Git root'
    touch "$repo/tmux/plugins/tmux-yank/keep"
    expect_status 1
    assert_contains 'Plugin path is incomplete or conflicting'
    assert_not_contains 'mock-tpm:start'
    [[ -f $repo/tmux/plugins/tmux-yank/keep && ! -e $repo/tmux/plugins/tmux-yank/.git ]] ||
        fail 'conflicting plugin path was modified'
    assert_socket_cleaned

    setup_case plugin-empty
    make_mock_tpm "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank"
    expect_status 1
    assert_contains 'Plugin path is incomplete or conflicting'
    assert_not_contains 'mock-tpm:start'
    [[ -d $repo/tmux/plugins/tmux-yank && -z $(ls -A "$repo/tmux/plugins/tmux-yank") ]] ||
        fail 'existing empty plugin directory was modified'
    assert_socket_cleaned

    setup_case plugin-link
    make_mock_tpm "$repo/tmux/plugins/tpm"
    ln -s "$case_dir/missing" "$repo/tmux/plugins/tmux-yank"
    expect_status 1
    assert_contains 'Plugin path is incomplete or conflicting'
    [[ -L $repo/tmux/plugins/tmux-yank && $(readlink "$repo/tmux/plugins/tmux-yank") = "$case_dir/missing" ]] ||
        fail 'dangling plugin symlink was replaced'
    assert_socket_cleaned
    printf 'ok: conflicting plugin path is preserved\n'
}

real_git() {
    env -i HOME="$home" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
        GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
        GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0= \
        GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false SSH_ASKPASS=/bin/false \
        SSH_ASKPASS_REQUIRE=force GCM_INTERACTIVE=Never "$REAL_GIT" "$@"
}

test_real_parent_git_inheritance() {
    setup_case parent-git
    rm -rf "$repo/.git"
    real_git init -q -b main "$repo"
    make_mock_tpm "$repo/tmux/plugins/tpm"
    rm -rf "$repo/tmux/plugins/tpm/.git"
    real_git init -q -b main "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank"
    touch "$repo/tmux/plugins/tmux-yank/keep"

    local parent_root
    parent_root="$(real_git -C "$repo/tmux/plugins/tmux-yank" rev-parse --show-toplevel)"
    [[ $parent_root -ef $repo ]] || fail 'real Git did not find the enclosing dotfiles checkout'
    real_git -C "$repo/tmux/plugins/tmux-yank" remote || fail 'real Git did not accept the parent checkout'
    mock_git_mode=real
    expect_status 1
    assert_contains 'Plugin path is incomplete or conflicting'
    assert_not_contains 'mock-tpm:start'
    [[ -f $repo/tmux/plugins/tmux-yank/keep && ! -e $repo/tmux/plugins/tmux-yank/.git ]] ||
        fail 'parent-checkout conflict was altered'
    assert_socket_cleaned
    printf 'ok: real Git parent checkout cannot mask a conflicting plugin\n'
}

test_post_install_validation() {
    setup_case false-success
    mock_broken_plugin=tmux-yank
    expect_status 1
    assert_contains 'mock-tpm:finished'
    assert_contains 'Installed plugin is not a usable Git checkout'
    [[ -f $repo/tmux/plugins/tmux-yank/partial && ! -e $repo/tmux/plugins/tmux-yank/.git ]] ||
        fail 'false-success plugin directory was altered'
    local parent_root
    parent_root="$(mock_git_root "$repo/tmux/plugins/tmux-yank")"
    [[ $parent_root -ef $repo ]] || fail 'false-success fixture did not inherit the parent Git root'
    assert_socket_cleaned

    setup_case no-entrypoint
    make_mock_tpm "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank/.git"
    touch "$repo/tmux/plugins/tmux-yank/keep"
    expect_status 1
    assert_contains 'Installed plugin has no tracked executable .tmux file'
    [[ -f $repo/tmux/plugins/tmux-yank/keep ]] || fail 'incomplete checkout was altered'
    assert_socket_cleaned

    setup_case untracked-entrypoint
    make_mock_tpm "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank/.git"
    ln -s "$TEST_SCRIPT" "$repo/tmux/plugins/tmux-yank/yank.tmux"
    touch "$repo/tmux/plugins/tmux-yank/.git/untracked-entrypoint"
    expect_status 1
    assert_contains 'Installed plugin has no tracked executable .tmux file'
    [[ -L $repo/tmux/plugins/tmux-yank/yank.tmux ]] || fail 'untracked entrypoint was altered'
    assert_socket_cleaned

    setup_case no-head
    make_mock_tpm "$repo/tmux/plugins/tpm"
    mkdir -p "$repo/tmux/plugins/tmux-yank/.git"
    ln -s "$TEST_SCRIPT" "$repo/tmux/plugins/tmux-yank/yank.tmux"
    touch "$repo/tmux/plugins/tmux-yank/.git/no-head"
    expect_status 1
    assert_contains 'Installed plugin is not a usable Git checkout'
    [[ -f $repo/tmux/plugins/tmux-yank/.git/no-head ]] || fail 'unborn checkout was altered'
    assert_socket_cleaned
    printf 'ok: post-TPM checkout roots and usable files are validated\n'
}

test_long_tmpdir() {
    setup_case long-tmp
    scratch="$case_dir/a-deliberately-long-temporary-directory-for-unix-sockets"
    mkdir -p "$scratch"
    socket_root_override="$(cd -P /tmp && pwd -P)"
    run_ok
    assert_socket_cleaned
    printf 'ok: long TMPDIR uses a short private socket path\n'
}

test_tpm_path_mismatch() {
    setup_case equals
    mv "$home" "$case_dir/home=equals"
    home="$case_dir/home=equals"
    expect_status 1
    assert_contains 'TPM resolved a different plugin directory'
    assert_not_contains 'mock-tpm:start'
    [[ ! -e $repo/tmux/plugins/tmux-yank ]] || fail 'TPM installed into a mismatched directory'
    assert_socket_cleaned
    printf 'ok: mismatched TPM plugin directory is rejected\n'
}

live_tmux() {
    env -i HOME="$home" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
        GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
        GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0= \
        TMUX_TMPDIR="$live_dir" "$REAL_TMUX" "$@"
}

test_live_socket_isolation() {
    setup_case live
    live_dir="$case_dir/live-socket"
    mkdir -p "$live_dir"
    active_live_dir="$live_dir"
    active_live_home="$home"
    live_tmux -f /dev/null start-server \; set-option -s exit-empty off \; \
        set-option -g @sentinel untouched \; set-environment -g TMUX_PLUGIN_MANAGER_PATH original
    local pid socket private_pid
    local -a private_pid_files
    pid="$(live_tmux display-message -p '#{pid}')"
    socket="$live_dir/tmux-$(id -u)/default"
    [[ -S $socket ]] || fail 'disposable live server socket was not created'
    incoming_tmux="$socket,$pid,0"
    incoming_pane='%1'
    incoming_tmpdir="$live_dir"
    mock_tmux_mode=real
    run_ok
    assert_contains 'mock-tpm:finished'
    private_pid_files=("$case_dir"/private-server-*)
    [[ ${#private_pid_files[@]} = 1 && -f ${private_pid_files[0]} ]] ||
        fail 'private server PID was not recorded'
    private_pid="${private_pid_files[0]##*private-server-}"
    [[ $private_pid != "$pid" ]] || fail 'TPM used the live server process'
    for _ in {1..50}; do
        if ! kill -0 "$private_pid" 2>/dev/null; then
            break
        fi
        sleep 0.1
    done
    if kill -0 "$private_pid" 2>/dev/null; then
        fail 'private tmux server process was left running'
    fi
    [[ ! -e $case_dir/unexpected-loader ]] || fail 'private server launched the repo plugin loader'
    [[ $(live_tmux show-option -gqv @sentinel) = untouched ]] || fail 'live server options changed'
    [[ $(live_tmux show-environment -g TMUX_PLUGIN_MANAGER_PATH) = TMUX_PLUGIN_MANAGER_PATH=original ]] ||
        fail 'live server environment changed'
    [[ $(live_tmux display-message -p '#{config_files}') = /dev/null ]] ||
        fail 'the disposable live server loaded an unexpected config'
    assert_socket_cleaned
    live_tmux kill-server
    active_live_dir=
    printf 'ok: live socket untouched; no private server or plugin loader left\n'
}

test_first_install_and_rerun
test_already_present
test_dry_run_and_arguments
test_missing_dependencies
test_custom_configs
test_default_runtime_path
test_linked_xdg_config
test_linked_legacy_config
test_failed_clone
test_failed_plugin_install
test_conflicting_tpm_paths
test_conflicting_plugin_path
test_real_parent_git_inheritance
test_post_install_validation
test_long_tmpdir
test_tpm_path_mismatch
test_live_socket_isolation
printf 'tmux plugin tests passed\n'
fi
