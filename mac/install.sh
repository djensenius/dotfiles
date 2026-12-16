#!/usr/bin/env bash
# Homebrew-aware macOS bootstrapper for this dotfiles repository.
# Safe to re-run: it checks each item and only creates missing or drifted pieces.

set -euo pipefail

MAC_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOTFILES_DIR="$(cd -P "$MAC_DIR/.." && pwd)"

DRY_RUN=false
CHECK_MODE=false
INSTALL_APPS=false
DRIFT_MODE=false
ADOPT_GITCONFIG=false
SET_FISH_SHELL=false
ASSUME_YES=false
ONLY_SECTIONS=""
SKIP_SECTIONS=""
BREW_CATEGORIES=""
BREW_CATEGORIES_SET=false
MENU_SELECTION=""
BOOTSTRAP_STATE=""
HOMEBREW_PREFIXES="${INSTALL_MAC_HOMEBREW_PREFIXES:-/opt/homebrew /usr/local}"
FAILED=0
DRIFT=0
CHANGES=0
WARNINGS=0
BACKUP_DIR=""
HERDR_REPAIR_DEFERRED=false
LINKS_FILE="${INSTALL_MAC_LINKS_FILE:-$MAC_DIR/links.txt}"
# Manual source reconciliation: each entry is "mise-tool:homebrew-formula".
# The list is intentionally explicit so mise/config.toml changes cannot make this
# installer uninstall newly named Homebrew formulae without a code review.
MISE_OWNED_HOMEBREW_FORMULAE=(
    jactionlint:actionlint
)

# common.sh is shellchecked on its own; CI runs shellcheck without -x.
# shellcheck source=mac/lib/common.sh disable=SC1091
. "$MAC_DIR/lib/common.sh"
# shellcheck source=scripts/lib/herdr-app-settings.sh disable=SC1091
. "$DOTFILES_DIR/scripts/lib/herdr-app-settings.sh"

ALL_SECTIONS=(preflight brew links mise herdr-plugins tmux nvim agent-stack shell)

show_help() {
    cat <<'EOF'
install-mac — provision a macOS workstation with these dotfiles and tools

Usage: ./install-mac [OPTIONS]

Runs, in order:
  preflight       Darwin, Xcode Command Line Tools and Homebrew
  brew            Install the selected Homebrew categories (mac/Brewfile by default)
  links           Dotfile links from mac/links.txt plus gh/herdr/herdr-app/gitconfig rules
  mise            mise trust, then mise install (never upgrade); --check probes missing tools
  herdr-plugins   Install only missing Herdr plugins from herdr/plugins.txt
  tmux            Clone TPM if missing, then run TPM install_plugins
  nvim            nvim --headless '+Lazy! sync' +qa
  agent-stack     ./ai-tools/install.sh (default; skip with --skip agent-stack)
  shell           Only with --fish-shell, add brew fish to /etc/shells and chsh

Options:
  --dry-run             Print planned changes without changing anything
  --check               Read-only check; exits 2 when drift is found
  --only a,b            Run only the named sections
  --skip a,b            Skip the named sections
  --categories a,b      Install only the named Homebrew categories
  --apps                Add all mac/Brewfile.apps categories to the selection
  --drift               Compare installed Homebrew items against both full Brewfiles
  --adopt-gitconfig     Move an existing ~/.gitconfig to ~/.gitconfig.local,
                        backing up any existing local file, then link repo config
  --fish-shell          Offer to make Homebrew fish the login shell
  --yes, -y             Accept confirmations, including Homebrew installation
  --help, -h            Show this help

With stdin and stdout on a terminal, choose setup sections and Homebrew
categories unless --only, --skip, --categories, --check, --dry-run, --drift,
or --yes is given. Otherwise mac/Brewfile is used unless --categories selects
specific blocks; mac/Brewfile.apps is opt-in via --apps or --categories.
In the menu, --apps checks all app categories initially; you can uncheck them.

Missing Command Line Tools and Homebrew are installed only with consent.
If Apple's installer opens a dialog, finish it and rerun the same command.
--check, --dry-run, and --drift do not install either prerequisite.

Homebrew categories ([x] = interactive default):
EOF
    local id state desc
    while IFS=$'\t' read -r id state desc; do
        printf '  [%s] %-18s %s\n' "$state" "$id" "$desc"
    done < <(brew_category_table)
    printf '\nExit codes: 0 ok, 1 a section failed, 2 drift under --check, 64 usage.\n'
}

valid_section() {
    local wanted="$1" section
    for section in "${ALL_SECTIONS[@]}"; do
        [ "$wanted" = "$section" ] && return 0
    done
    return 1
}

validate_section_list() {
    local list="$1" item old_ifs
    [ -n "$list" ] || return 0
    old_ifs=$IFS
    IFS=,
    # shellcheck disable=SC2086 # intentional word splitting on comma-separated sections
    set -- $list
    IFS=$old_ifs
    for item in "$@"; do
        [ -n "$item" ] || usage_error "empty section name in '$list'"
        valid_section "$item" || usage_error "unknown section '$item'"
    done
}

list_contains() {
    local list="$1" wanted="$2" item old_ifs
    [ -n "$list" ] || return 1
    old_ifs=$IFS
    IFS=,
    # shellcheck disable=SC2086 # intentional word splitting on comma-separated sections
    set -- $list
    IFS=$old_ifs
    for item in "$@"; do
        [ "$item" = "$wanted" ] && return 0
    done
    return 1
}

selected_section() {
    local section_name="$1"
    if [ -n "$ONLY_SECTIONS" ] && ! list_contains "$ONLY_SECTIONS" "$section_name"; then
        return 1
    fi
    if list_contains "$SKIP_SECTIONS" "$section_name"; then
        return 1
    fi
    return 0
}

# Homebrew categories come from "# category: <id>" markers in the Brewfiles; the
# comment line after a marker describes it.
brew_category_table() {
    awk -v all_apps="${1:-false}" '
        FNR == 1 { apps = (FILENAME ~ /Brewfile\.apps$/); pending = "" }
        /^# category: / { pending = $3; next }
        pending != "" {
            desc = ""
            if ($0 ~ /^# /) { desc = $0; sub(/^# /, "", desc) }
            mark = (!apps || all_apps == "true" || pending == "productivity-apps") ? "x" : " "
            print pending "\t" mark "\t" desc
            pending = ""
        }
    ' "$MAC_DIR/Brewfile" "$MAC_DIR/Brewfile.apps"
}

validate_category_list() {
    local list="$1" item known
    local -a items
    case "$list" in
        ''|,*|*,|*,,*) usage_error "empty category name in '$list'" ;;
    esac
    [[ "$list" != *$'\n'* ]] || usage_error "--categories needs a comma-separated list on one line"
    known="$(brew_category_table | cut -f1)"
    IFS=, read -r -a items <<<"$list"
    for item in "${items[@]}"; do
        grep -Fx -q -- "$item" <<<"$known" || usage_error "unknown Homebrew category '$item' (see --help)"
    done
}

include_app_categories() {
    local id
    while IFS= read -r id; do
        case ",$BREW_CATEGORIES," in
            *",$id,"*) ;;
            *) BREW_CATEGORIES="${BREW_CATEGORIES:+$BREW_CATEGORIES,}$id" ;;
        esac
    done < <(awk '/^# category: / { print $3 }' "$MAC_DIR/Brewfile.apps")
}

can_prompt() { [ -t 0 ] && [ -t 1 ]; }

