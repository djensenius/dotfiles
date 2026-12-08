#!/usr/bin/env bash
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
repo_config="$repo_dir/tmux/tmux.conf"
active_config="${XDG_CONFIG_HOME:-$HOME/.config}/tmux/tmux.conf"
legacy_config="$HOME/.tmux.conf"
runtime_dir="$HOME/.config/tmux"
plugin_dir="$runtime_dir/plugins"
tpm_dir="$plugin_dir/tpm"

# Depending on the tmux version, these files can be loaded together. TPM
# reads the XDG file when present and otherwise falls back to the legacy file.
for config in "$active_config" "$legacy_config" "$runtime_dir/tmux.conf"; do
    if [[ -e "$config" || -L "$config" ]]; then
        if [[ ! -f "$config" || ! "$config" -ef "$repo_config" ]]; then
            if [[ "$config" = "$active_config" ]]; then
                printf 'Skipping tmux plugins: active XDG config is not the repository config: %s\n' "$config"
            else
                printf 'Skipping tmux plugins: preserving other tmux config: %s\n' "$config"
            fi
            exit 0
        fi
    fi
done

if [[ ! -f "$active_config" && ! -f "$legacy_config" ]]; then
    printf 'Skipping tmux plugins: active XDG config is not the repository config and no repository legacy config exists: %s\n' "$active_config"
    exit 0
fi

# The repo config's loader and plugin path are hard-coded under ~/.config/tmux,
# even when the active XDG config is a symlink somewhere else.
if [[ ! -d "$runtime_dir" || ! "$runtime_dir" -ef "$repo_dir/tmux" ]]; then
    printf 'Skipping tmux plugins: default tmux runtime directory is not the repository directory: %s\n' "$runtime_dir"
    exit 0
fi

# Do not let a surrounding tmux session or Git worktree redirect our work.
# Retain the user's Git configuration and credential helpers, but prohibit
# terminal/askpass prompts for both the TPM clone and TPM's plugin clones.
unset TMUX TMUX_PANE GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES
export GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false
export SSH_ASKPASS=/bin/false SSH_ASKPASS_REQUIRE=force GCM_INTERACTIVE=Never
export MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false MISE_EXEC_AUTO_INSTALL=false

# Executable shims can exist even when their managed tool is missing.
if ! command -v tmux >/dev/null 2>&1 || ! command tmux -V </dev/null >/dev/null 2>&1; then
    printf 'Tmux plugin setup requires a usable tmux executable for the active repository config; install it or use --skip-plugins.\n' >&2
    exit 1
fi
if ! command -v git >/dev/null 2>&1 || ! command git --version </dev/null >/dev/null 2>&1; then
    printf 'Tmux plugin setup requires a usable Git executable for the active repository config; install it or use --skip-plugins.\n' >&2
    exit 1
fi

is_git_root() {
    local root
    root="$(git -C "$1" rev-parse --show-toplevel </dev/null 2>/dev/null)" || return 1
    [[ "$root" -ef "$1" ]]
}

valid_tpm() {
    [[ -d "$tpm_dir" && -f "$tpm_dir/tpm" && -x "$tpm_dir/tpm" &&
       -f "$tpm_dir/bin/install_plugins" && -x "$tpm_dir/bin/install_plugins" &&
       -f "$tpm_dir/scripts/install_plugins.sh" && -x "$tpm_dir/scripts/install_plugins.sh" &&
       -f "$tpm_dir/scripts/source_plugins.sh" && -x "$tpm_dir/scripts/source_plugins.sh" &&
       -f "$tpm_dir/scripts/helpers/plugin_functions.sh" &&
       -f "$tpm_dir/scripts/helpers/utility.sh" &&
       -f "$tpm_dir/scripts/helpers/shell_echo_functions.sh" ]] && is_git_root "$tpm_dir"
}

tpm_present=false
if [[ -e "$tpm_dir" || -L "$tpm_dir" ]]; then
    if ! valid_tpm; then
        printf 'TPM path is incomplete or conflicting; preserving: %s\n' "$tpm_dir" >&2
        exit 1
    fi
    tpm_present=true
fi

if "$dry_run"; then
    if ! "$tpm_present"; then
        printf '[dry-run] Would clone official TPM into %s\n' "$tpm_dir"
    else
        printf '[dry-run] Would keep existing TPM at %s\n' "$tpm_dir"
    fi
    printf '[dry-run] Would install tmux plugins synchronously using a private server.\n'
    exit 0
fi

if ! "$tpm_present"; then
    mkdir -p -- "$plugin_dir"
    if git clone https://github.com/tmux-plugins/tpm "$tpm_dir" </dev/null; then
        if ! valid_tpm; then
            printf 'Cloned TPM is incomplete; preserving: %s\n' "$tpm_dir" >&2
            exit 1
        fi
    else
        status=$?
        printf 'TPM clone failed (exit %s); preserving any existing files.\n' "$status" >&2
        exit "$status"
    fi
