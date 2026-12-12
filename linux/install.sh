#!/usr/bin/env bash
# General Linux setup for supported workstation/server distros.
# Supports Arch and Debian/Ubuntu families; Raspberry Pi device provisioning
# remains in ../install-pi / pi/install.sh.
set -euo pipefail

LINUX_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOTFILES_DIR="$(cd "$LINUX_DIR/.." && pwd)"
# shellcheck source=scripts/lib/herdr-app-settings.sh disable=SC1091
. "$DOTFILES_DIR/scripts/lib/herdr-app-settings.sh"
# shellcheck source=scripts/lib/terminfo.sh disable=SC1091
. "$DOTFILES_DIR/scripts/lib/terminfo.sh"

DO_PACKAGES=true
DO_LINKS=true
DO_MISE=true
DO_MISE_TOOLS=true
DO_PLUGINS=true
DO_AI_TOOLS=false
DRY_RUN=false
ASSUME_YES=false
FORCE=false
AI_SANDBOX=false
SANDBOX_MISE=false
FULL_SETUP=false
AGENTS=false
SHOW_HELP=false
DO_SHELL=true
MIGRATE_FISH=false
APERTURE=false
SANDBOX_PYTHON=""
COPILOT_VERSION="v1.0.119"
OPENCODE_VERSION="1.19.6"
CODEX_INSTALLER_URL="https://github.com/openai/codex/releases/download/rust-v0.173.0/install.sh"
CODEX_INSTALLER_SHA256="58a00f6540fe1abc76766e329ae799172836af75c1766e30e9dcc6c22f20ba99"
# Debian-family hosts use the official static Fish release instead of apt Fish.
FISH_VERSION="4.9.3"
FISH_SHA256_X86_64="8f643d10ad1abb0ef7072764c01ceb5cf61b2d373fda400cf60f0bad69b7e095"
FISH_SHA256_AARCH64="57349f0111728c64b703a84e611aa97ff4d1fa8466385d64e67bd5bc3ffa49fc"
# SHA-256 of every extracted `fish` binary this installer has placed at
# $FISH_PATH. A matching file is treated as managed and replaced on a pin bump.
# PRs bumping FISH_VERSION must APPEND the previous pin's x86_64 and aarch64
# binary hashes here (never remove entries), or old installs will be preserved.
FISH_MANAGED_SHA256=(
    95f99899a210debeb483a6d63cc4d713b394037581833ec19c32f3cfd07f78ee # 4.9.3 x86_64
    5b1fcfe99b26e80d1843a4549a8a9ce09d0993d0c1ade8f89561332560631eb9 # 4.9.3 aarch64
)
# INSTALL_LINUX_FISH_PATH is a test hook, like INSTALL_LINUX_OS_RELEASE; it is
# validated below once die() is defined.
FISH_PATH="${INSTALL_LINUX_FISH_PATH:-/usr/local/bin/fish}"
FISH_ARCH=""
FISH_SHA256=""
FISH_PRESENT=false
FISH_REPLACE=false
DISTRO_FAMILY=""
DISTRO_PRETTY=""
SUDO=""

DEBIAN_PACKAGES=(
    ca-certificates
    curl
    wget
    gpg
    git
    git-lfs
    unzip
    zip
    xz-utils
    tar
    rsync
    less
    locales
    # gping (mise) execs the system ping for the ping abbreviation.
    iputils-ping
    build-essential
    pkg-config
    libssl-dev
    python3
    python3-pip
    python3-venv
    btop
    tmux
    # Terminfo for SSH sessions from Kitty (xterm-kitty) and Ghostty
    # (ncurses' ghostty entry; xterm-ghostty is aliased to it below).
    kitty-terminfo
    ncurses-term
)