should_show_menu() {
    can_prompt && ! $BREW_CATEGORIES_SET && ! $CHECK_MODE && ! $DRY_RUN &&
        ! $DRIFT_MODE && ! $ASSUME_YES && [ -z "$ONLY_SECTIONS$SKIP_SECTIONS" ]
}

# Rows are tab-separated ID, check mark and optional description. Read menu
# input from the terminal (not the stream used to build the rows).
checkbox_menu() {
    local title="$1" row id mark desc input token count i
    local -a ids descs marks tokens
    shift
    count=$#
    [ "$count" -gt 0 ] || { fail "no choices found for $title"; return 1; }
    for row in "$@"; do
        IFS=$'\t' read -r id mark desc <<<"$row"
        ids+=("$id")
        marks+=("$mark")
        descs+=("$desc")
    done

    while :; do
        printf '\n%s ([x] = selected):\n' "$title"
        i=0
        while [ "$i" -lt "$count" ]; do
            printf '  %2d. [%s] %-18s %s\n' "$((i + 1))" "${marks[$i]}" "${ids[$i]}" "${descs[$i]}"
            i=$((i + 1))
        done
        printf 'Toggle numbers (e.g. "3 10"), a = all, n = none, Enter = continue, q = quit: '
        if ! IFS= read -r input; then
            printf '\n'
            fail "selection cancelled (input closed)"
            return 1
        fi
        case "$input" in
            '') break ;;
            q|Q) fail "selection cancelled"; return 1 ;;
            a|A|n|N)
                i=0
                while [ "$i" -lt "$count" ]; do
                    case "$input" in a|A) marks[i]=x ;; *) marks[i]=' ' ;; esac
                    i=$((i + 1))
                done
                continue
                ;;
        esac
        [[ "$input" =~ [^[:space:],] ]] || continue
        read -r -a tokens <<<"${input//,/ }"
        for token in "${tokens[@]}"; do
            case "$token" in
                *[!0-9]*) printf 'ignored "%s": choose a listed number\n' "$token"; continue ;;
            esac
            if [ "${#token}" -gt 3 ] || [ "$((10#$token))" -lt 1 ] || [ "$((10#$token))" -gt "$count" ]; then
                printf 'ignored "%s": choose a listed number\n' "$token"
                continue
            fi
            i=$((10#$token - 1))
            if [ "${marks[$i]}" = x ]; then marks[i]=' '; else marks[i]=x; fi
        done
    done

    MENU_SELECTION=""
    i=0
    while [ "$i" -lt "$count" ]; do
        if [ "${marks[$i]}" = x ]; then
            MENU_SELECTION="${MENU_SELECTION:+$MENU_SELECTION,}${ids[$i]}"
        fi
        i=$((i + 1))
    done
}

select_interactive_options() {
    local name row
    local -a rows
    for name in "${ALL_SECTIONS[@]}"; do
        if [ "$name" = shell ] && ! $SET_FISH_SHELL; then
            continue
        fi
        rows+=("$name"$'\tx')
    done
    checkbox_menu "Setup sections to run" "${rows[@]}" || return 1
    ONLY_SECTIONS="$MENU_SELECTION"
    if [ -z "$ONLY_SECTIONS" ]; then
        SKIP_SECTIONS="$(join_by_comma "${ALL_SECTIONS[@]}")"
    fi
    if selected_section brew; then
        rows=()
        while IFS= read -r row; do
            rows+=("$row")
        done < <(brew_category_table "$INSTALL_APPS")
        checkbox_menu "Homebrew categories to install" ${rows[@]+"${rows[@]}"} || return 1
        BREW_CATEGORIES="$MENU_SELECTION"
        BREW_CATEGORIES_SET=true
        ok "Homebrew categories selected: ${BREW_CATEGORIES:-none}"
    fi
}

parse_args() {
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --dry-run)
                DRY_RUN=true
                ;;
            --check)
                CHECK_MODE=true
                ;;
            --only)
                [ -n "${2:-}" ] || usage_error "--only needs a comma-separated list"
                ONLY_SECTIONS="$2"
                shift
                ;;
            --only=*)
                ONLY_SECTIONS="${1#--only=}"
                [ -n "$ONLY_SECTIONS" ] || usage_error "--only needs a comma-separated list"
                ;;
            --skip)
                [ -n "${2:-}" ] || usage_error "--skip needs a comma-separated list"
                SKIP_SECTIONS="$2"
                shift
                ;;
            --skip=*)
                SKIP_SECTIONS="${1#--skip=}"
                [ -n "$SKIP_SECTIONS" ] || usage_error "--skip needs a comma-separated list"
                ;;
            --categories)
                [ -n "${2:-}" ] || usage_error "--categories needs a comma-separated list"
                BREW_CATEGORIES="$2"
                BREW_CATEGORIES_SET=true
                shift
                ;;
            --categories=*)
                BREW_CATEGORIES="${1#--categories=}"
                [ -n "$BREW_CATEGORIES" ] || usage_error "--categories needs a comma-separated list"
                BREW_CATEGORIES_SET=true
                ;;
            --apps)
                INSTALL_APPS=true
                ;;
            --drift)
                DRIFT_MODE=true
                ;;
            --adopt-gitconfig)
                ADOPT_GITCONFIG=true
                ;;
            --fish-shell)
                SET_FISH_SHELL=true
                ;;
            --yes|-y)
                ASSUME_YES=true
                ;;
            --help|-h)
                show_help
                exit 0
                ;;
            *)
                usage_error "unknown option '$1'"
                ;;
        esac
        shift
    done

    validate_section_list "$ONLY_SECTIONS"
    validate_section_list "$SKIP_SECTIONS"

    if $DRY_RUN && $CHECK_MODE; then
        usage_error "--dry-run and --check are mutually exclusive"
    fi

    if $BREW_CATEGORIES_SET; then
        validate_category_list "$BREW_CATEGORIES"
        if $INSTALL_APPS; then
            include_app_categories
        fi
    fi
}

summary_and_exit() {
    printf '\nsummary changes=%s warnings=%s failed=%s drift=%s\n' \
        "$CHANGES" "$WARNINGS" "$FAILED" "$DRIFT"
    # A failure is more important than drift, even under --check.
    if [ "$FAILED" -ne 0 ]; then
        exit 1
    fi
    if $CHECK_MODE && [ "$DRIFT" -ne 0 ]; then
        exit 2
    fi
    exit 0
}

backup_dir() {
    local base suffix candidate
    if [ -z "$BACKUP_DIR" ]; then
        base="$HOME/.dotfiles-backup/$(date '+%Y%m%d-%H%M%S')"
        candidate="$base"
        suffix=1
        while [ -e "$candidate" ]; do
            candidate="$base-$suffix"
            suffix=$((suffix + 1))
        done
        mkdir -p "$candidate" || return 1
        BACKUP_DIR="$candidate"
    fi
}

