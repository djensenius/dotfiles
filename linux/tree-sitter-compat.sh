#!/usr/bin/env bash
# mise postinstall: retain the official CLI when it runs, otherwise build that
# exact release from source without removing the prebuilt or foreign files.
set -euo pipefail

fail() {
    printf 'tree-sitter compatibility: %s\n' "$*" >&2
    exit 1
}

file_identity() {
    stat -c '%d:%i' -- "$1" 2>/dev/null || stat -f '%d:%i' -- "$1"
}

[ "${MISE_TOOL_NAME:-}" = tree-sitter ] || fail "expected mise's tree-sitter postinstall environment"
version="${MISE_TOOL_VERSION:-}"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([+-][A-Za-z0-9.-]+)?$ ]] ||
    fail "invalid tree-sitter version: $version"
install_path="${MISE_TOOL_INSTALL_PATH:-}"
[[ "$install_path" = /* ]] && [ -d "$install_path" ] && [ ! -L "$install_path" ] ||
    fail "invalid or symlinked tree-sitter install directory: $install_path"

binary="$install_path/tree-sitter"
[ -x "$binary" ] || fail "tree-sitter executable is missing; preserving the installation"
if probe="$("$binary" --version)"; then
    case "$probe" in
        "tree-sitter $version"|"tree-sitter $version "*)
            printf 'tree-sitter compatibility: existing CLI works (%s)\n' "$probe"
            exit 0
            ;;
        *) fail "existing tree-sitter reports the wrong version: $probe; preserving it" ;;
    esac
fi

# Capture the link itself before the build. Its hard link prevents inode reuse,
# so a later replacement with an identical-looking link is still detectable.
[ -L "$binary" ] || fail "unrecognized tree-sitter executable; preserving it"
build=""
stage=""
cleanup() {
    [ -z "$build" ] || rm -rf -- "$build"
    [ -z "$stage" ] || rm -rf -- "$stage"
}
trap cleanup EXIT

stage="$(mktemp -d "$install_path/.dotfiles-tree-sitter.XXXXXX")"
ln -P -- "$binary" "$stage/expected" || fail "could not capture tree-sitter link; preserving it"
[ -L "$stage/expected" ] || fail "tree-sitter changed before capture; preserving it"
upstream="$(readlink "$stage/expected")"
[[ "$upstream" =~ ^tree-sitter-linux-[[:alnum:]_-]+$ ]] ||
    fail "unrecognized tree-sitter link; preserving it"
[ -f "$install_path/$upstream" ] && [ ! -L "$install_path/$upstream" ] &&
    [ -x "$install_path/$upstream" ] ||
    fail "unrecognized tree-sitter prebuilt; preserving it"
command -v cargo >/dev/null 2>&1 || fail "Cargo is required for the source fallback"

printf 'tree-sitter compatibility: prebuilt cannot run; building %s from source\n' "$version" >&2
[ -z "$probe" ] || printf '%s\n' "$probe" >&2
build="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles-tree-sitter.XXXXXX")"

args=(install --locked --version "=$version" --root "$build")
case "${MISE_OFFLINE:-}" in
    1|true) args+=(--offline) ;;
esac
if ! cargo "${args[@]}" tree-sitter-cli; then
    fail "source build failed; the prebuilt is unchanged"
fi
compiled="$build/bin/tree-sitter"
[ -f "$compiled" ] && [ ! -L "$compiled" ] && [ -x "$compiled" ] ||
    fail "source build did not produce a regular tree-sitter executable"
if ! built_version="$("$compiled" --version 2>&1)"; then
    fail "source-built tree-sitter cannot run: $built_version"
fi
case "$built_version" in
    "tree-sitter $version"|"tree-sitter $version "*) ;;
    *) fail "source-built tree-sitter reports the wrong version: $built_version" ;;
esac

cp "$compiled" "$stage/tree-sitter"
chmod 755 "$stage/tree-sitter"
ln -s "../$upstream" "$stage/prebuilt"
mkdir "$stage/held"
expected_id="$(file_identity "$stage/expected")" || fail "could not inspect the captured tree-sitter link"
[ -f "$install_path/$upstream" ] && [ ! -L "$install_path/$upstream" ] ||
    fail "tree-sitter prebuilt changed during the build; preserving it"

# From this point, retain the stage on every failure: it may contain an entry
# created by another process. A no-clobber hard link restores files or symlinks
# when possible; directories and conflicts remain in the reported stage.
ready="$stage"
stage=""
mv -- "$binary" "$ready/held/" ||
    fail "could not capture tree-sitter; staged files preserved at $ready"
held="$ready/held/tree-sitter"
if [ ! -L "$held" ] || [ "$(file_identity "$held")" != "$expected_id" ]; then
    ln -PT -- "$held" "$binary" || :
    fail "tree-sitter changed during the build; preserving it at $held"
fi
if ! ln -sT -- "${ready##*/}/tree-sitter" "$binary"; then
    ln -PT -- "$held" "$binary" || :
    fail "tree-sitter changed during selection; displaced entry preserved at $held"
fi
printf 'tree-sitter compatibility: source-built %s; prebuilt preserved\n' "$version"
