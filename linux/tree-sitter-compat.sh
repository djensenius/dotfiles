#!/usr/bin/env bash
# mise postinstall: retain the official CLI when it runs, otherwise build that
# exact release from source without removing the prebuilt or foreign files.
set -euo pipefail

fail() {
    printf 'tree-sitter compatibility: %s\n' "$*" >&2
    exit 1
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
if probe="$("$binary" --version 2>&1)"; then
    printf 'tree-sitter compatibility: existing CLI works (%s)\n' "$probe"
    exit 0
fi

# Only replace mise/aqua's recognizable link. The upstream executable stays in
# place; an unfamiliar or user-managed executable is never moved or replaced.
[ -L "$binary" ] || fail "unrecognized tree-sitter executable; preserving it"
upstream="$(readlink "$binary")"
[[ "$upstream" =~ ^tree-sitter-linux-[[:alnum:]_-]+$ ]] ||
    fail "unrecognized tree-sitter link; preserving it"
[ -f "$install_path/$upstream" ] && [ ! -L "$install_path/$upstream" ] &&
    [ -x "$install_path/$upstream" ] ||
    fail "unrecognized tree-sitter prebuilt; preserving it"
command -v cargo >/dev/null 2>&1 || fail "Cargo is required for the source fallback"

printf 'tree-sitter compatibility: prebuilt cannot run; building %s from source\n' "$version" >&2
[ -z "$probe" ] || printf '%s\n' "$probe" >&2
build="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles-tree-sitter.XXXXXX")"
stage=""
cleanup() {
    rm -rf -- "$build"
    [ -z "$stage" ] || rm -rf -- "$stage"
}
trap cleanup EXIT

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

stage="$(mktemp -d "$install_path/.dotfiles-tree-sitter.XXXXXX")"
cp "$compiled" "$stage/tree-sitter"
chmod 755 "$stage/tree-sitter"
ln -s "../$upstream" "$stage/prebuilt"
ln -s "${stage##*/}/tree-sitter" "$stage/new-link"
[ -L "$binary" ] && [ "$(readlink "$binary")" = "$upstream" ] &&
    [ -f "$install_path/$upstream" ] && [ ! -L "$install_path/$upstream" ] ||
    fail "tree-sitter changed during the build; preserving it"

# Keep the staged build even if the final rename fails; never remove a file
# another process may have put at the destination.
ready="$stage"
stage=""
mv -f "$ready/new-link" "$binary" ||
    fail "could not select the source build in $ready; the prebuilt is preserved"
printf 'tree-sitter compatibility: source-built %s; prebuilt preserved\n' "$version"
