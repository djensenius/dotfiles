#!/usr/bin/env bash
set -euo pipefail

# These symlinked commands keep Fish startup away from host Go, Git and mise.
case "${0##*/}" in
    uname)
        [ "${1:-}" = -s ] || { printf 'unexpected uname arguments: %s\n' "$*" >&2; exit 1; }
        printf '%s\n' "${GO_PATH_TEST_OS:?}"
        exit 0
        ;;
    go|git)
        /bin/mkdir -p "${GO_PATH_TEST_CASE:?}/${0##*/}-invoked"
        printf 'unexpected %s invocation\n' "${0##*/}" >&2
        exit 1
        ;;
    mise)
        case "${1:-}" in
            activate|hook-env)
                printf '%s\n' "if not contains -- \"\$GO_PATH_TEST_MISE_BIN\" \$PATH; set -gx PATH \"\$GO_PATH_TEST_MISE_BIN\" \$PATH; end"
                ;;
            *) printf 'unexpected mise arguments: %s\n' "$*" >&2; exit 1 ;;
        esac
        exit 0
        ;;
    gopls)
        printf 'fixture Go tool is available\n'
        exit 0
        ;;
esac

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TEST_FILE="$ROOT/linux/tests/go-path-test.sh"
if ! FISH="$(command -v fish)"; then
    printf 'SKIP: Fish is unavailable; Go path runtime tests were not run\n'
    exit 77
fi

tmp="$(mktemp -d "${TMPDIR:-/tmp}/go-path-test.XXXXXX")"
tmp="$(cd "$tmp" && pwd -P)"
trap 'rm -rf -- "$tmp"' EXIT

fail() {
    printf 'not ok: %s\n' "$*" >&2
    exit 1
}

