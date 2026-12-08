# User-based overrides (use $USER/$HOME, not presence of directories)
# The /Users-based GOBIN overrides must not replace Linux Go settings.

switch $USER
    case djensenius
        # Corp proxy for djensenius
        if not set -q GOPROXY
            set -gx GOPROXY 'https://goproxy.githubapp.com/mod,https://proxy.golang.org/,direct'
        else
            # If GOPROXY is already set (e.g., by the environment), keep it.
            set -gx GOPROXY $GOPROXY
        end
        if command -sq uname; and set -l host_os (command uname -s); and test -n "$host_os"; and test "$host_os" != Linux
            set -gx GOBIN /Users/djensenius/go
        end

    case david
        # Personal user: unset to use default Go proxy behavior
        set -e GOPROXY
        if command -sq uname; and set -l host_os (command uname -s); and test -n "$host_os"; and test "$host_os" != Linux
            set -gx GOBIN /Users/david/go
        end
end
