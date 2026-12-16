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

# Self-check: Linux-only entries pass; unrestricted or macOS/darwin-enabled entries fail.
cat >"$tmp/Brewfile.fixture" <<'EOF'
brew "bat"
brew "fd"
brew "git-delta"
brew "neovim"
brew "ripgrep"
EOF
cat >"$tmp/linux-only.toml" <<'EOF'
[tools]
delta = { version = "latest", os = ["linux"] }
neovim = { version = "latest", os = ['linux', "windows"] }
EOF
cat >"$tmp/unrestricted.toml" <<'EOF'
[tools]
delta = "latest"
neovim = { version = "latest", os = ["linux", "macos"] }
ripgrep = { version = "latest" }
fd = { version = "latest", os = ["linux", "darwin"] }
bat = { version = "latest", os = ['darwin/arm64'] }
EOF
if [ -n "$(overlap "$tmp/linux-only.toml" "$tmp/Brewfile.fixture")" ]; then
    printf 'self-check failed: Linux-only mise entries were reported as overlaps\n' >&2
    exit 1
fi
if [ "$(overlap "$tmp/unrestricted.toml" "$tmp/Brewfile.fixture" | tr '\n' ' ')" != "bat fd git-delta neovim ripgrep " ]; then
    printf 'self-check failed: unrestricted mise entries were not reported as overlaps\n' >&2
    exit 1
fi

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