ARCH_PACKAGES=(
    ca-certificates
    curl
    wget
    gnupg
    git
    git-lfs
    fish
    unzip
    zip
    xz
    tar
    rsync
    less
    glibc
    # In Arch's base, but minimal containers may lack it; gping needs ping.
    iputils
    base-devel
    pkgconf
    openssl
    python
    python-pip
    btop
    tmux
    # xterm-kitty and xterm-ghostty for SSH sessions from those terminals.
    kitty-terminfo
    ghostty-terminfo
)

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'; C_RED=$'\033[31m'
    C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RESET=$'\033[0m'
else
    C_BOLD=''; C_DIM=''; C_RED=''; C_GREEN=''; C_YELLOW=''; C_RESET=''
fi

log()  { printf '%s\n' "$*"; }
step() { printf '\n%s==> %s%s\n' "$C_BOLD" "$*" "$C_RESET"; }
ok()   { log "${C_GREEN}✓${C_RESET} $*"; }
skip() { log "${C_DIM}·${C_RESET} $*"; }
warn() { log "${C_YELLOW}⚠${C_RESET} $*"; }
die()  { log "${C_RED}✗${C_RESET} $*"; exit 1; }

have() { command -v "$1" >/dev/null 2>&1; }

case "$FISH_PATH" in
    /*) ;;
    *) die "INSTALL_LINUX_FISH_PATH must be an absolute path: $FISH_PATH" ;;
esac
case "$FISH_PATH" in
    *:*|*$'\n'*|*$'\r'*) die "INSTALL_LINUX_FISH_PATH must not contain ':', newlines or carriage returns" ;;
esac

select_sandbox_python() {
    SANDBOX_PYTHON="$(command -v python3)" || return 1
    if [ "${1:-}" != tomlkit ] || "$SANDBOX_PYTHON" -c 'import tomlkit' >/dev/null 2>&1; then
        return 0
    fi
    if [ -x /usr/bin/python3 ] && /usr/bin/python3 -c 'import tomlkit' >/dev/null 2>&1; then
        SANDBOX_PYTHON=/usr/bin/python3
        return 0
    fi
    return 1
}

show_help() {
    if $AGENTS; then
        cat <<'EOF'
install-linux --agents — full Linux dotfiles and AI agent setup

Usage: ./install-linux --agents [--aperture] [--skip-packages] [--skip-mise]
                                [--skip-mise-tools] [--skip-plugins] [--skip-shell]
                                [--force] [--dry-run] [--yes]

Links shared dotfiles, installs their packages and mise tools, and installs AI CLIs.
--aperture explicitly enables the private providers and MCP servers.
Fish becomes your login shell by default; --skip-shell leaves it unchanged.
The shared Fish configuration requires Fish 3.5 or newer, even with --skip-shell.
On Debian/Ubuntu, Fish 4.9.3 is installed from the checksum-verified official
release as /usr/local/bin/fish; Arch uses pacman Fish.
Keep an existing SSH session open until a new login works. The current shell is not replaced.
--force backs up conflicting config paths; --skip-mise-tools skips mise tool installation.
--skip-plugins skips Neovim, tmux and Herdr plugin setup; otherwise active
repository configs require usable executables and missing tools cause setup to fail.
--skip-packages requires existing Git and libatomic.so.1 for a new Hermes install.
Use ./install-linux --remote [options] to run this on another host over SSH.
--help shows this help.
EOF
        return
    fi
    if $SANDBOX_MISE; then
        cat <<'EOF'
install-linux --ai-sandbox --sandbox-mise — minimal Linux AI sandbox

Installs AI CLIs and an isolated Go/Rust mise profile without shared dotfile links.
Options: --aperture --skip-packages --skip-mise --skip-mise-tools --dry-run --yes
EOF
        return
    fi
    cat <<'EOF'
install-linux — provision a supported Linux machine with these dotfiles

Usage: ./install-linux [OPTIONS]

Supports distro families detected from /etc/os-release:
  • Debian/Ubuntu (apt-get)
  • Arch/Manjaro/EndeavourOS (pacman)

Runs, in order:
  1. baseline OS packages for the detected package manager
     (Debian/Ubuntu: official Fish 4.9.3 binary as /usr/local/bin/fish)
  2. common dotfile symlinks into ~/.config, keeping Herdr state dirs real
  3. mise installation, ~/.config/mise link, and global tool install
  4. Neovim, tmux and Herdr plugin setup
  5. optional AI/coding-agent tooling stack (with --ai-tools)

Options:
  --agents           Full setup: shared dotfiles, packages, mise tools, Fish login
                     shell and AI agent CLIs (see ./install-linux --agents --help)
  --remote           Prompt for an SSH user and host and run --agents there
                     (see ./install-linux --remote --help); works from macOS
  --skip-packages    Do not install baseline OS packages
  --skip-links       Do not create common ~/.config symlinks (mise link uses --skip-mise)
  --skip-mise        Do not install mise or run mise install
  --skip-mise-tools  Install/link mise, but do not run mise install
  --skip-plugins     Do not install Neovim, tmux or Herdr plugins (otherwise active
                     repository configs require usable tools)
  --skip-shell       With --agents, leave the login shell unchanged
  --ai-tools         Install ./ai-tools/install.sh after Linux setup (needs Git >= 2.45)
  --aperture         Opt in to Aperture providers and MCP (requires --agents or --ai-sandbox)
  --force            Replace existing config paths instead of leaving them alone
  --dry-run          Print what would run without changing anything
  --yes, -y          Do not prompt for confirmation
  --help, -h         Show this help

Advanced:
  --ai-sandbox       Minimal non-Codespaces sandbox: fish, Python, curl and AI CLIs,
                     without shared dotfile links
  --ai-sandbox --sandbox-mise
                     Minimal sandbox plus an isolated Go/Rust mise profile

Unsupported distro families and Raspberry Pi OS fail before package-manager changes.
EOF
}

os_release_path() {
    printf '%s\n' "${INSTALL_LINUX_OS_RELEASE:-/etc/os-release}"
}

os_release_value() {
    local release="$1" key="$2" line value
    line="$(grep -E "^${key}=" "$release" | tail -n 1 || true)"
    [ -n "$line" ] || return 0
    value="${line#*=}"
    case "$value" in
        \"*\") value="${value#\"}"; value="${value%\"}" ;;
        \'*\') value="${value#\'}"; value="${value%\'}" ;;
    esac
    printf '%s\n' "$value"
}

detect_distro_family() {
    local release id id_like ids pretty_lc
    local os_id os_id_like os_pretty
    release="$(os_release_path)"
    [ -r "$release" ] || die "Cannot read $release; install-linux needs /etc/os-release"

    os_id="$(os_release_value "$release" ID)"
    os_id_like="$(os_release_value "$release" ID_LIKE)"
    os_pretty="$(os_release_value "$release" PRETTY_NAME)"
    id="$(printf '%s' "$os_id" | tr '[:upper:]' '[:lower:]')"
    id_like="$(printf '%s' "$os_id_like" | tr '[:upper:]' '[:lower:]')"
    ids=" $id $id_like "
    DISTRO_PRETTY="${os_pretty:-$os_id}"
    pretty_lc="$(printf '%s' "$DISTRO_PRETTY" | tr '[:upper:]' '[:lower:]')"

    case "$ids $pretty_lc" in
        *' raspbian '*|*' raspberry pi os '*)
            die "Raspberry Pi OS detected (${DISTRO_PRETTY:-unknown}); use ./install-pi for Raspberry Pi provisioning."
            ;;
    esac

    case "$ids" in
        *' arch '*|*' manjaro '*|*' endeavouros '*) DISTRO_FAMILY="arch" ;;
        *' debian '*|*' ubuntu '*) DISTRO_FAMILY="debian" ;;
        *)
            die "Unsupported Linux distro family '$os_id' (ID_LIKE='${os_id_like:-}'). install-linux supports Arch, Ubuntu, and Debian families."
            ;;
    esac
}

setup_sudo() {
    if [ "$(id -u)" -eq 0 ]; then
        die "Do not run install-linux as root or with sudo; run it as your normal user so dotfiles are installed in your home directory. The installer uses sudo only for package-manager commands."
    fi
    have sudo || die "sudo is not installed. Install sudo, or install packages separately with --skip-packages and use --skip-shell to leave the login shell unchanged."
    SUDO="sudo"
    if sudo -n true 2>/dev/null; then
        ok "sudo available without a password prompt"
    else
        log "sudo needs your password for package installation."
        $DRY_RUN || sudo -v || die "Could not obtain sudo privileges"
    fi
}

as_root() {
    if $DRY_RUN; then
        log "${C_DIM}[dry-run] ${SUDO:+sudo }$*${C_RESET}"
        return 0
    fi
    if [ -n "$SUDO" ]; then
        sudo "$@"
    else
        "$@"
    fi
}

as_user() {
    if $DRY_RUN; then
        log "${C_DIM}[dry-run] $*${C_RESET}"
        return 0
    fi
    "$@"
}

preflight() {
    step "Preflight"
    [ "$(uname -s)" = "Linux" ] || die "install-linux targets Linux. On macOS use ./install-mac."
    if [ "$(id -u)" -eq 0 ]; then
        die "Do not run install-linux as root or with sudo; run it as your normal user so dotfiles are installed in your home directory. The installer uses sudo only for package-manager commands."
    fi
    [ -d "$DOTFILES_DIR/fish" ] || die "$DOTFILES_DIR does not look like the dotfiles repo (no fish/ directory)."
    detect_distro_family
    ok "OS: $DISTRO_PRETTY ($DISTRO_FAMILY family)"
    check_official_fish
    ok "Dotfiles: $DOTFILES_DIR"
    if $DRY_RUN; then
        ok "Dry run: no changes will be made"
    fi

    if ! $ASSUME_YES && ! $DRY_RUN && [ -t 0 ]; then
        printf '\nProceed? [Y/n] '
        local reply
        read -r reply
        case "$reply" in
            [nN]*) die "Aborted." ;;
        esac
    fi
}

check_official_fish() {
    # Debian-family package installs own $FISH_PATH; check it before any changes.
    [ "$DISTRO_FAMILY" = debian ] && $DO_PACKAGES || return 0
    local machine version=""
    machine="$(uname -m)"
    case "$machine" in
        x86_64) FISH_ARCH=x86_64; FISH_SHA256="$FISH_SHA256_X86_64" ;;
        aarch64|arm64) FISH_ARCH=aarch64; FISH_SHA256="$FISH_SHA256_AARCH64" ;;
        *) die "Official Fish $FISH_VERSION is published only for Linux x86_64 and aarch64; found '$machine'. Install Fish 3.5 or newer yourself and rerun with --skip-packages." ;;
    esac
    FISH_PRESENT=false
    FISH_REPLACE=false
    [ -e "$FISH_PATH" ] || [ -L "$FISH_PATH" ] || return 0
    # An exact pinned release is reused and a known managed binary is replaced;
    # anything else is preserved.
    if [ ! -L "$FISH_PATH" ] && [ -f "$FISH_PATH" ] && [ -x "$FISH_PATH" ]; then
        version="$("$FISH_PATH" --version 2>/dev/null </dev/null || true)"
    fi
    if [ "$version" = "fish, version $FISH_VERSION" ]; then
        FISH_PRESENT=true
    elif is_managed_fish "$FISH_PATH"; then
        FISH_REPLACE=true
        log "Existing $FISH_PATH is an earlier official Fish installed by this setup${version:+ ($version)}; it will be replaced with Fish $FISH_VERSION."
    else
        die "Existing $FISH_PATH is not a regular Fish $FISH_VERSION executable${version:+ ($version)}; preserving it. Move it aside to install the official Fish $FISH_VERSION, or rerun with --skip-packages to use it as is."
    fi
}

# Succeeds when PATH is a regular file whose SHA-256 is a known managed Fish.
is_managed_fish() {
    local path="$1" digest known
    [ ! -L "$path" ] && [ -f "$path" ] || return 1
    have sha256sum || return 1
    digest="$(sha256sum "$path" 2>/dev/null)" || return 1
    digest="${digest%% *}"
    for known in "${FISH_MANAGED_SHA256[@]}"; do
        [ "$digest" = "$known" ] && return 0
    done
    return 1
}

install_official_fish() (
    [ "$DISTRO_FAMILY" = debian ] || exit 0
    if $FISH_PRESENT; then
        skip "Official Fish $FISH_VERSION already installed at $FISH_PATH"
        exit 0
    fi
    local url="https://github.com/fish-shell/fish-shell/releases/download/$FISH_VERSION/fish-$FISH_VERSION-linux-$FISH_ARCH.tar.xz"
    local tool tmp archive digest names listing binary version dir staged
    if $DRY_RUN; then
        log "${C_DIM}[dry-run] Download $url, verify SHA-256 $FISH_SHA256 and install it as $FISH_PATH${C_RESET}"
        $FISH_REPLACE && log "${C_DIM}[dry-run] Replace the earlier managed Fish at $FISH_PATH${C_RESET}"
        exit 0
    fi
    for tool in curl sha256sum tar xz mktemp install; do
        have "$tool" || die "$tool is required to install the official Fish $FISH_VERSION release"
    done
    umask 077
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/dotfiles-fish.XXXXXX")" ||
        die "Cannot create a private temporary directory for the Fish download"
    trap 'rm -rf -- "$tmp"' EXIT
    archive="$tmp/fish.tar.xz"
    curl -fsSL --proto '=https' --tlsv1.2 --output "$archive" "$url" ||
        die "Could not download Fish $FISH_VERSION from $url"
    digest="$(sha256sum "$archive")" || die "Could not hash the Fish $FISH_VERSION release"
    [ "${digest%% *}" = "$FISH_SHA256" ] ||
        die "Fish $FISH_VERSION release checksum mismatch; refusing to install"
    names="$(tar -tJf "$archive")" || die "Cannot read the Fish $FISH_VERSION release archive"
    listing="$(tar -tvJf "$archive")" || die "Cannot read the Fish $FISH_VERSION release archive"
    # The release contains exactly one regular file named fish.
    if [ "$names" != fish ] || [[ "$listing" == *$'\n'* ]] || [ "${listing:0:1}" != - ]; then
        die "Unexpected Fish $FISH_VERSION release archive contents; refusing to install"
    fi
    mkdir "$tmp/extract"
    tar -xJf "$archive" -C "$tmp/extract" fish || die "Cannot extract the Fish $FISH_VERSION release"
    binary="$tmp/extract/fish"
    [ -f "$binary" ] && [ ! -L "$binary" ] ||
        die "Unexpected Fish $FISH_VERSION release archive contents; refusing to install"
    chmod 0755 "$binary"
    version="$(env -i HOME="$tmp" PATH=/usr/bin:/bin "$binary" --version 2>/dev/null </dev/null || true)"
    [ "$version" = "fish, version $FISH_VERSION" ] ||
        die "Downloaded Fish reports '${version:-nothing}', expected $FISH_VERSION; refusing to install"

    dir="$(dirname "$FISH_PATH")"
    staged="$dir/.fish.dotfiles-new.$$"
    [ -d "$dir" ] || as_root mkdir -p -m 0755 "$dir" || die "Cannot create $dir"
    as_root install -m 0755 "$binary" "$staged" || die "Could not stage Fish $FISH_VERSION in $dir"
    # Preserve anything that appeared or changed since preflight instead of
    # replacing it; only a still-managed earlier Fish is replaced.
    if [ -e "$FISH_PATH" ] || [ -L "$FISH_PATH" ]; then
        if ! $FISH_REPLACE || ! is_managed_fish "$FISH_PATH"; then
            as_root rm -f -- "$staged"
            die "$FISH_PATH appeared or changed during setup; preserving it. Rerun setup to check it."
        fi
    fi
    if ! as_root mv -f -- "$staged" "$FISH_PATH"; then
        as_root rm -f -- "$staged"
        die "Could not install Fish $FISH_VERSION as $FISH_PATH"
    fi
    [ "$("$FISH_PATH" --version 2>/dev/null </dev/null || true)" = "fish, version $FISH_VERSION" ] ||
        die "Installed Fish at $FISH_PATH is not usable"
    ok "Installed official Fish $FISH_VERSION at $FISH_PATH"
)

selected_fish() {
    # On Debian-family hosts prefer the managed path over any leftover apt Fish.
    if [ "$DISTRO_FAMILY" = debian ] && { [ -e "$FISH_PATH" ] || [ -L "$FISH_PATH" ]; }; then
        printf '%s\n' "$FISH_PATH"
    elif [ "$DISTRO_FAMILY" != debian ] || ! $DO_PACKAGES; then
        command -v fish || true
    fi
}

install_packages() {
    $DO_PACKAGES || { skip "Skipping baseline packages (--skip-packages)"; return; }
    step "Installing baseline packages"
    [ -n "$SUDO" ] || setup_sudo

    local -a toml_package=() sandbox_package=()
    $AI_SANDBOX && sandbox_package=(libatomic1)
    if $AI_SANDBOX && $APERTURE; then
        case "$DISTRO_FAMILY" in
            debian) toml_package=(python3-tomlkit ruby ruby-psych) ;;
            arch) toml_package=(python-tomlkit ruby) ;;
        esac
    fi
    case "$DISTRO_FAMILY" in
        debian)
            have apt-get || die "apt-get not found for Debian/Ubuntu family install"
            as_root env DEBIAN_FRONTEND=noninteractive apt-get update
            if $AI_SANDBOX && ! $FULL_SETUP; then
                if $SANDBOX_MISE; then
                    as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl xz-utils python3 git build-essential libatomic1 "${toml_package[@]}"
                else
                    as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl xz-utils python3 git libatomic1 "${toml_package[@]}"
                fi
            else
                as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${DEBIAN_PACKAGES[@]}" "${toml_package[@]}" "${sandbox_package[@]}"
            fi
            ok "Installed Debian/Ubuntu baseline packages"
            install_official_fish
            ;;
        arch)
            have pacman || die "pacman not found for Arch family install"
            if $AI_SANDBOX && ! $FULL_SETUP; then
                if $SANDBOX_MISE; then
                    as_root pacman -Syu --needed --noconfirm ca-certificates curl fish python git base-devel gcc-libs "${toml_package[@]}"
                else
                    as_root pacman -Syu --needed --noconfirm ca-certificates curl fish python git gcc-libs "${toml_package[@]}"
                fi
            else
                as_root pacman -Syu --needed --noconfirm "${ARCH_PACKAGES[@]}" "${toml_package[@]}"
            fi
            ok "Installed Arch baseline packages"
            ;;
    esac
    # The minimal sandbox installs no terminfo packages.
    if ! $AI_SANDBOX || $FULL_SETUP; then
        install_ghostty_terminfo_alias
    fi
}

install_ghostty_terminfo_alias() {
    if $DRY_RUN; then
        if infocmp xterm-ghostty >/dev/null 2>&1; then
            skip "Ghostty terminfo (xterm-ghostty) already installed"
        else
            log "${C_DIM}[dry-run] Alias xterm-ghostty to ncurses' ghostty terminfo in $GHOSTTY_TERMINFO_DIR if packages provide only ghostty${C_RESET}"
        fi
        return 0
    fi
    ensure_ghostty_terminfo_alias as_root
    case "$GHOSTTY_TERMINFO_STATUS" in
        present) skip "Ghostty terminfo (xterm-ghostty) already installed" ;;
        aliased) ok "Added xterm-ghostty terminfo alias of ncurses' ghostty in $GHOSTTY_TERMINFO_DIR" ;;
        failed) warn "Could not add the xterm-ghostty terminfo alias in $GHOSTTY_TERMINFO_DIR; from your local Ghostty client run: infocmp -x xterm-ghostty | ssh THIS-HOST -- tic -x -" ;;
        *) warn "No Ghostty terminfo on this host; from your local Ghostty client run: infocmp -x xterm-ghostty | ssh THIS-HOST -- tic -x -" ;;
    esac
}

bootstrap_full_python() {
    $DO_PACKAGES || die "python3 is required to preflight existing Fish configuration; install python3 or rerun without --skip-packages."
    step "Bootstrapping Python for configuration preflights"
    [ -n "$SUDO" ] || setup_sudo
    case "$DISTRO_FAMILY" in
        debian)
            have apt-get || die "apt-get not found for Debian/Ubuntu family install"
            as_root env DEBIAN_FRONTEND=noninteractive apt-get update
            as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3
            ;;
        arch)
            have pacman || die "pacman not found for Arch family install"
            as_root pacman -Syu --needed --noconfirm python
            ;;
    esac
    if ! $DRY_RUN; then
        hash -r
        have python3 || die "Python bootstrap did not provide python3; install it and retry."
    fi
}

backup_path_for() {
    local target="$1" backup suffix
    backup="$target.backup"
    suffix=1
    while [ -e "$backup" ] || [ -L "$backup" ]; do
        backup="$target.backup.$suffix"
        suffix=$((suffix + 1))
    done
    printf '%s\n' "$backup"
}

ensure_real_dir() {
    local dir="$1" backup
    if [ -d "$dir" ] && [ ! -L "$dir" ]; then
        skip "Real directory present: ${dir/#$HOME/\~}"
        return 0
    fi
    if [ -e "$dir" ] || [ -L "$dir" ]; then
        backup="$(backup_path_for "$dir")"
        as_user mv "$dir" "$backup"
        warn "Moved existing ${dir/#$HOME/\~} aside -> ${backup/#$HOME/\~}"
    fi
    as_user mkdir -p "$dir"
    ok "Created real directory: ${dir/#$HOME/\~}"
}

resolved_path() {
    local path="$1" dir base
    [ -e "$path" ] || [ -L "$path" ] || return 1
    dir="$(dirname "$path")"
    base="$(basename "$path")"
    (cd -P "$dir" && printf '%s/%s\n' "$(pwd -P)" "$base")
}

selected_command_path() {
    local path="$1"
    [[ "$path" == */* ]] || return 1
    [ -f "$path" ] && [ -x "$path" ] || return 1
    if [[ "$path" != /* ]]; then
        [[ "${PWD:-}" == /* ]] && [ "$PWD" -ef . ] || return 1
        path="${PWD%/}/$path"
    fi
    printf '%s\n' "$path"
}

mise_config_points_to_repo() {
    local active_config="$HOME/.config/mise/config.toml" repo_config="$DOTFILES_DIR/mise/config.toml"
    local active_resolved repo_resolved
    active_resolved="$(resolved_path "$active_config")" || return 1
    repo_resolved="$(resolved_path "$repo_config")" || return 1
    [ "$active_resolved" = "$repo_resolved" ]
}

# mise's data directory as setup's mise commands see it. full_mise_command
# clears MISE_* (including MISE_DATA_DIR) but keeps XDG_DATA_HOME; other runs
# inherit the caller's environment.
mise_data_dir() {
    local xdg_data="${XDG_DATA_HOME:-$HOME/.local/share}"
    if $FULL_SETUP; then
        printf '%s/mise\n' "$xdg_data"
    else
        printf '%s\n' "${MISE_DATA_DIR:-$xdg_data/mise}"
    fi
}

# Put ~/.local/bin and mise's shims on PATH. The shims directory defaults to
# the one setup's mise commands use (see mise_data_dir).
add_mise_paths_to_path() {
    local bin_dir="$HOME/.local/bin" shims="${1:-$(mise_data_dir)/shims}"
    case ":$PATH:" in
        *":$bin_dir:"*) ;;
        *) export PATH="$bin_dir:$PATH" ;;
    esac
    case ":$PATH:" in
        *":$shims:"*) ;;
        *) export PATH="$shims:$PATH" ;;
    esac
}

link_config() {
    local rel="$1" target="$2" src backup
    src="$DOTFILES_DIR/$rel"
    [ -e "$src" ] || { warn "Missing in repo, not linked: $rel"; return; }
    if $DRY_RUN && $FULL_SETUP && $MIGRATE_FISH && [ "$rel" = fish ]; then
        log "[dry-run] Link $target -> $src after backing up the existing Fish configuration"
        return
    fi

    if [ -L "$target" ] && [ "$(readlink "$target")" = "$src" ]; then
        skip "Already linked: ${target/#$HOME/\~}"
        return
    fi

    if [ "$rel" = mise ] && ! $DRY_RUN; then
        if $FORCE || { [ ! -e "$target" ] && [ ! -L "$target" ]; }; then
            check_mise_config "$src/config.toml" "$3"
        fi
    fi
    if [ -e "$target" ] || [ -L "$target" ]; then
        if ! $FORCE; then
            warn "Leaving existing ${target/#$HOME/\~} in place (use --force to replace)"
            return
        fi
        backup="$(backup_path_for "$target")"
        as_user mv "$target" "$backup"
        warn "Moved existing ${target/#$HOME/\~} aside -> ${backup/#$HOME/\~}"
    fi

    as_user mkdir -p "$(dirname "$target")"
    as_user ln -sfn "$src" "$target"
    ok "Linked ${target/#$HOME/\~} -> $rel"
}

link_configs() (
    $DO_LINKS || { skip "Skipping symlinks (--skip-links)"; return; }
    # Keep new linking directories private and usable regardless of the caller's umask.
    umask 077
    step "Linking common dotfiles"

    as_user mkdir -p "$HOME/.config" "$HOME/.local/bin"
    link_config gitconfig "$HOME/.gitconfig"
    link_config gitignore_local "$HOME/.gitignore_local"
    link_config vale.ini "$HOME/.vale.ini"
    link_config fish "$HOME/.config/fish"
    link_config nvim "$HOME/.config/nvim"
    link_config tmux "$HOME/.config/tmux"
    link_config starship.toml "$HOME/.config/starship.toml"
    link_config atuin "$HOME/.config/atuin"
    link_config bat "$HOME/.config/bat"
    link_config bottom "$HOME/.config/bottom"
    link_config btop "$HOME/.config/btop"
    link_config delta "$HOME/.config/delta"
    link_config eza "$HOME/.config/eza"
    link_config fastfetch "$HOME/.config/fastfetch"
    link_config yazi "$HOME/.config/yazi"
    link_config zellij "$HOME/.config/zellij"
    link_config tmuxinator "$HOME/.config/tmuxinator"
    link_config gitmux.conf "$HOME/.config/gitmux.conf"
    link_config prettierrc.json "$HOME/.config/prettierrc.json"
    link_config gh/config.yml "$HOME/.config/gh/config.yml"
    link_config gh-dash/config.yml "$HOME/.config/gh-dash/config.yml"

    # Herdr writes sockets, logs, session state and plugins under ~/.config/herdr,
    # so keep that directory real and link only the repo-owned config pieces.
    ensure_real_dir "$HOME/.config/herdr"
    link_config herdr/config.toml "$HOME/.config/herdr/config.toml"
    link_config herdr/scripts "$HOME/.config/herdr/scripts"

    # Desktop Herdr App is separate from the TUI; own only its settings file.
    link_herdr_app_settings "$DOTFILES_DIR" "$FORCE" as_user
)

full_mise_command() (
    local name
    local -a clean_env=(env)
    while IFS= read -r name; do
        case "$name" in
            MISE_OFFLINE|MISE_TOKEN|MISE_*_TOKEN|MISE_*_API_KEY|MISE_*_CREDENTIAL_COMMAND) ;;
            MISE_*) clean_env+=(-u "$name") ;;
        esac
    done < <(compgen -e)
    clean_env+=("XDG_CONFIG_HOME=$HOME/.config"
        "MISE_CONFIG_DIR=$HOME/.config/mise" "MISE_GLOBAL_CONFIG_FILE=$HOME/.config/mise/config.toml")
    cd -- "$HOME" || die "Cannot enter HOME for mise: $HOME"
    as_user "${clean_env[@]}" "$@"
)

cleanup_workstation_build_tmpdir() {
    local status="$1"
    rm -rf -- "$WORKSTATION_BUILD_TMPDIR" ||
        warn "Could not remove temporary build directory: $WORKSTATION_BUILD_TMPDIR" || true
    exit "$status"
}

workstation_build_signal() {
    if $WORKSTATION_BUILD_TMPDIR_READY; then
        exit "$1"
    fi
    [ "$WORKSTATION_PENDING_SIGNAL" -ne 0 ] || WORKSTATION_PENDING_SIGNAL="$1"
}

setup_workstation_build_tmpdir() {
    WORKSTATION_BUILD_TMPDIR_READY=false
    WORKSTATION_PENDING_SIGNAL=0
    # Record signals until mktemp's result is assigned and cleanup is installed.
    trap 'workstation_build_signal 129' HUP
    trap 'workstation_build_signal 130' INT
    trap 'workstation_build_signal 143' TERM
    WORKSTATION_BUILD_TMPDIR="$(
        # A process-group signal must not kill mktemp before it reports its path.
        trap '' HUP INT TERM
        umask 077
        mktemp -d "$HOME/.dotfiles-build.XXXXXXXXXX"
    )" ||
        { [ "$WORKSTATION_PENDING_SIGNAL" -eq 0 ] || exit "$WORKSTATION_PENDING_SIGNAL"
          die "Cannot create a private build temporary directory under $HOME"; }
    trap 'cleanup_workstation_build_tmpdir "$?"' EXIT
    export TMPDIR="$WORKSTATION_BUILD_TMPDIR"
    WORKSTATION_BUILD_TMPDIR_READY=true
    [ "$WORKSTATION_PENDING_SIGNAL" -eq 0 ] || exit "$WORKSTATION_PENDING_SIGNAL"
}

run_with_workstation_build_tmpdir() {
    local status
    local -a temporary_signal_traps=()
    # Wait for the scoped cleanup before exiting when only this shell is signaled.
    if [ -z "$(trap -p HUP)" ]; then
        trap 'exit 129' HUP
        temporary_signal_traps+=(HUP)
    fi
    if [ -z "$(trap -p INT)" ]; then
        trap 'exit 130' INT
        temporary_signal_traps+=(INT)
    fi
    if [ -z "$(trap -p TERM)" ]; then
        trap 'exit 143' TERM
        temporary_signal_traps+=(TERM)
    fi
    (setup_workstation_build_tmpdir; run_installation)
    status=$?
    if [ "${#temporary_signal_traps[@]}" -gt 0 ]; then
        trap - "${temporary_signal_traps[@]}"
    fi
    return "$status"
}

check_mise_config() {
    if $FULL_SETUP; then
        full_mise_command bash "$DOTFILES_DIR/mise/check-config.sh" "$@"
    else
        as_user bash "$DOTFILES_DIR/mise/check-config.sh" "$@"
    fi
}

probe_mise_version() (
    # Only REAL_MISE is passed through for wrappers that select a real binary.
    # Paths beneath /dev/null cannot contain config or leave state on disk.
    probe_env=(
        "HOME=$HOME" "PATH=$PATH"
        XDG_CONFIG_HOME=/dev/null/config XDG_DATA_HOME=/dev/null/data
        XDG_CACHE_HOME=/dev/null/cache XDG_STATE_HOME=/dev/null/state
        MISE_CONFIG_DIR=/dev/null/mise MISE_GLOBAL_CONFIG_FILE=/dev/null/config.toml
        MISE_SYSTEM_CONFIG_DIR=/dev/null/system MISE_SYSTEM_CONFIG_FILE=/dev/null/system.toml
        "MISE_CEILING_PATHS=$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false
    )
    if [[ ${REAL_MISE+x} ]]; then
        probe_env+=("REAL_MISE=$REAL_MISE")
    fi
    # Expand HOME and the executable only inside the clean shell.
    # shellcheck disable=SC2016
    /usr/bin/env -i "${probe_env[@]}" /bin/bash --noprofile --norc -c \
        'cd -- "$HOME" && exec "$1" --version' probe "$1" >/dev/null 2>&1
)

select_existing_mise() {
    local local_mise="$HOME/.local/bin/mise"
    mise_bin=""
    if $FULL_SETUP && { [ -e "$local_mise" ] || [ -L "$local_mise" ]; }; then
        mise_bin="$local_mise"
    elif have mise; then
        mise_bin="$(selected_command_path "$(command -v mise)")" ||
            die "Selected mise command is not a usable path; inspect PATH and retry."
    elif [ -e "$local_mise" ] || [ -L "$local_mise" ]; then
        mise_bin="$local_mise"
    fi
}

prepare_mise() {
    local local_mise="$HOME/.local/bin/mise"
    select_existing_mise
    if [ -z "$mise_bin" ]; then
        have curl || $DRY_RUN || die "curl is required to install mise; install packages first or provide mise on PATH"
        if $FULL_SETUP; then
            (
                umask 077
                as_user mkdir -p "$HOME/.local/bin" &&
                    full_mise_command bash -o pipefail -c 'curl -fsSL https://mise.run | sh'
            ) ||
                die "mise installer failed; check the network and retry"
        else
            as_user bash -o pipefail -c 'curl -fsSL https://mise.run | sh'
        fi
        add_mise_paths_to_path
        if $FULL_SETUP && { [ -e "$local_mise" ] || [ -L "$local_mise" ]; }; then
            mise_bin="$local_mise"
        elif have mise; then
            mise_bin="$(selected_command_path "$(command -v mise)")" ||
                die "Selected mise command is not a usable path; inspect PATH and retry."
        elif ! $DRY_RUN; then
            die "mise install failed; check ~/.local/bin/mise and retry"
        fi
    fi
}

preflight_full_mise() {
    local phase="$1" mise_bin="" target="$HOME/.config/mise"
    $FULL_SETUP && $DO_MISE || return 0
    if $DRY_RUN; then
        [ "$phase" != before ] || warn "mise compatibility and persisted ignore checks cannot run in this dry run; they will be checked before adoption."
        return 0
    fi
    # A separate, retained config with tools skipped is not being adopted or used.
    if ! $DO_MISE_TOOLS && ! $FORCE && { [ -e "$target" ] || [ -L "$target" ]; } &&
        ! mise_config_points_to_repo; then
        return 0
    fi
    if [ "$phase" = before ]; then
        have python3 || return 0
        select_existing_mise
        [ -n "$mise_bin" ] || return 0
    else
        prepare_mise
    fi
    if [ ! -f "$mise_bin" ] || [ ! -x "$mise_bin" ]; then
        die "Existing mise at $mise_bin is not usable; preserving it. Inspect or move it before retrying."
    fi
    if ! check_mise_config "$DOTFILES_DIR/mise/config.toml" "$mise_bin"; then
        probe_mise_version "$mise_bin" ||
            die "Existing mise at $mise_bin is not usable; preserving it. Inspect or move it before retrying."
        return 1
    fi
}

install_mise() {
    $DO_MISE || { skip "Skipping mise (--skip-mise)"; return; }
    local mise_bin="" local_mise="$HOME/.local/bin/mise"
    step "Installing mise"
    prepare_mise

    if [ -n "$mise_bin" ]; then
        if [ ! -f "$mise_bin" ] || [ ! -x "$mise_bin" ]; then
            die "Existing mise at $mise_bin is not usable; preserving it. Inspect or move it before retrying."
        fi
        if ! $DRY_RUN && ! probe_mise_version "$mise_bin"; then
            die "Existing mise at $mise_bin is not usable; preserving it. Inspect or move it before retrying."
        fi
        ok "Using mise at $mise_bin"
    else
        mise_bin="$local_mise"
    fi

    link_config mise "$HOME/.config/mise" "$mise_bin"
    if ! $DRY_RUN && ! mise_config_points_to_repo; then
        if $DO_MISE_TOOLS; then
            die "\$HOME/.config/mise/config.toml is not this repo's mise/config.toml. Re-run with --force to replace \$HOME/.config/mise, or use --skip-mise-tools to leave your existing mise config active."
        fi
        warn "\$HOME/.config/mise/config.toml is not this repo's mise/config.toml; repo tools are not active globally."
    fi

    $DO_MISE_TOOLS || { skip "Skipping mise tools (--skip-mise-tools)"; return; }
    log "Running mise install from ~/.config/mise/config.toml"
    if $FULL_SETUP; then
        full_mise_command "$mise_bin" trust "$DOTFILES_DIR/mise/config.toml" ||
            die "mise could not trust the repo config: $DOTFILES_DIR/mise/config.toml"
        full_mise_command "$mise_bin" install -C "$HOME" ||
            die "mise tool installation failed using $HOME/.config/mise/config.toml"
    else
        as_user "$mise_bin" trust "$DOTFILES_DIR/mise/config.toml"
        as_user "$mise_bin" install -C "$HOME"
    fi
    add_mise_paths_to_path
    ok "mise tools installed"
}

install_workstation_plugins() (
    $DO_PLUGINS || { skip "Skipping workstation plugins (--skip-plugins)"; return; }
    step "Installing workstation plugins"
    if $DRY_RUN; then
        log "[dry-run] If the repository Neovim config is active, would install plugins via $LINUX_DIR/nvim-plugins.sh"
        log "[dry-run] If the repository tmux config is active and compatible, would install plugins via $LINUX_DIR/tmux-plugins.sh"
        log "[dry-run] If the repository Herdr config is active, would install plugins via $LINUX_DIR/herdr-plugins.sh"
        log "[dry-run] Plugin prerequisites will be checked during setup."
        return
    fi

    # A missing mise-managed tool must not install itself through a shim.
    export MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false MISE_EXEC_AUTO_INSTALL=false
    # Shims and the helpers' mise must use the data directory setup installed into.
    MISE_DATA_DIR="$(mise_data_dir)"
    export MISE_DATA_DIR
    add_mise_paths_to_path
    local active_nvim="${XDG_CONFIG_HOME:-$HOME/.config}/${NVIM_APPNAME:-nvim}"
    local nvim_bin="" nvim_helper="$LINUX_DIR/nvim-plugins.sh" status
    if [ ! -d "$active_nvim" ] || [ ! "$active_nvim" -ef "$DOTFILES_DIR/nvim" ]; then
        skip "Skipping Neovim plugins: active config is not the repository config: $active_nvim"
    else
        if ! nvim_bin="$(command -v nvim)" || ! selected_command_path "$nvim_bin" >/dev/null ||
            ! "$nvim_bin" --version </dev/null >/dev/null 2>&1; then
            die "Neovim plugin setup requires a usable nvim executable for the active repository config; install it or use --skip-plugins."
        fi
        [ -f "$nvim_helper" ] && [ -x "$nvim_helper" ] ||
            die "Neovim plugin helper is missing or not executable: $nvim_helper"
        if "$nvim_helper"; then
            :
        else
            status=$?
            warn "Neovim plugin setup failed (exit $status)."
            return "$status"
        fi
    fi

    if [ ! -f "$DOTFILES_DIR/tmux/tmux.conf" ]; then
        skip "Skipping tmux plugins: repository tmux config is unavailable"
    else
        [ -f "$LINUX_DIR/tmux-plugins.sh" ] && [ -x "$LINUX_DIR/tmux-plugins.sh" ] ||
            die "Tmux plugin helper is missing or not executable: $LINUX_DIR/tmux-plugins.sh"
        if "$LINUX_DIR/tmux-plugins.sh"; then
            :
        else
            status=$?
            warn "Tmux plugin setup failed (exit $status)."
            return "$status"
        fi
    fi

    if [ ! -f "$DOTFILES_DIR/herdr/config.toml" ]; then
        skip "Skipping Herdr plugins: repository Herdr config is unavailable"
    else
        [ -f "$LINUX_DIR/herdr-plugins.sh" ] && [ -x "$LINUX_DIR/herdr-plugins.sh" ] ||
            die "Herdr plugin helper is missing or not executable: $LINUX_DIR/herdr-plugins.sh"
        if "$LINUX_DIR/herdr-plugins.sh"; then
            :
        else
            status=$?
            warn "Herdr plugin setup failed (exit $status)."
            return "$status"
        fi
    fi
)

install_ai_tools() {
    $DO_AI_TOOLS || return 0
    step "Installing AI/coding-agent tools"

    local installer="$DOTFILES_DIR/ai-tools/install.sh"
    [ -x "$installer" ] || die "AI tools installer not executable: $installer"
    local skip_aperture=0
    if ! $DO_MISE || ! $DO_MISE_TOOLS; then skip_aperture=1; fi
    as_user env "DOTFILES_AI_TOOLS_SKIP_APERTURE=$skip_aperture" "$installer"
}

check_hermes_preflight() {
    local executable phase="${1:-after}" defer=false
    if [ -e "$HOME/.local/bin/hermes" ] || [ -L "$HOME/.local/bin/hermes" ]; then
        executable="$HOME/.local/bin/hermes"
    elif have hermes; then
        executable="$(command -v hermes)"
    else
        if $DO_PACKAGES && { [ "$phase" = before ] || $DRY_RUN; }; then
            defer=true
        fi
        if [ -n "$SANDBOX_PYTHON" ]; then
            local -a args=(--check-hermes-install)
            $defer && args+=(--defer-hermes-dependencies)
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" "${args[@]}"
        else
            warn "python3 is not installed; Hermes installation paths will be checked before CLI installation."
        fi
        if ! have git || ! git --version >/dev/null 2>&1; then
            if $defer; then
                warn "Git is unavailable; Hermes dependency checks are deferred until after package installation."
            else
                die "Hermes requires usable Git; install it or rerun without --skip-packages."
            fi
        fi
        return
    fi
    if [ -n "$SANDBOX_PYTHON" ]; then
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --check-hermes-home
    fi
    if $DRY_RUN; then
        warn "Existing Hermes at $executable was not version-checked in this dry run; it will be verified before use."
        return
    fi
    if [ -n "$SANDBOX_PYTHON" ]; then
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --probe-hermes "$executable" >/dev/null ||
            die "Existing Hermes at $executable cannot be safely verified; preserving it."
    else
        warn "python3 is not installed; Hermes will be inspected before CLI installation."
    fi
}

check_codex_preflight() {
    if [ -e "$HOME/.local/bin/codex" ] || [ -L "$HOME/.local/bin/codex" ]; then
        if [ ! -x "$HOME/.local/bin/codex" ] ||
            ! "$HOME/.local/bin/codex" --version >/dev/null 2>&1; then
            die "Existing ~/.local/bin/codex is not usable; preserving it. Resolve the conflict before installing."
        fi
    elif have codex; then
        codex --version >/dev/null 2>&1 ||
            die "Existing Codex on PATH is not usable; preserving it. Resolve the conflict before installing."
    elif [ -n "$SANDBOX_PYTHON" ]; then
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --check-codex-install
    elif $DRY_RUN; then
        warn "python3 is not installed; Codex installation path checks cannot run in this dry run."
    else
        warn "python3 is not installed; Codex installation paths will be checked after package installation."
    fi
}

check_opencode_preflight() {
    local executable version
    if [ -e "$HOME/.local/bin/opencode" ] || [ -L "$HOME/.local/bin/opencode" ]; then
        executable="$HOME/.local/bin/opencode"
    elif have opencode; then
        executable="$(command -v opencode)"
    else
        case "$(uname -m)" in
            x86_64|aarch64) ;;
            *) die "OpenCode requires Linux x86_64 or aarch64" ;;
        esac
        if [ -n "$SANDBOX_PYTHON" ]; then
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --check-opencode-install
        else
            case "$HOME" in /*) ;; *) die "HOME must be absolute";; esac
            case "/$HOME/" in */../*) die "HOME cannot contain parent-directory components";; esac
            local path="$HOME/.local/bin"
            while [ -n "$path" ]; do
                [ ! -L "$path" ] || die "Refusing symlink in OpenCode installation path: $path"
                if [ -e "$path" ] && [ ! -d "$path" ]; then
                    die "Expected a directory: $path"
                fi
                path="${path%/*}"
            done
        fi
        return
    fi
    if [ ! -x "$executable" ] || ! version="$("$executable" --version 2>/dev/null)" ||
        [ "$version" != "$OPENCODE_VERSION" ]; then
        die "Existing OpenCode at $executable is unusable or incompatible; expected $OPENCODE_VERSION. Preserving it; resolve the conflict before installing."
    fi
}

check_pi_preflight() {
    local executable version major minor
    if [ -e "$HOME/.local/bin/pi" ] || [ -L "$HOME/.local/bin/pi" ]; then
        executable="$HOME/.local/bin/pi"
    elif have pi; then
        executable="$(command -v pi)"
    else
        case "$(uname -m)" in
            x86_64|aarch64) ;;
            *) die "Pi requires Linux x86_64 or aarch64" ;;
        esac
        if [ -n "$SANDBOX_PYTHON" ]; then
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --check-pi-install
        else
            warn "python3 is not installed; Pi installation paths will be checked before CLI installation."
        fi
        return
    fi
    if [ -z "$SANDBOX_PYTHON" ]; then
        warn "python3 is not installed; Pi will be inspected before CLI installation."
        return
    fi
    if ! version="$("$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --probe-pi "$executable")"; then
        die "Existing Pi at $executable cannot be safely verified; preserving it. Resolve the conflict before installing."
    fi
    if $APERTURE; then
        if [[ ! "$version" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]]; then
            die "Cannot verify Pi version at $executable for Aperture; Pi 1.7.0 or newer is required. Existing installation preserved."
        fi
        major=$((10#${BASH_REMATCH[1]}))
        minor=$((10#${BASH_REMATCH[2]}))
        if (( major < 1 || (major == 1 && minor < 7) )); then
            die "Pi 1.7.0 or newer is required for Aperture; existing Pi at $executable is preserved."
        fi
    fi
}

check_claude_preflight() {
    local executable
    if [ -f "$HOME/.local/bin/claude" ] && [ -x "$HOME/.local/bin/claude" ]; then
        return
    fi
    if [ -e "$HOME/.local/bin/claude" ] || [ -L "$HOME/.local/bin/claude" ]; then
        executable="$HOME/.local/bin/claude"
    elif have claude; then
        executable="$(command -v claude)"
    else
        case "$(uname -m)" in
            x86_64|aarch64) ;;
            *) die "Claude Code requires Linux x86_64 or aarch64" ;;
        esac
        if [ -n "$SANDBOX_PYTHON" ]; then
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --check-claude-install
        else
            warn "python3 is not installed; Claude Code installation paths will be checked before CLI installation."
        fi
        return
    fi
    if [ -z "$SANDBOX_PYTHON" ]; then
        warn "python3 is not installed; Claude Code will be inspected before CLI installation."
        return
    fi
    if ! "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --probe-claude "$executable" >/dev/null; then
        die "Existing Claude Code at $executable cannot be safely verified; preserving it. Resolve the conflict before installing."
    fi
}

check_kilo_preflight() {
    local executable
    if [ -e "$HOME/.local/bin/kilo" ] || [ -L "$HOME/.local/bin/kilo" ]; then
        executable="$HOME/.local/bin/kilo"
    elif have kilo; then
        executable="$(command -v kilo)"
    else
        case "$(uname -m)" in
            x86_64|aarch64) ;;
            *) die "Kilo requires Linux x86_64 or aarch64" ;;
        esac
        if [ -n "$SANDBOX_PYTHON" ]; then
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --check-kilo-install
        else
            warn "python3 is not installed; Kilo installation paths will be checked before CLI installation."
        fi
        return
    fi
    if [ -z "$SANDBOX_PYTHON" ]; then
        warn "python3 is not installed; Kilo will be inspected before CLI installation."
        return
    fi
    if $FULL_SETUP && $DRY_RUN; then
        warn "Existing Kilo at $executable was not version-checked in this dry run; it will be verified before use."
        return
    fi
    if ! "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --probe-kilo "$executable" >/dev/null; then
        die "Existing Kilo at $executable cannot be safely verified; preserving it. Resolve the conflict before installing."
    fi
}

install_sandbox() {
    step "Installing Copilot CLI ($COPILOT_VERSION)"
    if [ -e "$HOME/.local/bin/copilot" ] || [ -L "$HOME/.local/bin/copilot" ]; then
        if [ -x "$HOME/.local/bin/copilot" ] &&
            "$HOME/.local/bin/copilot" --version >/dev/null 2>&1; then
            skip "Using existing Copilot CLI in ~/.local/bin"
        else
            die "Existing ~/.local/bin/copilot is not usable; preserving it. Resolve the conflict before installing."
        fi
    elif have copilot && copilot --version >/dev/null 2>&1; then
        skip "Using Copilot CLI from PATH ($(command -v copilot))"
    else
        if ! $DRY_RUN; then
            have curl || die "curl is required for the Copilot CLI installer"
        fi
        # The inner shell expands the version and user home, not this shell.
        # shellcheck disable=SC2016
        as_user bash -o pipefail -c 'curl -fsSL https://gh.io/copilot-install | VERSION="$1" PREFIX="$HOME/.local" bash' _ "$COPILOT_VERSION"
        if ! $DRY_RUN; then
            [ -x "$HOME/.local/bin/copilot" ] || die "Copilot CLI installer did not create ~/.local/bin/copilot"
            "$HOME/.local/bin/copilot" --version >/dev/null 2>&1 ||
                die "Installed Copilot CLI is not usable"
        fi
    fi
    step "Installing Codex CLI"
    if [ -e "$HOME/.local/bin/codex" ] || [ -L "$HOME/.local/bin/codex" ]; then
        if [ -x "$HOME/.local/bin/codex" ] &&
            "$HOME/.local/bin/codex" --version >/dev/null 2>&1; then
            skip "Using existing Codex CLI in ~/.local/bin"
        else
            die "Existing ~/.local/bin/codex is not usable; preserving it. Resolve the conflict before installing."
        fi
    elif have codex && codex --version >/dev/null 2>&1; then
        skip "Using Codex CLI from PATH ($(command -v codex))"
    else
        check_codex_preflight
        if $DRY_RUN; then
            log "[dry-run] Download and verify the pinned Codex installer; install in an isolated directory"
        else
            have curl || die "curl is required for the Codex CLI installer"
            have sha256sum || die "sha256sum is required to verify the Codex CLI installer"
            local installer digest codex_home standalone private_bin
            installer="$(curl -fsSL "$CODEX_INSTALLER_URL")"
            digest="$(printf '%s\n' "$installer" | sha256sum)"
            [ "${digest%% *}" = "$CODEX_INSTALLER_SHA256" ] ||
                die "Codex CLI installer checksum mismatch; refusing to execute it"
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --reserve-codex-install
            codex_home="${CODEX_HOME:-$HOME/.codex}"
            standalone="$codex_home/packages/standalone"
            private_bin="$standalone/dotfiles-bin"
            printf '%s\n' "$installer" |
                HOME="$standalone/dotfiles-home" CODEX_HOME="$codex_home" \
                CODEX_INSTALL_DIR="$private_bin" PATH="$private_bin:$PATH" \
                CODEX_NON_INTERACTIVE=1 CODEX_INSTALL_DAEMON_ONLY=0 CODEX_INSTALL_DEFER_SELECTION=0 \
                sh -c 'umask 077; exec sh'
            [ -x "$private_bin/codex" ] || die "Codex CLI installer did not create its executable"
            "$private_bin/codex" --version >/dev/null 2>&1 || die "Installed Codex CLI is not usable"
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --publish-codex-install
        fi
    fi
    step "Installing OpenCode CLI"
    check_opencode_preflight
    if [ -e "$HOME/.local/bin/opencode" ] || [ -L "$HOME/.local/bin/opencode" ]; then
        skip "Using existing OpenCode CLI in ~/.local/bin"
    elif have opencode; then
        skip "Using OpenCode CLI from PATH ($(command -v opencode))"
    elif $DRY_RUN; then
        log "[dry-run] Download and verify the pinned OpenCode release"
    else
        have curl || die "curl is required for the OpenCode CLI"
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --install-opencode
    fi
    step "Installing Pi CLI"
    check_pi_preflight
    if [ -e "$HOME/.local/bin/pi" ] || [ -L "$HOME/.local/bin/pi" ]; then
        skip "Using existing Pi CLI in ~/.local/bin"
    elif have pi; then
        skip "Using Pi CLI from PATH ($(command -v pi))"
    elif $DRY_RUN; then
        log "[dry-run] Download and verify the pinned Pi release"
    else
        have curl || die "curl is required for the Pi CLI"
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --install-pi
        check_pi_preflight
    fi
    step "Installing Claude Code CLI"
    check_claude_preflight
    if [ -e "$HOME/.local/bin/claude" ] || [ -L "$HOME/.local/bin/claude" ]; then
        skip "Using existing Claude Code CLI in ~/.local/bin"
    elif have claude; then
        skip "Using Claude Code CLI from PATH ($(command -v claude))"
    elif $DRY_RUN; then
        log "[dry-run] Download and verify the pinned Claude Code release"
    else
        have curl || die "curl is required for the Claude Code CLI"
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --install-claude
        check_claude_preflight
    fi
    step "Installing Kilo CLI"
    check_kilo_preflight
    if [ -e "$HOME/.local/bin/kilo" ] || [ -L "$HOME/.local/bin/kilo" ]; then
        skip "Using existing Kilo in ~/.local/bin"
    elif have kilo; then
        skip "Using Kilo from PATH ($(command -v kilo))"
    elif $DRY_RUN; then
        log "[dry-run] Download and verify the pinned Kilo release"
    else
        have curl || die "curl is required for the Kilo CLI"
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --install-kilo
        check_kilo_preflight
    fi
    step "Installing Hermes CLI"
    check_hermes_preflight
    if [ -e "$HOME/.local/bin/hermes" ] || [ -L "$HOME/.local/bin/hermes" ]; then
        if $DRY_RUN; then
            skip "Existing Hermes in ~/.local/bin is unverified in this dry run"
        else
            skip "Using existing Hermes in ~/.local/bin"
        fi
    elif have hermes; then
        if $DRY_RUN; then
            skip "Existing Hermes on PATH is unverified in this dry run"
        else
            skip "Using Hermes from PATH ($(command -v hermes))"
        fi
    elif $DRY_RUN; then
        log "[dry-run] Download and verify the pinned Hermes installer"
    else
        have curl || die "curl is required for the Hermes CLI"
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" --install-hermes
    fi
    local -a config_args=(--apply)
    $APERTURE && config_args+=(--aperture)
    $FULL_SETUP && config_args+=(--fish-profile-dir "$HOME/.local/share/dotfiles-sandbox/fish")
    if $DRY_RUN; then
        log "[dry-run] Configure sandbox Fish profile"
    else
        "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" "${config_args[@]}"
    fi
}

sandbox_mise_profile() {
    cat <<'EOF'
# Isolated mise Go/Rust paths for the Linux AI sandbox.
set -l sandbox "$HOME/.local/share/dotfiles-sandbox"
set -l mise_bin "$sandbox/mise"
if not test -x "$mise_bin"
    echo "Sandbox mise is unavailable at $mise_bin; rerun setup-local." >&2
else
    set -l go_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE="$sandbox/mise-system.toml" MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false sh -c 'cd "$HOME" && exec "$@"' sh "$mise_bin" -C "$HOME" where go)
    if test $status -eq 0; and test -d "$go_dir/bin"
        fish_add_path --path --move "$go_dir/bin"
    else
        echo "Sandbox Go is unavailable; rerun setup-local to install it." >&2
    end
end
set -l proxy_dir "$sandbox/rust-proxies"
set -l unexpected invalid
if test -d "$proxy_dir"; and not test -L "$proxy_dir"
    set unexpected (command find "$proxy_dir" -mindepth 1 -maxdepth 1 ! -name rustup ! -name cargo ! -name rustc -print -quit)
    if test $status -ne 0
        set unexpected invalid
    end
end
if test (count $unexpected) -eq 0; and test -L "$proxy_dir/rustup"; and test -L "$proxy_dir/cargo"; and test -L "$proxy_dir/rustc"; and test -x "$proxy_dir/rustup"; and test -x "$proxy_dir/cargo"; and test -x "$proxy_dir/rustc"; and test "$proxy_dir/rustup" -ef "$proxy_dir/cargo"; and test "$proxy_dir/rustup" -ef "$proxy_dir/rustc"
    fish_add_path --path --move "$proxy_dir"
else
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
EOF
}

sandbox_mise_profile_pre_cwd() {
    cat <<'EOF'
# Isolated mise Go/Rust paths for the Linux AI sandbox.
set -l sandbox "$HOME/.local/share/dotfiles-sandbox"
set -l mise_bin "$sandbox/mise"
if not test -x "$mise_bin"
    echo "Sandbox mise is unavailable at $mise_bin; rerun setup-local." >&2
else
    set -l go_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE="$sandbox/mise-system.toml" MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false "$mise_bin" -C "$HOME" where go)
    if test $status -eq 0; and test -d "$go_dir/bin"
        fish_add_path --path --move "$go_dir/bin"
    else
        echo "Sandbox Go is unavailable; rerun setup-local to install it." >&2
    end
end
set -l proxy_dir "$sandbox/rust-proxies"
set -l unexpected invalid
if test -d "$proxy_dir"; and not test -L "$proxy_dir"
    set unexpected (command find "$proxy_dir" -mindepth 1 -maxdepth 1 ! -name rustup ! -name cargo ! -name rustc -print -quit)
    if test $status -ne 0
        set unexpected invalid
    end
end
if test (count $unexpected) -eq 0; and test -L "$proxy_dir/rustup"; and test -L "$proxy_dir/cargo"; and test -L "$proxy_dir/rustc"; and test -x "$proxy_dir/rustup"; and test -x "$proxy_dir/cargo"; and test -x "$proxy_dir/rustc"; and test "$proxy_dir/rustup" -ef "$proxy_dir/cargo"; and test "$proxy_dir/rustup" -ef "$proxy_dir/rustc"
    fish_add_path --path --move "$proxy_dir"
else
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
EOF
}

sandbox_mise_profile_recent() {
    cat <<'EOF'
# Isolated mise Go/Rust paths for the Linux AI sandbox.
set -l sandbox "$HOME/.local/share/dotfiles-sandbox"
set -l mise_bin "$sandbox/mise"
if not test -x "$mise_bin"
    echo "Sandbox mise is unavailable at $mise_bin; rerun setup-local." >&2
else
    set -l go_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE=/dev/null MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false "$mise_bin" -C "$HOME" where go)
    if test $status -eq 0; and test -d "$go_dir/bin"
        fish_add_path --path "$go_dir/bin"
    else
        echo "Sandbox Go is unavailable; rerun setup-local to install it." >&2
    end
end
set -l candidates
if test -x "$mise_bin"
    set -l rust_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE=/dev/null MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false "$mise_bin" -C "$HOME" where rust)
    if test $status -eq 0; and test -n "$rust_dir"
        set -a candidates "$rust_dir" "$rust_dir/bin"
    end
end
set -l cargo_bin "$HOME/.cargo/bin"
if set -q CARGO_HOME; and test -n "$CARGO_HOME"
    set cargo_bin "$CARGO_HOME/bin"
end
set -a candidates "$cargo_bin"
set -l path_rustup (command -s rustup)
if test -n "$path_rustup"
    set -a candidates (dirname "$path_rustup")
end
set -l found_proxy false
for candidate in $candidates
    if test -x "$candidate/rustup"; and test -x "$candidate/cargo"; and test -x "$candidate/rustc"; and test "$candidate/rustup" -ef "$candidate/cargo"; and test "$candidate/rustup" -ef "$candidate/rustc"
        fish_add_path --path --move "$candidate"
        set found_proxy true
        break
    end
end
if test "$found_proxy" = false
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
EOF
}

sandbox_mise_profile_5178() {
    cat <<'EOF'
# Isolated mise Go/Rust paths for the Linux AI sandbox.
set -l sandbox "$HOME/.local/share/dotfiles-sandbox"
set -l mise_bin "$sandbox/mise"
if not test -x "$mise_bin"
    echo "Sandbox mise is unavailable at $mise_bin; rerun setup-local." >&2
else
    set -l go_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE=/dev/null MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false "$mise_bin" -C "$HOME" where go)
    if test $status -eq 0; and test -d "$go_dir/bin"
        fish_add_path --path "$go_dir/bin"
    else
        echo "Sandbox Go is unavailable; rerun setup-local to install it." >&2
    end
end
if not command -sq rustup; or not command -sq cargo; or not command -sq rustc
    set -l cargo_bin "$HOME/.cargo/bin"
    if set -q CARGO_HOME; and test -n "$CARGO_HOME"
        set cargo_bin "$CARGO_HOME/bin"
    end
    if test -x "$cargo_bin/rustup"; and test -x "$cargo_bin/cargo"; and test -x "$cargo_bin/rustc"
        fish_add_path --path "$cargo_bin"
    else
        echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
    end
end
EOF
}

sandbox_mise_profile_legacy() {
    cat <<'EOF'
# Isolated mise Go/Rust paths for the Linux AI sandbox.
set -l sandbox "$HOME/.local/share/dotfiles-sandbox"
set -l mise_bin "$sandbox/mise"
if not test -x "$mise_bin"
    echo "Sandbox mise is unavailable at $mise_bin; rerun setup-local." >&2
else
    set -l go_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE=/dev/null MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false "$mise_bin" -C "$HOME" where go)
    if test $status -eq 0; and test -d "$go_dir/bin"
        fish_add_path --path "$go_dir/bin"
    else
        echo "Sandbox Go is unavailable; rerun setup-local to install it." >&2
    end
end
set -l cargo_bin "$HOME/.cargo/bin"
if set -q CARGO_HOME; and test -n "$CARGO_HOME"
    set cargo_bin "$CARGO_HOME/bin"
end
if test -x "$cargo_bin/rustup"; and test -x "$cargo_bin/cargo"; and test -x "$cargo_bin/rustc"
    fish_add_path --path --move "$cargo_bin"
else if not command -sq rustup; or not command -sq cargo; or not command -sq rustc
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
EOF
}

sandbox_mise_profile_is_old() {
    cmp -s "$1" <(sandbox_mise_profile_pre_cwd) ||
        cmp -s "$1" <(sandbox_mise_profile_pre_cwd | sed "s@MISE_SYSTEM_CONFIG_FILE=\"\\\$sandbox/mise-system.toml\"@MISE_SYSTEM_CONFIG_FILE=/dev/null@") ||
        cmp -s "$1" <(sandbox_mise_profile_recent) ||
        cmp -s "$1" <(sandbox_mise_profile_legacy) ||
        cmp -s "$1" <(sandbox_mise_profile_5178)
}

check_sandbox_rust_proxies() {
    local sandbox="$HOME/.local/share/dotfiles-sandbox"
    local dir="$sandbox/rust-proxies" record="$sandbox/rust-proxy-source" source path name
    if [ ! -e "$dir" ] && [ ! -L "$dir" ] && [ ! -e "$record" ] && [ ! -L "$record" ]; then
        return
    fi
    if [ -L "$dir" ] || [ ! -d "$dir" ] || [ -L "$record" ] || [ ! -f "$record" ]; then
        die "Conflicting sandbox Rust proxy directory or source record: $dir"
    fi
    source="$(cat "$record")"
    [[ "$source" = /* && "$source" != *$'\n'* ]] || die "Invalid sandbox Rust proxy source: $record"
    for name in rustup cargo rustc; do
        path="$dir/$name"
        if [ ! -L "$path" ] || [ "$(readlink "$path")" != "$source/$name" ] || [ ! -x "$path" ]; then
            die "Conflicting or unavailable sandbox Rust proxy: $path"
        fi
    done
    if [ ! "$dir/rustup" -ef "$dir/cargo" ] || [ ! "$dir/rustup" -ef "$dir/rustc" ]; then
        die "Sandbox Rust proxies do not refer to rustup: $dir"
    fi
    for path in "$dir"/* "$dir"/.[!.]* "$dir"/..?*; do
        [ -e "$path" ] || [ -L "$path" ] || continue
        case "${path##*/}" in rustup|cargo|rustc) ;; *) die "Unexpected sandbox Rust proxy entry: $path" ;; esac
    done
}

