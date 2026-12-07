for profile in dotfiles-ai-sandbox.fish dotfiles-aperture.fish
    set -l path "$HOME/.local/share/dotfiles-sandbox/fish/$profile"
    if test -f "$path"
        source "$path"
    end
end
