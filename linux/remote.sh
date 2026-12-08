#!/usr/bin/env bash
# Remote full setup for ./install-linux --remote; linux/install.sh dispatches
# here before any local Linux checks, so it also runs from macOS (Bash 3.2).
set -euo pipefail

usage() {
    cat <<'EOF'
install-linux --remote — run ./install-linux --agents on a remote Linux host over SSH

Usage: ./install-linux --remote [--aperture] [--skip-packages] [--skip-mise]
                                [--skip-mise-tools] [--skip-plugins] [--skip-shell]
                                [--force] [--dry-run] [--yes]

Prompts for an SSH username (empty means ubuntu) and hostname, clones the
dotfiles to ~/dotfiles on the remote host (an existing checkout is reused
unchanged) and runs ./install-linux --agents there with the options above.
--agents is implied. --dry-run still connects and clones; only the remote
installation is previewed.
--skip-plugins bypasses plugin setup; active repository configs otherwise
require usable Neovim, tmux, Git and Herdr executables.
EOF
}

options=()
help=false
while (($#)); do
    case "$1" in
        --aperture|--skip-packages|--skip-mise|--skip-mise-tools|--skip-plugins|--skip-shell|--force|--dry-run|--yes)
            options+=("$1") ;;
        --agents) ;; # implied by --remote
        --help|-h) help=true ;;
        *) usage >&2; printf 'Unsupported option with --remote: %s\n' "$1" >&2; exit 2 ;;
    esac
    shift
done
if $help; then
    usage
    exit 0
fi

printf 'SSH username [ubuntu]: '
IFS= read -r username || { printf '\nFailed to read username\n' >&2; exit 1; }
username=${username:-ubuntu}
printf 'SSH hostname: '
IFS= read -r host || { printf '\nFailed to read hostname\n' >&2; exit 1; }

if [[ ! $username =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*[$]?$ ]]; then
    printf 'Invalid SSH username\n' >&2
    exit 2
fi
if [[ ! $host =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ && ! $host =~ ^[0-9a-fA-F:]+$ ]]; then
    printf 'Invalid SSH hostname\n' >&2
    exit 2
fi

# The script contains no single quotes, so its fixed content can be passed as
# one argument through either a POSIX or Fish login shell.
remote_script=$(cat <<'REMOTE'
set -euo pipefail
repo="https://github.com/djensenius/dotfiles.git"
if [ "$(id -u)" -eq 0 ]; then
    echo "Remote setup must run as a non-root user." >&2
    exit 1
fi
if [[ "${HOME:-}" != /* ]] || [ ! -d "$HOME" ]; then
    echo "Remote HOME must be an existing absolute directory." >&2
    exit 1
fi
if ! command -v git >/dev/null 2>&1; then
    echo "Git is required on the remote host; install git and retry." >&2
    exit 1
fi
home=$(cd -P -- "$HOME" && pwd -P)
checkout="$home/dotfiles"
if [ -e "$checkout" ] || [ -L "$checkout" ]; then
    if [ -L "$checkout" ] || [ ! -d "$checkout" ]; then
        echo "Unsafe existing checkout path: $checkout; move it aside and retry." >&2
        exit 1
    fi
    root=$(git -C "$checkout" rev-parse --show-toplevel 2>/dev/null) || {
        echo "Existing path is not a Git checkout: $checkout; move it aside and retry." >&2
        exit 1
    }
    if [ "$root" != "$checkout" ]; then
        echo "Existing path is not the checkout root: $checkout; move it aside and retry." >&2
        exit 1
    fi
    origin=$(git -C "$checkout" remote get-url origin 2>/dev/null) || {
        echo "Existing checkout has no origin: $checkout." >&2
        exit 1
    }
    if [ "$origin" != "$repo" ]; then
        echo "Existing checkout has an unexpected origin: $checkout." >&2
        exit 1
    fi
    echo "Reusing existing checkout unchanged: $checkout"
else
    if ! git clone -- "$repo" "$checkout"; then
        echo "Remote clone failed; inspect $checkout before retrying." >&2
        exit 1
    fi
fi
# Detect --agents support from the parser without running the installer.
if [ ! -f "$checkout/install-linux" ] || [ ! -f "$checkout/linux/install.sh" ] ||
    ! grep -Eq -- "^[[:space:]]*--agents[)]" "$checkout/linux/install.sh"; then
    echo "The checkout at $checkout predates ./install-linux --agents." >&2
    echo "Update ~/dotfiles on the remote host deliberately (for example with git pull) and retry." >&2
    exit 1
fi
if ! bash "$checkout/install-linux" --agents "$@"; then
    echo "Remote install-linux --agents failed." >&2
    exit 1
fi
REMOTE
)

remote_command="exec bash -c '$remote_script' bash"
# Bash 3.2 treats an empty array as unset under set -u.
for option in ${options[@]+"${options[@]}"}; do
    remote_command+=" $option"
done
if ssh -t -l "$username" -- "$host" "$remote_command"; then
    printf 'Remote setup completed successfully.\n'
else
    status=$?
    printf 'Remote SSH or setup failed (status %s).\n' "$status" >&2
    exit "$status"
fi