backup_path() {
    local target="$1" preserve_contents="${2:-false}" rel dest root suffix base_dest dest_parent
    rel="${target#"$HOME"/}"
    if [ "$rel" = "$target" ]; then
        rel="$(basename "$target")"
    fi
    # Not in a subshell: backup_dir sets BACKUP_DIR once for the whole run.
    if backup_dir; then
        root="$BACKUP_DIR"
    else
        fail "failed to create backup directory under $(pretty_path "$HOME/.dotfiles-backup")"
        return 1
    fi
    dest="$root/$rel"
    base_dest="$dest"
    suffix=1
    while [ -e "$dest" ] || [ -L "$dest" ]; do
        dest="$base_dest.$suffix"
        suffix=$((suffix + 1))
    done
    dest_parent="$(dirname "$dest")"
    if ! mkdir -p "$dest_parent"; then
        fail "failed to create backup parent $(pretty_path "$dest_parent")"
        return 1
    fi
    if $preserve_contents; then
        if ! herdr_app_backup_to "$target" "$dest"; then
            fail "failed to back up $(pretty_path "$target") to $(pretty_path "$dest")"
            return 1
        fi
    elif ! mv "$target" "$dest"; then
        fail "failed to back up $(pretty_path "$target") to $(pretty_path "$dest")"
        return 1
    fi
    warn "backed up $(pretty_path "$target") to $(pretty_path "$dest")"
}

plan_or_backup() {
    local target="$1"
    if $DRY_RUN || $CHECK_MODE; then
        change "would back up $(pretty_path "$target")"
        return 0
    fi
    backup_path "$target"
}

ensure_real_parent_dirs() {
    local target="$1" parent current rel prefix
    parent="$(dirname "$target")"
    case "$parent" in
        "$HOME"|"$HOME"/*) ;;
        *)
            mkdir -p "$parent" || { fail "failed to create directory $(pretty_path "$parent")"; return 1; }
            return 0
            ;;
    esac

    rel="${parent#"$HOME"/}"
    [ "$rel" != "$parent" ] || return 0
    prefix="$HOME"
    while [ -n "$rel" ]; do
        current="$prefix/${rel%%/*}"
        if [ -L "$current" ] && points_into_dotfiles "$current"; then
            if $DRY_RUN || $CHECK_MODE; then
                change "would convert repo symlink parent $(pretty_path "$current") to a real directory"
                return 0
            fi
            backup_path "$current" || return 1
            mkdir -p "$current" || { fail "failed to create directory $(pretty_path "$current")"; return 1; }
            change "converted repo symlink parent $(pretty_path "$current") to a real directory"
        elif [ ! -e "$current" ]; then
            if $DRY_RUN || $CHECK_MODE; then
                change "would create directory $(pretty_path "$current")"
                return 0
            fi
            mkdir -p "$current" || { fail "failed to create directory $(pretty_path "$current")"; return 1; }
            change "created directory $(pretty_path "$current")"
        elif [ ! -d "$current" ]; then
            plan_or_backup "$current" || return 1
            if ! $DRY_RUN && ! $CHECK_MODE; then
                mkdir -p "$current" || { fail "failed to create directory $(pretty_path "$current")"; return 1; }
                change "created directory $(pretty_path "$current")"
            fi
        fi

        if [ "$rel" = "${rel#*/}" ]; then
            break
        fi
        prefix="$current"
        rel="${rel#*/}"
    done
}

ensure_real_dir() {
    local dir="$1"
    ensure_real_parent_dirs "$dir" || return 1

    if [ -d "$dir" ] && [ ! -L "$dir" ]; then
        ok "real directory: $(pretty_path "$dir")"
        return 0
    fi
    # A link to a directory outside this repo is the user's choice; keep it.
    # Only links into the repo (e.g. ~/.config/herdr -> repo/herdr) are replaced.
    if [ -L "$dir" ] && [ -d "$dir" ] && ! points_into_dotfiles "$dir"; then
        ok "directory link kept: $(pretty_path "$dir") -> $(readlink "$dir")"
        return 0
    fi

    if [ -e "$dir" ] || [ -L "$dir" ]; then
        plan_or_backup "$dir" || return 1
    fi

    if $DRY_RUN || $CHECK_MODE; then
        change "would create real directory $(pretty_path "$dir")"
        return 0
    fi

    mkdir -p "$dir" || { fail "failed to create real directory $(pretty_path "$dir")"; return 1; }
    change "created real directory $(pretty_path "$dir")"
}

is_correct_link() {
    local source="$1" target="$2"
    [ -L "$target" ] || return 1
    [ -e "$source" ] || return 1
    same_resolved_path "$target" "$source"
}

check_mise_config_adoption() {
    local source_rel="$1" target_raw="$2" mode="${3:-link}" source target
    [ "$source_rel" = mise ] || return 0
    if $DRY_RUN || $CHECK_MODE; then
        return 0
    fi
    source="$DOTFILES_DIR/mise"
    target="$(expand_home_path "$target_raw")"
    is_correct_link "$source" "$target" && return 0
    if [ "$mode" = realdir ] ||
        { [ "$mode" = link-if-absent ] && { [ -e "$target" ] || [ -L "$target" ]; }; }; then
        return 0
    fi
    if ! bash "$DOTFILES_DIR/mise/check-config.sh" "$source/config.toml"; then
        fail "managed mise config is incompatible; existing configuration kept"
        return 1
    fi
}

