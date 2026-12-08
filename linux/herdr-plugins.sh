#!/usr/bin/env bash
# Install the Herdr marketplace plugins synchronously.
# Mirrors setup_herdr_plugins in install.sh; keep the plugin list in sync.
# Unlike install.sh, a missing herdr fails when the repo config is active.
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
# Herdr resolves its config directory from XDG_CONFIG_HOME.
active_config="${XDG_CONFIG_HOME:-$HOME/.config}/herdr/config.toml"

# Only act when the linked repository Herdr config is active.
if [[ ! -f "$active_config" || ! "$active_config" -ef "$repo_dir/herdr/config.toml" ]]; then
    printf 'Skipping Herdr plugins: active config is not the repository config: %s\n' "$active_config"
    exit 0
fi

# A missing mise-managed tool must not install itself through a shim, and
# executable shims can exist even when their managed tool is missing.
export MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false MISE_EXEC_AUTO_INSTALL=false
if ! command -v herdr >/dev/null 2>&1 || ! command herdr --version </dev/null >/dev/null 2>&1; then
    printf 'Herdr plugin setup requires a usable herdr executable for the active repository config; install it or use --skip-plugins.\n' >&2
    exit 1
fi

# Same list as setup_herdr_plugins in install.sh. herdr-floax and
# herdr-navigator build with cargo; termscope needs python3, fd and
# Television (`tv`, from mise on Linux).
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
# Capture the list first: grep -q can close the pipe early under pipefail.
installed="$(herdr plugin list </dev/null 2>/dev/null || true)"
if grep -q '^- herdr-picker-plus ' <<<"$installed"; then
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
