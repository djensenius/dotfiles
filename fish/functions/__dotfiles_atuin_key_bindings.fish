function __dotfiles_atuin_key_bindings --argument-names action --description 'Record or reapply authoritative Atuin key bindings'
    switch "$action"
        case record
            set -l user_binds (bind --user)
            if set -q user_binds[1]
                and string match -qr -- '^bind\s+(?:(?:-M\s+(?:default|insert)|--)\s+)*(?:ctrl-r|\\\\cr)\s+_atuin_search$' $user_binds
                set -g __dotfiles_atuin_bind_ctrl_r 1
            else
                set -g __dotfiles_atuin_bind_ctrl_r 0
            end

            if set -q user_binds[1]
                and string match -qr -- '^bind\s+(?:(?:-M\s+(?:default|insert)|-k|--)\s+)*(?:up|\\\\eOA|\\\\e\\\\?\[A)\s+_atuin_bind_up$' $user_binds
                set -g __dotfiles_atuin_bind_up 1
            else
                set -g __dotfiles_atuin_bind_up 0
            end
        case apply ''
            if string match -qr -- '^(?:[4-9]|\d{2,})\.' $version
                if test "$__dotfiles_atuin_bind_ctrl_r" = 1; and functions -q _atuin_search
                    bind ctrl-r _atuin_search
                    bind -M insert ctrl-r _atuin_search
                end
                if test "$__dotfiles_atuin_bind_up" = 1; and functions -q _atuin_bind_up
                    bind up _atuin_bind_up
                    bind -M insert up _atuin_bind_up
                end
            else
                if test "$__dotfiles_atuin_bind_ctrl_r" = 1; and functions -q _atuin_search
                    bind \cr _atuin_search
                    bind -M insert \cr _atuin_search
                end
                if test "$__dotfiles_atuin_bind_up" = 1; and functions -q _atuin_bind_up
                    bind -k up _atuin_bind_up 2>/dev/null
                    bind \eOA _atuin_bind_up
                    bind \e\[A _atuin_bind_up
                    bind -M insert -k up _atuin_bind_up 2>/dev/null
                    bind -M insert \eOA _atuin_bind_up
                    bind -M insert \e\[A _atuin_bind_up
                end
            end
    end
end