link_config() {
    local source_rel="$1" target_raw="$2" mode="${3:-link}" source target
    target="$(expand_home_path "$target_raw")"

    if $HERDR_REPAIR_DEFERRED; then
        case "$target" in
            "$HOME/.config/herdr"|"$HOME/.config/herdr"/*)
                ok "skipping Herdr link while server is running: $(pretty_path "$target")"
                return 0
                ;;
        esac
    fi

    if [ "$mode" = "realdir" ]; then
        ensure_real_dir "$target"
        return $?
    fi

    source="$DOTFILES_DIR/$source_rel"
    if [ ! -e "$source" ]; then
        if [ "$mode" = "optional" ]; then
            ok "optional source missing: $source_rel"
            return 0
        fi
        fail "missing source in repo: $source_rel"
        return 1
    fi

    check_mise_config_adoption "$source_rel" "$target_raw" "$mode" || return 1
    ensure_real_parent_dirs "$target" || return 1

    if [ "$mode" = "link-if-absent" ] && { [ -e "$target" ] || [ -L "$target" ]; }; then
        if is_correct_link "$source" "$target"; then
            ok "already linked: $(pretty_path "$target")"
        else
            ok "left existing path alone: $(pretty_path "$target")"
        fi
        return 0
    fi

    if is_correct_link "$source" "$target"; then
        ok "already linked: $(pretty_path "$target") -> $source_rel"
        return 0
    fi

    if [ -e "$target" ] || [ -L "$target" ]; then
        plan_or_backup "$target" || return 1
    fi

    if $DRY_RUN || $CHECK_MODE; then
        change "would link $(pretty_path "$target") -> $source_rel"
        return 0
    fi

    mkdir -p "$(dirname "$target")" || { fail "failed to create directory $(pretty_path "$(dirname "$target")")"; return 1; }
    ln -s "$source" "$target" || { fail "failed to link $(pretty_path "$target") -> $source_rel"; return 1; }
    change "linked $(pretty_path "$target") -> $source_rel"
}

process_links_manifest() {
    local line source target mode status old_flags action="${1:-link}"
    [ -f "$LINKS_FILE" ] || { fail "missing links manifest: $LINKS_FILE"; return 1; }
    status=0

    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%%#*}"
        old_flags="$-"
        set -f
        # shellcheck disable=SC2086 # manifest fields are intentionally whitespace-separated
        set -- $line
        case "$old_flags" in
            *f*) ;;
            *) set +f ;;
        esac
        [ "$#" -eq 0 ] && continue
        if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
            fail "invalid links manifest line: $line"
            status=1
            continue
        fi
        source="$1"
        target="$2"
        mode="${3:-link}"
        case "$mode" in
            link|realdir|link-if-absent|optional) ;;
            *)
                fail "invalid link mode '$mode' for $target"
                status=1
                continue
                ;;
        esac
        if [ "$action" = preflight ]; then
            if ! check_mise_config_adoption "$source" "$target" "$mode"; then
                status=1
            fi
        else
            if ! link_config "$source" "$target" "$mode"; then
                status=1
            fi
        fi
    done <"$LINKS_FILE"
    return "$status"
}

herdr_server_running() {
    pgrep -u "$(id -u)" -x herdr >/dev/null 2>&1
}

repair_herdr_symlink_dir() {
    local dir="$HOME/.config/herdr" source_dir socket_count runtime_file plugins_dir
    [ -L "$dir" ] && points_into_dotfiles "$dir" || return 0
    source_dir="$(link_target_path "$dir")"

    socket_count="$(find "$source_dir" -maxdepth 1 \( -type s -o -name '*.sock' \) -print 2>/dev/null | wc -l | tr -d ' ')"
    if [ "$socket_count" != "0" ]; then
        if herdr_server_running; then
            warn "Herdr socket files found and a herdr process is running; stop Herdr and re-run to convert $(pretty_path "$dir") safely"
            HERDR_REPAIR_DEFERRED=true
            if $CHECK_MODE; then
                DRIFT=1
            fi
            return 0
        fi
        warn "Herdr socket files found in repo copy; treating them as stale because no herdr process is running"
    fi

    if $DRY_RUN || $CHECK_MODE; then
        change "would convert $(pretty_path "$dir") from a repo symlink to a real directory"
        return 0
    fi

    backup_path "$dir" || return 1
    mkdir -p "$dir" || { fail "failed to create real Herdr config directory $(pretty_path "$dir")"; return 1; }
    for runtime_file in session.json release-notes.json .plugins.lock plugins.json sessions; do
        if [ -e "$source_dir/$runtime_file" ]; then
            mv "$source_dir/$runtime_file" "$dir/$runtime_file" || { fail "failed to move Herdr runtime path $runtime_file into real config dir"; return 1; }
            change "moved Herdr runtime path $runtime_file into real config dir"
        fi
    done
    plugins_dir="$source_dir/plugins"
    if [ -e "$plugins_dir" ]; then
        mv "$plugins_dir" "$dir/plugins" || { fail "failed to move Herdr plugins directory into real config dir"; return 1; }
        change "moved Herdr plugins directory into real config dir"
    fi
    for runtime_file in "$source_dir"/*.log; do
        [ -e "$runtime_file" ] || continue
        mv "$runtime_file" "$dir/$(basename "$runtime_file")" || { fail "failed to move Herdr runtime file $(basename "$runtime_file") into real config dir"; return 1; }
        change "moved Herdr runtime file $(basename "$runtime_file") into real config dir"
    done
    if ! find "$source_dir" -maxdepth 1 \( -type s -o -name '*.sock' \) -exec rm -f {} + 2>/dev/null; then
        fail "failed to remove stale Herdr socket files from repo copy"
        return 1
    fi
    change "converted $(pretty_path "$dir") to a real Herdr config directory"
}

recover_gh_hosts_from_history() {
    local destination="$1" delete_commit tmp_destination
    have git || return 1
    git -C "$DOTFILES_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1 || return 1
    delete_commit="$(git -C "$DOTFILES_DIR" log -n 1 --diff-filter=D --format=%H -- gh/hosts.yml 2>/dev/null || true)"
    [ -n "$delete_commit" ] || return 1
    tmp_destination="$destination.tmp.$$"
    if ! (umask 077 && git -C "$DOTFILES_DIR" show "$delete_commit^:gh/hosts.yml" >"$tmp_destination" 2>/dev/null); then
        rm -f "$tmp_destination"
        return 1
    fi
    mv "$tmp_destination" "$destination" || { rm -f "$tmp_destination"; return 1; }
    chmod 600 "$destination" 2>/dev/null || true
}

repair_gh_symlink_dir() {
    local dir="$HOME/.config/gh" source_dir
    [ -L "$dir" ] && points_into_dotfiles "$dir" || return 0
    source_dir="$(link_target_path "$dir")"

    if $DRY_RUN || $CHECK_MODE; then
        change "would convert $(pretty_path "$dir") from a repo symlink to a real directory and preserve hosts.yml"
        return 0
    fi

    backup_path "$dir" || return 1
    mkdir -p "$dir" || { fail "failed to create real gh config directory $(pretty_path "$dir")"; return 1; }
    if [ -e "$source_dir/hosts.yml" ]; then
        cp -p "$source_dir/hosts.yml" "$dir/hosts.yml" || { fail "failed to copy gh hosts.yml into real config dir"; return 1; }
        chmod 600 "$dir/hosts.yml" 2>/dev/null || warn "failed to chmod gh hosts.yml to 600"
        change "copied gh hosts.yml into real config dir"
    elif recover_gh_hosts_from_history "$dir/hosts.yml"; then
        change "recovered gh hosts.yml from git history into real config dir"
    else
        warn "gh hosts.yml was not found in the repo copy or git history; run 'gh auth login' if gh is logged out"
    fi
    change "converted $(pretty_path "$dir") to a real gh config directory"
}

cleanup_ghostty_dangling_link() {
    local target="$HOME/.config/ghostty"
    [ -L "$target" ] || return 0
    [ ! -e "$target" ] || return 0
    points_into_dotfiles "$target" || return 0
    # Back up rather than delete: nothing the bootstrap replaces is lost.
    plan_or_backup "$target"
}

install_gitconfig() {
    local target="$HOME/.gitconfig" source="$DOTFILES_DIR/gitconfig" local_config="$HOME/.gitconfig.local"

    [ -e "$source" ] || { fail "missing source in repo: gitconfig"; return 1; }

    if is_correct_link "$source" "$target"; then
        ok "already linked: $(pretty_path "$target") -> gitconfig"
        if [ ! -e "$local_config" ] && [ ! -L "$local_config" ]; then
            warn "$(pretty_path "$local_config") is missing; machine-local git settings such as signing keys and credential helpers will not override repo defaults"
        fi
        return 0
    fi

    if [ ! -e "$target" ] && [ ! -L "$target" ]; then
        if $DRY_RUN || $CHECK_MODE; then
            change "would link $(pretty_path "$target") -> gitconfig"
            return 0
        fi
        ln -s "$source" "$target" || { fail "failed to link $(pretty_path "$target") -> gitconfig"; return 1; }
        change "linked $(pretty_path "$target") -> gitconfig"
        return 0
    fi

    if [ -f "$target" ] && [ ! -L "$target" ]; then
        if ! $ADOPT_GITCONFIG; then
            warn "gitconfig drift: $(pretty_path "$target") is a real file; use --adopt-gitconfig to move it to ~/.gitconfig.local"
            if $CHECK_MODE; then
                DRIFT=1
            fi
            return 0
        fi

        if $DRY_RUN || $CHECK_MODE; then
            change "would move $(pretty_path "$target") to $(pretty_path "$local_config") and link repo gitconfig"
            return 0
        fi

        if [ -e "$local_config" ] || [ -L "$local_config" ]; then
            backup_path "$local_config" || return 1
        fi
        mv "$target" "$local_config" || { fail "failed to move $(pretty_path "$target") to $(pretty_path "$local_config")"; return 1; }
        ln -s "$source" "$target" || { fail "failed to link $(pretty_path "$target") -> gitconfig"; return 1; }
        change "adopted existing gitconfig as $(pretty_path "$local_config") and linked repo gitconfig"
        return 0
    fi

    if [ -L "$target" ]; then
        # A wrong or dangling link holds no settings of its own: back it up and relink.
        plan_or_backup "$target" || return 1
        if $DRY_RUN || $CHECK_MODE; then
            change "would link $(pretty_path "$target") -> gitconfig"
            return 0
        fi
        ln -s "$source" "$target" || { fail "failed to link $(pretty_path "$target") -> gitconfig"; return 1; }
        change "replaced wrong link $(pretty_path "$target") -> gitconfig"
        return 0
    fi

    warn "gitconfig drift: $(pretty_path "$target") is not a file or link; leaving it unchanged"
    if $CHECK_MODE; then
        DRIFT=1
    fi
}

install_herdr_app_settings() {
    if ! link_herdr_app_settings "$DOTFILES_DIR" true command backup_path; then
        fail "failed to link desktop Herdr App settings; app-owned files left alone"
        return 1
    fi
    if $HERDR_APP_SETTINGS_CHANGED; then
        change "desktop Herdr App settings link: ${HERDR_APP_HOME:-${XDG_CONFIG_HOME:-$HOME/.config}/herdr-app}/settings.json"
    fi
}

install_links() {
    section "links"
    process_links_manifest preflight || return 1
    ensure_real_dir "$HOME/.config"
    ensure_real_dir "$HOME/.local/bin"
    repair_herdr_symlink_dir
    repair_gh_symlink_dir
    cleanup_ghostty_dangling_link
    install_gitconfig
    process_links_manifest
    install_herdr_app_settings
}

preflight() {
    section "preflight"
    ensure_bootstrap_tools
}

# Runs once per invocation; preflight and the brew section share the result.
ensure_bootstrap_tools() {
    case "$BOOTSTRAP_STATE" in
        ok) return 0 ;;
        failed) return 1 ;;
    esac
    if [ "$(uname -s)" != Darwin ]; then
        fail "install-mac runs only on macOS (Darwin)"
        BOOTSTRAP_STATE=failed
        return 1
    fi
    ok "Darwin host"
    if ensure_clt && ensure_homebrew; then
        BOOTSTRAP_STATE=ok
        return 0
    fi
    BOOTSTRAP_STATE=failed
    return 1
}

ensure_clt() {
    if xcode-select -p >/dev/null 2>&1; then
        ok "Xcode Command Line Tools present"
        return 0
    fi
    if $CHECK_MODE; then
        change "Xcode Command Line Tools missing (./install-mac offers to start Apple's installer)"
        return 0
    fi
    if $DRY_RUN; then
        change "would start Apple's Xcode Command Line Tools installer (xcode-select --install), then stop until it finishes"
        return 0
    fi
    if ! $ASSUME_YES && ! can_prompt; then
        fail "Xcode Command Line Tools missing; rerun in a terminal, pass --yes, or run xcode-select --install first"
        return 1
    fi
    if ! confirm "Xcode Command Line Tools are missing. Start Apple's installer (xcode-select --install)?"; then
        fail "Xcode Command Line Tools installation declined; run xcode-select --install, then rerun ./install-mac"
        return 1
    fi
    if ! xcode-select --install; then
        fail "could not start Apple's installer; finish any open Command Line Tools dialog or run xcode-select --install, then rerun the same install-mac command"
        return 1
    fi
    if xcode-select -p >/dev/null 2>&1; then
        change "installed Xcode Command Line Tools"
        return 0
    fi
    # xcode-select --install only opens Apple's dialog; it finishes asynchronously.
    fail "started Apple's Xcode Command Line Tools installer; finish it in the dialog, then rerun the same install-mac command"
    return 1
}

activate_homebrew() {
    local prefix env
    local -a prefixes
    have brew && return 0
    read -r -a prefixes <<<"$HOMEBREW_PREFIXES"
    for prefix in ${prefixes[@]+"${prefixes[@]}"}; do
        [ -x "$prefix/bin/brew" ] || continue
        # Same environment as `eval "$(brew shellenv)"` in a login shell.
        if env="$("$prefix/bin/brew" shellenv bash 2>/dev/null)" && [ -n "$env" ]; then
            eval "$env"
        fi
        case ":$PATH:" in
            *":$prefix/bin:"*) ;;
            *) PATH="$prefix/bin:$prefix/sbin:$PATH" ;;
        esac
        export PATH
        hash -r
        have brew && return 0
    done
    return 1
}

ensure_homebrew() {
    local installer
    if activate_homebrew; then
        ok "Homebrew present: $(command -v brew)"
        return 0
    fi
    if $CHECK_MODE; then
        change "Homebrew missing (./install-mac offers to run the official installer from https://brew.sh/)"
        return 0
    fi
    if $DRY_RUN; then
        change "would install Homebrew with the official installer from https://brew.sh/ after confirmation"
        return 0
    fi
    if ! $ASSUME_YES && ! can_prompt; then
        fail "Homebrew missing; rerun in a terminal or pass --yes to consent to the official installer from https://brew.sh/"
        return 1
    fi
    if ! confirm "Homebrew is missing. Install it with the official installer from https://brew.sh/?"; then
        fail "Homebrew installation declined; install it from https://brew.sh/, then rerun ./install-mac"
        return 1
    fi
    if $ASSUME_YES; then
        # NONINTERACTIVE=1 makes the Homebrew installer use `sudo -n`, so unlock sudo first.
        if can_prompt; then
            printf 'Homebrew needs administrator access; enter your password to unlock sudo.\n'
            sudo -v || { fail "sudo authentication is required to install Homebrew"; return 1; }
        elif ! sudo -n true 2>/dev/null; then
            fail "Homebrew needs administrator access; run ./install-mac in a terminal, or unlock sudo first (e.g. sudo -v) before a non-interactive --yes run"
            return 1
        fi
    fi
    if ! installer="$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || [ -z "$installer" ]; then
        fail "failed to download the official Homebrew installer"
        return 1
    fi
    if $ASSUME_YES; then
        NONINTERACTIVE=1 /bin/bash -c "$installer" || { fail "Homebrew installation failed"; return 1; }
    else
        ( unset NONINTERACTIVE; /bin/bash -c "$installer" ) || { fail "Homebrew installation failed"; return 1; }
    fi
    hash -r
    if ! activate_homebrew; then
        fail "Homebrew installer finished but brew was not found in: $HOMEBREW_PREFIXES"
        return 1
    fi
    change "installed Homebrew: $(command -v brew)"
}

brew_bundle_env() {
    HOMEBREW_NO_AUTO_UPDATE=1 \
    HOMEBREW_NO_INSTALL_CLEANUP=1 \
    HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK=1 \
        brew "$@"
}

brew_bundle() {
    local file="$1" label="$2"
    if brew_bundle_env bundle check --no-upgrade --file="$file" >/dev/null 2>&1; then
        ok "brew bundle satisfied: $label"
        return 0
    fi

    if $CHECK_MODE; then
        change "brew bundle drift: $label"
        return 0
    fi
    if $DRY_RUN; then
        change "would run brew bundle install --file=$file --no-upgrade ($label)"
        return 0
    fi

    if brew_bundle_env bundle install --file="$file" --no-upgrade; then
        change "installed missing Homebrew items from $label"
    else
        fail "brew bundle install failed: $label"
        return 1
    fi
}

homebrew_formula_installed() {
    local formula="$1" installed_formulae
    if ! installed_formulae="$(brew_bundle_env list --formula 2>/dev/null)"; then
        fail "Homebrew installed-formula probe failed for $formula; leaving formula untouched"
        return 2
    fi
    grep -Fx -- "$formula" <<<"$installed_formulae" >/dev/null
}

homebrew_formula_installed_on_request() {
    local formula="$1" requested_formulae
    if ! requested_formulae="$(brew_bundle_env list --installed-on-request 2>/dev/null)"; then
        fail "Homebrew installed-on-request probe failed for $formula; leaving formula untouched"
        return 2
    fi
    grep -Fx -- "$formula" <<<"$requested_formulae" >/dev/null
}

homebrew_cleanup_env() {
    HOMEBREW_NO_AUTO_UPDATE=1 \
    HOMEBREW_NO_INSTALL_CLEANUP=1 \
        brew "$@"
}

brewfile_brew_formulae() {
    awk '
        /^[[:space:]]*brew[[:space:]]+"/ {
            line=$0
            sub(/^[[:space:]]*brew[[:space:]]+"/, "", line)
            sub(/".*/, "", line)
            print line
            n=split(line, parts, "/")
            print parts[n]
        }
    ' "$MAC_DIR/Brewfile" "$MAC_DIR/Brewfile.apps" 2>/dev/null | sort -u
}