fi

umask 077
# Unix socket paths are short, including tmux's own tmux-UID/default suffix.
socket_base="$(cd -P -- "${TMPDIR:-/tmp}" && pwd -P)"
socket_base_bytes="$(export LC_ALL=C; printf '%s' "${#socket_base}")"
if [ "$socket_base_bytes" -gt 60 ]; then
    socket_base="$(cd -P /tmp && pwd -P)"
fi
socket_dir="$(mktemp -d "$socket_base/tpm.XXXXXX")"
export TMUX_TMPDIR="$socket_dir"
cleanup() {
    local status=$?
    trap - EXIT
    tmux kill-server >/dev/null 2>&1 || true
    if ! rm -rf -- "$socket_dir"; then
        printf 'Could not remove private tmux directory: %s\n' "$socket_dir" >&2
        [ "$status" -ne 0 ] || status=1
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# A sessionless server avoids loading the user's config or running plugin
# startup scripts. TPM reads the active config itself to discover plugins.
if ! tmux -f /dev/null start-server \; \
    set-option -s exit-empty off \; \
    set-environment -g TMUX_PLUGIN_MANAGER_PATH "$plugin_dir"; then
    printf 'Could not start the private tmux server.\n' >&2
    exit 1
fi

list_plugins() (
    # TPM's helpers do not run with Bash's strict options enabled.
    set +e +u
    set +o pipefail
    HELPERS_DIR="$tpm_dir/scripts/helpers"
    # shellcheck source=/dev/null
    . "$HELPERS_DIR/plugin_functions.sh" || return 1
    if [[ "$(tpm_path)" != "$plugin_dir/" ]]; then
        printf 'TPM resolved a different plugin directory; refusing installation.\n' >&2
        return 1
    fi
    tpm_plugins_list_helper
)

if ! plugins="$(list_plugins)"; then
    printf 'Could not inspect the TPM plugin list.\n' >&2
    exit 1
fi

# TPM can clone into an existing empty directory. Refuse all conflicting
# destinations first rather than changing user-owned or incomplete plugins.
plugin_names=()
while IFS= read -r line; do
    read -r -a entries <<<"$line"
    [ "${#entries[@]}" -gt 0 ] || continue
    for plugin in "${entries[@]}"; do
        plugin="${plugin%%#*}"
        plugin="${plugin##*/}"
        plugin="${plugin%.git}"
        if [[ -z "$plugin" || "$plugin" = . || "$plugin" = .. ]]; then
            printf 'Invalid TPM plugin destination; refusing installation.\n' >&2
            exit 1
        fi
        plugin_names+=("$plugin")
        path="$plugin_dir/$plugin"
        if [[ -e "$path" || -L "$path" ]]; then
            if [[ ! -d "$path" ]] || ! is_git_root "$path"; then
                printf 'Plugin path is incomplete or conflicting; preserving: %s\n' "$path" >&2
                exit 1
            fi
        fi
    done
done <<<"$plugins"

if [ "${#plugin_names[@]}" -eq 0 ]; then
    printf 'No TPM plugins were found; refusing installation.\n' >&2
    exit 1
fi

if "$tpm_dir/bin/install_plugins" </dev/null; then
    :
else
    status=$?
    printf 'Tmux plugin installation failed (exit %s).\n' "$status" >&2
    exit "$status"
fi

# TPM considers a directory installed if "git remote" succeeds, even when
# Git actually found the enclosing dotfiles checkout. Confirm each result is
# its own checkout and has the executable files TPM will load.
has_plugin_entrypoint() {
    local entry
    for entry in "$1"/*.tmux; do
        if [[ -f "$entry" && -x "$entry" ]] &&
            git -C "$1" ls-files --error-unmatch -- "${entry##*/}" </dev/null >/dev/null 2>&1; then
            return 0
        fi
    done
    return 1
}

for plugin in "${plugin_names[@]}"; do
    path="$plugin_dir/$plugin"
    if [[ ! -d "$path" ]] || ! is_git_root "$path" ||
        ! git -C "$path" rev-parse --verify 'HEAD^{commit}' </dev/null >/dev/null 2>&1; then
        printf 'Installed plugin is not a usable Git checkout; preserving: %s\n' "$path" >&2
        exit 1
    fi
    if [[ "$plugin" = tpm ]]; then
        if ! valid_tpm; then
            printf 'Installed TPM is incomplete; preserving: %s\n' "$path" >&2
            exit 1
        fi
    elif ! has_plugin_entrypoint "$path"; then
        printf 'Installed plugin has no tracked executable .tmux file; preserving: %s\n' "$path" >&2
        exit 1
    fi
done
printf 'Tmux plugin installation complete.\n'
