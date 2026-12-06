function __fish_add_history
    set -l cmd (string replace -- \n \\n (string join ' ' $argv) | string replace \\ \\\\)
    if test -z $cmd
        return
    end
    begin
        echo -- '- cmd:' $cmd
        and date +' when: %s'
    end >>$__fish_user_data_dir/fish_history
    and history merge
end

function __copilot_what-the-shell
    set TMPFILE (mktemp)
    trap 'rm -f $TMPFILE' EXIT
    if github-copilot-cli what-the-shell $argv --shellout $TMPFILE
        if test -e $TMPFILE
            set FIXED_CMD (cat $TMPFILE)
            __fish_add_history $FIXED_CMD
            eval $FIXED_CMD
        else
            echo "Apologies! Extracting command failed"
        end
    else
        return 1
    end
end
alias '!!'='__copilot_what-the-shell'

function __copilot_git-assist
    set TMPFILE (mktemp)
    trap 'rm -f $TMPFILE' EXIT
    if github-copilot-cli git-assist $argv --shellout $TMPFILE
        if test -e $TMPFILE
            set FIXED_CMD (cat $TMPFILE)
            __fish_add_history $FIXED_CMD
            eval $FIXED_CMD
        else
            echo "Apologies! Extracting command failed"
        end
    else
        return 1
    end
end
alias 'git!'='__copilot_git-assist'

function __copilot_gh-assist
    set TMPFILE (mktemp)
    trap 'rm -f $TMPFILE' EXIT
    if github-copilot-cli gh-assist $argv --shellout $TMPFILE
        if test -e $TMPFILE
            set FIXED_CMD (cat $TMPFILE)
            __fish_add_history $FIXED_CMD
            eval $FIXED_CMD
        else
            echo "Apologies! Extracting command failed"
        end
    else
        return 1
    end
end
alias 'gh!'='__copilot_gh-assist'

# Keep generated completions separate from the potentially linked Fish config.
begin
    set -l has_copilot 0
    if command -q copilot
        set has_copilot 1
    end
    set -l data_home "$HOME/.local/share"
    if set -q XDG_DATA_HOME; and string match -q '/*' -- "$XDG_DATA_HOME"
        set data_home "$XDG_DATA_HOME"
    end
    set data_home (path normalize -- "$data_home")
    set -l completion_dir "$data_home/dotfiles/fish/completions"
    set -l repo_dir (path dirname (path dirname (path resolve (status dirname))))
    set -l component /
    set -l safe 1
    if test (string sub -l (string length "$repo_dir/") -- "$completion_dir") = "$repo_dir/"
        set safe 0
    end
    for part in (string split / -- (string sub -s 2 -- "$completion_dir"))
        test $safe -eq 1; or break
        set component "$component$part"
        if test -L "$component"
            set safe 0
            break
        end
        if not test -d "$component"
            if test $has_copilot -eq 0
                set safe 0
                break
            end
            # Another shell may have created it after our existence check.
            /bin/sh -c 'umask 077; exec mkdir -m 700 -- "$1"' sh "$component" 2>/dev/null
        end
        if test -L "$component"; or not test -d "$component"
            set safe 0
            break
        end
        if test "$component" = "$data_home"; or test (string sub -l (string length "$data_home/") -- "$component") = "$data_home/"
            if not test -O "$component"
                set safe 0
                break
            end
        end
        set component "$component/"
    end
    set -l target "$completion_dir/copilot.fish"
    if test -L "$target"; or begin
            test -e "$target"; and begin
                not test -f "$target"; or not test -O "$target"
            end
        end
        set safe 0
    end
    if test $safe -eq 1; and test -O "$completion_dir"
        # Leave the user's normal completion directory ahead of generated ones.
        if not contains -- "$completion_dir" $fish_complete_path
            set -g fish_complete_path $fish_complete_path[1] "$completion_dir" $fish_complete_path[2..-1]
        end
        if test $has_copilot -eq 1; and not test -e "$target"; and not test -L "$target"
            # A private directory serializes concurrent shells and prevents
            # partial or failed output from becoming a completion.
            set -l lock "$completion_dir/.copilot-generation"
            if /bin/sh -c 'umask 077; exec mkdir -m 700 -- "$1"' sh "$lock" 2>/dev/null
                if copilot completion fish >"$lock/copilot.fish"
                    if test -s "$lock/copilot.fish"
                        if not command chmod 600 -- "$lock/copilot.fish"
                            echo "Cannot set permissions on Copilot Fish completion: $lock/copilot.fish" >&2
                        else if not command ln -n -- "$lock/copilot.fish" "$target"
                            echo "Cannot install Copilot Fish completion: $target" >&2
                        end
                    else
                        echo "Copilot produced an empty Fish completion" >&2
                    end
                else
                    echo "Copilot Fish completion generation failed" >&2
                end
                command rm -f -- "$lock/copilot.fish"
                command rmdir -- "$lock"
            else if test -L "$lock"; or not test -d "$lock"
                echo "Cannot create Copilot Fish completion staging directory: $lock" >&2
            else
                echo "Copilot Fish completion generation is in progress or interrupted; if no generator is running, remove $lock and restart Fish" >&2
            end
        end
    else if test $has_copilot -eq 1
        echo "Unsafe Copilot Fish completion directory: $completion_dir" >&2
    end
end