homebrew_formula_curated() {
    local formula="$1"
    brewfile_brew_formulae | grep -Fx -- "$formula" >/dev/null
}

mise_config_has_tool() {
    local tool="$1"
    awk -v wanted="$tool" '
        /^\[tools\]/ { in_tools=1; next }
        /^\[/ { in_tools=0 }
        in_tools && /^[[:space:]]*[^#[:space:]][^=]*=/ {
            key=$0
            sub(/=.*/, "", key)
            gsub(/^[[:space:]\"]+|[[:space:]\"]+$/, "", key)
            if (key == wanted) found=1
        }
        END { exit found ? 0 : 1 }
    ' "$DOTFILES_DIR/mise/config.toml"
}

mise_tool_verified_for_homebrew_cleanup() {
    local tool="$1" formula="$2" active_config repo_config active_resolved repo_resolved expected_shim resolved
    active_config="$HOME/.config/mise/config.toml"
    repo_config="$DOTFILES_DIR/mise/config.toml"
    expected_shim="$HOME/.local/share/mise/shims/$tool"

    if ! active_resolved="$(resolved_path "$active_config")" || ! repo_resolved="$(resolved_path "$repo_config")" || [ "$active_resolved" != "$repo_resolved" ]; then
        fail "mise repo config inactive for $formula: $active_config is not linked to $repo_config; leaving formula untouched"
        return 1
    fi
    add_mise_shims_to_path
    if ! resolved="$(command -v "$tool" 2>/dev/null)"; then
        fail "mise-managed replacement unavailable for $formula: $tool is not on PATH via mise shims; leaving formula untouched"
        return 1
    fi
    if [ "$resolved" != "$expected_shim" ]; then
        fail "mise-managed replacement unavailable for $formula: $tool resolves to $resolved instead of $expected_shim; leaving formula untouched"
        return 1
    fi
    if ! "$expected_shim" --version >/dev/null 2>&1; then
        fail "mise-managed replacement unusable for $formula: $expected_shim --version failed; leaving formula untouched"
        return 1
    fi
}

cleanup_mise_owned_homebrew_formula() {
    local tool="$1" formula="$2"

    if ! mise_config_has_tool "$tool"; then
        ok "mise-owned Homebrew cleanup candidate inactive: $formula (mise tool $tool not configured)"
        return 0
    fi
    if homebrew_formula_curated "$formula"; then
        ok "Homebrew formula curated in Brewfile; keeping $formula"
        return 0
    fi
    if homebrew_formula_installed "$formula"; then
        :
    else
        case "$?" in
            1)
                ok "unexpected Homebrew formula absent: $formula"
                return 0
                ;;
            *)
                return 1
                ;;
        esac
    fi
    if homebrew_formula_installed_on_request "$formula"; then
        :
    else
        case "$?" in
            1)
                ok "unexpected Homebrew formula is dependency-only; keeping $formula"
                return 0
                ;;
            *)
                return 1
                ;;
        esac
    fi
    if $DRY_RUN; then
        change "would uninstall Homebrew formula $formula after a successful mise install verifies $tool (mise manages $tool)"
        return 0
    fi

    if ! mise_tool_verified_for_homebrew_cleanup "$tool" "$formula"; then
        if $CHECK_MODE; then
            change "Homebrew formula drift: $formula is installed by Homebrew, but mise-managed $tool is unavailable; leaving formula untouched"
        fi
        return 1
    fi

    if $CHECK_MODE; then
        change "Homebrew formula drift: $formula is installed by Homebrew but $tool is managed by mise"
        return 0
    fi

    if homebrew_cleanup_env uninstall "$formula"; then
        change "uninstalled unexpected Homebrew formula $formula (mise manages $tool)"
    else
        fail "failed to uninstall unexpected Homebrew formula $formula (mise manages $tool)"
        return 1
    fi
}