check_sandbox_mise() {
    local sandbox="$HOME/.local/share/dotfiles-sandbox"
    local profile="${XDG_CONFIG_HOME:-$HOME/.config}/fish/conf.d/dotfiles-sandbox-mise.fish"
    local path
    # Refuse symlinked ancestors and conflicting managed files, including dangling links.
    for path in "$HOME/.local" "$HOME/.local/share" "$sandbox" "$sandbox/mise-config"; do
        [ ! -L "$path" ] || die "Sandbox mise path is a symlink: $path"
        [ ! -e "$path" ] || [ -d "$path" ] || die "Sandbox mise path is not a directory: $path"
    done
    if [ -e "$sandbox/mise.toml" ] || [ -L "$sandbox/mise.toml" ]; then
        if [ ! -L "$sandbox/mise.toml" ] || [ "$(readlink "$sandbox/mise.toml")" != "$LINUX_DIR/sandbox-mise.toml" ]; then
            die "Conflicting sandbox mise config: $sandbox/mise.toml"
        fi
    fi
    if [ -e "$sandbox/mise-system.toml" ] || [ -L "$sandbox/mise-system.toml" ]; then
        if [ -L "$sandbox/mise-system.toml" ] || [ ! -f "$sandbox/mise-system.toml" ] ||
            [ ! -r "$sandbox/mise-system.toml" ] || [ -s "$sandbox/mise-system.toml" ]; then
            die "Conflicting sandbox mise system config: $sandbox/mise-system.toml"
        fi
    fi
    if [ -e "$sandbox/mise" ] || [ -L "$sandbox/mise" ]; then
        if [ ! -L "$sandbox/mise" ] || [ ! -x "$sandbox/mise" ] ||
            [ -L "$sandbox/mise-source" ] || [ ! -f "$sandbox/mise-source" ] ||
            [ "$(readlink "$sandbox/mise")" != "$(cat "$sandbox/mise-source")" ]; then
            die "Conflicting or unavailable sandbox mise executable: $sandbox/mise"
        fi
    elif [ -e "$sandbox/mise-source" ] || [ -L "$sandbox/mise-source" ]; then
        die "Conflicting sandbox mise executable record: $sandbox/mise-source"
    fi
    check_sandbox_rust_proxies
    if [ -d "$sandbox/mise-config" ] && [ -n "$(ls -A "$sandbox/mise-config")" ]; then
        die "Sandbox mise config directory must be empty: $sandbox/mise-config"
    fi
    if [ -e "$profile" ] || [ -L "$profile" ]; then
        if [ -L "$profile" ] || [ ! -f "$profile" ] ||
            { ! cmp -s "$profile" <(sandbox_mise_profile) && ! sandbox_mise_profile_is_old "$profile"; }; then
            die "Conflicting sandbox mise Fish profile: $profile"
        fi
    fi
}

