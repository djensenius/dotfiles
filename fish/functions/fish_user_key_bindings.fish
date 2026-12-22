function fish_user_key_bindings
    if command -q fzf
        and functions -q fzf_key_bindings
        if test "$__dotfiles_atuin_bind_ctrl_r" = 1
            FZF_CTRL_R_COMMAND="" fzf_key_bindings
        else
            fzf_key_bindings
        end
    end

    if functions -q __dotfiles_atuin_key_bindings
        __dotfiles_atuin_key_bindings apply
    end
end