cleanup_mise_owned_homebrew_formulae() {
    local entry tool formula status=0
    if ! have brew; then
        ok "Homebrew unavailable; skipping mise-owned Homebrew formula cleanup"
        return 0
    fi

    for entry in "${MISE_OWNED_HOMEBREW_FORMULAE[@]}"; do
        tool="${entry%%:*}"
        formula="${entry#*:}"
        cleanup_mise_owned_homebrew_formula "$tool" "$formula" || status=1
    done
    return "$status"
}

# Taps live in the category that needs them, so copy whole blocks verbatim.
filtered_brewfile() {
    awk -v selected=",$1," '
        FNR == 1 { category = ""; keep = 0 }
        /^# category: / {
            category = $3
            keep = (category != "" && index(selected, "," category ","))
        }
        keep { print }
        category == "" && !/^[[:space:]]*(#|$)/ {
            printf "uncategorized entry in %s: %s\n", FILENAME, $0 > "/dev/stderr"
            bad = 1
        }
        END { exit bad }
    ' "$MAC_DIR/Brewfile" "$MAC_DIR/Brewfile.apps"
}

install_brew() {
    local status=0 tmp label
    section "brew"
    if $BREW_CATEGORIES_SET && [ -z "$BREW_CATEGORIES" ]; then
        ok "no Homebrew categories selected; skipping brew bundle"
        return 0
    fi
    if ! have brew; then
        ensure_bootstrap_tools || return 1
    fi
    if ! have brew; then
        # Only reachable under --dry-run or --check, which never install Homebrew.
        if $DRY_RUN; then
            label="mac/Brewfile"
            if $BREW_CATEGORIES_SET; then
                label="categories $BREW_CATEGORIES"
            elif $INSTALL_APPS; then
                label="mac/Brewfile and mac/Brewfile.apps"
            fi
            change "would run brew bundle for $label after Homebrew is installed"
        else
            ok "brew bundle not checked until Homebrew is installed"
        fi
        return 0
    fi
    if $BREW_CATEGORIES_SET; then
        tmp="$(mktemp -d)" || { fail "could not create a temporary Brewfile"; return 1; }
        if filtered_brewfile "$BREW_CATEGORIES" >"$tmp/Brewfile"; then
            brew_bundle "$tmp/Brewfile" "categories $BREW_CATEGORIES" || status=1
        else
            fail "Homebrew category markers in mac/Brewfile or mac/Brewfile.apps are invalid"
            status=1
        fi
        rm -rf -- "$tmp" || { fail "could not remove temporary Brewfile directory: $tmp"; return 1; }
        return "$status"
    fi
    brew_bundle "$MAC_DIR/Brewfile" "mac/Brewfile" || status=1
    if $INSTALL_APPS; then
        brew_bundle "$MAC_DIR/Brewfile.apps" "mac/Brewfile.apps" || status=1
    else
        ok "app casks skipped (pass --apps or --categories to include mac/Brewfile.apps)"
    fi
    return "$status"
}

