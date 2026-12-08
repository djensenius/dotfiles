#!/usr/bin/env bash
# Raspberry Pi provisioning: apt packages, mise + tools, dotfiles symlinks,
# tmux/neovim/herdr plugins, and optionally the generalized AI/coding-agent
# tooling. Run it with ../install-pi from a clone of this repo.
#
# Safe to re-run: every step is idempotent and skips work already done.

set -euo pipefail

PI_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOTFILES_DIR="$(cd "$PI_DIR/.." && pwd)"
# shellcheck source=scripts/lib/herdr-app-settings.sh disable=SC1091
. "$DOTFILES_DIR/scripts/lib/herdr-app-settings.sh"
# shellcheck source=scripts/lib/terminfo.sh disable=SC1091
. "$DOTFILES_DIR/scripts/lib/terminfo.sh"
# Filled in by detect_target_user and init_logging, once HOME is known to
# point at the account being provisioned rather than root's.
TARGET_USER=""
DEMOTE_USER=""
LOG_FILE=""
BACKUP_DIR=""

DO_APT=true
DO_MISE=true
DO_LINKS=true
DO_TMUX=true
DO_NVIM=true
DO_HERDR=true
DO_AI_TOOLS=false
SET_FISH_SHELL=false
DRY_RUN=false
ASSUME_YES=false
FORCE=false

APT_PACKAGES=(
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
    build-essential
    pkg-config
    libssl-dev
    python3
    python3-pip
    python3-venv
    btop
    tmuxinator
    # Terminfo for SSH sessions from Kitty (xterm-kitty) and Ghostty
    # (ncurses' ghostty entry; xterm-ghostty is aliased to it below).
    kitty-terminfo
    ncurses-term
)

