#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# Tools restricted by mise's `os` option to other platforms are not mise-owned
# on macOS, so Homebrew may install them there. mise accepts both `macos` and
# `darwin` for macOS, so either keeps an entry mise-owned.
mise_tools() {
    awk '
        /^\[tools\]/ { in_tools=1; next }
        /^\[/ { in_tools=0 }
        in_tools && /^[[:space:]]*[^#[:space:]][^=]*=/ {
            key=$0
            sub(/=.*/, "", key)
            gsub(/^[[:space:]\"]+|[[:space:]\"]+$/, "", key)
            if (key == "npm:neovim") next # Node.js provider package, not the Neovim editor
            if (match($0, /[{,][[:space:]]*os[[:space:]]*=[[:space:]]*\[[^]]*\]/)) {
                os_list=substr($0, RSTART, RLENGTH)
                if (os_list !~ /["\047](macos|darwin)[\/"\047]/) next
            }
            sub(/^[^:]+:/, "", key)
            sub(/^@[^\/]+\//, "", key)
            sub(/@.*/, "", key)
            sub(/^.*\//, "", key) # owner/repo or host/path keys: compare the basename, like brew_names
            if (key == "delta") key = "git-delta" # Homebrew formula name
            print key
        }
    ' "$1" | sort -u
}

brew_names() {
    awk '
        /^[[:space:]]*brew[[:space:]]+"/ {
            line=$0
            sub(/^[[:space:]]*brew[[:space:]]+"/, "", line)
            sub(/".*/, "", line)
            n=split(line, parts, "/")
            name=parts[n]
            sub(/@.*/, "", name)
            print name
        }
        /^[[:space:]]*cask[[:space:]]+"/ {
            line=$0
            sub(/^[[:space:]]*cask[[:space:]]+"/, "", line)
            sub(/".*/, "", line)
            print line
        }
    ' "$@" | sort -u
}

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# Print mise-owned tools that a Brewfile also installs: overlap CONFIG BREWFILE...
overlap() {
    local config="$1"
    shift
    mise_tools "$config" >"$tmp/mise"
    brew_names "$@" >"$tmp/brew"
    comm -12 "$tmp/mise" "$tmp/brew"
}

assert_fixture_overlap() {
    local label="$1"
    local config="$2"
    local brewfile="$3"
    local expected="$4"
    local actual
    actual="$(overlap "$config" "$brewfile" | tr '\n' ' ')"
    if [ "$actual" != "$expected" ]; then
        printf 'self-check failed (%s): expected "%s", got "%s"\n' "$label" "$expected" "$actual" >&2
        exit 1
    fi
    printf 'ok fixture: %s\n' "$label"
}

# Self-check: Linux-only entries pass; unrestricted or macOS/darwin-enabled entries fail.
cat >"$tmp/Brewfile.fixture" <<'EOF'
brew "atuin"
brew "bat"
brew "fd"
brew "fzf"
brew "git-delta"
brew "neovim"
brew "ripgrep"
brew "starship"
brew "zoxide"
EOF
cat >"$tmp/linux-only.toml" <<'EOF'
[tools]
delta = { version = "latest", os = ["linux"] }
neovim = { version = "latest", os = ['linux', "windows"] }
"npm:neovim" = "latest"
EOF
cat >"$tmp/unrestricted.toml" <<'EOF'
[tools]
delta = "latest"
neovim = { version = "latest", os = ["linux", "macos"] }
ripgrep = { version = "latest" }
fd = { version = "latest", os = ["linux", "darwin"] }
bat = { version = "latest", os = ['darwin/arm64'] }
EOF
assert_fixture_overlap "linux-only and npm:neovim" "$tmp/linux-only.toml" "$tmp/Brewfile.fixture" ""
assert_fixture_overlap "unrestricted and macos/darwin-enabled" "$tmp/unrestricted.toml" "$tmp/Brewfile.fixture" "bat fd git-delta neovim ripgrep "

# Ownership guard for macOS Homebrew-owned CLI apps: Linux-only entries do not
# overlap, while unrestricted and macOS-enabled entries must be reported.
for tool in atuin fzf starship zoxide; do
    cat >"$tmp/${tool}-linux-only.toml" <<EOF
[tools]
${tool} = { version = "latest", os = ["linux"] }
EOF
    cat >"$tmp/${tool}-unrestricted.toml" <<EOF
[tools]
${tool} = "latest"
EOF
    cat >"$tmp/${tool}-macos-only.toml" <<EOF
[tools]
${tool} = { version = "latest", os = ["macos"] }
EOF
    cat >"$tmp/${tool}-macos-enabled.toml" <<EOF
[tools]
${tool} = { version = "latest", os = ["linux", "macos"] }
EOF
    assert_fixture_overlap "${tool} linux-only" "$tmp/${tool}-linux-only.toml" "$tmp/Brewfile.fixture" ""
    assert_fixture_overlap "${tool} unrestricted" "$tmp/${tool}-unrestricted.toml" "$tmp/Brewfile.fixture" "${tool} "
    assert_fixture_overlap "${tool} macos-only" "$tmp/${tool}-macos-only.toml" "$tmp/Brewfile.fixture" "${tool} "
    assert_fixture_overlap "${tool} macos-enabled" "$tmp/${tool}-macos-enabled.toml" "$tmp/Brewfile.fixture" "${tool} "
done

if overlap="$(overlap "$ROOT/mise/config.toml" "$ROOT/mac/Brewfile" "$ROOT/mac/Brewfile.apps")" &&
    [ -n "$overlap" ]; then
    printf 'Brewfile entries overlap mise-owned tools:\n%s\n' "$overlap" >&2
    exit 1
fi

if overlap="$(overlap "$ROOT/mise/config-test.toml" "$ROOT/mac/Brewfile" "$ROOT/mac/Brewfile.apps")" &&
    [ -n "$overlap" ]; then
    printf 'Brewfile entries overlap test mise-owned tools:\n%s\n' "$overlap" >&2
    exit 1
fi

printf 'ok Brewfiles do not overlap mise-owned tools\n'