install_sandbox_mise() {
    $DO_MISE || { skip "Skipping sandbox mise (--skip-mise)"; return; }
    local sandbox="$HOME/.local/share/dotfiles-sandbox" mise_bin name
    local -a network_env=() installer_env=()
    local profile="${XDG_CONFIG_HOME:-$HOME/.config}/fish/conf.d/dotfiles-sandbox-mise.fish"
    step "Installing isolated sandbox mise"
    check_sandbox_mise
    for name in HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY http_proxy https_proxy all_proxy no_proxy \
        SSL_CERT_FILE SSL_CERT_DIR CURL_CA_BUNDLE REQUESTS_CA_BUNDLE GIT_SSL_CAINFO GIT_SSL_CAPATH \
        CARGO_HOME RUSTUP_HOME RUSTUP_DIST_SERVER RUSTUP_UPDATE_ROOT; do
        if printenv "$name" >/dev/null; then
            network_env+=("$name=$(printenv "$name")")
        fi
    done
    local -a mise_env=(env -i HOME="$HOME" PATH="$PATH" "${network_env[@]}"
        MISE_CONFIG_DIR="$sandbox/mise-config" \
        MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" \
        MISE_SYSTEM_CONFIG_FILE="$sandbox/mise-system.toml" MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" \
        MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false)
    if [ -L "$sandbox/mise" ]; then
        mise_bin="$sandbox/mise"
    elif have mise; then
        mise_bin="$(command -v mise)"
    else
        if [ -e "$HOME/.local/bin/mise" ] || [ -L "$HOME/.local/bin/mise" ]; then
            if [ ! -x "$HOME/.local/bin/mise" ] || ! (cd -- "$HOME" && "${mise_env[@]}" "$HOME/.local/bin/mise" --version >/dev/null 2>&1); then
                die "Existing ~/.local/bin/mise is not usable; preserving it."
            fi
            export PATH="$HOME/.local/bin:$PATH"
            mise_env[3]="PATH=$PATH"
            mise_bin="$HOME/.local/bin/mise"
        fi
    fi
    if [ -z "${mise_bin:-}" ]; then
        have curl || $DRY_RUN || die "curl is required to install mise"
        if $DRY_RUN; then
            as_user bash -o pipefail -c 'curl -fsSL https://mise.run | sh'
        else
            # Retain installer options without inheriting mise's configuration settings.
            for name in MISE_VERSION MISE_SELF_UPDATE_MINIMUM_RELEASE_AGE MISE_MINIMUM_RELEASE_AGE \
                MISE_INSTALL_OS MISE_INSTALL_ARCH MISE_INSTALL_EXT MISE_INSTALL_MUSL MISE_INSTALL_PATH \
                MISE_INSTALL_FROM_GITHUB MISE_TARBALL_URL MISE_INSTALL_SKIP_IF_EXISTS \
                MISE_INSTALL_HELP MISE_DEBUG MISE_QUIET SHELL ZDOTDIR TMPDIR; do
                if printenv "$name" >/dev/null; then
                    installer_env+=("$name=$(printenv "$name")")
                fi
            done
            (cd -- "$HOME" && "${mise_env[@]}" "${installer_env[@]}" bash -o pipefail -c 'curl -fsSL https://mise.run | sh')
        fi
        # The sandbox runs mise with env -i, so it uses the default data directory.
        add_mise_paths_to_path "$HOME/.local/share/mise/shims"
        mise_env[3]="PATH=$PATH"
        have mise || $DRY_RUN || die "mise install failed"
        if have mise; then mise_bin="$(command -v mise)"; fi
    fi
    if $DRY_RUN; then
        log "[dry-run] Configure isolated mise and install Go and Rust"
        return
    fi
    check_sandbox_mise
    mise_bin="$(realpath -s -- "$mise_bin")"
    if [ ! -x "$mise_bin" ] || ! (cd -- "$HOME" && "${mise_env[@]}" "$mise_bin" --version >/dev/null 2>&1); then
        die "Selected sandbox mise is not usable: $mise_bin"
    fi
    mkdir -p "$sandbox/mise-config" "$(dirname "$profile")"
    [ -L "$sandbox/mise.toml" ] || ln -s "$LINUX_DIR/sandbox-mise.toml" "$sandbox/mise.toml"
    if [ ! -e "$sandbox/mise-system.toml" ] && [ ! -L "$sandbox/mise-system.toml" ]; then
        (umask 077; set -o noclobber; : >"$sandbox/mise-system.toml") ||
            die "Cannot create sandbox mise system config"
    fi
    check_sandbox_mise
    if [ ! -L "$sandbox/mise" ]; then
        (set -o noclobber; printf '%s\n' "$mise_bin" >"$sandbox/mise-source") ||
            die "Cannot create sandbox mise executable record"
        ln -s "$mise_bin" "$sandbox/mise"
    fi
    if [ ! -f "$profile" ]; then
        (set -o noclobber; sandbox_mise_profile >"$profile") || die "Cannot create $profile"
    elif sandbox_mise_profile_is_old "$profile"; then
        local updated="$profile.update.$$"
        (set -o noclobber; sandbox_mise_profile >"$updated") || die "Cannot create $updated"
        if [ -L "$profile" ] || ! sandbox_mise_profile_is_old "$profile"; then
            rm -f -- "$updated"
            die "Sandbox mise Fish profile changed during update: $profile"
        fi
        chmod --reference="$profile" "$updated"
        mv -- "$updated" "$profile"
    fi
    $DO_MISE_TOOLS || { skip "Skipping sandbox mise tools (--skip-mise-tools)"; return; }
    (cd -- "$HOME" && "${mise_env[@]}" "$sandbox/mise" -C "$HOME" install)
    local rustup_bin="" default_result version toolchain installed rust_dir candidate path_rustup
    local -a matching_toolchains=()
    local -a candidates=()
    if rust_dir="$(cd -- "$HOME" && "${mise_env[@]}" "$sandbox/mise" -C "$HOME" where rust)" && [ -n "$rust_dir" ]; then
        candidates+=("$rust_dir" "$rust_dir/bin")
    fi
    candidates+=("${CARGO_HOME:-$HOME/.cargo}/bin")
    if path_rustup="$(command -v rustup)"; then candidates+=("$(dirname "$path_rustup")"); fi
    for candidate in "${candidates[@]}"; do
        if [ -x "$candidate/rustup" ] && [ -x "$candidate/cargo" ] && [ -x "$candidate/rustc" ] &&
            [ "$candidate/rustup" -ef "$candidate/cargo" ] && [ "$candidate/rustup" -ef "$candidate/rustc" ]; then
            rustup_bin="$candidate/rustup"
            break
        fi
    done
    [ -n "$rustup_bin" ] || die "Rust was installed but rustup proxies are unavailable"
    if [ -d "$sandbox/rust-proxies" ]; then
        local recorded_source
        recorded_source="$(cat "$sandbox/rust-proxy-source")"
        candidate="$(realpath -s -- "$candidate")"
        [[ "$candidate" != *$'\n'* ]] || die "Sandbox Rust proxy path contains a newline"
        if [ "$candidate" -ef "$sandbox/rust-proxies" ] || [ "$candidate" -ef "$recorded_source" ]; then
            candidate="$recorded_source"
        else
            die "Sandbox Rust proxy source changed; preserving existing $sandbox/rust-proxies"
        fi
    else
        candidate="$(realpath -s -- "$candidate")"
        [[ "$candidate" != *$'\n'* ]] || die "Sandbox Rust proxy path contains a newline"
        mkdir "$sandbox/rust-proxies"
        (set -o noclobber; printf '%s\n' "$candidate" >"$sandbox/rust-proxy-source") ||
            die "Cannot create sandbox Rust proxy source record"
        for name in rustup cargo rustc; do
            ln -s "$candidate/$name" "$sandbox/rust-proxies/$name"
        done
    fi
    check_sandbox_rust_proxies
    if default_result="$(env -i HOME="$HOME" PATH="$PATH" "${network_env[@]}" LC_ALL=C "$rustup_bin" default 2>&1)"; then
        skip "Keeping existing rustup default"
    else
        [ "$default_result" = "error: no default toolchain is configured" ] ||
            die "Cannot determine rustup default: $default_result"
        version="$(cd -- "$HOME" && "${mise_env[@]}" "$sandbox/mise" -C "$HOME" current rust)" ||
            die "Cannot determine the selected sandbox Rust version"
        [[ "$version" = stable || "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([+-][a-zA-Z0-9.-]+)?$ ]] ||
            die "Unexpected sandbox Rust version '$version'; refusing to set a default"
        installed="$(env -i HOME="$HOME" PATH="$PATH" "${network_env[@]}" LC_ALL=C "$rustup_bin" toolchain list)" ||
            die "Cannot list installed rustup toolchains"
        mapfile -t matching_toolchains < <(printf '%s\n' "$installed" |
            awk -v version="$version" '$1 == version || index($1, version "-") == 1 {print $1}')
        [ "${#matching_toolchains[@]}" -eq 1 ] ||
            die "Sandbox Rust version '$version' has ${#matching_toolchains[@]} matching installed rustup toolchains; refusing to set a default"
        toolchain="${matching_toolchains[0]}"
        env -i HOME="$HOME" PATH="$PATH" "${network_env[@]}" LC_ALL=C "$rustup_bin" default "$toolchain" ||
            die "Cannot set rustup default to installed toolchain $toolchain"
        ok "Set rustup default to installed toolchain $toolchain"
    fi
    ok "Installed sandbox Go and Rust"
    log "Rust uses rustup proxies and respects project toolchains."
}

valid_sandbox_aperture_target() {
    local target="$1" root resolved version canonical_root
    shift
    [[ "$target" = /* && "$target" != *$'\n'* && "$target" != *$'\r'* ]] || return 1
    [ -f "$target" ] && [ -x "$target" ] && [ ! -L "$target" ] || return 1
    resolved="$(realpath -e -- "$target")" && [ "$resolved" = "$target" ] || return 1
    for root in "$@"; do
        canonical_root="$(realpath -e -- "$root" 2>/dev/null)" || continue
        [ "$canonical_root" = "$root" ] || continue
        case "$target" in
            "$root"/go-github-com-tailscale-aperture-cli-cmd-aperture/*/bin/aperture)
                version="${target#"$root"/go-github-com-tailscale-aperture-cli-cmd-aperture/}"
                version="${version%/bin/aperture}"
                [ -n "$version" ] && [[ "$version" != */* ]] && return 0 ;;
        esac
    done
    return 1
}

missing_sandbox_aperture_target() {
    local target="$1" root version resolved path
    shift
    [[ "$target" = /* && "$target" != *$'\n'* && "$target" != *$'\r'* ]] || return 1
    [ ! -e "$target" ] && [ ! -L "$target" ] || return 1
    resolved="$(realpath -m -- "$target")" && [ "$resolved" = "$target" ] || return 1
    for root in "$@"; do
        case "$target" in
            "$root"/go-github-com-tailscale-aperture-cli-cmd-aperture/*/bin/aperture)
                version="${target#"$root"/go-github-com-tailscale-aperture-cli-cmd-aperture/}"
                version="${version%/bin/aperture}"
                [ -n "$version" ] && [[ "$version" != */* ]] || return 1
                path="${target%/*}"
                while [ -n "$path" ]; do
                    [ ! -L "$path" ] || return 1
                    if [ -e "$path" ]; then
                        [ -d "$path" ] && [ -x "$path" ] || return 1
                    fi
                    path="${path%/*}"
                done
                return 0 ;;
        esac
    done
    return 1
}

check_existing_sandbox_aperture() {
    local local_bin="$HOME/.local/bin/aperture" record_base="$HOME/.local/share/dotfiles-sandbox/aperture-cli-target"
    local executable path resolved hash size record home_root depth=0
    local -a contents=()
    APERTURE_RECORDED_TARGET=""
    APERTURE_STALE_PATHS=()
    APERTURE_STALE_HASHES=()
    record="$record_base"
    home_root="$(realpath -e -- "$HOME")/.local/share/mise/installs"
    [ ! -L "$HOME/.local/bin" ] || die "Aperture executable directory is a symlink: $HOME/.local/bin"
    if [ ! -e "$local_bin" ] && [ ! -L "$local_bin" ]; then
        if executable="$(command -v aperture)"; then
            die "Cannot safely verify existing Aperture command at $executable without executing it; preserving it. Inspect it and remove it from PATH before retrying."
        fi
    fi
    while [ -e "$record" ] || [ -L "$record" ]; do
        for path in "$HOME/.local" "$HOME/.local/share" "$HOME/.local/share/dotfiles-sandbox"; do
            [ ! -L "$path" ] && [ -d "$path" ] ||
                die "Cannot safely inspect Aperture installation record; preserving $record."
        done
        [ ! -L "$record" ] && [ -f "$record" ] && [ -r "$record" ] ||
            die "Conflicting Aperture installation record: $record"
        size="$(stat -c '%s' -- "$record")" || die "Cannot inspect Aperture installation record: $record"
        [[ "$size" =~ ^[0-9]+$ ]] && [ "$size" -le 8192 ] ||
            die "Invalid Aperture installation record: $record"
        mapfile -t contents <"$record"
        [ "${#contents[@]}" -eq 2 ] && [[ "${contents[1]}" =~ ^[0-9a-f]{64}$ ]] ||
            die "Invalid Aperture installation record: $record"
        path="${contents[0]}"
        if valid_sandbox_aperture_target "$path" "$home_root" /usr/local/share/mise/installs; then
            hash="$(sha256sum <"$path")" || die "Cannot inspect recorded Aperture installation: $path"
            [ "${hash%% *}" = "${contents[1]}" ] ||
                die "Recorded Aperture installation changed; preserving $path."
            APERTURE_RECORDED_TARGET="$path"
            break
        fi
        missing_sandbox_aperture_target "$path" "$home_root" /usr/local/share/mise/installs ||
            die "Recorded Aperture installation is unavailable or unsafe: $path"
        APERTURE_STALE_PATHS+=("$path")
        APERTURE_STALE_HASHES+=("${contents[1]}")
        depth=$((depth + 1))
        [ "$depth" -le 100 ] || die "Too many Aperture installation records; preserving them for inspection."
        record="$record_base.repair-$depth"
    done
    APERTURE_RECORD_PATH="$record"
    if [ -e "$local_bin" ] || [ -L "$local_bin" ]; then
        if [ -n "$APERTURE_RECORDED_TARGET" ] && [ -L "$local_bin" ] &&
            [ "$(readlink -- "$local_bin")" = "$APERTURE_RECORDED_TARGET" ] &&
            resolved="$(realpath -e -- "$local_bin")" && [ "$resolved" = "$APERTURE_RECORDED_TARGET" ]; then
            return 0
        fi
        if [ -z "$APERTURE_RECORDED_TARGET" ] && [ "${#APERTURE_STALE_PATHS[@]}" -gt 0 ]; then
            die "Recorded Aperture installation is missing; preserving existing $local_bin. Inspect or move it before retrying."
        fi
        die "Cannot safely verify existing $local_bin against an installation record; preserving it. Inspect or move it before retrying."
    fi
    return 1
}

check_sandbox_aperture_mise() {
    local sandbox="$HOME/.local/share/dotfiles-sandbox" config_dir system_config path
    for path in "$HOME/.local" "$HOME/.local/share" "$sandbox" "$sandbox/aperture-mise-config"; do
        [ ! -L "$path" ] || die "Aperture mise path is a symlink: $path"
        [ ! -e "$path" ] || [ -d "$path" ] || die "Aperture mise path is not a directory: $path"
    done
    config_dir="$sandbox/aperture-mise-config"
    system_config="$sandbox/aperture-mise-system.toml"
    if [ -d "$config_dir" ] && [ -n "$(ls -A "$config_dir")" ]; then
        die "Aperture mise config directory must be empty: $config_dir"
    fi
    if [ -e "$system_config" ] || [ -L "$system_config" ]; then
        if [ -L "$system_config" ] || [ ! -f "$system_config" ] ||
            [ ! -r "$system_config" ] || [ -s "$system_config" ]; then
            die "Conflicting Aperture mise system config: $system_config"
        fi
    fi
}

install_sandbox_aperture() {
    $DO_MISE || { skip "Skipping Aperture CLI (--skip-mise)"; return; }
    $DO_MISE_TOOLS || { skip "Skipping Aperture CLI (--skip-mise-tools)"; return; }
    if check_existing_sandbox_aperture; then
        skip "Preserving previously installed ~/.local/bin/aperture"
        return
    fi
    check_sandbox_aperture_mise
    if $DRY_RUN; then
        log "[dry-run] Install Aperture CLI with isolated mise"
        return
    fi

    local mise_bin name tool_dir target hash record old_record size i executable reused=false
    local -a old_contents=()
    local config_dir="$HOME/.local/share/dotfiles-sandbox/aperture-mise-config"
    local system_config="$HOME/.local/share/dotfiles-sandbox/aperture-mise-system.toml"
    local source="go:github.com/tailscale/aperture-cli/cmd/aperture"
    local -a network_env=()
    if [ -n "$APERTURE_RECORDED_TARGET" ]; then
        if executable="$(command -v aperture)"; then
            die "Cannot safely verify existing Aperture command at $executable without executing it; preserving it."
        fi
        mkdir -p "$HOME/.local/bin"
        ln -s "$APERTURE_RECORDED_TARGET" "$HOME/.local/bin/aperture" ||
            die "Cannot restore Aperture CLI link; preserving existing path"
        ok "Restored Aperture CLI link"
        return
    fi
    mkdir -p "$config_dir"
    if [ ! -e "$system_config" ]; then
        (umask 077; set -o noclobber; : >"$system_config") ||
            die "Cannot create Aperture mise system config"
    fi
    for name in HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY http_proxy https_proxy all_proxy no_proxy \
        SSL_CERT_FILE SSL_CERT_DIR CURL_CA_BUNDLE REQUESTS_CA_BUNDLE GIT_SSL_CAINFO GIT_SSL_CAPATH TMPDIR; do
        if printenv "$name" >/dev/null; then network_env+=("$name=$(printenv "$name")"); fi
    done
    local -a mise_env=(env -i HOME="$HOME" PATH="$PATH" "${network_env[@]}"
        MISE_CONFIG_DIR="$config_dir" MISE_GLOBAL_CONFIG_FILE="$LINUX_DIR/sandbox-aperture-mise.toml"
        MISE_SYSTEM_CONFIG_FILE="$system_config" MISE_SYSTEM_CONFIG_DIR="$config_dir"
        MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false)
    if have mise; then
        mise_bin="$(command -v mise)"
    elif [ -x "$HOME/.local/bin/mise" ]; then
        mise_bin="$HOME/.local/bin/mise"
    elif [ -e "$HOME/.local/bin/mise" ] || [ -L "$HOME/.local/bin/mise" ]; then
        die "Existing ~/.local/bin/mise is not usable; preserving it."
    else
        have curl || die "curl is required to install mise"
        (cd -- "$HOME" && "${mise_env[@]}" bash -o pipefail -c 'curl -fsSL https://mise.run | sh') ||
            die "mise installer failed"
        mise_bin="$HOME/.local/bin/mise"
    fi
    [ -x "$mise_bin" ] || die "Selected mise is not usable: $mise_bin"
    (cd -- "$HOME" && "${mise_env[@]}" "$mise_bin" -C "$HOME" trust "$LINUX_DIR/sandbox-aperture-mise.toml")
    (cd -- "$HOME" && "${mise_env[@]}" "$mise_bin" -C "$HOME" install go "$source")
    tool_dir="$(cd -- "$HOME" && "${mise_env[@]}" "$mise_bin" -C "$HOME" where "$source")" ||
        die "Cannot locate installed Aperture CLI"
    target="$(realpath -e -- "$tool_dir/bin/aperture")" ||
        die "Installed Aperture CLI is unavailable in $tool_dir/bin"
    [ ! -L "$tool_dir/bin/aperture" ] &&
        valid_sandbox_aperture_target "$target" "$(realpath -e -- "$HOME")/.local/share/mise/installs" /usr/local/share/mise/installs ||
        die "Installed Aperture CLI has an unsafe or unexpected location: $tool_dir/bin/aperture"
    hash="$(sha256sum <"$target")" || die "Cannot inspect installed Aperture CLI: $target"
    for i in "${!APERTURE_STALE_PATHS[@]}"; do
        old_record="$HOME/.local/share/dotfiles-sandbox/aperture-cli-target"
        if [ "$i" -gt 0 ]; then old_record="$old_record.repair-$i"; fi
        [ ! -L "$old_record" ] && [ -f "$old_record" ] && [ -r "$old_record" ] ||
            die "Aperture installation record changed; preserving $old_record."
        size="$(stat -c '%s' -- "$old_record")" ||
            die "Cannot inspect Aperture installation record: $old_record"
        [[ "$size" =~ ^[0-9]+$ ]] && [ "$size" -le 8192 ] ||
            die "Aperture installation record changed; preserving $old_record."
        mapfile -t old_contents <"$old_record"
        [ "${#old_contents[@]}" -eq 2 ] &&
            [ "${old_contents[0]}" = "${APERTURE_STALE_PATHS[$i]}" ] &&
            [ "${old_contents[1]}" = "${APERTURE_STALE_HASHES[$i]}" ] ||
            die "Aperture installation record changed; preserving $old_record."
        if [ "$target" = "${APERTURE_STALE_PATHS[$i]}" ]; then
            [ "${hash%% *}" = "${APERTURE_STALE_HASHES[$i]}" ] ||
                die "Reinstalled Aperture differs from its existing record; preserving $target and all records for inspection."
            reused=true
        else
            missing_sandbox_aperture_target "${APERTURE_STALE_PATHS[$i]}" \
                "$(realpath -e -- "$HOME")/.local/share/mise/installs" /usr/local/share/mise/installs ||
                die "A previous Aperture installation changed; preserving ${APERTURE_STALE_PATHS[$i]}."
        fi
    done
    if ! $reused; then
        record="$APERTURE_RECORD_PATH"
        (umask 077; set -o noclobber; printf '%s\n%s\n' "$target" "${hash%% *}" >"$record") ||
            die "Cannot create Aperture installation record; preserving $record"
    fi
    mkdir -p "$HOME/.local/bin"
    ln -s "$target" "$HOME/.local/bin/aperture" ||
        die "Cannot expose Aperture CLI; preserving existing path"
    ok "Installed Aperture CLI"
}

check_full_fish_version() {
    local fish version major minor
    fish="$(selected_fish)"
    if [ -z "$fish" ] && $DRY_RUN && $DO_PACKAGES; then
        warn "Fish version cannot be checked in this dry run; full setup requires Fish 3.5 or newer after package installation."
        return
    fi
    if [ -z "$fish" ] || ! version="$("$fish" --version 2>/dev/null)" ||
        [[ ! "$version" =~ ^fish,\ version\ ([0-9]{1,3})\.([0-9]{1,3})([.~-][a-zA-Z0-9.+~_-]+)?$ ]]; then
        die "Cannot determine Fish version; install Fish 3.5 or newer and rerun ./install-linux --agents."
    fi
    major=$((10#${BASH_REMATCH[1]}))
    minor=$((10#${BASH_REMATCH[2]}))
    if (( major < 3 || (major == 3 && minor < 5) )); then
        die "Full setup requires Fish 3.5 or newer; found $version. Install a newer Fish and rerun ./install-linux --agents before linking the shared configuration."
    fi
}

check_full_fish() {
    local fish="$HOME/.config/fish" profile="$HOME/.config/fish/conf.d/dotfiles-sandbox-mise.fish"
    MIGRATE_FISH=false
    if [ "${XDG_CONFIG_HOME:-$HOME/.config}" != "$HOME/.config" ]; then
        die "Full setup requires XDG_CONFIG_HOME to be unset or $HOME/.config; resolve the configuration location first."
    fi
    "$SANDBOX_PYTHON" - "$LINUX_DIR/sandbox-config.py" "$HOME/.config" <<'PY'
import runpy, sys
from pathlib import Path
runpy.run_path(sys.argv[1])["safe_path"](Path(sys.argv[2]))
PY
    if [ -L "$fish" ] && [ "$(readlink "$fish")" = "$DOTFILES_DIR/fish" ]; then
        :
    elif [ -e "$fish" ] || [ -L "$fish" ]; then
        MIGRATE_FISH=true
        if [ -d "$fish" ] && [ ! -L "$fish" ]; then
            "$SANDBOX_PYTHON" - "$LINUX_DIR/sandbox-config.py" "$fish" "$FORCE" <<'PY'
import runpy, sys
from pathlib import Path
m = runpy.run_path(sys.argv[1])
fish = m["safe_path"](Path(sys.argv[2]))
force = sys.argv[3] == "true"
conf = fish / "conf.d"
unknown = [p for p in fish.iterdir() if p.name != "conf.d"]
if conf.exists() or conf.is_symlink():
    if conf.is_symlink() or not conf.is_dir():
        unknown.append(conf)
    else:
        for p in conf.iterdir():
            if p.name == "dotfiles-sandbox-mise.fish":
                continue
            if p.name not in ("dotfiles-ai-sandbox.fish", "dotfiles-aperture.fish"):
                unknown.append(p)
                continue
            content = m["read_file"](m["safe_path"](p))
            allowed = (m["PATH_PROFILE"], m["OLD_PATH_PROFILE"]) if p.name == "dotfiles-ai-sandbox.fish" else (m["APERTURE_PROFILE"],)
            if content not in allowed:
                sys.exit(f"Conflicting Fish profile: {p}")
if unknown and not force:
    sys.exit(f"Custom Fish configuration at {unknown[0]}; use --force to back up the entire Fish directory before linking.")
PY
            if [ ! -L "$fish/conf.d" ] && { [ -e "$profile" ] || [ -L "$profile" ]; }; then
                if [ -L "$profile" ] || [ ! -f "$profile" ] ||
                    { ! cmp -s "$profile" <(sandbox_mise_profile) && ! sandbox_mise_profile_is_old "$profile"; }; then
                    die "Conflicting sandbox mise Fish profile: $profile"
                fi
            fi
            if [ ! -L "$fish/conf.d" ] && { [ -e "$fish/conf.d/dotfiles-aperture.fish" ] || [ -L "$fish/conf.d/dotfiles-aperture.fish" ]; }; then
                APERTURE=true
            fi
        elif ! $FORCE; then
            die "Conflicting Fish configuration: $fish; use --force to back it up before linking."
        fi
    fi
    if [ -e "$HOME/.local/share/dotfiles-sandbox/fish/dotfiles-aperture.fish" ] ||
        [ -L "$HOME/.local/share/dotfiles-sandbox/fish/dotfiles-aperture.fish" ]; then
        APERTURE=true
    fi
}

migrate_full_fish() {
    local previously_aperture="$APERTURE"
    check_full_fish
    if [ "$previously_aperture" = false ] && $APERTURE; then
        die "Aperture Fish profile appeared during setup; retry to preflight its configuration."
    fi
    $MIGRATE_FISH || return 0
    local fish="$HOME/.config/fish" backup
    backup="$(backup_path_for "$fish")"
    as_user mv "$fish" "$backup"
    log "Backed up previous Fish configuration to $backup"
}

configure_login_shell() {
    $DO_SHELL || { skip "Leaving login shell unchanged (--skip-shell)"; return; }
    local uid entry user current fish passwd_uid
    uid="$EUID"
    entry="$(getent passwd "$uid")" || die "Cannot look up the invoking UID $uid in the passwd database."
    IFS=: read -r user _ passwd_uid _ _ _ current <<<"$entry"
    if [ -z "$user" ] || [ "$passwd_uid" != "$uid" ] || [ "$uid" = 0 ]; then
        die "Cannot identify a non-root invoking account in the passwd database."
    fi
    fish="$(selected_fish)"
    if [ -z "$fish" ] && $DRY_RUN && $DO_PACKAGES; then
        log "[dry-run] Register the installed Fish executable in /etc/shells and set it as $user's login shell."
        return
    fi
    if [[ "$fish" != /* ]] || [ ! -f "$fish" ] || [ ! -x "$fish" ]; then
        die "Fish is not an executable absolute path; install fish or use --skip-shell."
    fi
    case "$fish" in
        *$'\n'*|*$'\r'*|*:*) die "Fish path cannot be safely registered in /etc/shells: $fish" ;;
    esac
    if ! grep -Fxq -- "$fish" /etc/shells; then
        [ -n "$SUDO" ] || setup_sudo
        if $DRY_RUN; then
            log "[dry-run] Register $fish in /etc/shells"
        else
            printf '\n%s\n' "$fish" | as_root tee -a /etc/shells >/dev/null ||
                die "Could not register $fish in /etc/shells; register it manually or use --skip-shell."
        fi
    fi
    if ! $DRY_RUN && ! grep -Fxq -- "$fish" /etc/shells; then
        die "Could not verify $fish in /etc/shells; register it manually or use --skip-shell."
    fi
    if [ "$current" = "$fish" ]; then
        skip "Login shell is already $fish"
        return
    fi
    [ -n "$SUDO" ] || setup_sudo
    as_root chsh -s "$fish" "$user" ||
        die "Could not set $user's login shell to $fish; check chsh policy or use --skip-shell."
    if $DRY_RUN; then
        log "[dry-run] Login shell would be set to $fish; the current shell would be unchanged."
    else
        ok "Login shell set to $fish; the current shell is unchanged."
    fi
}

main() {
    # --remote runs on the operator's machine, so dispatch before any local
    # Linux, root, sudo or distro checks (and before the banner).
    local arg remote=false
    local -a remote_args=()
    for arg in "$@"; do
        if [ "$arg" = --remote ]; then
            remote=true
        else
            remote_args+=("$arg")
        fi
    done
    if $remote; then
        exec bash "$LINUX_DIR/remote.sh" ${remote_args[@]+"${remote_args[@]}"}
    fi

    while [ $# -gt 0 ]; do
        case "$1" in
            --agents)          AGENTS=true ;;
            --skip-packages)   DO_PACKAGES=false ;;
            --skip-links)      DO_LINKS=false ;;
            --skip-mise)       DO_MISE=false ;;
            --skip-mise-tools) DO_MISE_TOOLS=false ;;
            --skip-plugins)    DO_PLUGINS=false ;;
            --ai-tools)        DO_AI_TOOLS=true ;;
            --ai-sandbox)      AI_SANDBOX=true ;;
            --sandbox-mise)    SANDBOX_MISE=true ;;
            --skip-shell)      DO_SHELL=false ;;
            --aperture)        APERTURE=true ;;
            --force)           FORCE=true ;;
            --dry-run)         DRY_RUN=true ;;
            --yes|-y)          ASSUME_YES=true ;;
            --help|-h)         SHOW_HELP=true ;;
            *) printf 'Unknown option: %s\nUse --help for usage.\n' "$1" >&2; exit 1 ;;
        esac
        shift
    done

    # Help is chosen after parsing so option order does not matter.
    if $SHOW_HELP; then
        show_help
        exit 0
    fi
    if $AGENTS; then
        $AI_SANDBOX && die "--agents already includes the AI sandbox; omit --ai-sandbox."
        $SANDBOX_MISE && die "--agents cannot be combined with --sandbox-mise; use ./install-linux --ai-sandbox --sandbox-mise for the minimal flow."
        $DO_AI_TOOLS && die "--agents cannot be combined with --ai-tools; run ./install-linux --ai-tools separately."
        $DO_LINKS || die "--agents requires shared links; omit --skip-links."
        AI_SANDBOX=true
        FULL_SETUP=true
    fi
    if $APERTURE && ! $AI_SANDBOX; then
        die "--aperture requires --agents or --ai-sandbox"
    fi
    if $SANDBOX_MISE && ! $AI_SANDBOX; then
        die "--sandbox-mise requires --ai-sandbox"
    fi
    if $SANDBOX_MISE && [[ "$HOME" == *:* ]]; then
        die "Sandbox mise does not support a HOME containing ':'"
    fi
    if $AI_SANDBOX && ! $FULL_SETUP && $APERTURE && $DO_MISE && $DO_MISE_TOOLS && [[ "$HOME" == *:* ]]; then
        die "Sandbox Aperture mise does not support a HOME containing ':'"
    fi
    if $AI_SANDBOX; then
        $DO_AI_TOOLS && die "--ai-sandbox cannot be combined with --ai-tools; run the full stack separately"
        if [ -n "${CODESPACES:-}" ] || [ -d /workspaces/github ]; then
            if $FULL_SETUP; then
                die "--agents is for non-Codespaces Linux only; use ./install.sh in Codespaces"
            fi
            die "--ai-sandbox is for non-Codespaces Linux only"
        fi
        $FULL_SETUP || DO_LINKS=false
    fi
    printf '%s🐧 install-linux — Linux dotfiles setup%s\n' "$C_BOLD" "$C_RESET"
    preflight

    if ! $DRY_RUN && { ! $AI_SANDBOX || $FULL_SETUP; } && [[ ! ${TMPDIR+x} ]]; then
        # A sourced installer or existing cleanup/signal traps need their own scope.
        if [[ ${BASH_SOURCE[0]} != "$0" ]] || [ -n "$(trap -p EXIT HUP INT TERM)" ]; then
            run_with_workstation_build_tmpdir
            return
        fi
        setup_workstation_build_tmpdir
    fi
    run_installation
}

run_installation() {
    preflight_full_mise before
    if $AI_SANDBOX; then
        if $FULL_SETUP; then
            have python3 || bootstrap_full_python
            if have python3; then
                select_sandbox_python
                check_full_fish
            else
                warn "python3 is not installed; Fish and configuration preflights are planned after bootstrap and cannot run in this dry run."
            fi
        fi
        # Validate existing configuration before package or CLI installation.
        if $APERTURE && ! have python3 && { ! $FULL_SETUP || ! $DRY_RUN; }; then
            die "python3 is required to inspect Kilo Cloud account state before --aperture installation"
        fi
        have python3 || { $DO_PACKAGES || die "python3 is required when using --skip-packages"; }
        if have python3; then
            select_sandbox_python
            config_args=(--check)
            $FULL_SETUP && config_args+=(--fish-profile-dir "$HOME/.local/share/dotfiles-sandbox/fish")
            if $APERTURE; then
                if select_sandbox_python tomlkit; then
                    config_args+=(--aperture)
                elif $DO_PACKAGES; then
                    warn "tomlkit is not installed; Codex conflict checks require the package installation."
                    config_args+=(--aperture --defer-codex-check)
                else
                    die "python3 tomlkit is required for --aperture: neither PATH python3 nor /usr/bin/python3 can import it"
                fi
                if ! ruby -rpsych -rjson -e 'exit' >/dev/null 2>&1; then
                    if $DO_PACKAGES; then
                        warn "Ruby with Psych and JSON is unavailable; Hermes YAML checks require package installation."
                        config_args+=(--defer-hermes-check)
                    else
                        die "Ruby with Psych and JSON is required for --aperture"
                    fi
                fi
            fi
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" "${config_args[@]}"
        fi
        check_codex_preflight
        check_opencode_preflight
        check_pi_preflight
        check_claude_preflight
        check_kilo_preflight
        check_hermes_preflight before
        if $SANDBOX_MISE && $DO_MISE; then
            check_sandbox_mise
        fi
        if $APERTURE && ! $FULL_SETUP && $DO_MISE && $DO_MISE_TOOLS; then
            if ! check_existing_sandbox_aperture; then
                check_sandbox_aperture_mise
            fi
        fi
    fi
    install_packages
    if $FULL_SETUP; then
        check_full_fish_version
    fi
    preflight_full_mise after
    if $AI_SANDBOX; then
        if have python3; then
            select_sandbox_python
            config_args=(--check)
            $FULL_SETUP && config_args+=(--fish-profile-dir "$HOME/.local/share/dotfiles-sandbox/fish")
            if $APERTURE; then
                if select_sandbox_python tomlkit; then
                    config_args+=(--aperture)
                elif $DRY_RUN && $DO_PACKAGES; then
                    warn "tomlkit is not installed; Codex conflict checks cannot run in this dry run."
                    config_args+=(--aperture --defer-codex-check)
                else
                    die "python3 tomlkit is required for Aperture: neither PATH python3 nor /usr/bin/python3 can import it; resolve the interpreter or package installation before installing agents"
                fi
                if ! ruby -rpsych -rjson -e 'exit' >/dev/null 2>&1; then
                    if $DRY_RUN && $DO_PACKAGES; then
                        warn "Ruby with Psych and JSON is unavailable; Hermes YAML checks cannot run in this dry run."
                        config_args+=(--defer-hermes-check)
                    else
                        die "Ruby with Psych and JSON is required for --aperture before installing agents"
                    fi
                fi
            fi
            "$SANDBOX_PYTHON" "$LINUX_DIR/sandbox-config.py" "${config_args[@]}"
        elif $DRY_RUN && $DO_PACKAGES; then
            warn "python3 is not installed; configuration conflict checks will run after package installation."
        else
            die "python3 is required for sandbox configuration"
        fi
        check_opencode_preflight
        check_pi_preflight
        check_claude_preflight
        check_kilo_preflight
        check_hermes_preflight
        install_sandbox
        if $FULL_SETUP; then
            if $DRY_RUN && [ -z "$SANDBOX_PYTHON" ]; then
                warn "Fish migration will be checked after Python bootstrap."
            else
                migrate_full_fish
            fi
            link_configs
            install_mise
            install_workstation_plugins || return "$?"
            check_full_fish_version
            configure_login_shell
        fi
        if $SANDBOX_MISE; then
            install_sandbox_mise
        fi
        if $APERTURE && ! $FULL_SETUP; then
            install_sandbox_aperture
        fi
        step "Done"
        log "Start a new Fish shell; ~/.local/bin is added to PATH by the sandbox profile."
        return
    fi
    link_configs
    install_mise
    install_workstation_plugins || return "$?"
    install_ai_tools

    step "Done"
    printf '\nNext:\n'
    printf '  • Open a new shell and ensure ~/.local/bin plus ~/.local/share/mise/shims are on PATH.\n'
    printf "  • The linked fish config activates mise automatically; for bash/zsh, add mise activation to your shell rc (for example: eval \"\\\$(~/.local/bin/mise activate bash)\").\n"
    if $DO_AI_TOOLS; then
        printf '  • AI/coding-agent tooling was requested with ./install-linux --ai-tools.\n'
    else
        printf '  • Run ./install-linux --ai-tools to install the generalized AI/coding-agent tooling stack.\n'
    fi
}

main "$@"
