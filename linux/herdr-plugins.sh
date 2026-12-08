#!/usr/bin/env bash
# Install the Herdr marketplace plugins synchronously.
# Mirrors setup_herdr_plugins in install.sh; keep the plugin list in sync.
set -euo pipefail

dry_run=false
case "$#" in
    0) ;;
    1) if [ "$1" = --dry-run ]; then
        dry_run=true
    else
        printf 'Usage: %s [--dry-run]\n' "$0" >&2
        exit 2
    fi ;;
    *) printf 'Usage: %s [--dry-run]\n' "$0" >&2; exit 2 ;;
esac

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
active_config="$HOME/.config/herdr/config.toml"

# Only act when the linked repository Herdr config is active.
if [[ ! -f "$active_config" || ! "$active_config" -ef "$repo_dir/herdr/config.toml" ]]; then
    printf 'Skipping Herdr plugins: active config is not the repository config: %s\n' "$active_config"
    exit 0
fi

if ! command -v herdr >/dev/null 2>&1; then
    printf 'Warning: herdr not installed - skipping Herdr plugin setup.\n' >&2
    exit 0
fi

# Same list as setup_herdr_plugins in install.sh. herdr-floax and
# herdr-navigator build with cargo; termscope needs python3.
plugins=(
    paulbkim-dev/vim-herdr-navigation
    JanTvrdik/herdr-command-palette
    rmarganti/herdr-pluck
    Tyru5/herdr-floax
    thanhdat77/herdr-navigator
    iurysza/termscope
)

if "$dry_run"; then
    printf '[dry-run] Would remove the legacy Herdr plugin herdr-picker-plus if installed.\n'
    for plugin in "${plugins[@]}"; do
        printf '[dry-run] Would run: herdr plugin install %s --yes\n' "$plugin"
    done
    exit 0
fi

failed=()

# herdr-navigator <= v0.3.1 used the plugin id `herdr-picker-plus`; the config
# binds `herdr-navigator.*`, so the stale id has to go.
if herdr plugin list </dev/null 2>/dev/null | grep -q '^- herdr-picker-plus '; then
    printf '==> Herdr: removing legacy plugin herdr-picker-plus\n'
    if ! herdr plugin uninstall herdr-picker-plus </dev/null; then
        printf 'Failed to remove legacy Herdr plugin herdr-picker-plus.\n' >&2
        failed+=(herdr-picker-plus)
    fi
fi

# `install` is also the update path, so always re-run it.
for plugin in "${plugins[@]}"; do
    printf '==> Herdr: installing %s\n' "$plugin"
    if ! herdr plugin install "$plugin" --yes </dev/null; then
        printf 'Failed to install Herdr plugin %s (see output above).\n' "$plugin" >&2
        failed+=("$plugin")
    fi
done

if [ "${#failed[@]}" -gt 0 ]; then
    printf 'Herdr plugin setup failed:' >&2
    printf ' [%s]' "${failed[@]}" >&2
    printf '\n' >&2
    exit 1
fi
printf 'Herdr plugin setup complete.\n'