# ---------------------------------------------------------------- output ----

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'; C_RED=$'\033[31m'
    C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_RESET=$'\033[0m'
else
    C_BOLD=''; C_DIM=''; C_RED=''; C_GREEN=''; C_YELLOW=''; C_RESET=''
fi

log_to_file() {
    [ -n "$LOG_FILE" ] || return 0
    printf '[%s] %s\n' "$(date '+%F %T')" "$*" >>"$LOG_FILE"
}

log()  { printf '%s\n' "$*"; log_to_file "$*"; }
step() { printf '\n%s==> %s%s\n' "$C_BOLD" "$*" "$C_RESET"; log_to_file "==> $*"; }
ok()   { log "${C_GREEN}✓${C_RESET} $*"; }
skip() { log "${C_DIM}·${C_RESET} $*"; }
warn() { log "${C_YELLOW}⚠${C_RESET} $*"; }
die()  { log "${C_RED}✗${C_RESET} $*"; exit 1; }

have() { command -v "$1" >/dev/null 2>&1; }

# A dry run must leave the disk untouched, including whatever INSTALL_PI_LOG
# points at, which a real run truncates. It has nothing worth keeping either —
# every line also goes to the terminal — so it logs to /dev/null rather than a
# temporary file it would have to clean up.
init_logging() {
    if $DRY_RUN; then
        LOG_FILE=/dev/null
        return 0
    fi
    LOG_FILE="${INSTALL_PI_LOG:-$HOME/install-pi.log}"
    local dir
    dir="$(dirname "$LOG_FILE")"
    run_as_user mkdir -p "$dir" 2>/dev/null || mkdir -p "$dir" 2>/dev/null || true
    # install(1) so the file belongs to the target user, not root, when this
    # was started with sudo.
    run_as_user install -m 644 /dev/null "$LOG_FILE" 2>/dev/null ||
        : >"$LOG_FILE" ||
        { printf 'Cannot write to log file %s\n' "$LOG_FILE" >&2; exit 1; }
}

show_help() {
    cat <<'EOF'
install-pi — provision a Raspberry Pi with these dotfiles and tools

Usage: ./install-pi [OPTIONS]

Runs, in order:
  1. apt packages (git, build tools, python, ...)
  2. mise, from its own apt repository
  3. dotfiles symlinks into ~/.config
  4. pi/mise.toml -> ~/.config/mise/config.toml, then `mise install`
  5. tmux plugin manager + plugins
  6. neovim plugin sync (headless)
  7. herdr marketplace plugins
  8. optional AI/coding-agent tooling stack (with --ai-tools)

Options:
  --skip-apt        Do not touch apt (no package installs, no mise repo)
  --skip-mise       Do not install mise or its tool manifest
  --skip-links      Do not create ~/.config symlinks
  --skip-tmux       Do not install tmux plugins
  --skip-nvim       Do not sync neovim plugins
  --skip-herdr      Do not install herdr plugins
  --ai-tools        After Pi setup, install the full AI/coding-agent tooling stack
  --fish-shell      Make the mise-managed fish your login shell (chsh)
  --force           Replace existing configs (desktop Herdr App settings are always backed up)
  --dry-run         Print what would run without changing anything
  --yes, -y         Do not prompt for confirmation
  --help, -h        Show this help

Environment:
  INSTALL_PI_LOG    Log file path (default: ~/install-pi.log). --dry-run does
                    not write a log, and leaves this file alone.

Everything is idempotent — re-run it after `git pull` to pick up changes.
EOF
}

# ------------------------------------------------------------ privileges ----

SUDO=""

# Work out whose machine this actually is. Under `sudo ./install-pi` the
# process is root but the account being provisioned is $SUDO_USER, so HOME is
# repointed and every non-privileged command is demoted back to that user —
# otherwise the symlinks, plugin checkouts and chsh would all land on root.
detect_target_user() {
    if [ "$(id -u)" -ne 0 ]; then
        TARGET_USER="$(id -un)"
        DEMOTE_USER=""
        return 0
    fi

    if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
        TARGET_USER="$SUDO_USER"
        DEMOTE_USER="$SUDO_USER"
    else
        TARGET_USER="root"
        DEMOTE_USER=""
    fi

    local home
    home="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
    [ -n "$home" ] ||
        printf 'Cannot resolve the home directory of %s\n' "$TARGET_USER" >&2
    [ -n "$home" ] || exit 1
    export HOME="$home"
    export USER="$TARGET_USER" LOGNAME="$TARGET_USER"
}

setup_sudo() {
    if [ "$(id -u)" -eq 0 ]; then
        SUDO=""
        skip "Running as root; sudo not needed"
        return
    fi
    have sudo || die "Not root and sudo is not installed. Re-run as root, or install sudo."
    SUDO="sudo"
    if sudo -n true 2>/dev/null; then
        ok "sudo available without a password prompt"
    else
        log "sudo needs your password for the apt steps."
        $DRY_RUN || sudo -v || die "Could not obtain sudo privileges"
    fi
}

# Run a command as root (or directly, when already root).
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

# apt-get as root, never prompting for interactive config.
apt_get() {
    as_root env DEBIAN_FRONTEND=noninteractive apt-get "$@"
}

# Run a command as the account being provisioned. PATH is passed through
# explicitly because sudo resets it, and later phases rely on the mise shims
# this script prepends.
run_as_user() {
    if [ -n "$DEMOTE_USER" ]; then
        sudo -u "$DEMOTE_USER" -H env "PATH=$PATH" "$@"
    else
        "$@"
    fi
}

as_user() {
    if $DRY_RUN; then
        log "${C_DIM}[dry-run] $*${C_RESET}"
        return 0
    fi
    run_as_user "$@"
}

# as_user with the command's own chatter captured in the log instead of the
# terminal. A dry run has nothing to capture and must show the planned command,
# so it skips the redirect.
as_user_quiet() {
    if $DRY_RUN; then
        as_user "$@"
        return 0
    fi
    as_user "$@" >>"$LOG_FILE" 2>&1
}

# Run a command with its output on the terminal *and* in the log. pipefail
# means the command's own exit status still wins over tee's.
tee_log() {
    "$@" 2>&1 | tee -a "$LOG_FILE"
}

# ---------------------------------------------------------------- checks ----

preflight() {
    step "Preflight"

    [ "$(uname -s)" = "Linux" ] ||
        die "install-pi targets Raspberry Pi OS / Debian. On macOS use the README's manual steps."

    if $DO_APT; then
        have apt-get || die "apt-get not found — this script only supports Debian-based systems."
    fi

    local arch
    arch="$(uname -m)"
    case "$arch" in
        aarch64|arm64) ok "Architecture: $arch" ;;
        *) warn "Architecture is $arch, not aarch64. Several tools in pi/mise.toml publish aarch64 binaries only and will fail to install." ;;
    esac

    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        ok "OS: $(. /etc/os-release && echo "$PRETTY_NAME")"
    fi

    [ -d "$DOTFILES_DIR/fish" ] ||
        die "$DOTFILES_DIR does not look like the dotfiles repo (no fish/ directory)."
    ok "Dotfiles: $DOTFILES_DIR"
    ok "Provisioning: $TARGET_USER (home: $HOME)"
    if $DRY_RUN; then
        ok "Log: not written (dry run)"
    else
        ok "Log: $LOG_FILE"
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

