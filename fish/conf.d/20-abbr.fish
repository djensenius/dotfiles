# Abbreviations (expand as you type). Guard against duplicates.

function __abbr_add --argument-names name expansion
    for dependency in $argv[3..]
        type -q $dependency; or return
    end
    if not abbr --query $name
        abbr --add $name $expansion
    end
end

# Install after config.fish initializes mise and interactive integrations.
function __abbr_install
    __abbr_add monolith 'gh cs create -R github/github -m xLargePremiumLinux --devcontainer-path .devcontainer/devcontainer.json --status' gh
    __abbr_add youtub-dl yt-dlp yt-dlp
    __abbr_add vim nvim nvim
    __abbr_add vi nvim nvim
    __abbr_add clear-tmux-window 'tmux set-window-option -t1 automatic-rename on' tmux
    __abbr_add kw 'curl https://wttr.in/Kitchener' curl
    __abbr_add brewu 'brew update; brew upgrade; brew upgrade --cask' brew
    __abbr_add cat bat bat
    __abbr_add cd z z
    __abbr_add du dust dust
    __abbr_add grep rgf rgf rg fzf bat nvim
    __abbr_add lls 'eza --long --header --git' eza
    __abbr_add ls eza eza
    __abbr_add more most most
    __abbr_add npmu 'npm -g outdated; npm update -g' npm
    __abbr_add ping gping gping
    __abbr_add preview 'fzf --preview '\''bat --color "always" {}'\''' fzf bat
    __abbr_add restartdock 'rm /var/folders/*/*/*/com.apple.dock.iconcache; killall Dock' rm killall
    __abbr_add top btm btm
    __abbr_add tree 'eza --tree --level=2 --long --header --git' eza
    __abbr_add weather 'curl https://wttr.in' curl
end

# Keep elevated editing in the user's Neovim environment instead of starting
# a separate root-owned editor and plugin tree.
function __sudoedit_editor
    set -l tokens (commandline -opc)
    if test (count $tokens) -eq 2
        echo -- -e
        return 0
    end
    return 1
end
set -l fish_bin (status fish-path)
if not abbr --query sudoedit-editor; and $fish_bin --no-config -c 'abbr --add probe --command sudo probe' 2>/dev/null
    abbr --add sudoedit-editor --command sudo --regex '^(vi|vim|nvim)$' --function __sudoedit_editor
end