setup_case() {
    CASE_DIR="$tmp/$1"
    HOME_DIR="$CASE_DIR/home"
    TEST_BIN="$CASE_DIR/tools"
    BEFORE="$CASE_DIR/before"
    AFTER="$CASE_DIR/after"
    INITIAL_PATH="$TEST_BIN:$BEFORE:$AFTER"
    mkdir -p "$HOME_DIR/.config/fish/conf.d" "$TEST_BIN" "$BEFORE" "$AFTER"
    # Fish derives USER from the OS, so set the fixture user before 30-host.
    /bin/cp <(printf '%s\n' "set -gx USER \"\$GO_PATH_TEST_USER\"" \
        "if set -q GO_PATH_TEST_ISOLATE
$ISOLATE_PATH
end") "$HOME_DIR/.config/fish/conf.d/00-go-path-test.fish"
    ln -s "$ROOT/fish/conf.d/30-host-conditional.fish" "$HOME_DIR/.config/fish/conf.d/30-host-conditional.fish"
    ln -s "$ROOT/fish/conf.d/35-go-path.fish" "$HOME_DIR/.config/fish/conf.d/35-go-path.fish"
    ln -s /bin/bash "$TEST_BIN/bash"
    ln -s "$TEST_FILE" "$TEST_BIN/uname"
    ln -s "$TEST_FILE" "$TEST_BIN/go"
    ln -s "$TEST_FILE" "$TEST_BIN/git"
}

run_fish() {
    local os="$1" initial_path="$2" result=0
    local -a variables=("GO_PATH_TEST_USER=fixture")
    shift 2
    while [ "$#" -gt 0 ] && [[ "$1" == *=* ]]; do
        variables+=("$1")
        shift
    done
    (
        cd "$HOME_DIR"
        env -i HOME="$HOME_DIR" USER=fixture TERM=dumb \
            XDG_CONFIG_HOME="$HOME_DIR/.config" XDG_DATA_HOME="$HOME_DIR/.local/share" \
            XDG_CACHE_HOME="$HOME_DIR/.cache" XDG_STATE_HOME="$HOME_DIR/.local/state" \
            MISE_FISH_AUTO_ACTIVATE=0 GO_PATH_TEST_CASE="$CASE_DIR" GO_PATH_TEST_OS="$os" \
            GO_PATH_TEST_CONFIG="$ROOT/fish/conf.d/35-go-path.fish" \
            GO_PATH_TEST_MISE_BIN="$CASE_DIR/mise-bin" PATH="$initial_path" \
            "${variables[@]}" "$FISH" "$@"
    ) || result=$?
    [ ! -e "$CASE_DIR/go-invoked" ] || fail 'Fish startup invoked go'
    [ ! -e "$CASE_DIR/git-invoked" ] || fail 'Fish startup invoked git'
    return "$result"
}

check_path() {
    local label="$1" os="$2" expected="$3" output
    shift 3
    output="$(run_fish "$os" "$INITIAL_PATH" "$@" -c "string join : -- \$PATH" 2>&1)" ||
        fail "$label: Fish failed: $output"
    [ "$output" = "$expected" ] || fail "$label: expected <$expected>, got <$output>"
    printf 'ok: %s\n' "$label"
}

# Keep only fixture executables on PATH in the full linked-config test. Existing
# startup hooks still run and may reorder or remove any fixture path.
ISOLATE_PATH="
function __go_path_test_isolate_path --on-variable PATH
    set -l safe
    for entry in \$PATH
        if string match -q \"\$GO_PATH_TEST_CASE/*\" -- \"\$entry\"
            set -a safe \"\$entry\"
        end
    end
    if test (count \$safe) -ne (count \$PATH)
        set -gx PATH \$safe
    end
end"

setup_case default
mkdir -p "$HOME_DIR/go/bin"
check_path 'default with unset Go variables' Linux "$INITIAL_PATH:$HOME_DIR/go/bin"
check_path 'empty Go variables use the default' Linux "$INITIAL_PATH:$HOME_DIR/go/bin" GOBIN= GOPATH=

setup_case missing-default
check_path 'missing default directory is ignored' Linux "$INITIAL_PATH"

setup_case precedence
mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/explicit bin" "$CASE_DIR/first workspace/bin" "$CASE_DIR/second workspace/bin"
check_path 'GOBIN wins over GOPATH and default' Linux "$INITIAL_PATH:$CASE_DIR/explicit bin" \
    "GOBIN=$CASE_DIR/explicit bin" "GOPATH=$CASE_DIR/first workspace:$CASE_DIR/second workspace"
check_path 'first GOPATH entry wins over later entries and default' Linux "$INITIAL_PATH:$CASE_DIR/first workspace/bin" \
    "GOPATH=$CASE_DIR/first workspace:$CASE_DIR/second workspace"
check_path 'empty GOBIN falls back to GOPATH' Linux "$INITIAL_PATH:$CASE_DIR/first workspace/bin" \
    GOBIN= "GOPATH=$CASE_DIR/first workspace:$CASE_DIR/second workspace"

setup_case invalid
mkdir -p "$HOME_DIR/go/bin" "$HOME_DIR/relative-gobin" "$HOME_DIR/relative-gopath/bin" \
    "$CASE_DIR/second/bin" "$CASE_DIR/colon:relative" "$CASE_DIR/trailing:"
touch "$CASE_DIR/not-a-directory"
check_path 'relative GOBIN is ignored without fallback' Linux "$INITIAL_PATH" \
    GOBIN=relative-gobin "GOPATH=$CASE_DIR/second"
check_path 'missing GOBIN is ignored without fallback' Linux "$INITIAL_PATH" \
    "GOBIN=$CASE_DIR/missing" "GOPATH=$CASE_DIR/second"
check_path 'file GOBIN is ignored without fallback' Linux "$INITIAL_PATH" \
    "GOBIN=$CASE_DIR/not-a-directory" "GOPATH=$CASE_DIR/second"
check_path 'colon in GOBIN does not add a relative PATH entry' Linux "$INITIAL_PATH" \
    "GOBIN=$CASE_DIR/colon:relative"
check_path 'trailing colon in GOBIN does not add an empty PATH entry' Linux "$INITIAL_PATH" \
    "GOBIN=$CASE_DIR/trailing:"
check_path 'relative first GOPATH is ignored without fallback' Linux "$INITIAL_PATH" \
    "GOPATH=relative-gopath:$CASE_DIR/second"
check_path 'missing first GOPATH bin is ignored without fallback' Linux "$INITIAL_PATH" \
    "GOPATH=$CASE_DIR/missing:$CASE_DIR/second"
check_path 'empty first GOPATH is ignored without adding /bin' Linux "$INITIAL_PATH" \
    "GOPATH=:$CASE_DIR/second"
mkdir -p "$HOME_DIR/relative-home/go/bin" "$HOME_DIR/home:part/go/bin"
check_path 'relative HOME does not add a default path' Linux "$INITIAL_PATH" HOME=relative-home
check_path 'colon in HOME does not split the default path' Linux "$INITIAL_PATH" "HOME=$HOME_DIR/home:part"

setup_case existing-components
mkdir -p "$HOME_DIR/go/bin"
INITIAL_PATH="$TEST_BIN:$BEFORE::relative-entry:$AFTER"
baseline="$(run_fish Darwin "$INITIAL_PATH" -c "string join : -- \$PATH" 2>&1)" ||
    fail "existing PATH baseline: Fish failed: $baseline"
check_path 'existing empty and relative PATH entries are preserved' Linux "$baseline:$HOME_DIR/go/bin"

setup_case dedup
mkdir -p "$HOME_DIR/go/bin"
INITIAL_PATH="$TEST_BIN:$BEFORE:$HOME_DIR/go/bin:$AFTER"
check_path 'existing Go path stays in place without duplication' Linux "$INITIAL_PATH"
INITIAL_PATH="$TEST_BIN:$BEFORE:$AFTER"
output="$(run_fish Linux "$INITIAL_PATH" -c \
    "source \"\$GO_PATH_TEST_CONFIG\"; string join : -- \$PATH" 2>&1)" ||
    fail "repeated sourcing: Fish failed: $output"