# ------------------------------------------------------------------ apt ------

install_apt_packages() {
    $DO_APT || { skip "Skipping apt packages (--skip-apt)"; return; }
    step "Installing apt packages"

    tee_log apt_get update

    # One batch is much faster, but a single unavailable package (tmuxinator is
    # not in every Debian release) would abort the lot — so fall back to
    # installing individually and only warn about what is genuinely missing.
    if tee_log apt_get install -y --no-install-recommends "${APT_PACKAGES[@]}"; then
        ok "Installed ${#APT_PACKAGES[@]} apt packages"
    else
        warn "Batch install failed; retrying package by package"
        local pkg failed=()
        for pkg in "${APT_PACKAGES[@]}"; do
            apt_get install -y --no-install-recommends "$pkg" >>"$LOG_FILE" 2>&1 ||
                failed+=("$pkg")
        done
        if [ ${#failed[@]} -gt 0 ]; then
            warn "Unavailable on this release: ${failed[*]}"
        fi
        ok "Installed remaining apt packages"
    fi

    ensure_locale
    install_ghostty_terminfo_alias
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

ensure_locale() {
    # fish, neovim and the Catppuccin/nerd-font glyphs all assume a UTF-8
    # locale; Raspberry Pi OS Lite ships without one generated. Any UTF-8
    # locale will do, so a Pi already set to en_GB.UTF-8 keeps its own regional
    # settings rather than being switched to en_US.
    local existing
    # grep exits 1 when a fresh Raspberry Pi OS Lite image has no UTF-8 locale
    # at all, which is precisely the case this function exists to handle, so
    # the no-match status must not trip `set -e`.
    existing="$(locale -a 2>/dev/null | grep -iE '\.utf-?8$' | head -1 || true)"
    if [ -n "$existing" ]; then
        skip "UTF-8 locale already available ($existing)"
        return
    fi
    log "Generating en_US.UTF-8 locale"
    as_root sed -i 's/^# *en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen
    as_root locale-gen
    as_root update-locale LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
    ok "Locale set to en_US.UTF-8"
}

# ----------------------------------------------------------------- mise ------

install_mise() {
    $DO_MISE || { skip "Skipping mise (--skip-mise)"; return; }
    step "Installing mise"

    if have mise; then
        ok "mise already installed ($(mise --version 2>/dev/null | head -1))"
        return
    fi

    if ! $DO_APT; then
        # --skip-apt rules out mise's apt repository, so use its own installer.
        log "Installing mise via https://mise.run (apt steps skipped)"
        as_user bash -c 'curl -fsSL https://mise.run | sh'
        export PATH="$HOME/.local/bin:$PATH"
        if ! have mise && ! $DRY_RUN; then
            die "mise install failed"
        fi
        ok "mise installed to ~/.local/bin/mise"
        return
    fi

    as_root install -dm 755 /etc/apt/keyrings
    if [ ! -s /etc/apt/keyrings/mise-archive-keyring.gpg ]; then
        if $DRY_RUN; then
            log "${C_DIM}[dry-run] fetch mise gpg key -> /etc/apt/keyrings/mise-archive-keyring.gpg${C_RESET}"
        else
            wget -qO - https://mise.jdx.dev/gpg-key.pub |
                gpg --dearmor |
                as_root tee /etc/apt/keyrings/mise-archive-keyring.gpg >/dev/null
        fi
    fi

    local arch line
    arch="$(dpkg --print-architecture 2>/dev/null || echo arm64)"
    line="deb [signed-by=/etc/apt/keyrings/mise-archive-keyring.gpg arch=$arch] https://mise.jdx.dev/deb stable main"
    if $DRY_RUN; then
        log "${C_DIM}[dry-run] write /etc/apt/sources.list.d/mise.list${C_RESET}"
    else
        printf '%s\n' "$line" | as_root tee /etc/apt/sources.list.d/mise.list >/dev/null
    fi

    tee_log apt_get update
    tee_log apt_get install -y mise
    ok "mise installed from its apt repository"
}

install_mise_tools() {
    $DO_MISE || { skip "Skipping mise tools (--skip-mise)"; return; }
    step "Installing tools with mise"

    if ! have mise && ! $DRY_RUN; then
        warn "mise not on PATH; skipping tool install"
        return 0
    fi

    local mise_dir="$HOME/.config/mise"
    local mise_config="$mise_dir/config.toml"

    # On a workstation ~/.config/mise is a symlink to this repo's mise/ (see
    # fish/config.fish). Writing config.toml through it would rewrite the repo's
    # own workstation manifest, so the link is replaced by a real directory.
    ensure_real_dir "$mise_dir"

    # A copy, not a symlink: mise treats a config resolved through a symlink
    # into the repo as non-global. That also means an existing symlink has to
    # go first, or cp would follow it and overwrite the file it points at
    # (mise/config.toml in this repo, for anyone who linked the workstation
    # manifest there).
    if [ -e "$mise_config" ] || [ -L "$mise_config" ]; then
        if ! $FORCE && ! cmp -s "$PI_DIR/mise.toml" "$mise_config" 2>/dev/null; then
            backup_path "$mise_config"
        else
            as_user rm -f "$mise_config"
        fi
    fi
    as_user cp "$PI_DIR/mise.toml" "$mise_config"
    ok "Wrote ~/.config/mise/config.toml from pi/mise.toml"

    # mise recognizes <repo>/mise/config.toml as a project manifest when this
    # script is launched from the clone. Explicitly ignore it and run from the
    # global config directory so workstation-only tools are never merged into
    # the Pi installation.
    local ignored_config_paths="$DOTFILES_DIR/mise/config.toml"
    if [ -n "${MISE_IGNORED_CONFIG_PATHS:-}" ]; then
        ignored_config_paths="${MISE_IGNORED_CONFIG_PATHS}:$ignored_config_paths"
    fi
    as_user env "MISE_IGNORED_CONFIG_PATHS=$ignored_config_paths" \
        mise -C "$mise_dir" trust "$mise_config"
    log "Running mise install (downloads prebuilt binaries; a few minutes on a Pi)"
    tee_log as_user env "MISE_IGNORED_CONFIG_PATHS=$ignored_config_paths" \
        mise -C "$mise_dir" install
    ok "mise tools installed"

    # Later phases (tmux plugins, nvim sync, herdr) need the freshly installed
    # binaries in this shell's PATH.
    local shims="$HOME/.local/share/mise/shims"
    if [ -d "$shims" ]; then
        export PATH="$shims:$PATH"
    fi
    return 0
}

# ---------------------------------------------------------------- links ------

# Move <target> into the backup tree, keeping its path relative to $HOME so
# that two configs sharing a basename (~/.config/gh/config.yml and
# ~/.config/gh-dash/config.yml) cannot overwrite each other's backup.
backup_path() {
    local target="$1" preserve_contents="${2:-false}" rel dest base suffix=1
    rel="${target#"$HOME"/}"
    if $preserve_contents && [ "$rel" = "$target" ]; then
        rel="$(basename "$target")"
    fi
    dest="$BACKUP_DIR/$rel"
    if $preserve_contents; then
        base="$dest"
        while [ -e "$dest" ] || [ -L "$dest" ]; do
            dest="$base.$suffix"
            suffix=$((suffix + 1))
        done
        herdr_app_backup_to "$target" "$dest" as_user || return 1
    else
        as_user mkdir -p "$(dirname "$dest")"
        as_user mv "$target" "$dest"
    fi
    warn "Backed up ${target/#$HOME/\~} to ${dest/#$HOME/\~}"
}

# Make sure <path> is a real directory. A symlink there — the workstation
# layout links ~/.config/mise into this repo, and ~/.config/herdr could be
# linked the same way — would send everything written "inside" it into the
# clone instead.
ensure_real_dir() {
    local dir="$1"
    if [ -L "$dir" ]; then
        if $FORCE; then
            as_user rm -f "$dir"
        else
            backup_path "$dir"
        fi
    fi
    as_user mkdir -p "$dir"
}

remove_legacy_herdr_fish_link() {
    local target="$HOME/.local/bin/herdr-fish"
    local legacy_src="$DOTFILES_DIR/herdr/scripts/herdr-fish.sh"

    if [ -L "$target" ] && [ "$(readlink "$target")" = "$legacy_src" ]; then
        as_user rm -f "$target"
        ok "Removed legacy Herdr fish wrapper link: ${target/#$HOME/~}"
    fi
}

# link_config <repo-relative source> <absolute target>
link_config() {
    local src="$DOTFILES_DIR/$1" target="$2"

    if [ ! -e "$src" ]; then
        warn "Missing in repo, not linked: $1"
        return
    fi

    if [ -L "$target" ] && [ "$(readlink "$target")" = "$src" ]; then
        skip "Already linked: ${target/#$HOME/\~}"
        return
    fi

    if [ -e "$target" ] || [ -L "$target" ]; then
        if $FORCE; then
            as_user rm -rf "$target"
        else
            backup_path "$target"
        fi
    fi

    as_user mkdir -p "$(dirname "$target")"
    # -n so a re-run replaces a symlink rather than dereferencing it and
    # creating a nested copy inside the target directory.
    as_user ln -sfn "$src" "$target"
    ok "Linked ${target/#$HOME/\~} -> $1"
}

link_configs() {
    $DO_LINKS || { skip "Skipping symlinks (--skip-links)"; return; }
    step "Linking config files"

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

    # herdr keeps live sockets, logs and its own plugin checkouts in
    # ~/.config/herdr, so the directory itself must stay real — link only the
    # pieces this repo owns.
    ensure_real_dir "$HOME/.config/herdr"
    link_config herdr/config.toml "$HOME/.config/herdr/config.toml"
    link_config herdr/scripts "$HOME/.config/herdr/scripts"
    remove_legacy_herdr_fish_link
    # Unlike unrelated Pi targets, personal desktop settings survive --force.
    link_herdr_app_settings "$DOTFILES_DIR" true as_user backup_path

    # tmux.conf references this by name, so it has to resolve on PATH.
    link_config scripts/tmux-background-install-indicator.sh \
        "$HOME/.local/bin/tmux-background-install-indicator.sh"
}

# --------------------------------------------------------------- plugins -----

install_tmux_plugins() {
    $DO_TMUX || { skip "Skipping tmux plugins (--skip-tmux)"; return; }
    step "Setting up tmux plugins"

    local tpm="$HOME/.config/tmux/plugins/tpm"
    if [ -d "$tpm/.git" ]; then
        skip "tpm already cloned"
    else
        as_user mkdir -p "$HOME/.config/tmux/plugins"
        as_user git clone --depth 1 https://github.com/tmux-plugins/tpm "$tpm"
        ok "Cloned tpm"
    fi

    # Some plugins still look in the legacy ~/.tmux location.
    as_user mkdir -p "$HOME/.tmux/plugins"
    if [ ! -e "$HOME/.tmux/plugins/tpm" ]; then
        as_user ln -sfn "$tpm" "$HOME/.tmux/plugins/tpm"
    fi

    if ! have tmux && ! $DRY_RUN; then
        warn "tmux not on PATH; skipping plugin install (re-run after opening a new shell)"
        return
    fi

    # tmux-thumbs and tmux-floax build with cargo, so this needs the mise rust.
    log "Installing tmux plugins (a couple of these build from source)"
    if as_user_quiet "$tpm/bin/install_plugins"; then
        ok "tmux plugins installed"
    else
        warn "Some tmux plugins failed to install — see $LOG_FILE"
    fi
}

sync_neovim() {
    $DO_NVIM || { skip "Skipping neovim sync (--skip-nvim)"; return; }
    step "Syncing neovim plugins"

    if ! have nvim && ! $DRY_RUN; then
        warn "nvim not on PATH; skipping (run 'nvim' once to let lazy.nvim bootstrap)"
        return
    fi

    log "Running lazy.nvim sync headless (a few minutes on a first run)"
    if as_user_quiet nvim --headless "+Lazy! sync" +qa; then
        ok "Neovim plugins synced"
    else
        warn "Neovim plugin sync reported errors — see $LOG_FILE"
    fi
}

install_herdr_plugins() {
    $DO_HERDR || { skip "Skipping herdr plugins (--skip-herdr)"; return; }
    step "Installing herdr plugins"

    if ! have herdr && ! $DRY_RUN; then
        warn "herdr not on PATH; skipping plugin install"
        return
    fi

    # herdr-navigator <= v0.3.1 shipped under the plugin id `herdr-picker-plus`.
    # The config binds `herdr-navigator.*`, so the stale id has to go or the
    # rebuilt plugin cannot claim its actions. install.sh does the same.
    if ! $DRY_RUN && run_as_user herdr plugin list 2>/dev/null | grep '^- herdr-picker-plus ' >/dev/null; then
        as_user_quiet herdr plugin uninstall herdr-picker-plus ||
            warn "Failed to remove the legacy herdr plugin herdr-picker-plus"
    fi

    local plugin failed=()
    for plugin in \
        paulbkim-dev/vim-herdr-navigation \
        JanTvrdik/herdr-command-palette \
        rmarganti/herdr-pluck \
        Tyru5/herdr-floax \
        thanhdat77/herdr-navigator \
        iurysza/termscope; do
        as_user_quiet herdr plugin install "$plugin" --yes ||
            failed+=("$plugin")
    done
    if [ ${#failed[@]} -gt 0 ]; then
        warn "Failed to install herdr plugins: ${failed[*]} — see $LOG_FILE"
    else
        ok "herdr plugins installed"
    fi
}

install_ai_tools() {
    $DO_AI_TOOLS || return 0
    step "Installing AI/coding-agent tools"

    local installer="$DOTFILES_DIR/ai-tools/install.sh"
    if [ ! -x "$installer" ]; then
        die "AI tools installer not executable: $installer"
    fi
    if $DRY_RUN; then
        log "${C_DIM}[dry-run] $installer${C_RESET}"
        return 0
    fi
    as_user "$installer"
}

# ------------------------------------------------------------ login shell ----

set_login_shell() {
    $SET_FISH_SHELL || return 0
    step "Making fish the login shell"

    local fish_path
    # mise which / command -v are read-only, so a dry run resolves the real
    # path rather than guessing at mise's backend-specific install layout.
    fish_path="$(run_as_user mise which fish 2>/dev/null || true)"
    [ -n "$fish_path" ] || fish_path="$(command -v fish || true)"
    if [ -z "$fish_path" ]; then
        if $DRY_RUN; then
            log "${C_DIM}[dry-run] fish is not installed yet; its path would come from 'mise which fish' after step 4${C_RESET}"
        else
            warn "fish not found; not changing the login shell"
        fi
        return 0
    fi

    local current_shell
    current_shell="$(getent passwd "$TARGET_USER" | cut -d: -f7)"
    if [ "$current_shell" = "$fish_path" ]; then
        skip "fish is already $TARGET_USER's login shell"
        return
    fi

    if ! grep -qxF "$fish_path" /etc/shells 2>/dev/null; then
        if $DRY_RUN; then
            log "${C_DIM}[dry-run] append $fish_path to /etc/shells${C_RESET}"
        else
            printf '%s\n' "$fish_path" | as_root tee -a /etc/shells >/dev/null
        fi
    fi

    # chsh runs as root and names the account explicitly: as the user it would
    # prompt for a password, and under sudo it would retarget root's shell.
    if as_root chsh -s "$fish_path" "$TARGET_USER"; then
        warn "Your login shell now depends on mise. Open a second SSH session and confirm it works before closing this one."
        ok "Login shell for $TARGET_USER set to $fish_path"
    else
        warn "chsh failed; run: chsh -s $fish_path $TARGET_USER"
    fi
}

# ----------------------------------------------------------------- main ------

main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --skip-apt)    DO_APT=false ;;
            --skip-mise)   DO_MISE=false ;;
            --skip-links)  DO_LINKS=false ;;
            --skip-tmux)   DO_TMUX=false ;;
            --skip-nvim)   DO_NVIM=false ;;
            --skip-herdr)  DO_HERDR=false ;;
            --ai-tools)    DO_AI_TOOLS=true ;;
            --fish-shell)  SET_FISH_SHELL=true ;;
            --force)       FORCE=true ;;
            --dry-run)     DRY_RUN=true ;;
            --yes|-y)      ASSUME_YES=true ;;
            --help|-h)     show_help; exit 0 ;;
            *) printf 'Unknown option: %s\nUse --help for usage.\n' "$1" >&2; exit 1 ;;
        esac
        shift
    done

    detect_target_user
    init_logging
    BACKUP_DIR="$HOME/.dotfiles-backup/$(date +%Y%m%d-%H%M%S)"

    local start_time
    start_time=$(date +%s)

    printf '%s🍓 install-pi — Raspberry Pi dotfiles setup%s\n' "$C_BOLD" "$C_RESET"
    if $DRY_RUN; then
        log "${C_YELLOW}Dry run: nothing will be changed${C_RESET}"
    fi

    preflight
    # Both apt and /etc/shells need root; everything else runs as you.
    if $DO_APT || $SET_FISH_SHELL; then
        setup_sudo
    fi
    install_apt_packages
    install_mise
    link_configs
    install_mise_tools
    install_tmux_plugins
    sync_neovim
    install_herdr_plugins
    set_login_shell
    install_ai_tools

    local elapsed=$(( $(date +%s) - start_time ))
    step "Done in $((elapsed / 60))m $((elapsed % 60))s"
    $DRY_RUN || log "Log: $LOG_FILE"
    if [ -d "$BACKUP_DIR" ]; then
        log "Replaced configs were backed up to $BACKUP_DIR"
    fi
    printf '\nNext:\n'
    printf '  • Open a new shell so mise shims are on PATH.\n'
    if $SET_FISH_SHELL; then
        printf '  • Verify fish works in a second SSH session before closing this one.\n'
    else
        printf '  • Run ./install-pi --fish-shell to make fish your login shell.\n'
    fi
    if $DO_AI_TOOLS; then
        printf '  • AI/coding-agent tooling was requested with ./install-pi --ai-tools; re-run it after related updates.\n'
    else
        printf '  • Run ./install-pi --ai-tools to install the full AI/coding-agent tooling stack (Pi, Herdr, subagents, memory, browser).\n'
    fi
    printf "  • Sync shell history: atuin login -u <user>\n"
}

main "$@"