brewfile_items() {
    local file="$1"
    awk '
        /^[[:space:]]*(tap|brew|cask)[[:space:]]+"/ {
            line=$0
            sub(/^[[:space:]]*(tap|brew|cask)[[:space:]]+"/, "", line)
            sub(/".*/, "", line)
            print line
        }
    ' "$file"
}

brew_drift() {
    local current tmp desired_file current_file
    section "brew drift"
    have brew || { fail "brew not found on PATH"; return 1; }
    tmp="$(mktemp -d)"
    desired_file="$tmp/desired"
    current_file="$tmp/current"
    {
        brewfile_items "$MAC_DIR/Brewfile"
        brewfile_items "$MAC_DIR/Brewfile.apps"
    } | sort -u >"$desired_file"

    if current="$(brew_bundle_env bundle dump --file=- --force 2>/dev/null)"; then
        printf '%s\n' "$current" | awk '
            /^[[:space:]]*(tap|brew|cask)[[:space:]]+"/ {
                line=$0
                sub(/^[[:space:]]*(tap|brew|cask)[[:space:]]+"/, "", line)
                sub(/".*/, "", line)
                print line
            }
        ' | sort -u >"$current_file"
    else
        {
            brew_bundle_env tap 2>/dev/null || true
            brew_bundle_env leaves 2>/dev/null || true
            brew_bundle_env list --cask 2>/dev/null || true
        } | sort -u >"$current_file"
    fi

    if diff -u "$desired_file" "$current_file"; then
        ok "Homebrew state matches curated Brewfiles"
    else
        warn "Homebrew drift shown above; curate mac/Brewfile or mac/Brewfile.apps if intentional"
    fi
    rm -rf "$tmp"
}

add_mise_shims_to_path() {
    local shims="$HOME/.local/share/mise/shims"
    case ":$PATH:" in
        *":$shims:"*) ;;
        *)
            PATH="$shims:$PATH"
            export PATH
            ;;
    esac
}

add_user_local_bin_to_path() {
    case ":$PATH:" in
        *":$HOME/.local/bin:"*) ;;
        *) PATH="$HOME/.local/bin:$PATH"; export PATH ;;
    esac
}

install_mise_tools() {
    local status=0
    section "mise"
    add_user_local_bin_to_path
    if $DRY_RUN; then
        if ! have mise; then
            change "would install mise from https://mise.run to ~/.local/bin"
        fi
        change "would run mise trust $DOTFILES_DIR/mise/config.toml"
        change "would run mise install -C $HOME"
        cleanup_mise_owned_homebrew_formulae || status=1
        return "$status"
    fi
    if ! have mise; then
        if $CHECK_MODE; then
            change "mise missing; tools cannot be checked until mise is installed"
            return 0
        fi
        if ! have curl; then
            fail "curl not found; cannot install mise from https://mise.run"
            return 1
        fi
        printf 'Installing mise from https://mise.run\n'
        if ! curl -fsSL https://mise.run | sh; then
            fail "mise installer failed"
            return 1
        fi
        hash -r
        add_user_local_bin_to_path
        if ! have mise; then
            fail "mise installer completed but ~/.local/bin/mise is not executable"
            return 1
        fi
    fi
    if $CHECK_MODE; then
        local missing
        if missing="$(mise ls --missing --no-header -C "$HOME" 2>/dev/null)"; then
            if [ -n "$missing" ]; then
                change "mise tool drift: missing tools from mise/config.toml"
                printf '%s\n' "$missing" | sed 's/^/  /'
            else
                ok "mise tools satisfied"
            fi
        else
            fail "mise missing-tool probe failed (is mise/config.toml trusted?)"
            return 1
        fi
        cleanup_mise_owned_homebrew_formulae || status=1
        return "$status"
    fi
    if mise trust "$DOTFILES_DIR/mise/config.toml" && mise install -C "$HOME"; then
        add_mise_shims_to_path
        change "mise tools installed from trusted config"
    else
        fail "mise install failed"
        return 1
    fi
    cleanup_mise_owned_homebrew_formulae || status=1
    return "$status"
}

herdr_plugin_id() {
    case "$1" in
        paulbkim-dev/vim-herdr-navigation) printf 'vim-herdr-navigation\n' ;;
        JanTvrdik/herdr-command-palette) printf 'jt.command-palette\n' ;;
        rmarganti/herdr-pluck) printf 'rmarganti.herdr-pluck\n' ;;
        Tyru5/herdr-floax) printf 'herdr-floax\n' ;;
        thanhdat77/herdr-navigator) printf 'herdr-navigator\n' ;;
        iurysza/termscope) printf 'termscope\n' ;;
        wyattjoh/herdr-plugin-renamer) printf 'herdr-plugin-renamer\n' ;;
        kuwa72/herdr-focus-attention) printf 'kuwa72.focus-attention\n' ;;
        juninaba/herdr-slack-notify) printf 'agent-slack-notify\n' ;;
        ZingerLittleBee/Heeler/plugin) printf 'heeler\n' ;;
        *) printf '%s\n' "${1##*/}" ;;
    esac
}

herdr_installed_plugin_ids() {
    awk '/^- / { print $2 }'
}

install_herdr_plugins() {
    local plugin plugin_id installed installed_ids plugins_file="$DOTFILES_DIR/herdr/plugins.txt"
    section "herdr-plugins"
    [ -f "$plugins_file" ] || { fail "missing Herdr plugin manifest: herdr/plugins.txt"; return 1; }
    have herdr || { warn "herdr not found on PATH; skipping Herdr plugins"; return 0; }

    if ! installed="$(herdr plugin list 2>/dev/null)"; then
        fail "herdr plugin list failed"
        return 1
    fi
    installed_ids="$(printf '%s\n' "$installed" | herdr_installed_plugin_ids)"

    # herdr-navigator <= v0.3.1 used the plugin id herdr-picker-plus, which
    # blocks the current plugin. The bootstrap never uninstalls, so report it.
    local legacy_navigator=false
    if printf '%s\n' "$installed_ids" | grep -Fx herdr-picker-plus >/dev/null; then
        legacy_navigator=true
        warn "legacy Herdr plugin herdr-picker-plus blocks herdr-navigator; remove it with: herdr plugin uninstall herdr-picker-plus"
        $CHECK_MODE && DRIFT=1
    fi

    while IFS= read -r plugin || [ -n "$plugin" ]; do
        plugin="${plugin%%#*}"
        set -f
        # shellcheck disable=SC2086 # plugin ids do not contain shell whitespace
        set -- $plugin
        set +f
        [ "$#" -eq 0 ] && continue
        plugin="$1"
        plugin_id="$(herdr_plugin_id "$plugin")"
        if printf '%s\n' "$installed_ids" | grep -Fx "$plugin_id" >/dev/null; then
            ok "Herdr plugin present: $plugin_id ($plugin)"
            continue
        fi
        if [ "$plugin_id" = herdr-navigator ] && $legacy_navigator; then
            warn "skipping $plugin until herdr-picker-plus is uninstalled"
            continue
        fi
        if $DRY_RUN || $CHECK_MODE; then
            change "would install Herdr plugin $plugin"
            continue
        fi
        if herdr plugin install "$plugin" --yes; then
            change "installed Herdr plugin $plugin"
        else
            fail "failed to install Herdr plugin $plugin"
        fi
    done <"$plugins_file"
}