[ "$output" = "$INITIAL_PATH:$HOME_DIR/go/bin" ] || fail "repeated sourcing changed PATH: $output"
printf 'ok: repeated sourcing does not duplicate the Go path\n'

setup_case non-linux
mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/explicit" "$CASE_DIR/workspace/bin"
check_path 'Darwin leaves PATH unchanged' Darwin "$INITIAL_PATH" \
    "GOBIN=$CASE_DIR/explicit" "GOPATH=$CASE_DIR/workspace"
check_path 'other non-Linux leaves PATH unchanged' FreeBSD "$INITIAL_PATH" \
    "GOBIN=$CASE_DIR/explicit" "GOPATH=$CASE_DIR/workspace"

setup_case native-os
mkdir -p "$HOME_DIR/go/bin"
native_uname="$(command -p -v uname)" || fail 'system uname is unavailable'
rm -- "$TEST_BIN/uname"
ln -s "$native_uname" "$TEST_BIN/uname"
native_os="$("$native_uname" -s)"
expected="$INITIAL_PATH"
if [ "$native_os" = Linux ]; then
    expected="$INITIAL_PATH:$HOME_DIR/go/bin"
fi
check_path 'native operating-system detection' "$native_os" "$expected"

setup_case host-override
mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/explicit" "$CASE_DIR/workspace/bin"
output="$(run_fish Linux "$INITIAL_PATH" GO_PATH_TEST_USER=djensenius GO_PATH_TEST_ISOLATE=1 \
    "GOBIN=$CASE_DIR/explicit" "GOPATH=$CASE_DIR/workspace" \
    -c "printf '%s\n' \"\$GOBIN\"; string join : -- \$PATH" 2>&1)" ||
    fail "host override: Fish failed: $output"
expected="$(printf '%s\n%s' /Users/djensenius/go "$INITIAL_PATH")"
[ "$output" = "$expected" ] || fail "host override was not honored: $output"
printf 'ok: existing host override takes precedence\n'

setup_case universal
mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/user-path"
run_fish Darwin "$INITIAL_PATH" "GO_PATH_TEST_SEED=$CASE_DIR/user-path" \
    -c "set -U fish_user_paths \"\$GO_PATH_TEST_SEED\"" ||
    fail 'could not seed isolated universal fish_user_paths'
baseline="$(run_fish Darwin "$INITIAL_PATH" -c "string join : -- \$PATH" 2>&1)" ||
    fail "universal baseline: Fish failed: $baseline"
output="$(run_fish Linux "$INITIAL_PATH" -c "string join : -- \$PATH" 2>&1)" ||
    fail "universal startup: Fish failed: $output"
[ "$output" = "$baseline:$HOME_DIR/go/bin" ] || fail "universal startup changed existing PATH order: $output"
output="$(run_fish Darwin "$INITIAL_PATH" -c \
    "set -q -U fish_user_paths; or exit 1; printf '%s\n' \$fish_user_paths" 2>&1)" ||
    fail "universal verification: Fish failed: $output"
[ "$output" = "$CASE_DIR/user-path" ] || fail "universal fish_user_paths changed: $output"
printf 'ok: universal fish_user_paths and existing PATH order are preserved\n'

setup_case interactive
# Delegate to the stock helper while setting USER and filtering host executables
# before the linked configuration reaches its host overrides.
helper="$(run_fish Linux "$INITIAL_PATH" --no-config -c \
    'functions -c fish_add_path __go_path_test_real_add_path; functions __go_path_test_real_add_path' 2>&1)" ||
    fail "could not capture the stock Fish path helper: $helper"
rm -rf -- "$HOME_DIR/.config/fish"
ln -s "$ROOT/fish" "$HOME_DIR/.config/fish"
mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/mise-bin" "$HOME_DIR/.local/share/fish/vendor_functions.d"
/bin/cp <(printf '%s\n%s\n%s\n' "$helper" "$ISOLATE_PATH" \
    "function fish_add_path
    set -gx USER \"\$GO_PATH_TEST_USER\"
    __go_path_test_real_add_path \$argv
end") "$HOME_DIR/.local/share/fish/vendor_functions.d/fish_add_path.fish"
ln -s "$TEST_FILE" "$HOME_DIR/go/bin/gopls"
ln -s "$TEST_FILE" "$TEST_BIN/mise"
output="$(run_fish Linux "$INITIAL_PATH" -i -c \
    "status is-interactive; or exit 1; printf 'PATH=%s\n' (string join : -- \$PATH); printf 'GOPLS=%s\n' (command -s gopls); command gopls" 2>&1)" ||
    fail "linked interactive startup: Fish failed: $output"
expected="$(printf 'PATH=%s\nGOPLS=%s\n%s' \
    "$CASE_DIR/mise-bin:$INITIAL_PATH:$HOME_DIR/go/bin" "$HOME_DIR/go/bin/gopls" 'fixture Go tool is available')"
[ "$output" = "$expected" ] || fail "linked interactive startup produced unexpected output: $output"
printf 'ok: full linked interactive startup retains and runs a Go-installed tool\n'
