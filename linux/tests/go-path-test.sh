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
    mkdir -p "$HOME_DIR/.config/fish/conf.d" "$HOME_DIR/.local/share/fish/vendor_conf.d" \
        "$TEST_BIN" "$BEFORE" "$AFTER"
    # Mask any host vendor mise hook rather than sourcing it during tests.
    touch "$HOME_DIR/.local/share/fish/vendor_conf.d/mise-activate.fish"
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

find_safe_go() {
    local candidate="${GO_PATH_TEST_GO:-}" realpath_tool file_tool resolved format
    if [ -z "$candidate" ]; then
        candidate="$(command -v go || true)"
    fi
    [ -n "$candidate" ] || return 1
    realpath_tool="$(command -p -v realpath)" || return 1
    file_tool="$(command -p -v file)" || return 1
    resolved="$("$realpath_tool" "$candidate")" || return 1
    case "$resolved" in
        */bin/go) ;;
        *) return 1 ;;
    esac
    [ -x "$resolved" ] && [ -d "${resolved%/bin/go}/src/runtime" ] || return 1
    format="$("$file_tool" -b "$resolved")" || return 1
    case "$format" in
        *ELF*|*Mach-O*) printf '%s\n' "$resolved" ;;
        *) return 1 ;;
    esac
}

run_go_install() {
    local target="$1"
    local -a variables=(
        "HOME=$HOME_DIR" "PATH=$TEST_BIN" "TMPDIR=$CASE_DIR/tmp" "GOCACHE=$CASE_DIR/go-cache"
        "XDG_CONFIG_HOME=$HOME_DIR/.config" "XDG_CACHE_HOME=$HOME_DIR/.cache"
        "GO_PATH_TEST_CASE=$CASE_DIR" GO111MODULE=off GOENV=off GOTOOLCHAIN=local
        GOPROXY=off GOSUMDB=off GOTELEMETRY=off GOWORK=off CGO_ENABLED=0
    )
    if [ -n "$target" ]; then
        variables+=("GOBIN=$target")
    fi
    (
        cd "$HOME_DIR/go/src/go-path-fixture"
        env -i "${variables[@]}" "$go_binary" install .
    ) || fail "isolated go install failed for ${target:-default GOBIN}"
    [ ! -e "$CASE_DIR/git-invoked" ] || fail 'isolated go install invoked git'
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

setup_case no-uname
rm -- "$TEST_BIN/uname"
mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/explicit" "$CASE_DIR/workspace/bin" "$CASE_DIR/second workspace/bin"
gopath="$CASE_DIR/workspace:$CASE_DIR/second workspace"
for user in fixture david djensenius; do
    for proxy_mode in unset provided; do
        variables=("GO_PATH_TEST_USER=$user" "GOBIN=$CASE_DIR/explicit" "GOPATH=$gopath")
        if [ "$proxy_mode" = provided ]; then
            variables+=(GOPROXY=fixture-proxy)
        fi
        case "$user:$proxy_mode" in
            david:*|fixture:unset) expected_proxy='unset' ;;
            djensenius:unset) expected_proxy='set:https://goproxy.githubapp.com/mod,https://proxy.golang.org/,direct' ;;
            *) expected_proxy=set:fixture-proxy ;;
        esac
        # Keep a sentinel after the combined output so even stderr-only newlines
        # cannot be stripped by command substitution.
        output="$(
            run_fish Linux "$INITIAL_PATH" "${variables[@]}" -c \
                "printf 'PATH=%s\nGOBIN=%s\nGOPATH=%s\n' (string join : -- \$PATH) \"\$GOBIN\" \"\$GOPATH\"; if set -q GOPROXY; printf 'GOPROXY=set:%s\n' \"\$GOPROXY\"; else; printf 'GOPROXY=unset\n'; end" 2>&1 &&
                printf '%s' '<end>'
        )" || fail "$user missing uname ($proxy_mode GOPROXY): Fish failed: $output"
        expected="$(printf 'PATH=%s\nGOBIN=%s\nGOPATH=%s\nGOPROXY=%s\n%s' \
            "$INITIAL_PATH" "$CASE_DIR/explicit" "$gopath" "$expected_proxy" '<end>')"
        [ "$output" = "$expected" ] ||
            fail "$user missing uname ($proxy_mode GOPROXY): unexpected stdout or stderr: $output"
        printf 'ok: %s missing uname with %s GOPROXY preserves PATH, Go settings and proxy semantics without stderr\n' \
            "$user" "$proxy_mode"
    done
done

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

