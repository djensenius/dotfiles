function __dotfiles_brew_before_mise_shims --description 'Keep Homebrew bin ahead of mise shims without displacing active mise runtimes'
    set -q HOMEBREW_PREFIX; and test -n "$HOMEBREW_PREFIX"; or return 0

    set -l brew_bin (path normalize -- "$HOMEBREW_PREFIX/bin")
    test -d "$brew_bin"; and test -x "$brew_bin/brew"; or return 0

    set -l mise_data_dir
    if set -q MISE_DATA_DIR; and test -n "$MISE_DATA_DIR"
        set mise_data_dir "$MISE_DATA_DIR"
    else if set -q XDG_DATA_HOME; and test -n "$XDG_DATA_HOME"
        set mise_data_dir "$XDG_DATA_HOME/mise"
    else if set -q HOME; and test -n "$HOME"
        set mise_data_dir "$HOME/.local/share/mise"
    else
        return 0
    end

    set -l shims_dir (path normalize -- "$mise_data_dir/shims")
    test "$brew_bin" = "$shims_dir"; and return 0

    set -l shim_idx 0
    set -l brew_idx 0
    set -l idx 0
    for entry in $PATH
        set idx (math $idx + 1)
        test -z "$entry"; and continue
        set -l norm (path normalize -- "$entry")
        if test $shim_idx -eq 0; and test "$norm" = "$shims_dir"
            set shim_idx $idx
        else if test "$norm" = "$brew_bin"
            test $shim_idx -eq 0; and return 0
            set brew_idx $idx
            break
        end
    end

    test $shim_idx -gt 0; and test $brew_idx -gt $shim_idx; or return 0

    set -l new_path
    test $shim_idx -gt 1; and set -a new_path $PATH[1..(math $shim_idx - 1)]
    set -a new_path $PATH[$brew_idx] $PATH[$shim_idx..(math $brew_idx - 1)]
    test $brew_idx -lt (count $PATH); and set -a new_path $PATH[(math $brew_idx + 1)..-1]
    set -gx PATH $new_path
end
