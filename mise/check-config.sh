#!/usr/bin/env bash
# Check a candidate managed config before replacing an active user config.
set -euo pipefail

config="$1"
mise_binary="${2:-mise}"
directory="$(cd "$(dirname "$config")" && pwd -P)"
config="$directory/$(basename "$config")"
env MISE_CONFIG_DIR="$directory" MISE_GLOBAL_CONFIG_FILE="$config" \
    MISE_SYSTEM_CONFIG_FILE="$directory/.compatibility-system.toml" \
    MISE_SYSTEM_CONFIG_DIR="$directory/.compatibility-system" \
    MISE_OVERRIDE_CONFIG_FILENAMES=managed-mise-preflight-only.toml \
    "$mise_binary" config ls >/dev/null