for user in david djensenius; do
    setup_case "host-$user"
    mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/explicit" "$CASE_DIR/workspace/bin"
    check_path "$user on Linux uses the default Go target" Linux "$INITIAL_PATH:$HOME_DIR/go/bin" \
        "GO_PATH_TEST_USER=$user"
    output="$(run_fish Linux "$INITIAL_PATH" "GO_PATH_TEST_USER=$user" -c \
        "if set -q GOBIN; printf 'set\n'; else; printf 'unset\n'; end" 2>&1)" ||
        fail "$user unset GOBIN: Fish failed: $output"
    [ "$output" = unset ] || fail "$user unset GOBIN was changed: $output"
    printf 'ok: %s on Linux leaves an unset GOBIN unset\n' "$user"
    check_path "$user on Linux honors explicit GOBIN" Linux "$INITIAL_PATH:$CASE_DIR/explicit" \
        "GO_PATH_TEST_USER=$user" "GOBIN=$CASE_DIR/explicit" "GOPATH=$CASE_DIR/workspace"
    check_path "$user on Linux honors GOPATH" Linux "$INITIAL_PATH:$CASE_DIR/workspace/bin" \
        "GO_PATH_TEST_USER=$user" "GOPATH=$CASE_DIR/workspace"
    output="$(run_fish Linux "$INITIAL_PATH" "GO_PATH_TEST_USER=$user" GOBIN= "GOPATH=$CASE_DIR/workspace" \
        -c "set -q GOBIN; or exit 1; printf 'GOBIN=<%s>\n' \"\$GOBIN\"; string join : -- \$PATH" 2>&1)" ||
        fail "$user empty GOBIN: Fish failed: $output"
    expected="$(printf 'GOBIN=<>\n%s' "$INITIAL_PATH:$CASE_DIR/workspace/bin")"
    [ "$output" = "$expected" ] || fail "$user empty GOBIN was changed: $output"
    printf 'ok: %s on Linux preserves an explicitly empty GOBIN\n' "$user"
    for os in Darwin FreeBSD; do
        output="$(run_fish "$os" "$INITIAL_PATH" "GO_PATH_TEST_USER=$user" "GOBIN=$CASE_DIR/explicit" \
            -c "printf '%s\n' \"\$GOBIN\"; string join : -- \$PATH" 2>&1)" ||
            fail "$user $os override: Fish failed: $output"
        expected="$(printf '%s\n%s' "/Users/$user/go" "$INITIAL_PATH")"
        [ "$output" = "$expected" ] || fail "$user $os override changed: $output"
        printf 'ok: %s retains the existing %s GOBIN override\n' "$user" "$os"
    done
done

if go_binary="$(find_safe_go)"; then
    setup_case real-go
    mkdir -p "$HOME_DIR/go/src/go-path-fixture" "$CASE_DIR/tmp" "$CASE_DIR/go-cache" "$CASE_DIR/explicit bin"
    /bin/cp <(printf '%s\n' 'package main' 'import "fmt"' \
        'func main() { fmt.Println("real Go tool is available") }') \
        "$HOME_DIR/go/src/go-path-fixture/main.go"
    run_go_install ""
    for user in david djensenius; do
        output="$(run_fish Linux "$INITIAL_PATH" "GO_PATH_TEST_USER=$user" -c \
            "printf 'TOOL=%s\n' (command -s go-path-fixture); command go-path-fixture" 2>&1)" ||
            fail "$user real default tool: Fish failed: $output"
        expected="$(printf 'TOOL=%s\n%s' "$HOME_DIR/go/bin/go-path-fixture" 'real Go tool is available')"
        [ "$output" = "$expected" ] || fail "$user real default tool was not found: $output"
        printf 'ok: %s runs a real Go-installed default tool\n' "$user"
    done
    run_go_install "$CASE_DIR/explicit bin"
    for user in david djensenius; do
        output="$(run_fish Linux "$INITIAL_PATH" "GO_PATH_TEST_USER=$user" "GOBIN=$CASE_DIR/explicit bin" -c \
            "printf 'TOOL=%s\n' (command -s go-path-fixture); command go-path-fixture" 2>&1)" ||
            fail "$user real GOBIN tool: Fish failed: $output"
        expected="$(printf 'TOOL=%s\n%s' "$CASE_DIR/explicit bin/go-path-fixture" 'real Go tool is available')"
        [ "$output" = "$expected" ] || fail "$user real GOBIN tool was not found: $output"
        printf 'ok: %s runs a real Go-installed GOBIN tool\n' "$user"
    done
else
    [ -z "${GO_PATH_TEST_GO:-}" ] || fail 'GO_PATH_TEST_GO is not a safe Go distribution executable'
    printf 'SKIP: real Go install (no safe non-shim Go executable available)\n'
fi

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
mkdir -p "$HOME_DIR/go/bin" "$CASE_DIR/explicit/bin" "$CASE_DIR/mise-bin" \
    "$HOME_DIR/.local/share/fish/vendor_functions.d"
/bin/cp <(printf '%s\n%s\n%s\n' "$helper" "$ISOLATE_PATH" \
    "function fish_add_path
    set -gx USER \"\$GO_PATH_TEST_USER\"
    __go_path_test_real_add_path \$argv
end") "$HOME_DIR/.local/share/fish/vendor_functions.d/fish_add_path.fish"
ln -s "$TEST_FILE" "$HOME_DIR/go/bin/gopls"
ln -s "$TEST_FILE" "$CASE_DIR/explicit/bin/gopls"
ln -s "$TEST_FILE" "$TEST_BIN/mise"
for user in david djensenius; do
    for mode in default explicit; do
        variables=("GO_PATH_TEST_USER=$user")
        target="$HOME_DIR/go/bin"
        if [ "$mode" = explicit ]; then
            target="$CASE_DIR/explicit/bin"
            variables+=("GOBIN=$target")
        fi
        output="$(run_fish Linux "$INITIAL_PATH" "${variables[@]}" -i -c \
            "status is-interactive; or exit 1; printf 'PATH=%s\n' (string join : -- \$PATH); printf 'GOPLS=%s\n' (command -s gopls); command gopls" 2>&1)" ||
            fail "$user $mode linked interactive startup: Fish failed: $output"
        expected="$(printf 'PATH=%s\nGOPLS=%s\n%s' \
            "$CASE_DIR/mise-bin:$INITIAL_PATH:$target" "$target/gopls" 'fixture Go tool is available')"
        [ "$output" = "$expected" ] || fail "$user $mode linked interactive startup produced unexpected output: $output"
        printf 'ok: %s linked interactive startup retains the %s Go tool\n' "$user" "$mode"
    done
done