install_tmux_plugins() {
    local tpm_dir="$HOME/.config/tmux/plugins/tpm" legacy_dir="$HOME/.tmux/plugins/tpm" install_script="$HOME/.config/tmux/plugins/tpm/bin/install_plugins"
    section "tmux"
    # A directory alone is not enough: an empty or interrupted clone must be
    # replaced. Match pi/install.sh (git checkout) and require both entry points.
    if { [ -d "$tpm_dir" ] || [ -L "$tpm_dir" ]; } &&
        ! { [ -d "$tpm_dir/.git" ] && [ -x "$tpm_dir/tpm" ] && [ -x "$install_script" ]; }; then
        warn "TPM at $(pretty_path "$tpm_dir") is incomplete; it will be backed up and re-cloned"
        plan_or_backup "$tpm_dir" || return 1
        if $DRY_RUN || $CHECK_MODE; then
            change "would clone TPM into $(pretty_path "$tpm_dir")"
            return 0
        fi
    fi
    if [ ! -d "$tpm_dir" ]; then
        if $DRY_RUN || $CHECK_MODE; then
            change "would clone TPM into $(pretty_path "$tpm_dir")"
            return 0
        fi
        mkdir -p "$(dirname "$tpm_dir")" || { fail "failed to create directory $(pretty_path "$(dirname "$tpm_dir")")"; return 1; }
        if git clone --depth 1 https://github.com/tmux-plugins/tpm "$tpm_dir"; then
            change "cloned TPM"
        else
            fail "failed to clone TPM"
            return 1
        fi
    else
        ok "TPM present"
    fi

    if [ -L "$legacy_dir" ] && [ ! -e "$legacy_dir" ]; then
        plan_or_backup "$legacy_dir" || return 1
    fi

    if [ ! -e "$legacy_dir" ] && [ ! -L "$legacy_dir" ]; then
        if $DRY_RUN || $CHECK_MODE; then
            change "would link legacy TPM path $(pretty_path "$legacy_dir") -> $(pretty_path "$tpm_dir")"
            return 0
        fi
        mkdir -p "$(dirname "$legacy_dir")" || { fail "failed to create directory $(pretty_path "$(dirname "$legacy_dir")")"; return 1; }
        ln -s "$tpm_dir" "$legacy_dir" || { fail "failed to link legacy TPM path"; return 1; }
        change "linked legacy TPM path"
    fi

    if [ ! -x "$install_script" ]; then
        warn "TPM install script missing or not executable: $(pretty_path "$install_script")"
        return 0
    fi
    if $DRY_RUN; then
        change "would run TPM install_plugins"
        return 0
    fi
    if $CHECK_MODE; then
        ok "TPM install_plugins not run under --check"
        return 0
    fi
    if "$install_script"; then
        change "ran TPM install_plugins"
    else
        fail "TPM install_plugins failed"
        return 1
    fi
}

sync_nvim() {
    section "nvim"
    have nvim || { warn "nvim not found on PATH; skipping Lazy sync"; return 0; }
    if $DRY_RUN; then
        change "would run nvim --headless '+Lazy! sync' +qa"
        return 0
    fi
    if $CHECK_MODE; then
        ok "Neovim Lazy sync not run under --check"
        return 0
    fi
    if nvim --headless '+Lazy! sync' +qa; then
        change "synced Neovim plugins"
    else
        fail "Neovim Lazy sync failed"
        return 1
    fi
}

install_agent_stack() {
    section "agent-stack"
    local installer="$DOTFILES_DIR/ai-tools/install.sh"
    if [ ! -x "$installer" ]; then
        warn "ai-tools installer not executable; skipping"
        return 0
    fi
    if $DRY_RUN; then
        change "would run ./ai-tools/install.sh"
        return 0
    fi
    if $CHECK_MODE; then
        ok "ai-tools installer not run under --check"
        return 0
    fi
    if "$installer"; then
        change "installed AI/coding-agent tools"
    else
        fail "ai-tools installer failed"
        return 1
    fi
}

confirm() {
    local prompt="$1" reply
    $ASSUME_YES && return 0
    printf '%s [y/N] ' "$prompt"
    read -r reply
    case "$reply" in
        y|Y|yes|YES) return 0 ;;
        *) return 1 ;;
    esac
}

configure_fish_shell() {
    local fish_path
    section "shell"
    if ! $SET_FISH_SHELL; then
        ok "fish shell change skipped (pass --fish-shell to opt in)"
        return 0
    fi
    if ! fish_path="$(brew --prefix fish 2>/dev/null)" || [ ! -x "$fish_path/bin/fish" ]; then
        if $DRY_RUN || $CHECK_MODE; then
            change "Homebrew fish missing; shell setup requires an installed Homebrew fish"
            return 0
        fi
        fail "Homebrew fish not found (select foundations or install fish first)"
        return 1
    fi
    fish_path="$fish_path/bin/fish"

    if ! grep -qxF "$fish_path" /etc/shells 2>/dev/null; then
        if $DRY_RUN || $CHECK_MODE; then
            change "would add $fish_path to /etc/shells"
        elif confirm "Add $fish_path to /etc/shells with sudo?"; then
            if printf '%s\n' "$fish_path" | sudo tee -a /etc/shells >/dev/null; then
                change "added $fish_path to /etc/shells"
            else
                fail "failed to add $fish_path to /etc/shells"
                return 1
            fi
        else
            warn "fish shell change declined"
            return 0
        fi
    else
        ok "$fish_path already in /etc/shells"
    fi

    if [ "${SHELL:-}" = "$fish_path" ]; then
        ok "login shell already $fish_path"
        return 0
    fi
    if $DRY_RUN || $CHECK_MODE; then
        change "would run chsh -s $fish_path"
    elif confirm "Change login shell to $fish_path?"; then
        if chsh -s "$fish_path"; then
            change "changed login shell to $fish_path"
        else
            fail "failed to change login shell to $fish_path"
            return 1
        fi
    else
        warn "fish shell change declined"
    fi
}

run_section() {
    local section_name="$1"
    selected_section "$section_name" || { ok "skipping section: $section_name"; return 0; }
    case "$section_name" in
        preflight) preflight ;;
        brew) install_brew ;;
        links) install_links ;;
        mise) install_mise_tools ;;
        herdr-plugins) install_herdr_plugins ;;
        tmux) install_tmux_plugins ;;
        nvim) sync_nvim ;;
        agent-stack) install_agent_stack ;;
        shell) configure_fish_shell ;;
        *) usage_error "unknown section '$section_name'" ;;
    esac
}

main() {
    local section_name section_status
    parse_args "$@"
    activate_homebrew || true
    if should_show_menu; then
        select_interactive_options || summary_and_exit
    fi

    if $DRIFT_MODE; then
        set +e
        brew_drift
        section_status=$?
        set -e
        [ "$section_status" -eq 0 ] || FAILED=1
        summary_and_exit
    fi

    for section_name in "${ALL_SECTIONS[@]}"; do
        set +e
        run_section "$section_name"
        section_status=$?
        set -e
        [ "$section_status" -eq 0 ] || FAILED=1
        if [ "$BOOTSTRAP_STATE" = failed ]; then
            summary_and_exit
        fi
    done

    summary_and_exit
}

main "$@"
