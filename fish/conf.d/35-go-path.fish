# Expose Go-installed tools on Linux without changing existing PATH precedence.
if command -sq uname; and test (command uname -s) = Linux
    set -l go_bin
    if set -q GOBIN; and test -n "$GOBIN"
        set go_bin "$GOBIN"
    else if set -q GOPATH; and test -n "$GOPATH"
        set -l --path go_paths "$GOPATH"
        if string match -q '/*' -- "$go_paths[1]"
            set go_bin "$go_paths[1]/bin"
        end
    else if set -q HOME; and test -n "$HOME"
        set go_bin "$HOME/go/bin"
    end

    # A colon cannot be represented inside a single PATH entry.
    if string match -q '/*' -- "$go_bin"; and not string match -q '*:*' -- "$go_bin"
        if test -d "$go_bin"; and not contains -- "$go_bin" $PATH
            set -a -gx PATH "$go_bin"
        end
    end
end
