# Interactive-only setup. Everything else lives in conf.d/*.fish

# Security-sensitive mise settings must come from env because ~/.config/mise
# is symlinked into this repo and mise treats the real path as non-global.
set -gx MISE_TRUSTED_CONFIG_PATHS "$HOME/Developer:$HOME/Code:/workspaces:$HOME/code"
set -gx MISE_GITHUB_CREDENTIAL_COMMAND "gh auth token"
set -gx MISE_PARANOID false
set -gx MISE_YES false

# mise/config.toml is also a project-config path. Ignore this repo's
# workstation manifest when a machine uses a separate global config, as the
# Raspberry Pi setup does.
begin
    set -l fish_config_dir (path resolve (status dirname))
    set -l dotfiles_dir (path dirname "$fish_config_dir")
    set -l repo_mise_config "$dotfiles_dir/mise/config.toml"
    set -l global_mise_config "$HOME/.config/mise/config.toml"

    if test -f "$repo_mise_config"; and test -f "$global_mise_config"
        if test (path resolve "$repo_mise_config") != (path resolve "$global_mise_config")
            set -l ignored_paths
            if set -q MISE_IGNORED_CONFIG_PATHS
                set ignored_paths (string split : -- "$MISE_IGNORED_CONFIG_PATHS")
            end
            if not contains -- "$repo_mise_config" $ignored_paths
                set -a ignored_paths "$repo_mise_config"
                set -gx MISE_IGNORED_CONFIG_PATHS (string join : $ignored_paths)
            end
        end
    end
end

# Initialize mise early so tools are available in all shells
if command -q mise
    # Avoid mise's default prompt hook; update once on startup and again only after cd.
    mise activate fish --no-hook-env | source
    mise hook-env -s fish | source
    functions -q __dotfiles_brew_before_mise_shims; and __dotfiles_brew_before_mise_shims

    function __mise_cd_hook --on-variable PWD --description 'Update mise environment when changing directories'
        mise hook-env -s fish | source
        functions -q __dotfiles_brew_before_mise_shims; and __dotfiles_brew_before_mise_shims
    end
end

# sudoedit may receive sudo's restricted PATH, so resolve the user-managed
# Neovim after mise has added its shims.
if command -q nvim
    set -gx SUDO_EDITOR (command -s nvim)
end

# Codespace path reconstruction (fixes PATH issues in GitHub Codespaces)
if status is-interactive; and test -d /workspaces; and functions -q __fish_reconstruct_path
    __fish_reconstruct_path
end

# Wait for PATH setup and mise activation before choosing an editor.
if not set -q EDITOR; and not set -q VISUAL; and command -q nvim
    set -gx EDITOR nvim
end

if status is-interactive
    # Prompt and tools that hook into the interactive shell
    if set -l starship_bin (command -s starship)
        "$starship_bin" init fish | source
    end
    command -q zoxide; and zoxide init fish | source
    if command -q fzf
        if set -l fzf_init (fzf --fish 2>/dev/null); and test (count $fzf_init) -gt 0
            if test "$__dotfiles_atuin_bind_ctrl_r" = 1
                string join \n -- $fzf_init | FZF_CTRL_R_COMMAND="" source
            else
                string join \n -- $fzf_init | source
            end
        else if functions -q fzf_key_bindings
            fzf_key_bindings
        end
    end

    # Atuin (login once on Codespaces; then init once per interactive shell)
    if command -q atuin
        if not set -q __dotfiles_atuin_initialized
            if test -d /workspaces; and test -x ~/.cargo/bin/atuin
                # Check if already logged in by looking for Username in status
                if not ~/.cargo/bin/atuin status | grep -q "Username:"
                    ~/.cargo/bin/atuin login -u $ATUIN_USERNAME -p $ATUIN_PASSWORD -k $ATUIN_KEY
                end
            end
            if set -l atuin_init (atuin init fish); and test (count $atuin_init) -gt 0
                and string join \n -- $atuin_init | source
                set -g __dotfiles_atuin_initialized 1
                __dotfiles_atuin_key_bindings record
            end
        else
            __dotfiles_atuin_key_bindings apply
        end
    end

    # Optional extra plugin
    command -q pay-respects; and pay-respects fish | source
end

# conf.d is sourced before this file; register shortcuts only once mise and
# zoxide have made their commands and functions available.
if functions -q __abbr_install
    __abbr_install
end
