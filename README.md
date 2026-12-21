# dotfiles

Modern development environment configuration files optimized for productivity and visual consistency. This setup provides a comprehensive development environment with integrated tools for coding, git workflow, terminal enhancement, and system monitoring.

**Key Features:**
- 🎨 **Consistent Theming**: [Catppuccin Mocha theme](https://github.com/catppuccin/catppuccin) across all applications
- 🚀 **Parallel Installation**: 40-60% faster setup with concurrent package installation
- ⚡ **Performance Optimized**: Fast startup times and efficient resource usage
- 🔧 **Development Focused**: Comprehensive language support and development tools
- 📦 **Automated Setup**: One-script installation for GitHub Codespaces
- 🐚 **Modern Shell**: Fish shell with starship prompt and productivity enhancements

All configurations use the [Catppuccin Mocha theme](https://github.com/catppuccin/catppuccin) for a consistent and visually appealing look across all tools and applications.

## Installation

### Automated Installation (Recommended)

For GitHub Codespaces, the setup is fully automated with **parallel installation** and **fast track** for essential tools:
```bash
./install.sh                    # Fast track mode: Essential tools ready in ~30s
./install.sh --sequential       # Original sequential mode (10-15 minutes)
./install.sh --help             # See all options
```

**Fast Track Optimization:** Essential tools (tmux + plugins + tmuxinator + nvim) are set up immediately in ~30 seconds, while other development tools install in the background.

**Fast Track Priority (ready in ~20 seconds)**:
- ✅ tmux configuration and plugins (TPM + all plugins installed)
- ✅ tmuxinator for session management  
- ✅ nvim configuration (plugins sync in background)
- ✅ starship prompt, FZF, LazyGit

**Background Installations (non-blocking)**:
- 🦀 Rust development tools (bat, rg, fd, eza, zoxide, atuin)
- 📦 NPM language servers and development tools
- 🔌 Neovim plugins and Mason language servers  
- 🛠️ Additional development tools (delta, yq, protobuf, luarocks)

**New Background Installation:** The parallel mode now runs Rust/Cargo tools, NPM packages, and Neovim plugins in the background, allowing you to start using your environment immediately while development tools install in the background.

**Visual Progress Indicator:** When using tmux, a spinning indicator (   ) appears in the status line showing active background installations with the same animation used by lualine in nvim.

**Background Installation Monitoring:**
```bash
# Check installation status
./scripts/check-rust-install.sh      # Rust tools (bat, rg, fd, etc.)
./scripts/check-npm-install.sh       # NPM packages (language servers, etc.)
./scripts/check-neovim-setup.sh      # Neovim plugins and Mason tools

# Monitor installation progress
tail -f ~/.dotfiles_rust_install.log    # Rust tools progress
tail -f ~/.dotfiles_npm_install.log     # NPM packages progress
tail -f ~/.dotfiles_neovim_setup.log    # Neovim setup progress

# Wait for completion (if needed)
wait $(cat ~/.dotfiles_rust_install.pid)  # Wait for Rust tools
wait $(cat ~/.dotfiles_npm_install.pid)   # Wait for NPM packages
wait $(cat ~/.dotfiles_neovim_setup.pid)  # Wait for Neovim setup
```

**Performance:** The new parallel installation reduces foreground setup time by **93%** - from 5+ minutes down to ~20 seconds for immediate productivity!

### Raspberry Pi Installation

A Raspberry Pi (64-bit Raspberry Pi OS, `arm64`) gets the whole setup — apt
packages, mise and every CLI tool, config symlinks, tmux/neovim/herdr plugins —
from one command:

```bash
git clone https://github.com/djensenius/dotfiles.git ~/.dotfiles
cd ~/.dotfiles
./install-pi
```

It detects whether it needs `sudo`, escalates only for apt, `/etc/shells` and
`chsh`, backs up any config it replaces, and is safe to re-run after a
`git pull`.
Add `--fish-shell` to make fish your login shell, `--ai-tools` to install the
full AI/coding-agent tooling stack after Raspberry Pi setup, or `--dry-run` to
preview.

See [pi/README.md](pi/README.md) for the full step list and options.

### Linux Installation

For a normal Ubuntu installation (rather than a GitHub Codespace), or another
non-Raspberry-Pi Linux machine in the Arch or Debian families, use the
generalized Linux bootstrapper instead of the Codespaces `install.sh`:

```bash
git clone https://github.com/djensenius/dotfiles.git ~/.dotfiles
cd ~/.dotfiles
./install-linux
```

It parses `/etc/os-release`, installs baseline packages with `apt-get` on
Debian/Ubuntu-family systems or `pacman -Syu --needed` on Arch-family systems,
links common dotfiles, keeps `~/.config/herdr` as a real state directory, links
`~/.config/mise` to this repo's `mise/`, and runs `mise install -C "$HOME"` so
the tools are active globally. Unsupported distro families and Raspberry Pi OS
fail before package-manager changes with a clear message (use `./install-pi` on
Raspberry Pi OS). Add `--ai-tools` when this Linux machine should also get the
AI/coding-agent tooling stack from [`ai-tools/`](ai-tools/); that optional stack
requires system Git 2.45.0 or newer. For the full workstation setup with AI
agent CLIs, use `./install-linux --agents`, or `./install-linux --remote` from
another machine (see [Full Linux setup and AI agents](#full-linux-setup-and-ai-agents)).

Both `./install-linux` and `./install-linux --agents` install workstation
plugins synchronously, like the Codespaces `./install.sh` steps but waiting
for each to finish; `--remote` runs the latter on the target. With the
repo-owned configurations active, setup runs:

- **Neovim** (`linux/nvim-plugins.sh`, which runs `linux/nvim-plugins.lua` in
  headless Neovim because `nvim +cmd +qa` exits 0 even when the command fails):
  1. Lazy sync. It fails if lazy.nvim itself did not load (for example, its
     first-run clone failed), or if any configured plugin is not installed or
     reported a clone, update or build error.
  2. Installs every parser in `nvim/lua/config/treesitter-parsers.lua` that
     does not load yet (native builds; Arborist's WASM builds are off), once
     any install already in progress finishes. A parser that fails to build
     is not retried; the step fails, naming each missing parser and its
     error, and gives up after about 15 minutes. The `latex` parser needs
     `node` (from mise); without it, setup warns and `latex` fails.
  3. `MasonToolsInstallSync`, then waits up to 10 minutes for the
     mason-tool-installer and mason-lspconfig `ensure_installed` packages
     (lspconfig names mapped to Mason packages); it fails and names any that
     are unknown or not installed. A package that Mason itself reports as
     unsupported on this platform (such as `selene` on Linux arm64) is
     skipped with a warning instead. The DAP adapter (`delve`) is in the
     mason-tool-installer list.

  Every step runs even if an earlier one fails; setup then exits nonzero and
  lists the failed steps. Other plugin startup errors are not checked.
- **tmux** (`linux/tmux-plugins.sh`): TPM and its plugins.
- **Herdr** (`linux/herdr-plugins.sh`): the same marketplace plugins as
  Codespaces `./install.sh`, removing the legacy `herdr-picker-plus` first.
  Every plugin is attempted; a failed install or legacy removal makes setup
  exit nonzero and lists the failures.

The Tree-sitter CLI and Herdr are in the Linux mise tool set. If a custom
configuration remains active after linking, its plugin step is skipped rather
than changing it. When plugin provisioning is requested for an active repo-owned
configuration, a missing required executable such as `nvim`, `tmux`, `git` or
`herdr` causes local or remote setup to fail with a clear error and nonzero
exit, even with `--skip-mise` or `--skip-packages`. Check the output for
skipped custom configurations. The first run may take a while: run setup on a
fresh login and do not use the machine (for example, do not open Neovim) until
it finishes.

**Go tool updates:** When go.nvim's build runs, its upstream-recommended
`update_all_sync()` updates Go tools and can replace matching executables in
`GOBIN` (or Go's default tool bin).

Use `--skip-plugins` to skip workstation plugin provisioning and its
required-executable checks; it does not itself skip package or mise tool
installation, and `--remote` forwards it.
The minimal `--ai-sandbox` flows do not run workstation plugin provisioning.

Even after TPM installs [tmux-thumbs](https://github.com/fcsonline/tmux-thumbs),
a missing native binary triggers its separate interactive installer on first
use; Linux setup does not run it.
For updates, that upstream installer removes the existing `thumbs` binary
before prompting.

On a non-dry-run workstation setup, if `TMPDIR` is unset, setup creates an
owned private temporary directory under `$HOME` for mise and plugin builds and
cleans it on exit. This can avoid a small default `/tmp` when `$HOME` has more
space. An explicitly set `TMPDIR` is preserved even if empty. Local `--dry-run`
writes no state; neither dry-runs nor the minimal sandbox create this temporary
directory.

Fish comes from pacman on Arch-family systems. On Debian/Ubuntu-family systems
it is **not** installed from apt: setup downloads the official
[Fish 4.9.3 release](https://github.com/fish-shell/fish-shell/releases/tag/4.9.3)
for x86_64 or aarch64, checks its pinned SHA-256 before extracting it, requires
the archive to contain only the `fish` executable reporting 4.9.3, and installs
it atomically as root-owned `/usr/local/bin/fish`. Other architectures, such
as 32-bit `armv7l`, stop on Debian/Ubuntu-family systems before any changes;
install Fish 3.5 or newer yourself and rerun with `--skip-packages`. (Raspberry
Pi OS is always redirected to `./install-pi`, which targets 64-bit `arm64`; see
[pi/README.md](pi/README.md).) A download or checksum failure leaves nothing
replaced. An existing `/usr/local/bin/fish` reporting exactly 4.9.3 is reused.
A regular file there whose SHA-256 matches an official Fish binary previously
installed by this setup is treated as managed and atomically replaced when the
pinned version changes. Anything else at that path (another version, a symlink
or a non-executable) is preserved and setup stops before package changes, so
move it aside or use `--skip-packages` to keep it. An earlier apt `fish` is not removed, but
Debian-family setup uses `/usr/local/bin/fish` for the Fish version check,
`/etc/shells` and the login shell. With `--skip-packages`, setup uses
`/usr/local/bin/fish` when present and otherwise Fish from PATH.

On Linux, the shared mise manifest also installs Neovim, the Tree-sitter CLI,
eza, bat, ripgrep, fd, dust, gping, bottom, lazygit, delta (git-delta),
Television (`tv`, for the Herdr `termscope` plugin), and CLI apps such as
Atuin, fzf, jq, kubectl, Starship, yq and zoxide. These entries use mise's
`os = ["linux"]` option, so macOS installs the apps from `mac/Brewfile` instead.
Languages and runtimes remain mise-managed. The macOS installer bootstraps mise
with its official `https://mise.run` installer; an existing Homebrew mise is
reused if present and is not automatically uninstalled. The Brewfile/mise lint
checks both workstation manifests, permits platform-restricted Linux entries,
and rejects app ownership overlaps.
Because gping runs the system `ping`, the baseline packages include
`iputils-ping` on Debian/Ubuntu and `iputils` on Arch.

The manifest already includes `cargo-binstall`; mise uses it for supported
prebuilt Cargo tools when available and can fall back to source builds. Linux
Fish honors exported `GOBIN` or `GOPATH` when locating Go tools, falling back
to `$HOME/go/bin`; it does not discover values stored only by `go env -w`.

Linux setup installs Herdr plugins when the repo Herdr config is linked; see
[Plugin prerequisites](#plugin-prerequisites) for what they need.

`./install-linux` (including `--agents`, but not the minimal `--ai-sandbox`),
Codespaces `./install.sh` and `./install-pi` install terminfo for SSH
sessions from Kitty and Ghostty: `kitty-terminfo` provides `xterm-kitty`,
and `ncurses-term` provides ncurses' `ghostty` entry on Debian/Ubuntu
(`kitty-terminfo` and `ghostty-terminfo` on Arch). Where only `ghostty`
exists, as on Ubuntu 26.04 and Debian 13, the installers compile a
system-wide `xterm-ghostty` alias of it into `/etc/terminfo`. The alias is
a compiled snapshot that does not follow later `ncurses-term` updates; to
refresh it, run `sudo rm /etc/terminfo/x/xterm-ghostty` and rerun the installer.

If you connect to a remote Linux host from Ghostty and `infocmp xterm-ghostty`
still fails on that host (hosts whose ncurses lacks a `ghostty` entry, such
as older Ubuntu releases), install the terminfo from your **local Ghostty client**
to the remote host. The remote host needs `tic` installed; run this locally,
substituting your SSH destination:

```bash
infocmp -x xterm-ghostty | ssh YOUR-SERVER -- tic -x -
```

This copies the definition from the current client, rather than installing
Ghostty's GUI on the remote host. See the [Ghostty terminfo documentation](https://ghostty.org/docs/help/terminfo)
for details and alternatives.

#### Full Linux setup and AI agents

`./install-linux --agents` combines the normal shared dotfiles and AI agent
setup, separate from the `--ai-tools` stack. On the target, run as a non-root
user on a non-Codespaces Debian/Ubuntu- or Arch-family Linux system (not
Raspberry Pi OS). Git is needed to obtain the repository; Bash, network access
and interactive sudo for package installation are also needed.

On the machine to configure:

```bash
git clone https://github.com/djensenius/dotfiles.git ~/dotfiles
cd ~/dotfiles
./install-linux --agents
# Or explicitly opt in to the private Tailscale/Aperture gateway:
./install-linux --agents --aperture
```

`./linux/install-workstation` is a shortcut for
`./install-linux --agents --aperture`; any extra flags are forwarded.

Alternatively, run from a checkout on the operator's machine (Linux or macOS):

```bash
./install-linux --remote
# Or enable Aperture on the remote target:
./install-linux --remote --aperture
```

`--remote` prompts for an SSH username (empty means `ubuntu`) and hostname and
runs `./install-linux --agents` on that host; `--agents` is implied, so passing
it as well is accepted but redundant. It skips all local Linux, distro, root and
sudo checks, so the operator's machine only needs Bash, SSH and this checkout.
It uses normal SSH host-key checking and your usual SSH identity, agent and
configuration; verify the host key and arrange login access before proceeding.
It requests a terminal for interactive remote sudo, uses the remote non-root
user's own `HOME`, and explicitly runs Bash even with a Fish login shell.
Git must already be installed on the remote host. The script clones the public
repository over HTTPS to `~/dotfiles`; an existing checkout is reused **as-is**,
without pulling, resetting or deleting changes, only if it is the checkout root
with the expected HTTPS origin and is not a symlink. An unrelated directory,
unexpected origin, missing Git, clone failure or setup failure stops the run.
If a reused checkout predates `./install-linux --agents` (an older checkout
whose installer has no `--agents` option), remote setup stops before
installing anything and asks you to update `~/dotfiles` on the remote host
deliberately (for example with `git pull`) and retry.
Remote setup forwards only `--aperture`, `--skip-packages`, `--skip-mise`,
`--skip-mise-tools`, `--skip-plugins`, `--skip-shell`, `--force`, `--dry-run`
and `--yes`; other options are rejected before connecting, and `--help` shows
remote usage.
Remote `--dry-run` still connects over SSH and clones the repository if needed;
only the remote `install-linux --agents` installation is previewed.

The local setup installs the normal Linux baseline packages and links shared
dotfiles under `~/.config` and the home directory. It links the repository's
`mise/config.toml` and installs its full tool list. Claude is not installed by
mise; the dedicated native installer below handles it. Existing non-Fish
configuration paths are left in place unless `--force` backs them up; a
conflicting mise configuration blocks tool installation unless replaced or
`--skip-mise-tools` is used. Existing usable mise, Copilot, Codex, OpenCode, Pi and Claude Code
executables are reused; OpenCode must report exactly `1.19.6`, the version
verified for this setup. An incompatible or unrecognizable existing OpenCode
is preserved and setup stops for manual resolution. Otherwise mise is installed user-locally and the
[official Copilot CLI installer](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli)
installs `v1.0.119` to `~/.local/bin`; an existing usable Copilot version is
not replaced. The [official Codex standalone installer](https://github.com/openai/codex#installing-and-running-codex-cli)
is pinned to its `rust-v0.173.0` installer script and verified by SHA-256 before
execution; it selects the current release by default. It runs with a private
home and binary directory under `${CODEX_HOME:-~/.codex}/packages/standalone`
so it cannot rewrite the user's shell profiles or clean unrelated files in
`~/.local/bin`. Setup publishes `~/.local/bin/codex` as a symlink without
replacing an existing path. New installer and common-dotfile linking directories
use private, usable permissions even under restrictive umasks; existing directory
modes are unchanged.
OpenCode uses the official Linux release archives pinned to `v1.19.6`, with
SHA-256 verification before extraction. It installs to `~/.local/bin/opencode`
without modifying shell files or replacing an existing path; x86_64 uses the
baseline binary, and aarch64 is also supported.
Pi uses the [official Earendil Works standalone releases](https://github.com/earendil-works/pi/releases/tag/v1.7.0)
at `v1.7.0`, verified by pinned SHA-256, for Linux x86_64 and aarch64. The
standalone binary includes its runtime and does not require Node or npm.
It and its accompanying assets live under
`~/.local/share/dotfiles-sandbox/pi-1.7.0`, with a `~/.local/bin/pi` symlink.
An existing usable Pi is reused without replacing it; an incomplete managed
installation is preserved and must be resolved manually. Version checks run
with isolated home and Pi directories, bypassing the managed launcher to avoid
its staging cleanup. Existing standalone, npm and managed layouts must be
recognizable; other wrappers require manual resolution. Managed Pi requires
Node on PATH for this check. Setup does not install Pi extensions; its Aperture
configuration is opt-in as described below.
Claude Code uses the [official standalone Linux release archives](https://github.com/anthropics/claude-code/releases/tag/v2.1.335)
pinned to `v2.1.335` for x86_64 and aarch64. The SHA-256 values are pinned
from that release's published `SHASUMS256.txt` and checked before extraction.
The single binary is installed to `~/.local/bin/claude` without replacing
existing files or running the floating `claude.ai` installer. Existing Claude
Code at `~/.local/bin/claude` is reused when it is an executable file, including
a native symlink installation, even if it is not on PATH. Other existing Claude
executables on PATH must report `2.1.335 (Claude Code)`; incompatible or unusable
executables are preserved and setup stops. Version probes use an isolated
environment, not the user's Claude settings. No additional runtime or toolchain is installed.
None of these CLI installations requires Node. An unusable
existing `~/.local/bin/copilot`, `~/.local/bin/codex`, `~/.local/bin/opencode`, `~/.local/bin/pi`, `~/.local/bin/claude` or mise executable is
preserved and reported as a conflict.
Kilo uses the official [Kilo CLI v7.8.40 release archives](https://github.com/Kilo-Org/kilocode/releases/tag/v7.8.40),
verified against `kilo-cli-SHA256SUMS`, for Linux x86_64 and aarch64. The
complete release (including its sandbox and console assets) is installed under
`~/.local/share/dotfiles-sandbox/kilo-7.8.40` and exposed through
`~/.local/bin/kilo`; existing or unrecognized installations are preserved.
When no usable Codex is already installed, an existing standalone directory,
including an incomplete prior installation, is a conflict; inspect and resolve
it explicitly before retrying. Do not run another Codex installer concurrently.

Advanced minimal flows remain available: `./install-linux --ai-sandbox`
installs the AI CLIs (with `--aperture` if requested) without linking
workstation files, and `./install-linux --ai-sandbox --sandbox-mise` also
retains its isolated Go/Rust mise profile. These cannot be combined with
`--agents`. The isolated mise state from an older full setup is left on disk
but no longer activated by `--agents`. Minimal setup reserves an empty
`~/.local/share/dotfiles-sandbox/mise-system.toml` and `mise-config` directory,
records its selected mise executable there, and rejects conflicting contents.
Its mise operations ignore inherited global, system and project configuration.
This is configuration isolation, not a security boundary: packages, binaries
and tool storage can still be shared.

The shared mise manifest (including direct `ai-tools/install.sh` and Linux
`--agents`) installs the [Tailscale Aperture CLI](https://github.com/tailscale/aperture-cli)
alongside Go. Minimal `--ai-sandbox --aperture` configures providers and MCP
but does not install the Aperture CLI; install it separately if needed. Any
previously installed sandbox CLI and its installation records are left intact.
`--skip-mise`, `--skip-mise-tools`, and `--dry-run` do not install the CLI.
With `--ai-tools`, these skip flags suppress Aperture specifically; the existing
AI-tools installer still installs its other selected mise runtimes.
Installation does not configure or change its endpoint; supply a reachable
endpoint with `aperture --endpoint URL` or use an existing saved endpoint.
For direct AI-tools setup without the shared mise config activated globally,
run `mise -C /path/to/dotfiles exec -- aperture ...` from another directory.

The minimal installer uses rustup proxies and preserves an existing rustup
default. If no default exists, it may set one only when the isolated
mise-selected version matches exactly one installed rustup toolchain; this
changes the user's default for other projects too.

For `--agents`, `--skip-packages` assumes the needed dependencies are
already available, including Python 3. If Python 3 is missing and packages are
enabled, setup first installs Python alone so it can check existing
configuration before installing the remaining baseline packages, agents, or
linking Fish. A Python-free dry run previews this bootstrap and reports checks
that cannot yet run. The shared Fish configuration requires Fish 3.5 or newer.
Debian/Ubuntu setup installs the pinned official Fish 4.9.3 described above;
with `--skip-packages`, or on another distribution whose Fish is older, install
a newer Fish and rerun setup. The version is checked after package installation
and before Fish migration, links, or login-shell changes, including with
`--skip-shell`. `--skip-mise` skips mise and its tools;
`--skip-mise-tools` configures mise without installing its tools;
`--skip-plugins` skips workstation plugin provisioning;
`--skip-shell` leaves the login shell unchanged; `--force` backs up conflicting
configuration before linking. `--dry-run` previews changes, and `--yes` skips the installer confirmation. Sudo may still
prompt. See `./install-linux --agents --help`.

The shared mise manifest installs Starship, zoxide, fzf and Atuin before the
login-shell change; macOS also uses mise rather than Homebrew for these tools.
On Linux it also installs the CLI tools listed above, so Fish shortcuts such as
`vi`/`vim` → `nvim`, `ls` → `eza` and `cat` → `bat` are available after setup.
Existing Homebrew installations are not automatically removed.
Skipping mise or its tools leaves them to you to install. Fish initializes each
integration only when its command is available. Full setup prefers
`~/.local/bin/mise`, matching Fish startup, over a different mise on PATH. An
unusable local entry blocks setup and is preserved for manual inspection.
Fish also enables command-replacing abbreviations only when their targets are
available at startup; restart Fish after installing tools to enable them.

For full setup, the mise installer, trust and install commands ignore inherited
mise configuration overrides and use the linked global config. They retain the
caller's XDG data, cache and state directories (or mise's defaults when unset),
as well as proxy, certificate, Cargo/Rustup, `MISE_OFFLINE` and mise token, API
key and credential-command variables. Normal system and project config discovery
remains active. Plain `install-linux` (without `--agents`) retains its existing
environment behavior.

The full setup writes generated Fish profiles under
`~/.local/share/dotfiles-sandbox/fish`, outside the linked checkout. It requires
`XDG_CONFIG_HOME` to be unset or `~/.config`.
Fish also stores generated Copilot completions under
`${XDG_DATA_HOME:-~/.local/share}/dotfiles/fish/completions`, after normal user
completions in its search path. If generation is interrupted, Fish reports the
staging directory; once no generator is running, remove that directory and
restart Fish to retry. With an extremely restrictive inherited umask such as
`0777`, Fish itself can create a new data directory without access permissions
before these settings run. Completion generation then fails safely: the setup
cannot distinguish that directory from an inaccessible pre-existing directory
and does not change its permissions. Before starting Fish, ensure the data
directory and its parents already exist and are accessible to the user.
On older Fish versions without contextual
abbreviations, use `sudo -e` explicitly for elevated editing.
`--aperture` additionally selects the private provider in Fish, merges an
unauthenticated HTTP MCP server into `${COPILOT_HOME:-~/.copilot}/mcp-config.json`,
and merges the Aperture provider and MCP server into
`${CODEX_HOME:-~/.codex}/config.toml`. It also adds OpenCode's three Aperture
providers, model catalog and remote MCP server under
`${XDG_CONFIG_HOME:-~/.config}/opencode`. It also merges the supplied Pi
provider catalog and MCP server into `${PI_CODING_AGENT_DIR:-~/.pi/agent}`.
It merges the owner-supplied Kilo V1 provider catalog, Pi catalog context/output
limits and remote MCP server into `${XDG_CONFIG_HOME:-~/.config}/kilo/kilo.jsonc`.
It also merges Hermes' three Aperture providers, 68-model catalogs, default route,
and `mcp_servers.aperture` into `${HERMES_HOME:-~/.hermes}/config.yaml`.
The AI sandbox installs Hermes even without `--aperture`, unless a usable Hermes
is already available. It verifies the pinned upstream installer and runs only
its prerequisites, repository, venv and python-deps stages, without browser
or computer-use dependencies. Installation requires an unprivileged user,
Git and `libatomic.so.1`. Sandbox packages include Git and the library
(`libatomic1` on Debian/Ubuntu, `gcc-libs` on Arch); with `--skip-packages`,
install them separately first. Existing Hermes commands are not version-checked
during `--dry-run`; actual setup verifies them before use. The checkout and
runtime remain at `~/.local/share/dotfiles-sandbox/hermes`, and a launcher is
created at `~/.local/bin/hermes` without replacing an existing command.
The installer uses the selected `HERMES_HOME` for dependency state and isolated
HOME, XDG and temporary directories for the bootstrap. On rerun, an unset
`HERMES_HOME` reuses that installed home; a different explicit home is rejected
before configuration writes. The launcher itself still permits a runtime
`HERMES_HOME` override, which requires compatible dependency state there.
Profile homes, nested homes under the default `~/.hermes`, expanded home paths,
`HERMES_DATA_DIR_SUFFIX`, and overlapping installation/home paths are not supported.
Existing source-launcher probes copy their dependency state into a private
directory; pending recovery or publication, broken dependency environments, or
unsupported external symlinks in that state block probing. Probes execute the
recognized source launcher from a private copy with Python bytecode writes disabled,
and are not an OS security sandbox;
use only trusted commands. Unknown launcher formats and symlinked launcher paths
are rejected rather than executed; every launcher in a forwarding chain must be executable.
Existing install logs, update receipts, Hermes uv/partial caches, an existing
tools `facts.json`, or the checkout's install-state directory block installation
rather than being overwritten or reused. Existing Hermes conveniences in `HERMES_HOME/bin` or
`/usr/local/bin` also block installation because upstream may repair them.
On a partial
failure, inspect the reported reserved paths and remove only the state belonging
to the failed attempt before retrying; existing Hermes configuration is preserved.
Hermes configuration requires Ruby with Psych and JSON on `PATH`, even for a
fresh config. Aperture baseline packages include them. If unavailable during
initial preflight, YAML checks are deferred until after package installation
and run before CLI installation; a dry run reports the deferred checks.
With `--skip-packages`, install them first. Non-Aperture setup does not require Ruby.
Duplicate keys, aliases, unsupported YAML,
symlinks, conflicts, and concurrent edits fail closed without a write.
Flow-style mappings at the document root or in the managed model, provider,
and MCP sections must be converted to block-style mappings first; unrelated
flow-style mappings are preserved.
The managed MCP endpoint disables OAuth, including reuse of saved credentials.
An existing allowlist there is extended; without one, other providers remain
available. Higher-precedence config files are inspected and preserved; conflicting
Aperture settings or allowlists must be resolved manually. Conflicting model
selections in global `config.json`, `kilo.json`, or `opencode.json[c]`, or in
system-managed `/etc/kilo` configuration, must also be resolved manually.
Project model selection remains authoritative unless overridden by system-managed
configuration. KILO_CONFIG, KILO_CONFIG_DIR and
KILO_CONFIG_CONTENT overrides, Kilo V2-only or mixed V1/V2 configuration, and
V2 `mcp.servers` envelopes are rejected rather than migrated or overwritten.
Legacy project `.kilo/mcp.json`, `.kilocode/mcp.json`, and the global VS Code
legacy MCP store are also inspected for conflicting Aperture servers. Setup
inspects the current project only: later launches in other projects or
post-setup configuration changes can override routes or introduce credentials.
It cannot guarantee future runtime context. For a fresh Kilo installation setup
preserves the new-user Bash permission prompt; existing user policies are left unchanged.
An active Kilo Cloud organization can override
local configuration, so deselect it before setup. Setup also rejects `KILO_DB`
overrides and account databases it cannot safely inspect, including databases
with journal/WAL files; close Kilo and retry after they are checkpointed.
It rejects `KILO_AUTH_CONTENT` and remote `wellknown` authentication sources,
whose fetched configuration cannot be safely validated by setup.
Hermes routing and authentication overrides including `HERMES_MODEL`,
`HERMES_INFERENCE_MODEL`, `HERMES_PROVIDER`, and `HERMES_TUI_PROVIDER` are
rejected in the environment and the Hermes home's `.env` and `.op.env`.
`model.openai_runtime: codex_app_server` or dynamic runtime values, dynamic
enabled provider names and dynamic managed provider enablement, and conflicting managed provider
`api_mode` settings, disabled managed providers, provider alias collisions, and
managed provider credential pointers, commands, or extra headers are also
rejected. Setup rejects nonempty model-level header mappings because arbitrary
header names can carry credentials, default-model alias or provider-prefix
collisions, disabled TLS verification on managed providers, and headers or
disabled TLS verification on other entries that may resolve to the same
endpoint. Provider `extra_body.model` overrides on that endpoint are rejected
too. Configured fallback providers remain in effect if the primary fails.
Hermes may additionally load managed or project dotenv files and external
secret sources, including credential pools; setup does not inspect those or
control later environment changes and runtime flags.
Python 3 must already be on PATH for `--aperture` so this check runs before
package installation. Kilo normalizes newlines in XDG roots and trims HOME;
setup rejects those ambiguous paths instead of inspecting the wrong location.
The OpenCode default model is
`aperture-anthropic/alibaba/qwen3.8-max`; the supplied `not-required` API key is
a public no-auth placeholder, not a credential. The Codex provider uses the Responses API
at `https://ai.corp.ts.net/v1` and the MCP URL is `https://ai.corp.ts.net/v1/mcp`.
No Codex model or authentication settings are supplied.

Pi's three providers are `aperture-anthropic`, `aperture-completions`, and
`aperture-responses`, with 68 owner-supplied models each. The `not-required`
API keys are public no-auth placeholders. Setup preserves the supplied model
metadata exactly, including missing costs; Pi defaults omitted `reasoning` to
false and omitted `input` to text. It does not choose a default Pi provider or
model or modify `settings.json`; choose the desired provider/model in Pi.
Existing `enabledModels`, CLI flags, saved sessions and project settings may
affect selection. Pi credentials in `auth.json` take precedence over the
placeholder, so setup stops if an Aperture credential is already present;
resolve it manually without exposing it. It also stops for stored Pi MCP OAuth
state for the Aperture name and URL (including Pi's legacy URL-only entry),
which Pi could send to the unauthenticated gateway.

Pi 1.7.0 or newer is required for this opt-in configuration; an older or
unrecognized existing Pi is preserved and reported before package installation.
Setup uses Pi's built-in MCP when enabled, adding only the unauthenticated
`aperture` URL to the user-level `mcp.json`. It does not install `pi-mcp-adapter` or Node: the
current Pi release includes MCP, and the full AI stack has migrated from the
adapter to built-in MCP. A normally installed `pi-mcp-adapter` 7.0.1 is also
supported, including its `-builtin:mcp` setting. Setup adds `auth: false` to its
global `mcp-adapter.json` Aperture entry to prevent the adapter from using
stored OAuth tokens; it leaves other settings and packages unchanged. The
adapter version is identified from its installed package metadata, not verified
against a package digest; trust the installed package and its extensions. Other
adapter versions, filtered packages and manually loaded adapter extensions
require manual resolution. Known Git, local and npm-alias adapter sources,
including installed packages identified by their manifest in Pi's managed npm
directories, also stop preflight rather than assuming compatibility; unrelated
packages are preserved. Missing local source paths and inspected manifests are
rechecked before writes, including the original path of a symlinked manifest.
Git package inspection follows Pi's managed global/project locations and
recognizes hosted shorthands, normalized hosts, and refs. Sources with percent
encoding or ambiguous Git paths stop preflight without printing their URLs;
resolve those sources manually before retrying.
Legacy global npm and custom package-manager
locations, arbitrary extension code, and uninstalled or unidentifiable
differently named sources cannot be verified; review trusted plugins and
runtime package changes separately.
Setup stops if neither built-in MCP nor the
supported adapter is available in the current project, including when a
matching `!` exclusion glob disables built-in MCP. Patterns using minimatch
features such as globstars, POSIX character classes or extglobs require manual
resolution when they might match built-in MCP; unrelated patterns are preserved.
Ambiguous extension patterns and npm version expressions that setup cannot
verify require manual resolution. The configured npm adapter version must
accept the installed 7.0.1: Pi can reinstall a mismatched configured version
during startup. An
unpinned source or tag may later change on `pi update`; recheck after updates.

Preflight also reads the current directory's `.pi/settings.json`. Pi 1.7.0
resolves global and trusted project extensions and packages separately:
an empty project `extensions` array does not remove a global package, but
project extension overrides can alter built-in MCP and a project package with
the same identity takes precedence over its global counterpart. Setup checks
the effective entries in both scopes, without changing project settings:
for duplicate npm identities the last project entry wins, or the first global
entry if there is no project entry. A project `autoload: false` entry is a
delta over the global package, not a replacement, and filtered adapter
entries require manual resolution. Setup also verifies the global fallback,
even when a trusted project overrides it: an unsupported global adapter or
disabled global built-in MCP without a supported global adapter fails
preflight. Resolve or remove any unsupported global adapter, and enable
built-in MCP globally or install the supported global adapter before retrying.
This prevents a project-only configuration from silently leaving untrusted
launches without MCP, and prevents an unverified
global adapter from running if project trust is declined. If only a project
adapter is installed, preflight also requires `+builtin:mcp` in global
`extensions`: adapter 7.0.1 can disable the implicit built-in at startup.

Pi may use a persisted decision for the project or a parent, ask interactively,
or run untrusted without a UI; `--approve` and `--no-approve` override trust
for a run. Preflight does not change or rely on the trust store. Project trust,
later projects, CLI flags (including `--no-extensions` and `--no-mcp`), and
extension code can change effective behavior; setup cannot guarantee other Pi
launches.

For the adapter, setup checks the user-global `.config/mcp/mcp.json`,
`.agents/mcp.json`, `.agents/mcp/mcp.json`, Pi's `mcp-adapter.json`, and the
current project's `.mcp.json`, `.pi/mcp.json` and `.pi/mcp-adapter.json` for
conflicting Aperture entries. Imports, plugin sources, ancestor discovery,
enabled host discovery, exclusive configuration and external OAuth directory
settings require manual inspection and are rejected. Later projects, runtime
options and extensions can change source precedence or traffic; inspect them
before use. **A project Aperture entry overrides the global adapter server:**
the adapter blocks it in an untrusted project, even if previously approved,
and in a trusted project it may require separate server approval. Setup warns
when it finds such an entry; it does not approve or edit it. If a global adapter
is installed, preflight fails: Pi suppresses built-in MCP when the adapter
loads, even if `+builtin:mcp` is set, so an untrusted launch has no fallback.
Remove the project entry to use the global server, or remove the global
adapter and explicitly enable built-in MCP globally. A `.mcp.json` alone does
not trigger Pi's project trust prompt; the adapter's server approval still
applies. Trust the project and approve the
server in an interactive Pi session before noninteractive use, or remove the
project entry to use the global adapter server without project approval.
Without that action the adapter may not start Aperture; project trust alone
does not grant server approval. Setup also checks the current project's
`.pi/mcp.json` when using the built-in MCP: a trusted project can replace or
disable the global server, so conflicting Aperture entries stop preflight
without changing that file.
Changes made later or in other projects remain under user control. With private
gateway access, use
`pi --list-models aperture`, select the intended model, and use `/mcp` or
`pi mcp list`; verify provider and MCP traffic in gateway monitoring. Live
gateway verification has not been performed.

Pi configuration is merged without replacing unrelated providers, models,
servers, settings or packages. Existing Pi settings, auth, MCP and model BOMs
are accepted and retained; Pi 1.7.0 does not accept a BOM before JSON content
in `mcp-auth.json`. Existing `models.json` comments and line endings are
preserved; trailing commas are invalid in Pi models. The adapter's JSONC
comments and trailing commas are preserved as well. Conflicting
managed provider fields or model IDs, conflicting server definitions,
duplicate keys/IDs and invalid JSON stop
setup before CLI installation (and before OS packages when Python is available);
resolve them explicitly. New files are private,
and existing file modes are preserved. `PI_CODING_AGENT_DIR` must be an
absolute non-symlink path without `..`; the same path rules apply to its files.
The comment-preserving `tomlkit` Python package is installed through the OS
package manager only for `--aperture`; with `--skip-packages`, install
`python3-tomlkit` (Debian/Ubuntu) or `python-tomlkit` (Arch) first. If it is
not importable by the PATH-selected Python, setup tries `/usr/bin/python3`;
if neither can import it after package installation, setup stops before
installing the CLIs. If it is missing during a package-installing run, Codex
conflict checks happen after the package installation and before CLI
installation; a dry run warns that those checks could not be performed.
OpenCode loads global `config.json`, `opencode.json`, then `opencode.jsonc`,
merging later files over earlier ones. Setup preserves existing JSON/JSONC files
and comments by adding a separate, unused global filename; if all three exist
and the requested settings are not already present, it stops for manual
merging. A legacy `opencode/config` must be migrated manually first. Setup
rejects non-directory components in the OpenCode config path before CLI
installation, and before package installation when Python is available.
It also rejects conflicting values, disabled Aperture providers or MCP, and
an existing `enabled_providers` allowlist that omits an Aperture provider:
extend that list explicitly, retaining your other providers, before retrying.
Provider model whitelists must include every supplied model and blacklists must
exclude them; provider API and model ID, status, protocol and endpoint
overrides that conflict with the supplied catalog are rejected.
A truthy effective `provider.aperture-anthropic.options.authToken` conflicts
with the supplied API key and must be cleared or removed; `null`, `false`,
zero, and an empty string are preserved. Model-level options do not configure
SDK authentication. For all three Aperture protocols, provider and model
`Authorization` and `x-api-key` headers must not change the supplied no-auth
placeholder or add the other authentication scheme. Header names are
case-insensitive; unrelated headers are preserved. Effective provider headers
must be an object or null. Non-null entries require valid HTTP names and string
values; null entries are ignored by OpenCode. Other types are rejected rather
than coerced into unexpected headers.
Resolve `{env:...}` and `{file:...}` substitutions in managed settings,
provider/model/MCP keys, provider filters, global agent model selections,
Aperture authentication header names or values, and file substitutions in any
managed provider or model header before setup. Unrelated substitutions are
preserved, but referenced files must be readable regular files. Current
environment expansion must not add, remove, or change managed settings; later
environment changes are not monitored. File substitutions in block comments
are rejected.
An explicit model on the default global JSON-configured agent must match the
supplied OpenCode default. The `small_model` and enabled `title` and
`compaction` agent models must use a supplied Aperture provider and catalog
model: OpenCode can use them for title generation, project-copy naming, and
automatic or manual compaction. Omitted or empty selections use OpenCode's
fallbacks. Disabled background agents and other JSON agent models, including
`summary`, are preserved.
Setup cannot safely evaluate arbitrary agent frontmatter and refuses global
`agent` or `agents` Markdown files (including nested files), and top-level
`mode` or `modes` Markdown files, under the OpenCode config directory or
`~/.opencode`. It also refuses `~/.opencode/opencode.json` or
`opencode.jsonc`, which load after global config, and overlapping home and
global config directories. Resolve their precedence before setup; the files
are never modified. A legacy `agent` or `mode` default agent's `name` must match
its configuration key: renaming it can break OpenCode's prompt lookup. OpenCode
drops `name` from V2 `agents` entries. Non-default agent names are preserved.
Without an explicit default, OpenCode considers visible,
primary-capable numeric-index agents before `build`.
Explicit null `default_agent` and legacy `agent` or `mode` model values are
invalid, even in an earlier global config layer, and are rejected. OpenCode
ignores a V2 `agents` entry with an invalid model selection; setup follows
that behavior when determining the default agent. For other V2 agent entries,
invalid fields are rejected before setup.
Equivalent structured global `model` selections are preserved. OpenCode
v1.19.6 ignores a variant on the global `model` selection; setup accepts it
only when the underlying provider and model match the supplied default.
For reasoning-enabled models on the Anthropic API provider, setup uses supplied
per-model output limits. For adaptive reasoning models, valid existing output
limits are preserved instead. OpenCode requires a context value with each
limit; when none exists, setup uses its
`0` unknown-context default rather than guessing a window. An existing finite,
non-negative integer context value is preserved. A flat MCP server named
`servers` is preserved, but legacy nested `mcp.servers` envelopes and
`disabled` entries for the Aperture MCP server must be migrated to flat
`enabled` entries first.
Without an allowlist, setup does not create one. Setup refuses `--aperture`
when `OPENCODE_CONFIG`, `OPENCODE_CONFIG_DIR` or `OPENCODE_CONFIG_CONTENT` is
set, or when `OPENCODE_TEST_HOME` is present; it does not change those
variables. Project, environment and managed
OpenCode configs, project agent files, resumed sessions and explicit CLI
choices can override global settings at runtime; check their precedence before
using the gateway. OpenCode plugins can also change runtime configuration,
endpoints, and request headers. Setup preserves configured and auto-discovered
plugins without inspecting or running their code; preflight does not guarantee
their runtime behavior. Review and trust installed plugins, and verify traffic
in gateway monitoring. Setup checks JSONC syntax and managed conflicts, not the
complete OpenCode or Codex schemas; unrelated invalid settings may still
prevent either CLI from loading. Malformed managed provider, MCP, and agent
structures fail preflight with file context.
With `--aperture`, Claude Code user-scope settings in `~/.claude/settings.json`
are merged with `apiKeyHelper: "echo '-'"`,
`env.ANTHROPIC_BASE_URL: "https://ai.corp.ts.net"` and
`env.ENABLE_TOOL_SEARCH: "auto"`.
The user-scope `mcpServers.aperture` entry in `~/.claude.json` is
`{"type":"http","url":"https://ai.corp.ts.net/v1/mcp"}`, without authentication.
Unrelated settings, project records and MCP servers are preserved. Different
managed settings or any different `aperture` server (including extra auth
fields) are conflicts, not overwritten. Unset `CLAUDE_CONFIG_DIR` before
opting in: custom Claude configuration roots are not supported by this setup.
Without `--aperture`, neither Claude configuration file is read or changed
unless an earlier managed Aperture Fish profile keeps the opt-in active.
This only configures user scope; project/local settings, environment variables,
credentials or CLI flags may override it. Review those before use.

Pi preflight likewise does not validate the complete schema of unrelated
providers, models, packages or extensions; review them if Pi reports errors.
New configuration files and the sandbox lock are created with mode `0600`,
and newly created configuration directories with mode `0700`, even under a
restrictive umask. Existing file and lock modes are preserved.
Other servers and settings are preserved. Malformed JSON, duplicate keys, a
malformed TOML, different managed Aperture values, incompatible stdio MCP
settings or a disabled Aperture MCP server, conflicting managed profiles or
sandbox mise configuration, and symlinked configuration paths are rejected,
not silently overwritten. Configuration roots (`HOME`, `XDG_CONFIG_HOME`,
`COPILOT_HOME`, `CODEX_HOME` and `PI_CODING_AGENT_DIR`) must be absolute and cannot contain `..`
components; use a direct path instead. Recognized earlier managed sandbox mise
Fish profiles are backed up and migrated on rerun; a managed-only old Fish
directory is replaced by the repository link automatically. Custom Fish files
require `--force`, which backs up the whole old directory without discarding it.
Resolve conflicts explicitly and rerun; identical configuration is retained. Omitting
`--aperture` on a later run does not undo an earlier opt-in: remove
`dotfiles-aperture.fish`, the Copilot `aperture` MCP entry, and the managed
Codex provider, MCP and `model_provider` settings, and the managed OpenCode
settings, Pi Aperture providers and Pi Aperture MCP server, Claude's managed
`apiKeyHelper` and two `env` values, and Claude's user-scope `aperture` MCP server manually to disable
it; also remove the adapter's Aperture override if present, preserving any
later unrelated edits.

Stop Codex, OpenCode, Pi, Claude Code, other editors and configuration tools before running setup. The
sandbox lock coordinates only other sandbox runs using the same `HOME`.
Setup rechecks file contents and identity immediately before an atomic replace,
but a non-cooperating writer can still change a file between that check and
the replace, and its changes can be lost. Atomic replacement is not a
conditional compare-and-swap.

Start a new Fish shell (`fish`) to load the profiles, or source the installed
`dotfiles-ai-sandbox.fish` and `dotfiles-aperture.fish` (if opted in) from
`~/.local/share/dotfiles-sandbox/fish` in an
existing shell. Fish startup files can override the resulting PATH or provider
settings. In that shell, check `command -s copilot`, `command -s codex`, `command -s opencode`, `command -s pi`, `command -s claude`, `command -s go`,
`command -s rustup`, `command -s cargo` and `command -s rustc` resolve to the
intended executables. Run `go version`, `rustc --version` and
`rustup show active-toolchain` in the relevant project to verify the tools and
Rust toolchain; a project override or existing default can select a different
Rust version. When using Aperture, check the
`COPILOT_PROVIDER_TYPE`, `COPILOT_PROVIDER_BASE_URL`, `COPILOT_OFFLINE` and
`COPILOT_MODEL` values against `dotfiles-aperture.fish`; also check that
`COPILOT_PROVIDER_API_KEY` matches the profile. Resolve any overrides before
proceeding. The placeholder `not-needed` is not a credential.

Full local setup registers Fish (on Debian/Ubuntu, `/usr/local/bin/fish`) in
`/etc/shells` as needed and makes it the
invoking non-root user's login shell by default, without replacing the current
shell. Use `--skip-shell` to opt out. Keep an existing SSH session open and
verify a new login before closing it; use
`chsh -s /absolute/path/to/your/previous/shell` to revert if needed.

With Aperture enabled and the private network/gateway reachable, run `copilot`,
send `Hi Aperture`, and verify the request in Aperture's gateway logs or
monitoring; a CLI response alone does not prove which gateway served it.
Similarly run `codex` and verify the Codex request in gateway monitoring.
Run `opencode` and verify the intended OpenCode provider/model and MCP traffic
in the gateway monitoring as well; its live provider and MCP integration has
not been verified.
Run `claude --version`, then launch `claude`, send `Hi Aperture`, and use
`/mcp` to check the user-scope `aperture` HTTP server. Verify provider and MCP
requests in the private gateway logs; local configuration tests and a version
check do not establish live connectivity or routing.
**Live remote and Aperture end-to-end verification is pending**; it requires
access to a suitable SSH target and the private Tailscale/gateway network.
Kilo Code and Hermes provider configuration
await separate owner instructions; this is not yet the complete seven-agent
sandbox.

### macOS Installation

A Mac uses the Homebrew-aware bootstrapper. On a fresh Mac (with an SSH key
already added to GitHub), `git` is only an Xcode Command Line Tools shim, so
install the Command Line Tools first (or let the first `git` command trigger
Apple's prompt) and finish Apple's dialog:

```bash
xcode-select --install
git clone git@github.com:djensenius/dotfiles.git ~/.dotfiles
cd ~/.dotfiles
./install-mac
```

The installer also checks for the Command Line Tools and Homebrew and, with
your consent (or `--yes`), starts Apple's installer or runs the official
Homebrew installer from <https://brew.sh/>. If Apple's Command Line Tools
dialog is still running, finish it and rerun the same command; it resumes
safely. `--check`, `--dry-run` and `--drift` never install either prerequisite.
When the mise section runs without an existing mise, it installs mise through
the official `https://mise.run` script into `~/.local/bin`; an existing
Homebrew-installed mise is reused and is not removed. The shared Fish path
configuration adds `~/.local/bin` to interactive Fish PATH.
Without a terminal, `--yes` can install Homebrew only if sudo is already
unlocked (for example with `sudo -v`).

Fish login is optional. For zsh, add these lines to
`${ZDOTDIR:-$HOME}/.zshrc` yourself; the installer does not edit shell profiles:

```zsh
export PATH="$HOME/.local/bin:$PATH"
eval "$(mise activate zsh)"
```

Open a new terminal to apply them. If you already activate mise in `.zshrc`,
keep just one activation line.

The thin `install-mac` entry point runs `mac/install.sh`. It checks the machine,
installs the selected Homebrew categories, links the repo-owned dotfiles from
`mac/links.txt`, trusts and installs the `mise` tools, installs only missing
Herdr plugins from `herdr/plugins.txt`, syncs TPM and Neovim plugins, and then
runs the AI/coding-agent tooling installer at `./ai-tools/install.sh` directly.
The Brewfiles are curated from this laptop; `brew bundle dump` is useful for
read-only drift discovery but raw dumps should not be committed.

When stdin and stdout are a terminal and none of `--only`, `--skip`,
`--categories`, `--check`, `--dry-run`, `--drift` or `--yes` is given, it shows
two checkbox menus: first the setup sections (all checked; `shell` appears only
with `--fish-shell`), then, if `brew` is selected, the Homebrew categories below.
Toggle items by number, `a` selects all, `n` none, Enter continues and `q`
quits. Categories are the `# category:` blocks in `mac/Brewfile` and
`mac/Brewfile.apps`:

| Category | File | Contents | Menu default |
| --- | --- | --- | --- |
| `foundations` | `Brewfile` | Bootstrap, shell and Git foundations | checked |
| `terminal` | `Brewfile` | Multiplexers, editors, VCS UI (including `git-delta`) and search/navigation | checked |
| `development` | `Brewfile` | Build tools, linters and formatters not owned by mise | checked |
| `media` | `Brewfile` | Documents, media and terminal rendering helpers | checked |
| `network` | `Brewfile` | Network, database and service clients | checked |
| `embedded` | `Brewfile` | Embedded, mobile and game-development utilities | checked |
| `fonts` | `Brewfile` | Fonts shared by the terminal configs | checked |
| `terminal-apps` | `Brewfile` | Terminal apps configured here, including Kitty | checked |
| `productivity-apps` | `Brewfile.apps` | Browsers, communication and productivity, including Firefox and Raycast | checked |
| `utility-apps` | `Brewfile.apps` | Developer tools, networking and virtualization | unchecked |

Without the menu, every `mac/Brewfile` category is installed and
`mac/Brewfile.apps` is skipped unless `--apps` (all app categories) or
`--categories` selects it. In the menu, `--apps` checks all app categories
initially and you can still uncheck them.

Useful flags:

```bash
./install-mac --dry-run          # show planned actions, change nothing
./install-mac --check            # read-only drift check; exits 2 on drift
./install-mac --only links,mise  # run a subset of sections
./install-mac --skip agent-stack # skip a section
./install-mac --categories foundations,terminal,fonts # only these Homebrew categories
./install-mac --apps             # add all mac/Brewfile.apps categories
./install-mac --drift            # diff current Homebrew state against Brewfiles
./install-mac --adopt-gitconfig  # move ~/.gitconfig to ~/.gitconfig.local first
./install-mac --fish-shell --yes # opt in to chsh for Homebrew fish
./install-mac --yes              # accept confirmations, including Homebrew install
```

Apart from the consent-based Command Line Tools and Homebrew installs above, the
macOS bootstrap never upgrades packages, broadly uninstalls packages or Herdr plugins, applies macOS defaults, creates secrets or
SSH/GPG keys, logs in to services such as `gh`, 1Password or the App Store, or
loads launchd agents. The narrow uninstall exception is after `mise` succeeds:
`jactionlint` (the maintained GitHub Actions linter fork) is now owned by
`mise/config.toml`, and the mise-managed tool exposes the `jactionlint` command.
Because that maintained command replaces the old Homebrew-managed `actionlint`
command, a Homebrew `actionlint` formula is treated as cleanup drift only when
Homebrew reports it was installed on request, `jactionlint` is available from
mise, and the formula is not curated in `mac/Brewfile` or `mac/Brewfile.apps`.
That requested-formula drift is reported under `--check`, printed as a
would-uninstall under `--dry-run`, and uninstalled during a normal run, which may
remove the Homebrew `actionlint` formula and its `actionlint` command.
Brewfile-curated formulae
and Homebrew dependency formulae are kept. Anything it replaces (links, files, an
incomplete TPM checkout) is moved to `~/.dotfiles-backup/<timestamp>/`. If the
legacy Herdr plugin `herdr-picker-plus` is installed, it reports it (drift under
`--check`) and skips `herdr-navigator` until you run
`herdr plugin uninstall herdr-picker-plus`. `~/.gitconfig` is linked only when missing or already correct; use
`--adopt-gitconfig` to move machine-local settings to `~/.gitconfig.local`,
which the repo config includes last so local values win. Keep signing and
machine-local Git settings there, for example:

```gitconfig
[user]
  signingkey = ~/.ssh/id_rsa.pub
[commit]
  gpgsign = true
[gpg]
  format = ssh
[credential]
  helper = osxkeychain
```

The repo `gitconfig` keeps the shared identity (`user.name` and `user.email`)
so machines that already link `~/.gitconfig` continue to commit after a pull.
`git discard-tracked` permanently discards tracked and staged changes and
stashes currently untracked files using normal Git stash filters. It leaves
ignored files in place and aborts before changing anything if files obstruct
tracked paths. It requires Python 3 and conservatively rejects submodules,
unmerged, intent-to-add, skip-worktree or assume-unchanged entries, untracked
nested repositories, alternate Git metadata environments, config files and
selected config paths inside the worktree, and command-line config overrides.
It supports normal linked worktrees but rejects separate Git directories,
symlinks in Git metadata, and alternate object stores. The metadata checks
scan the metadata directories and are best effort: unusual layouts,
filesystem aliases or bind mounts can evade them and risk data loss.
Link the global gitconfig to this repo's `gitconfig`; a copied config without
the adjacent helper cannot run the alias. Do not modify the worktree or Git
metadata concurrently while it runs. It also aborts if the filesystem reports
an existing path under a different spelling from the Git index or HEAD,
including case or Unicode normalization differences; this can conservatively
reject legitimate paths.
Git uses delta for its pager and interactive patch display when available, and
otherwise passes output through unchanged. Its default editor honors `VISUAL`
(except on a dumb terminal) and `EDITOR`, then prefers Neovim, `vi`, and
`nano`; if none is available, Git reports an error instead of silently
committing. These choices are made when Git runs, including with Linux package
or mise installation skipped. Fish defaults `EDITOR` to Neovim only when it is
available after PATH setup and neither `EDITOR` nor `VISUAL` is set. Override
Git's choices in `~/.gitconfig.local` or
repository config; `GIT_EDITOR` and `GIT_PAGER` take precedence over the
configured editor and pager respectively.

### After `git pull` on another device

Repo-managed dotfiles are intended to keep working after a normal `git pull`.
If a machine already has the repo links installed, linked files such as Fish,
Neovim, tmux, Herdr scripts/config, desktop Herdr App settings, GitHub CLI config,
and `~/.gitconfig` update as soon as the clone updates. Machine-local state stays outside those links:
Herdr and `gh` keep real config directories, secrets and credentials stay in
local files such as `~/.gitconfig.local`, and installers back up drift before
replacing repo-owned paths.

Use the platform installer when a pull changes links, copied config, packages or
plugin manifests:

```bash
# macOS: inspect first, then repair/sync repo-owned links and generated state
./install-mac --check            # read-only; exits 2 when repo-managed state drifted
./install-mac                    # safe to re-run; backs up replaced repo-owned paths

# Raspberry Pi: relink configs and refresh mise/tmux/Neovim/Herdr plugin state
git pull
./install-pi                     # or ./install-pi --dry-run to preview

# Linux workstation: relink and sync repo-owned Neovim/tmux/Herdr plugins
./install-linux                  # or --agents; use --dry-run to preview

# AI/coding-agent tools: rerun whenever ai-tools/ changes
./ai-tools/install.sh              # ./install-agent-stack still forwards here
```

On macOS, `./install-mac --check` is the safe post-pull drift detector. It
validates expected links and install targets without writing; run the full
installer when it reports drift or when a pulled change updates Homebrew, mise,
TPM, Neovim, Herdr plugins, or the AI/coding-agent tooling. On Raspberry Pi,
`./install-pi` is the supported post-pull refresh path and remains idempotent;
it links repo configs, copies the Pi-specific mise manifest, and re-runs the
package/plugin sync steps that plain symlinks cannot cover. Run
`./install-pi --ai-tools` when that Raspberry Pi should also receive the full
AI/coding-agent tooling stack.

On Linux, the workstation plugin step runs `Lazy! sync`, which installs,
updates and cleans Lazy plugins to match the repo spec, and re-runs the Herdr
plugin installs (which also update them). Pass `--skip-plugins` to omit that
step.

`./ai-tools/install.sh` merges shared Pi coding-agent config into `~/.pi/agent`
instead of replacing the directory. Non-overlapping user state, such as extra
local MCP servers or unrelated Pi settings, is preserved, while repository-owned
defaults such as shared model/theme values, managed package sources, and the
shared `playwright`/`context7` MCP server definitions are intentionally reapplied
on each run. Re-run it after pulling changes under `ai-tools/`; package
refreshes such as Playwright browser downloads may still need the command called
out by Pi or the MCP server. `./install-agent-stack` remains as a deprecated
compatibility wrapper. GitHub Codespaces remains a bootstrap environment:
`./install.sh` is the setup entry point, not a continuous post-pull repair
service.

### Manual Local Installation

For local installation, most configurations can be symlinked to your `~/.config` directory:

1. **Clone this repository:**
   ```bash
   git clone https://github.com/djensenius/dotfiles.git ~/.dotfiles
   cd ~/.dotfiles
   ```

2. **Symlink configurations:**
   ```bash
   # Core shell and editor configs
   ln -sf ~/.dotfiles/fish ~/.config/
   ln -sf ~/.dotfiles/nvim ~/.config/
   ln -sf ~/.dotfiles/starship.toml ~/.config/
   
   # Terminal multiplexer
   ln -sf ~/.dotfiles/tmux ~/.config/
   
   # Development tools
   ln -sf ~/.dotfiles/gitconfig ~/.gitconfig
   ln -sf ~/.dotfiles/gitignore_local ~/.gitignore_local
   ```

3. **Special setup for TMUX:**
   ```bash
   git clone https://github.com/tmux-plugins/tpm ~/.tmux/plugins/tpm
   ~/.tmux/plugins/tpm/scripts/install_plugins.sh
   ```

4. **Special setup for Herdr:**
   Herdr keeps sockets, logs and its own managed plugin checkouts inside
   `~/.config/herdr`, so link the individual pieces rather than the directory.
   ```bash
   mkdir -p ~/.config/herdr
   ln -sf ~/.dotfiles/herdr/config.toml ~/.config/herdr/config.toml
   ln -sfn ~/.dotfiles/herdr/scripts ~/.config/herdr/scripts
   ```
   Then choose and install the plugins you need; see
   [Plugin prerequisites](#plugin-prerequisites).
   The separate desktop app uses only a
   [settings.json file link](#herdr-app); do not link its whole directory.

5. **Install required tools** (see [Applications](#applications) section for details)

See the [install.sh](install.sh) script for the complete automated setup process used in GitHub Codespaces.

The mise configurations intentionally pin Mermaid CLI to 11.15.0 to limit
unreviewed `chromium-bidi` trust drift: its Puppeteer peer range excludes version
25, which can resolve `chromium-bidi` 157. The scoped `allow_builds` permits only
Puppeteer's dependency script without enabling unrelated dependency scripts.
Script approval and a successful mise exit do not prove browser provisioning.
The peer version can still drift within its allowed range; inspect the resolved
graph and trust evidence before installation or upgrades, and check Node and
peer compatibility when revisiting the pin.

**Scoped Node compatibility:** Mermaid's
[`node = "24"` option](https://mise.jdx.dev/dev-tools/backends/npm.html#node),
verified in mise 2026.12.0's embedded aube backend, selects Node 24
for Puppeteer's install script and binds `mmdc` launchers to that runtime's
absolute executable. Global `node = 'latest'` and the user's Node on `PATH` remain
unchanged. This avoids an archive-specific Node 26 extraction failure involving
`extract-zip` 2.0.1 and `yauzl` 2.10.0: the real Chrome for Testing headless-shell
148.0.7778.97 archive silently stalls/exits on Node 26.13.0 but fully extracts on
Node 24. Generic ZIP/ZIP64 fixtures did not reproduce that failure; the previous
hosted Node 26.14.0 installs similarly left required executables missing.
mise retains the private Node while Mermaid uses it; locked mode does not yet
support this scoped npm Node option. Updated full hosted installation/rendering
results are still required before claiming live compatibility. There is no
global Node pin, separate CI browser provisioning, trust exception, or sandbox
bypass.

The scoped npm `node` option first shipped in **mise 2026.11.15** (2026.11.14
does not contain it). Both repository-managed configs therefore declare native
`min_version = "2026.11.15"`. **Older mise cannot use these managed configs for
any tool until upgraded**, including direct commands and automatic missing-tool
installation. This deliberate config-wide requirement is preferred to silently
ignoring Mermaid's Node binding or removing Mermaid's default availability.
It does not upgrade your binary or modify separate user configs or Pi/sandbox
profiles. Linux and macOS check native compatibility before adopting a
managed config, preserving existing configs when that check fails. Full local
Linux setup checks the selected mise before installing agents or changing
dotfiles; an existing mise is checked before baseline packages when possible.
These checks use the same sanitized mise state as full setup's trust and
install commands: inherited `MISE_STATE_DIR` is ignored, while
`XDG_STATE_HOME` is retained.
Linux `--skip-mise` avoids adopting it; `--skip-mise-tools` can leave a separate
existing config alone. macOS `--only mise` can still use a separate active user
config on older mise; selecting links adopts the managed config and requires a
compatible binary. Skipped sections do not introduce a global version guard.

For a manual Mermaid install from the repository root, explicitly select this
config rather than accidentally using an unrelated active config or project
override. The shared checker must verify the loaded candidate and fixed Mermaid
options before each operation:

```bash
repo="$(pwd -P)"
bash mise/check-config.sh "$repo/mise/config.toml" mise --trust &&
  bash mise/check-config.sh "$repo/mise/config.toml" mise --install-mermaid
```

The checker uses Python 3's standard-library JSON parser and native mise queries;
it does not infer success from `config ls`'s exit status alone. Child invocations
reset `MISE_IGNORED_CONFIG_PATHS` (including miserc fallback ignores),
`MISE_NO_CONFIG`, the `MISE_CONFIG_FILE`/`MISE_SYSTEM_DIR` aliases, config roots,
default/override config and tool-version filenames, `MISE_ENV`, `MISE_AUTO_ENV`,
`MISE_ENV_CONF_D`, `MISE_USE_TOML`, and ceiling paths. Parent values and persisted
ignore/trust entries are unchanged. A persisted refusal of the candidate or its
project causes a fail-closed refusal; selecting it as global config cannot evade
that refusal. There is no automatic unignore or latest-version fallback.
Trust-policy settings are not disabled or relaxed.

The [Mermaid hosted validation](.github/workflows/mermaid-validation.yml) runs on
affected pull requests using Ubuntu 22.04 and macOS 15 ARM64. It extracts the
production hard minimum, Mermaid and Node declarations (checking test parity),
uses checksum-pinned mise 2026.12.0 with fresh isolated directories and unchanged
npm trust defaults, and logs the resolved public package versions. It verifies
the native minimum with checksum-verified mise 2026.11.0 and 2026.11.15,
including inheritance, manual config selection and preservation on failure.
Native-test child Python processes disable bytecode writes so macOS framework
caches cannot mutate the isolated HOME; full-home preservation assertions remain
unchanged.
These native checks do not replace the full installation/rendering gate.
It also verifies
the selected installer Node receipt and the actual `mmdc` interpreter while
retaining global Node `latest`, alongside real SVG labels/geometry,
filter-decoded nonblank PNG pixels, PDF text, and
Markdown rewriting. Every mise command strips inherited mise/npm/pnpm/aube
configuration overrides and enforces the default `no-downgrade` policy with no
user-provided exclusions via aube's higher-precedence environment aliases.
Unexpected managed aube configuration fails validation; built-in exceptions
remain unchanged.
Browser failures include downloader tracing, both isolated browser-cache
inventories, and a real `mmdc` launch before the predicted-path assertion.
Chromium uses Puppeteer's freshly downloaded headless shell with its sandbox
enabled; Ubuntu 22.04 avoids the newer AppArmor user-namespace restriction without
disabling security controls. Installation, trust, browser, or rendering failures
fail the job; hosted results are required before claiming live compatibility.
The assertion tests can run without installing tools:
`python3 -B mise/tests/mermaid-validation-test.py` (Python 3.11+).

## Overview

This dotfiles collection includes configurations for:

- **🖥️ Terminal & Shell**: Fish shell with starship prompt, tmux and herdr multiplexers
- **📝 Editor**: Neovim with 46+ plugins for modern development ([details](nvim/README.md))
- **🔍 Search & Navigation**: fzf, ripgrep, fd, eza, zoxide for enhanced file operations
- **📊 Git Workflow**: lazygit, delta, gitsigns integration for visual git management
- **🔧 Development Tools**: Language servers, formatters, linters, and debugging tools
- **📱 System Monitoring**: bottom, fastfetch, k9s for system and cluster monitoring
- **🎨 Consistent Theming**: Catppuccin Mocha theme across all applications

## Applications

### [atuin](https://atuin.sh) ([repo](https://github.com/ellie/atuin))
Atuin is a powerful and customizable shell history manager.
- **Directory**: `atuin/`

### [bat](https://github.com/sharkdp/bat)
Bat is a cat clone with syntax highlighting and Git integration.
- **Directory**: `bat/`

### [bottom](https://github.com/ClementTsang/bottom)
Bottom is a cross-platform graphical process/system monitor.
- **Directory**: `bottom/`

### cloud-sync
A deletion-aware sync between selected `~/Documents` folders and OneDrive / Google Drive.
Two-way pairs merge newest-wins and propagate deletions after confirmation; one-way pairs
treat the source as authoritative. Deletions are detected against a per-pair state manifest,
so a file modified since the last snapshot is re-copied instead of deleted.
- **Script**: `scripts/onedrive_sync.py`
- **Fish function**: `fish/functions/cloud-sync.fish`
- **Usage**: `cloud-sync`, `cloud-sync --dry-run`, `cloud-sync --only NAME`
- **Exit status**: non-zero if any transfer, delete or listing failed, so it is safe to schedule

Cloud destinations go through [rclone](https://rclone.org), which `install.sh` does
**not** provision. Install it and create the remotes the pairs refer to — `onedrive`
and `gdrive` — before the first run:

```bash
brew install rclone
rclone config   # create a remote named "onedrive", then one named "gdrive"
rclone listremotes   # expect: gdrive:  onedrive:
cloud-sync --dry-run # plans without touching anything or prompting
```

The remote names are the `Dest(...)` first argument in `scripts/onedrive_sync.py`, so
renaming a remote means updating `PAIRS` to match. Without the remotes, a run fails
loudly rather than mistaking the unreachable destination for an empty one.

### [delta](https://github.com/dandavison/delta)
Delta is a syntax-highlighting pager for git, diff, and grep output.
- **Configuration**: Integrated into `gitconfig`

### [eza](https://github.com/eza-community/eza)
Eza is a modern replacement for ls with colors, icons, and git integration.
- **Installation**: Via cargo

### [codespaces](https://github.com/github/codespaces)
Codespaces is a cloud development environment provided by GitHub.
- **Directory**: `.devcontainer/`
- **Files**: `install.sh`, `prettierrc.json`

### [fastfetch](https://github.com/LinusDierheimer/fastfetch)
Fastfetch is a neofetch-like tool for fetching system information.
- **Directory**: `fastfetch/`

### [fzf](https://github.com/junegunn/fzf)
Fzf is a command-line fuzzy finder for files, commands, and more.
- **Installation**: Via mise on local Linux and macOS; Codespaces uses `~/.fzf`.

### [fd](https://github.com/sharkdp/fd)
Fd is a simple, fast and user-friendly alternative to find.
- **Installation**: Via cargo (as fd-find)

### [Fish](https://fishshell.com) ([repo](https://github.com/fish-shell/fish-shell))
Fish is a smart and user-friendly command line shell.
- **Directory**: `fish/`

### [gh](https://cli.github.com) ([repo](https://github.com/cli/cli))
Gh is GitHub’s official command line tool.
- **Directory**: `gh/`

### [gh-dash](https://github.com/dlvhdr/gh-dash)
Gh-dash is a GitHub CLI tool to view and manage issues and pull requests in a terminal dashboard.
- **Directory**: `gh-dash/`

### [git](https://git-scm.com) ([repo](https://github.com/git/git))
Git is a distributed version control system.
- **Files**: `gitconfig`, `gitignore-local`

### [gitmux](https://github.com/arl/gitmux)
Gitmux is a Tmux status line for Git.
- **File**: `gitmux.conf`

### [Ghostty](https://ghostty.org/) ([repo](https://github.com/ghostty-org/ghostty))
Ghostty is a fast, feature-rich terminal emulator built for performance and customization.
- **Archived configuration**: `no-longer-used/ghostty/` (not installed by this repository).

### [gopod](https://github.com/djensenius/gopod)
Gopod is a tool for making radio programs that are streaming online into podcasts.
- **Directory**: `gopod/`

### [herdr](https://herdr.dev)
Herdr is a terminal workspace manager for AI coding agents. Its config is a deliberate mirror of `tmux/tmux.conf` — same `Ctrl+a` prefix, same Catppuccin Mocha palette, and the same muscle memory — so switching between the two costs nothing.
- **Directory**: `herdr/`
- **Files**: `herdr/config.toml`, status/popup helpers, and the Kitty graphics diagnostic in `herdr/scripts/`
- **Linking**: Herdr keeps live sockets, logs and session state in `~/.config/herdr`, and owns `~/.config/herdr/plugins` for its own managed checkouts, so the directory is *not* symlinked wholesale. The installers link `config.toml` and `scripts/` individually.

#### Herdr App

The [desktop Herdr App](https://github.com/herdrdev/herdr-app) is separate from
the TUI above: its default home is `~/.config/herdr-app`, not `herdr/config.toml`.
All four installers (macOS, Linux, Raspberry Pi and Codespaces) link only
[`herdr-app/settings.json`](herdr-app/settings.json) inside a **real directory**.
`keys.json`, generated `AGENTS.md`/`.d.ts` files, shipped layouts/mods and runtime
state stay app-owned and unmanaged. An existing directory symlink or non-directory
config home is refused unchanged; make it a real directory before retrying.
Like the app, installers use nonempty `HERDR_APP_HOME` first, otherwise
`$XDG_CONFIG_HOME/herdr-app` when `XDG_CONFIG_HOME` is nonempty, otherwise
`~/.config/herdr-app`. Empty overrides fall through. Override paths must be
absolute, without parent-directory (`..`) components; use a direct path instead.

The settings retain zoom `1.0`, enabled sounds and minimum contrast `1.0`, and
select **Monaspace Neon Var** with `font_ligatures: true`. Monaspace is already
in the macOS Brewfile; on other hosts the font must be installed separately.
For installed v0.1.15, only the primary family and ligature toggle are mapped:
separate bold/italic families, Light weight, explicit fallback chains, line-height
and custom OpenType feature keys are unsupported. `font_size` is omitted to
preserve the installed **14px** default (terminal 15-point settings are not pixel
sizes), and `ui_font` is left unset. A layout's own font settings override personal
defaults; the `main` layout honors these defaults.

Run installers from the persistent dotfiles clone so links target that clone,
not a temporary worktree. macOS and Pi back up replaced settings under
`~/.dotfiles-backup/<timestamp>/`; Linux and Codespaces use adjacent
`settings.json.backup`, `.backup.1`, etc. Backups preserve the old bytes even
when settings were a relative symlink. Linux leaves an existing settings file
alone unless `--force` is given; Pi **always backs up desktop settings even with
`--force`**, without changing that flag for unrelated configs. macOS
`--dry-run`/`--check` and Linux/Pi `--dry-run` are read-only; skipping the links
section (`--skip links` on macOS, `--skip-links` on Linux/Pi) skips desktop links.

To adopt **only** desktop settings without running a bootstrap or repairing
unrelated configs, from the persistent clone:

```bash
(
  . ./scripts/lib/herdr-app-settings.sh
  link_herdr_app_settings "$(pwd -P)"
)
```

This helper also backs up existing settings (adjacent `.backup` files).
App settings writes follow the file symlink and can dirty the tracked target;
review `git diff -- herdr-app/settings.json` before pulling or committing.

#### tmux → herdr keymap

| tmux | herdr | Provided by |
| --- | --- | --- |
| `prefix` = `^a` | `prefix` = `ctrl+a` | config |
| `prefix h/j/k/l` focus pane | same | config |
| `prefix ^h/^j/^k/^l` resize 10 | same | native `resize_pane_*` bindings (0.05 split-ratio delta) |
| `prefix ^u` / `^d` swap pane | same | `[[keys.command]]` → `herdr pane swap` |
| `prefix \|` / `\` / `%` split side by side | same, plus `prefix v` | `split_vertical` — Herdr names splits after the divider, so this is "vertical" where tmux calls it `-h` |
| `prefix -` / `_` / `"` split stacked | same | `split_horizontal` |
| `prefix q` kill pane | same (detach moves to `prefix d`) | config |
| `prefix p` / `n` previous/next window | same | config |
| `prefix 1..9` select window | same | config |
| `prefix (` / `)` previous/next session | `prefix ,` / `prefix .` previous/next workspace | config |
| — | `prefix ^g` remove worktree checkout (confirms first) | config |
| — | `prefix ^p` / `prefix ^n` previous/next agent | config |
| — | `prefix alt+1..9` focus agent | config |
| `prefix F1` / `^b` toggle status | `prefix b` / `prefix F1` toggle sidebar | config |
| `prefix \`` gotop | `prefix \`` btop | `[[keys.command]]` |
| `prefix m` man prompt | same | `herdr/scripts/herdr-man-popup.sh` |
| `prefix /` command prompt | same | `herdr/scripts/herdr-run-popup.sh` |
| outdated-package popup | `prefix Shift+i` or `cli-update` | `herdr/scripts/herdr-cli-update.sh` |
| `<C-h/j/k/l>` vim-tmux-navigator | same | [vim-herdr-navigation](https://github.com/paulbkim-dev/vim-herdr-navigation) |
| tmux-sessionx (`prefix o`) | same | [herdr-navigator](https://github.com/thanhdat77/herdr-navigator) |
| tmux-floax (`prefix O`) | same | [herdr-floax](https://github.com/Tyru5/herdr-floax) |
| tmux-which-key (`prefix space`) | same | [herdr-command-palette](https://github.com/JanTvrdik/herdr-command-palette) |
| tmux-thumbs | `prefix y` | [herdr-pluck](https://github.com/rmarganti/herdr-pluck) |
| tmux-fzf-url (`prefix u`) | `prefix u` links, `prefix U` files | [termscope](https://github.com/iurysza/termscope) |
| tmux-yank, `set-clipboard on` | `copy_on_select` | config |
| catppuccin/tmux | `[theme] name = "catppuccin"` | config |

#### Desktop tab bar and status

The **desktop tab bar** is Herdr's own top row of tabs inside the full-width
terminal UI (as opposed to its narrow/mobile layout or the native tabs of
Ghostty, Rio or WezTerm). Since 0.8.2, its unused right edge can hold
right-aligned status entries.

`ui.tab_bar_right` shows Herdr's built-in `ZOOM` indicator plus
`herdr/scripts/herdr-status-report.sh --tab-bar`. The helper renders
`battery_hearts` and non-zero brew/npm/pi/pip/cargo/go/mise/herdr update counts from the
shared `tmux-outdated-packages` cache every five seconds. Battery hearts stay compact when
update counts are present; when no update counts are shown, the helper includes the battery
percentage after the hearts. This replaces the old dedicated `status` workspace and its
custom sidebar metadata.

The package checks themselves remain asynchronous. Before showing update
actions, `cli-update` waits for a fresh result from every installed checker,
requires the poller's versioned successful-generation token, snapshots that
validated cache generation, and uses only the snapshot for display and
upgrades. Failed or timed-out checks do not advance the token, while a partially
written or newer generation cannot be mistaken for an all-clear or change the
package list after it is shown. Refresh requests remain pending until the poller
acknowledges a post-request generation, so an in-flight older cycle cannot
satisfy the updater. The tmux plugin owns an atomic startup lock, so tmux, the
updater and the launch agent can all start the poller without creating competing
workers. The plugin starts it whenever tmux runs; on macOS, the launch agent
below directly supervises it when Herdr is used on its own:

  ```bash
  mkdir -p ~/Library/LaunchAgents
  ln -sf ~/.dotfiles/herdr/launchd/dev.djensenius.herdr-status.plist ~/Library/LaunchAgents/
  launchctl bootout "gui/$(id -u)/dev.djensenius.herdr-status" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/dev.djensenius.herdr-status.plist
  ```

Tune the display with `HERDR_STATUS_HEARTS` and `HERDR_STATUS_MAX_AGE`; override
the shared poller path with `HERDR_STATUS_POLLER`. Run the helper with
`--tab-bar` to preview its exact output or `--ensure-poller` to repair a stopped
poller. Pi packages come from the Pi agent npm prefix
`${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/npm`, which is separate from
`npm outdated -g`; their update action runs `pi update --extensions`. Herdr
plugin counts come from `herdr plugin list` SHA comparisons, and the updater
updates outdated plugins with `herdr plugin update owner/repo --yes` when its
help command confirms support. Older Herdr versions fall back to reinstalling
with `herdr plugin install owner/repo --yes`; native update failures do not
trigger reinstalls. The Herdr helpers treat missing `pi`/`herdr` cache files as
zero so they remain
compatible with older `tmux-outdated-packages` plugin checkouts.

tmux-speedtest stays tmux-only: it is on-demand rather than ambient, so it is
not polled into the Herdr tab bar.

#### Kitty graphics

`[terminal] kitty_graphics = true` is set in `herdr/config.toml` so image output
(yazi previews, plots, `timg`, `kitten icat`) renders inside panes through the
Kitty graphics protocol. It needs a Kitty-graphics-capable outer terminal —
Kitty, Ghostty, wezterm and Rio all qualify. Restart or reload the Herdr server
and detach/reattach after changing the setting; graphics support is negotiated
when the client attaches.

Remote Herdr sessions need the setting on **both** machines. The remote server's
config controls whether pane PTY graphics are parsed, while the local client's
config controls whether Herdr emits graphics to the outer terminal. Run the
normal installer on the remote host (`./install-pi` on Raspberry Pi,
`./install-linux` on supported Linux, or
`./install-mac --only links,mise,herdr-plugins,agent-stack` on macOS) so
`~/.config/herdr/config.toml` points at this repo's config there too. If images
still do not render, run `~/.config/herdr/scripts/herdr-image-doctor.sh` locally
and on the remote host and compare:

- `terminal.kitty_graphics` should be `true` on both ends.
- In `herdr status --json`, compare `client.version` with `server.version` and
  check `server.server_binary_stale`. For example, client `0.9.4`, server
  `0.9.1`, and `server_binary_stale: true` mean the running server is stale.
  Mise manages the installed Herdr binary: `mise install` installs the
  configured version, but does not refresh an already-running server or client.
  Restart the Herdr server to use the installed binary, then detach/reattach
  stale clients. Alternatively, `herdr update --handoff` downloads and installs
  the latest Herdr and **tries** a live server handoff; it is not just a runtime
  restart. Recheck status afterwards.
- Plain SSH image output should be tested separately from Herdr remote output;
  that distinguishes terminal/SSH capability problems from Herdr transport or
  config problems.

#### Tab naming

Herdr's native tab naming is used as-is. `ui.prompt_new_tab_name = true` asks for a name when a tab is created, and `prefix T` renames later. The tmux equivalents — [tmux-contextual-window-name](https://github.com/djensenius/tmux-contextual-window-name) and [tmux-nerd-font-window-name](https://github.com/joshmedeski/tmux-nerd-font-window-name) — are **not** ported; the tmux config's Copilot title special-case is unnecessary here because Herdr detects agents natively.

#### Agent integrations

Herdr detects GitHub Copilot CLI automatically — the agent shows up in the Agent sidebar with `idle`/`working`/`blocked` state via screen-manifest detection, with no setup. This replaces the tmux config's Copilot window-title special-case.

The optional hook adds **native session identity**, which lets Herdr resume a Copilot pane with `copilot --resume=<id>` after a server restart:

```bash
mkdir -p "${COPILOT_HOME:-$HOME/.copilot}"
herdr integration install copilot
herdr integration status
```

It writes `~/.copilot/hooks/herdr-agent-state.sh` (or `$COPILOT_HOME`) and adds
a `SessionStart` entry to `~/.copilot/settings.json`. This is a one-time step;
`./ai-tools/install.sh` creates the config directory and installs the integration
automatically when Copilot CLI is available. Undo with
`herdr integration uninstall copilot`.

The hook is not a state authority — Copilot's `idle`/`working`/`blocked` state always comes from screen detection, whether or not it is installed.

#### AI/coding-agent tools

The optional AI/coding-agent tooling in [`ai-tools/`](ai-tools/) uses Pi,
Herdr, and
[`pi-subagents`](https://github.com/nicobailon/pi-subagents) for delegation. A
coordinator can delegate read-only investigation to `scout`, implementation to
a `worker` (launched with `cwd` set to a persistent Git worktree the
coordinator creates, so its branch survives for review), and commit
review to the custom read-only `reviewer` profile. Foreground children stream
in the parent conversation; background children keep running in a detached
runner and show up in the FleetView and `/subagents-fleet`. Inside Herdr, the
parent pane reports active background work through Herdr's pane status:

```bash
./ai-tools/install.sh
# Compatibility wrapper, still supported but deprecated:
./install-agent-stack
```

For the private Aperture gateway, explicitly opt in instead:

```bash
./ai-tools/install.sh --aperture
```

This persists Claude Code and Pi routing to `http://ai` on the **current
tailnet**; it does not change Copilot CLI's provider or model. Pi uses the
Anthropic Messages API via `aperture-anthropic`: its default is
`openai/gpt-6.2-sol`, with scout `openai/gpt-6-luna`, researcher
`google/gemini-4-neon`, worker `google/gemini-4-neon`, reviewer
`anthropic/claude-opus-5.5`, and oracle `openai/gpt-6.2-astra`. Claude Code
uses `anthropic/claude-opus-5.5`, `ANTHROPIC_BASE_URL=http://ai`, the
Aperture CLI Anthropic backend's `ANTHROPIC_AUTH_TOKEN=-`,
`ANTHROPIC_DEFAULT_OPUS_MODEL=anthropic/claude-opus-5.5`, and
`ANTHROPIC_DEFAULT_SONNET_MODEL=anthropic/claude-sonnet-5.6` so `/model`
`opus` and `sonnet` aliases stay on Aperture routes (no Haiku alias is guessed
or written, and `ANTHROPIC_API_KEY` / auth routing are unchanged). Plain
`claude` uses this repository's managed `~/.claude/settings.json` Aperture
configuration; the separate `aperture claude` wrapper manages its own
per-launch routing and rejects persistent route env entries—do not mix the two
ownership paths. Unrelated Claude settings and hooks are preserved. Pi's
council Claude, Gemini and GPT profiles also use Aperture. The profile files in
`ai-tools/profiles-aperture/` pin `anthropic/claude-opus-5.5`,
`google/gemini-4-argon` and `openai/gpt-6.1-sol`; `openai/gpt-6.1-sol` is
deliberately unchanged there because the installer links profiles straight to
the checkout, so a host that pulls this change before migrating its catalog
still has that model. Migration (`apply-pi` or `--aperture`) additionally
writes explicit `subagents.agentOverrides` pins for the three council roles,
and those win over profile frontmatter: migrated hosts therefore run
council-GPT on `openai/gpt-6.2-sol` while the profile file still names 6.1 Sol.
The installer switches its own profile symlinks, leaving unrelated profiles
alone.

The curated Pi catalog has nine models: `openai/gpt-6.2-sol`,
`openai/gpt-6.1-sol` (kept for rollback), `openai/gpt-6-luna`,
`google/gemini-4-neon`, `google/gemini-4-argon`,
`anthropic/claude-sonnet-5.6`, `anthropic/claude-sonnet-5.5` (kept for
rollback), `anthropic/claude-opus-5.5` and `openai/gpt-6.2-astra`.
`google/gemini-4-neon-fast` is deliberately excluded. `anthropic/claude-opus-5.6`
is **not** advertised by the private gateway (pending), so it is not added or
assigned and Opus 5.5 remains the active Opus target; updating the repository
does not perform a live host rollout until you explicitly run `apply-pi` or
`--aperture`. The role assignments are informed cost and generation choices
(GPT-6.2 Sol lists the same price and limits as 6.1; Neon lists 25% less than
Argon with the same output cap), **not benchmark results**; compare on your own
tasks before relying on them. Thinking levels are not written by the installer:
pi-subagents' built-in defaults apply (scout low, researcher medium, worker,
reviewer and oracle high) and the council profiles pin high. Gemini's
advertised maximum effort is high, so Neon and Argon expose only low, medium
and high. Opt-in and later refreshes preserve existing unrelated Pi settings,
including theme and thinking level; shared defaults are added only when absent.

Catalog metadata for Argon and Neon was corrected against
`GET http://ai/v1/models` on 2026-12-19 (1,048,576-token context, 65,536
output tokens, Neon $3/$15 per million input/output tokens). Metadata for
`anthropic/claude-sonnet-5.6` (locally curated because the shared Linux catalog
stays unchanged) was verified against `GET http://ai/v1/models` on 2026-12-21
(243 entries; `/v1/messages`, `/responses`, `/chat`; 1,000,000-token context,
128,000 max output, $2/$10 per million input/output tokens, mandatory reasoning
efforts `low`/`medium`/`high`/`xhigh`/`max`). That endpoint reports no
image-input, cache-price, or adaptive-thinking fields: for Neon/Argon the
shared catalog values are kept without live verification, and for Sonnet 5.6
image input (`["text", "image"]`), cache prices ($0.10 cache hit and $2.50
5-minute cache write per million tokens; upstream 1-hour cache write is
$4/MTok, while Pi's catalog stores a single `cacheWrite` rate), and always-on
adaptive thinking / `supportsTemperature: false` come from primary Anthropic
documentation rather than the gateway. Usage costs that depend on unverified
cache rates may be inaccurate.

Existing installs are not migrated by an ordinary installer rerun. To upgrade
only Pi (Claude Code is neither read nor changed, so an invalid Claude file
cannot block it), stop other Pi configuration writers, back up the two Pi
files, then check before applying:

```bash
cd /path/to/this/checkout
backup=$(date +%Y%m%d%H%M%S)
cp -p ~/.pi/agent/models.json ~/.pi/agent/models.json.bak-$backup
cp -p ~/.pi/agent/settings.json ~/.pi/agent/settings.json.bak-$backup
node ai-tools/bin/aperture-config.mjs check-pi   # prints "would change"/"unchanged"
node ai-tools/bin/aperture-config.mjs apply-pi
```

Both commands require Aperture to be active for Pi already and fail without
writing otherwise. They upgrade only the exact previously generated six- and
eight-model provider blocks and exact previously managed routes (default
`openai/gpt-6.1-sol`, researcher or council-GPT pinned to the old Argon or
6.1-Sol model, or worker pinned to the previous
`aperture-anthropic/anthropic/claude-sonnet-5.5` route, in ordinary or
provider-scoped overrides), which are rewritten
to the new targets; any edited provider, extra model, custom route or
credential is reported as a conflict and left untouched. They read `auth.json`
only to refuse a conflicting credential and never print it. Run `/reload` in
Pi afterwards and check `/subagents-models`. Like the combined opt-in, the two
files are rolled back on a write failure but are not a crash-atomic
transaction; restore the backups if an interruption leaves them inconsistent.
Worker now routes to Neon instead of Sonnet 5.5; both Sonnet 5.6 and Sonnet 5.5
stay in the catalog and selectable. Any other worker model is a custom route and remains a
conflict. `check-pi` and `check` are static configuration validation only: they
do not contact `http://ai` or establish that the current tailnet, gateway or
Neon is reachable. The catalog is static, with no model autodiscovery and no
automatic fallback to another model or endpoint if Neon is unavailable.
A future idea, not implemented: gateway-endpoint profiles and an explicit
model-list refresh command could replace hand-checking `/v1/models`; nothing
here switches endpoints or falls back automatically.

The Pi and Claude routing files are staged and checked before installation.
If an ordinary write fails, previously installed files are rolled back when
unchanged. If a file changed concurrently or rollback otherwise fails, the
error lists every path requiring manual recovery and any retained original
backup; handle those backups as sensitive settings. This is not a multi-file
atomic transaction: a crash or interruption may leave partial changes and
staged files, and another writer can still race the checks and renames. Stop
other configuration writers during installation and inspect the files after
an interruption.

The private gateways can expose different model IDs and capabilities. The Pi
catalog registers these requested IDs with metadata derived from the bundled
Linux catalog; in particular that catalog spells Opus as `claude-opus-5-5`,
while the requested ID here is `claude-opus-5.5`. Registration does not prove
either gateway accepts it or the advertised limits. Check each tailnet's
`http://ai/v1/models` before use; correct unsupported IDs and limits in your
personal Pi/Claude settings after independently verifying equivalents. A later
opt-in rerun reports conflicting edits instead of overwriting them.

Pi's nine selected models have reasoning enabled based on the
[Pi 1.10.0 model catalog](https://github.com/earendil-works/pi/releases/tag/v1.10.0).
The Claude models use adaptive thinking and effort; Pi sends Anthropic
Messages budget-based thinking for the OpenAI and Gemini models instead.
Their native APIs use reasoning effort or Gemini thinking levels, not
Anthropic budgets. Anthropic Messages can encode a thinking request with
those model IDs, but that does **not** establish that Aperture accepts or
translates it to the native provider's equivalent. Aperture's
[Pi integration](https://github.com/tailscale/aperture-cli/blob/47819122701b68aceaa46b8c86a6a2dccdae4648/internal/clients/pilike/extension.go)
also notes that its model list does not report thinking capabilities. No
gateway translation or reasoning-level equivalence has been verified here;
requests may fail or ignore thinking. Verify each model and level on each
gateway before relying on reasoning, and consult gateway documentation or
operators if it does not work. The stub test checks Pi's request format only.

Connect to the intended personal or work Tailscale network and verify that
`ai` resolves to the intended gateway before sending prompts. HTTP is not
authenticated or encrypted by this configuration itself: Tailscale protects
traffic only when the connection actually traverses the trusted tailnet.
Review DNS, proxy settings and gateway access controls; never use this endpoint
on an untrusted network. No live gateway is needed by the installer. To verify,
inspect `~/.pi/agent/models.json`, `~/.pi/agent/settings.json`, and
`~/.claude/settings.json`, run `pi --list-models`, then send a harmless prompt
through Pi, a subagent and Claude Code on each tailnet. Project settings,
environment variables, command-line flags and extensions can override personal
settings; inspect them if the selected route differs.

The opt-in refuses conflicting credentials, routes, model settings, restricted
Pi model lists, incompatible JSON and symlinked configuration paths rather
than replacing them. It also checks user `subagents.agentOverrides` for council
models and `agentOverridesByProvider.aperture-anthropic` for all managed roles:
provider-specific overrides take precedence over ordinary role overrides and
profile frontmatter. A strict enforced `subagents.modelScope` must statically
allow every selected role model in both its global and applicable per-agent
lists. Dynamic `inherit` and `scoped` entries alone cannot guarantee this at
every launch. Adjust conflicting overrides or scope policies yourself; setup
never changes the policy. Project settings and per-run selections can still
override user routing. In particular, back up `~/.claude/settings.json` and
remove or migrate conflicting `env.ANTHROPIC_MODEL`,
`env.ANTHROPIC_DEFAULT_*` (combined `--aperture` / `apply` manages only exact
`ANTHROPIC_DEFAULT_OPUS_MODEL` and `ANTHROPIC_DEFAULT_SONNET_MODEL`, migrating
only an exact prior `anthropic/claude-sonnet-5.5` Sonnet alias; custom values
and `ANTHROPIC_DEFAULT_HAIKU_MODEL` remain conflicts), `env.ANTHROPIC_API_KEY`,
`env.ANTHROPIC_AUTH_TOKEN`, `env.ANTHROPIC_BASE_URL`, `apiKeyHelper`, and
top-level `model` entries before retrying; retain any credentials securely for
use outside Aperture. Also unset conflicting inherited `ANTHROPIC_*` and
`CLAUDE_CODE_USE_*` variables in the installer environment (only the exact
current managed defaults are permitted). The installer
reports the conflicting key without printing its value. Re-running
without `--aperture` does not undo a previous opt-in; it preserves Pi routing
and leaves Claude routing alone. To revert, manually remove the Aperture Pi
provider and its default/subagent selections and the Claude `model` and four
managed `ANTHROPIC_*` env entries (`ANTHROPIC_BASE_URL`,
`ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_DEFAULT_OPUS_MODEL`,
`ANTHROPIC_DEFAULT_SONNET_MODEL`), preserving other settings, then run the
ordinary installer to restore Pi's Copilot defaults. Use the configured
`PI_CODING_AGENT_DIR` and `CLAUDE_CONFIG_DIR` instead of the default paths when
overridden. Plain `claude` uses these managed settings; Aperture CLI's own
`aperture claude` wrapper manages its own per-launch routing and rejects these
persistent Claude env entries, so remove them manually before using that
wrapper instead of mixing both.
`node ai-tools/tests/aperture-live-routing.mjs` optionally exercises installed
Pi and Claude clients against an isolated loopback stub, not the live gateway;
it uses an exclusively created worktree-local scratch directory, disables
client tools and project context, reports skipped clients, and does not
establish tailnet compatibility. It is not a network sandbox.

The installer requires system Git 2.45.0 or newer for `--no-lazy-fetch`
enforcement and checks it before making integration or extension changes.
Upgrade Git with Homebrew (`brew install git`) on macOS or the operating
system's package manager; Git is intentionally not managed by mise. The
AI tools installer uses the mise-managed Node, Pi, and Herdr binaries, installs the
Copilot Herdr integration when Copilot is available, links the repository-owned
`review_git` and status extensions into Pi's agent directory, links the shared
Catppuccin footer config, links the
`reviewer` and `council-gpt`/`council-claude`/`council-gemini` profiles into
`~/.pi/agent/agents/` (the reviewer loads `../extensions/reviewer-git.ts`
relative to itself), and on macOS links `~/.local/bin/xbuild` to the tracked
[`ai-tools/bin/xbuild`](ai-tools/bin/xbuild) executable. Re-running the installer
converts older matching copies of extensions/profiles/footer/`xbuild` into
symlinks. Conflicting files, directories, or links are moved aside to a unique
`.backup`, `.backup.1`, etc. before linking; existing backups are never replaced.
Keep the dotfiles checkout in place so the links continue to work.

Copilot CLI custom agents live in `ai-tools/copilot/agents/*.agent.md`. The
installer symlinks that whole directory to `${COPILOT_HOME:-~/.copilot}/agents`
(user-level, available in every repo), so profiles added there later are picked
up without re-running it. If a real `agents` directory already exists, the
installer removes per-file links left by earlier installs and moves anything
else aside to `agents.backup` (copy profiles you want to keep into the repo
directory). None of the agents pins a model, so they use your current one, and all set
`include-custom-instructions: true` so they follow the repository's instructions
when Copilot runs them as subagents:

| Agent | Tools | Purpose |
| --- | --- | --- |
| `scout` | read, search | Read-only reconnaissance handoff before implementation |
| `planner` | read, search | Turns a scout report or task into ordered, testable steps |
| `worker` | read, search, edit, execute | Minimal scoped change plus focused checks and a report |
| `reviewer` | read, search, execute | Repo-aware review of a branch/commit/working tree with a verdict |
| `docs-sync` | read, search, execute | Reports README/docs drift from a code change |
| `shell-linter` | read, search, execute | Reviews shell scripts with `bash -n`/`shellcheck` |

`reviewer`, `docs-sync`, and `shell-linter` need the shell for `git diff`,
`bash -n`, and `shellcheck`. Their prompts forbid changes, but the `execute`
tool alias grants the full shell, so that restriction is instruction-only. Invoke an agent with
`/agent <name>`, `copilot --agent <name>`, or by asking Copilot to "use the
planner agent to …". The personal defaults below let the primary session choose
research → plan → worker → review proportionally without repeating that request.
This is instruction-driven orchestration, not a new native chained workflow.
Copilot already ships built-in subagents that need no configuration: `explore`
(fast read-only codebase questions), `task` (runs tests/builds, terse output),
`research`, `code-review` (review of staged/branch changes), `rubber-duck`
(plan critique), and `general-purpose`. Copilot delegates to them automatically;
ask for one by name to force it. `/fleet <goal>` runs independent subtasks in
parallel through those subagents and needs no setup. Add more profiles by
dropping `<name>.agent.md` (frontmatter: `name`, required `description`, `tools`,
optional `model` and `include-custom-instructions`) into `ai-tools/copilot/agents/`.

##### Opt-in Aperture availability routing (Pi root launcher)

> **Stacked prerequisite:** This feature builds on the curated nine-model
> Aperture Pi configuration from PR #581 (still required as the stacked base and
> not yet merged to `main`), which adds gateway-verified
> `anthropic/claude-sonnet-5.6`, retains `anthropic/claude-sonnet-5.5` for
> rollback/explicit pins, and leaves `anthropic/claude-opus-5.6` pending (not
> advertised). It is **disabled by default**, is **not** auto-enabled by
> `./ai-tools/install.sh --aperture`, and makes **no** active changes to
> `~/.pi/agent/settings.json`, `models.json`, `auth.json`, `~/.claude`, or any
> installed package.

When an Aperture tailnet gateway does not advertise every preferred model in the
static catalog, the explicit root-only launcher
[`ai-tools/bin/pi-aperture-availability`](ai-tools/bin/pi-aperture-availability)
adds pre-generation availability routing for three approved roles over the same
managed `aperture-anthropic` provider at `http://ai`. No installer run is
needed: on an enabled launch, the launcher provisions a private, non-ambient
companion runtime under `<agentDir>/aperture-availability-companion/` (never
under `<agentDir>/extensions/` and never writing `node_modules/` into this
repository) and links `node_modules/pi-subagents` to the already-installed,
verified `pi-subagents` `0.91.x` (`~0.91.0`) package under
`<agentDir>/npm/node_modules/pi-subagents`. It never runs a second package
install, never alters the installed `pi-subagents` package, performs no
SSID/tailnet scanning, and fails closed without overwriting anything if the
owner is missing, the version is outside `0.91.x`, or any path/symlink
conflicts. Because `./ai-tools/install.sh` leaves `pi-subagents` unpinned and
updates it on every run, a future installer run can upgrade `pi-subagents` past
`0.91.x`, in which case the launcher fails closed with a clear
`unsupported_owner_version` error rather than auto-upgrading or modifying
packages. To recover, stop active Pi/subagent jobs first, then either pin
explicitly with `pi install npm:pi-subagents@0.91.0` or use plain `pi`
directly.

###### Approved fallback chains

| Role | Preferred model | Approved fallback | Automatic fallback? |
| --- | --- | --- | --- |
| `main` | `aperture-anthropic/openai/gpt-6.2-sol` | `aperture-anthropic/openai/gpt-6.1-sol` | Opt-in (`--aperture-availability-roles main` + virtual selection) |
| `worker` | `aperture-anthropic/google/gemini-4-neon` | `aperture-anthropic/anthropic/claude-sonnet-5.6` | Opt-in (`worker`) |
| `researcher` | `aperture-anthropic/google/gemini-4-neon` | `aperture-anthropic/google/gemini-4-argon` | Opt-in (`researcher`) |
| `scout`, `reviewer`, `oracle`, council, all others | Configured physical model | None | Never downgraded |

`google/gemini-4-neon` remains preferred for `worker`, with
`anthropic/claude-sonnet-5.6` as the sole approved automatic fallback (verified
against `GET http://ai/v1/models` on 2026-12-21: 243 entries, 1,000,000-token
context, 128,000 max output, $2/$10 per million input/output tokens, mandatory
efforts `low`..`max`; image input, cache pricing $0.10/$2.50 5-minute TTL vs.
$4/MTok 1-hour upstream, and adaptive/temperature compat flags come from
primary Anthropic documentation rather than the gateway). Retained
`anthropic/claude-sonnet-5.5` stays configured and selectable in the nine-model
catalog for rollback or explicit per-run pins—explicit
`aperture-anthropic/anthropic/claude-sonnet-5.5` pins are preserved unchanged
(never rewritten to `5.6`)—and is **not** a third automatic fallback tier.
`anthropic/claude-opus-5.6` is **not** advertised by the private gateway
(pending), so `reviewer` and `council-claude` remain on
`anthropic/claude-opus-5.5` with no automatic downgrade and the passive
`ANTHROPIC_MODEL` environment guard remains `anthropic/claude-opus-5.5`.

###### How routing works

- **Main role (`aperture-anthropic/aperture-availability/main` vs physical
  default):** Opting into `main` registers the virtual model
  `aperture-anthropic/aperture-availability/main`, while keeping your existing
  physical default (`openai/gpt-6.2-sol`) untouched unless you explicitly select
  the virtual model via `--select-virtual-main`,
  `--model aperture-anthropic/aperture-availability/main`, or `/model`. Passing
  an explicit physical `--model` (for example
  `--model aperture-anthropic/openai/gpt-6.1-sol`) always bypasses automatic
  main routing.
  - `user` requests run a fresh `GET http://ai/v1/models` and dispatch the first
    advertised model in the `main` chain, verifying thinking, image modality,
    and active scoped-model compatibility with zero implicit clamping.
  - `continuation` requests re-verify that `previous.model` is still freshly
    advertised and refuse to replace the pin if it disappears.
  - `retry` requests use `failed.model` only (never falling back to `previous`
    or switching models) and stop if `failed.model` is missing or no longer
    advertised.
  - `direct` requests (such as compaction) require verifiable `previous`
    physical provenance; a direct or compaction call with no pin stops instead
    of guessing.
  - **No cross-model error retries:** Generation errors, mid-stream errors, or
    partial responses are never retried on another model.
- **Direct fresh `subagent` pre-launch routing (`worker`, `researcher`):** A
  parent `tool_call` hook intercepts direct `subagent` single calls, `tasks[]`
  batches (staged all-or-nothing), and `options.chain` (only when
  `extensions/subagent/config.json` includes `"workflow-scripts"` in
  `disabledFeatures`). For each unpinned leaf, it resolves the unmodified role
  through `pi-subagents/preflight`, requires the managed builtin agent
  definition and exact expected preferred model (leaving project/user shadows,
  higher-precedence pins, explicit pins, and `reuseFrom`/resumes untouched),
  verifies local native placement (refusing `machine`, `launcher`, `runner`, and
  untrusted project settings), performs a fresh `GET http://ai/v1/models`, and
  runs a second preflight before mutating **only** `model` under the original
  role so native `pi-subagents` `modelScope` and thinking-ceiling checks enforce
  the final physical model. The root virtual model is always blocked from child
  selection or inheritance (`inherit`, abbreviated forms, or thinking suffixes).
- **Dynamic workflows (`aperture_prepare_subagent` + explicit `model` pin):**
  In `pi-subagents` `0.91.x`, the nested `subagent_launch` hook propagates only
  changed `agent` and `task` fields and ignores `model` mutations. Dynamic
  workflows that need fallback must call the metadata-only
  `aperture_prepare_subagent` tool (`adviceOnly: true`; never launches a child)
  and pass the returned physical `provider/id` explicitly to `runs.run(...)`:

```js
// 1. In the parent turn, obtain a point-in-time physical candidate (nothing launched):
//    aperture_prepare_subagent({ role: "worker", cwd: "/path/to/worktree" })
//    -> details.model === "aperture-anthropic/anthropic/claude-sonnet-5.6"
//
// 2. Pass the explicit physical model pin inside subagent_workflow:
return runs.run("impl", {
  agent: "worker",
  model: "aperture-anthropic/anthropic/claude-sonnet-5.6",
  cwd: "/path/to/worktree",
  task: "Implement the assigned change.",
});
```

  At actual child admission, `subagent_launch` freshly verifies explicit
  Aperture pins (blocking without silently reselecting if the pinned model has
  disappeared) and blocks unpinned launches whose preferred model is absent with
  instructions to call `aperture_prepare_subagent` and pass an explicit `model`.

###### Transport bounds, diagnostic-only cache, and limitations

- **Strict transport and auth boundary:** Only the managed `aperture-anthropic`
  provider at canonical `http://ai` is accepted—there is no cross-endpoint or
  cross-provider fallback. Discovery runs a fresh `GET http://ai/v1/models` with
  a **2500 ms** total deadline, **512 KiB** decoded body cap, **4096** model
  record cap, strict schema validation, no redirects, canonical `response.url`
  verification, and no retries. Passive checks reject `auth.json` entries for
  `aperture-anthropic`, `!command` API keys (without executing them), custom
  headers, `authHeader`, `modelOverrides`, and conflicting `ANTHROPIC_*` or
  `CLAUDE_CODE_USE_*` environment overrides (permitting only the exact managed
  Aperture/Claude `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`,
  `ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, and
  `ANTHROPIC_DEFAULT_SONNET_MODEL` values) before any network call.
- **Diagnostic-only observation (no TTL authority):** `/aperture-availability`
  prints the last recorded observation for diagnostics only; it has **no** TTL
  and **no** routing authority. Every eligible request—even for the same role
  alias—performs a fresh `GET http://ai/v1/models`. A metadata listing does
  **not** prove runtime quota, authorization, reasoning/thinking translation,
  capability equivalence, or that the subsequent generation reaches the
  identical backend.
- **Supported session modes only (not Pi subcommands):**
  `ai-tools/bin/pi-aperture-availability` supports interactive, print, JSON,
  and RPC sessions only—do **not** use it for Pi subcommands such as
  `pi install`, `pi update`, or `pi auth` (the launcher prepends `-e` before
  forwarded arguments). Use plain `pi` for package and auth commands.
- **Chain, delayed-path, and non-hook limitations:**
  - Multi-step `options.chain` (`chain.length > 1`) requires `subagent_launch`
    to verify per-step freshness; if `subagent_launch` is unavailable (for
    example excluded via `--tools`), automatic routing is declined on the chain
    (including step 0)—pass explicit physical `model` pins instead.
  - Slash commands (`/run`, `/prompt-workflow`), prompt templates, RPC/SDK
    launches, schedules, journal-reused/resumed children, and grandchildren are
    outside parent `tool_call` hook coverage. Child processes never load the
    companion ambiently, and `PI_SUBAGENT_CHILD=1` disables root routing.

###### Opt-in commands, config, disabling, and rollback

```bash
# Default launch (no role flags): stock physical defaults, zero provisioning, zero GETs
./ai-tools/bin/pi-aperture-availability

# Register main virtual model only while keeping physical default unless selected via /model or --model
./ai-tools/bin/pi-aperture-availability --aperture-availability-roles main

# Opt into all three approved roles and explicitly select the virtual main model
./ai-tools/bin/pi-aperture-availability \
  --aperture-availability-roles main,worker,researcher \
  --select-virtual-main

# Keep an explicit physical main model while enabling worker/researcher hooks
./ai-tools/bin/pi-aperture-availability \
  --aperture-availability-roles worker,researcher \
  --model aperture-anthropic/openai/gpt-6.2-sol

# Or load a validated JSON policy file (mutually exclusive with --aperture-availability-roles)
# File schema: { "version": 1, "enabledRoles": ["main", "worker", "researcher"], "deadlineMs": 2500, "baseUrl": "http://ai" }
./ai-tools/bin/pi-aperture-availability \
  --aperture-availability-config /path/to/aperture-availability.json

# Respects PI_CODING_AGENT_DIR and --agent-dir; inspect status inside Pi with /aperture-availability
# Explicitly disable on a launcher call (or launch plain `pi` directly)
./ai-tools/bin/pi-aperture-availability --aperture-availability-roles off
./ai-tools/bin/pi-aperture-availability --aperture-availability-roles none
```

To disable or roll back to static physical selection at any time, omit the role
flags, pass `--aperture-availability-roles off`, switch models with `/model` or
`--model`, or restart plain `pi`. Because no active Pi or Claude configuration
files are modified, no settings rollback is needed; you may optionally delete
`<agentDir>/aperture-availability-companion/` to remove the provisioned
companion files.

###### Why a small repo-owned companion instead of existing plugins

Four maintained Pi plugins were compared read-only before building this
companion (not a claim that no other plugin exists anywhere):

- [`pi-router`](https://github.com/jiangge/pi-router) and
  [`@timmyjl12/pi-fallback-chains`](https://github.com/timmyjl12/pi-fallback-chains)
  focus on reactive failover across providers/models after failed requests
  rather than strict same-endpoint pre-generation metadata checks with zero
  post-error cross-model retries.
- [`proper-llm-router`](https://github.com/sharaf-nassar/proper-pi-extensions/tree/main/proper-llm-router)
  adds task/judge routing and alters model selection rather than preserving
  strict per-role approved chains and untouched protected roles.
- [`aliou/pi-ts-aperture`](https://github.com/aliou/pi-ts-aperture) provides
  Aperture model discovery, not approved per-role fallback chains or
  `pi-subagents` `0.91.x` preflight-checked parent child routing.

#### Persistent Copilot defaults

Run `./ai-tools/install.sh` from the **stable canonical dotfiles checkout**
after merging changes, never from a temporary task worktree. Instruction,
prompt, and agent assets are symlinked, not copied:

| Repository source | Personal destination under `${COPILOT_HOME:-$HOME/.copilot}` |
| --- | --- |
| `ai-tools/copilot/agents/` | `agents` |
| `ai-tools/copilot/instructions/dotfiles-coordinator.instructions.md` | `instructions/dotfiles-coordinator.instructions.md` |
| `ai-tools/copilot/prompts/coordinator-tick.md` | `prompts/coordinator-tick.md` |

Copilot uses `~/.copilot` by default, **not** `~/.config/copilot`; set
`COPILOT_HOME` consistently for both installation and CLI use to override it.
The CLI automatically loads both `$COPILOT_HOME/copilot-instructions.md` and
`$COPILOT_HOME/instructions/*.instructions.md`. This additive named file leaves
the top-level file and unrelated personal instructions untouched. Conflicting
named destinations are backed up (`.backup`, then numbered backups); repeat
installation keeps correct symlinks. Verify actual loaded sources with:

```bash
copilot instruction list --json
```

The nonsecret [Copilot settings defaults](ai-tools/copilot/settings.json) are
deep-merged into `$COPILOT_HOME/settings.json` (default `~/.copilot/settings.json`),
**not symlinked**. The validated atomic merge preserves unrelated personal keys,
nested settings, hooks, and permission rules, and intentionally reapplies
`defaultPermissionMode: "allow-all"`, `model: "auto"`, and `fusionTier: "high"`
on every install. The model and tier select **Fusion High** for **new sessions**,
not the currently running session. New files are regular files with mode
`0600`; existing file permission bits are preserved. Invalid/nonobject JSON
fails without changing settings. Existing settings symlinks or other non-regular
paths are refused and left unchanged; resolve them to a personal regular file
before retrying. Personal values and secrets must not be committed to dotfiles.

Copilot CLI 1.0.109 supports `defaultPermissionMode` values `manual`, `assisted`,
and `allow-all`. This default applies to **new interactive sessions**, not the
current session. Organization policy such as `disableBypass` and explicit
deny/ask rules still apply; outside-sandbox operations always prompt.
Noninteractive `-p`/autopilot execution may still require documented permission
flags. This does not change organization permissions, trust directories, or set
`COPILOT_ALLOW_ALL=true` (which would automatically trust the working directory).
Permission mode does not authorize broader objectives or replace owner decisions,
repository safeguards, or explicit 1Password approvals.

The [personal defaults](ai-tools/copilot/instructions/dotfiles-coordinator.instructions.md)
cover bounded planning/research, appropriate fleets, persistent worktree sessions
(`/new worktree` or `/fork worktree`), and coordinator-owned PR delivery. Delegated
roles do not recursively coordinate or merge. Routine execution is autonomous
within explicitly authorized repositories/objectives; product/scope decisions
remain yours. The coordinator reviews locally and requests Copilot review after
**every push**, addresses/responds to and resolves all feedback, and repeats
until satisfied. Normal merge requires a completed Copilot review on the exact
current head, no unresolved feedback, all relevant checks successful on that
head, and `gh pr merge --merge --match-head-commit <full-head-SHA>`.
Missing/pending/skipped checks or stale reviews block merge; permissions are
never bypassed. No Copilot models or budgets are pinned.

#### Shared Hindsight memory guidance

[`ai-tools/memory/hindsight-memory.md`](ai-tools/memory/hindsight-memory.md) is
the single source of guidance for using the shared Hindsight memory (what to
recall and retain, tags, privacy). It also asks agents to pair the memory
writes they make themselves with the harness's own memory, best effort and only
for facts both stores permit. Hindsight can also retain owner-approved personal
context, purchases, possessions, pets and new topics that a native memory
cannot hold. It sends retained content to an external LLM; credentials and
sensitive information about other people remain excluded. This is guidance,
not synchronisation: nothing monitors or imports background native memory
updates (such as Claude account memory), and when a native store or write tool
is unavailable the agent saves to Hindsight only and says so. The installer
symlinks it as additive user-level instructions:

| Harness | Destination |
| --- | --- |
| Copilot CLI | `${COPILOT_HOME:-~/.copilot}/instructions/hindsight-memory.instructions.md` |
| Claude Code | `${CLAUDE_CONFIG_DIR:-~/.claude}/rules/hindsight-memory.md` |
| Pi | `${PI_CODING_AGENT_DIR:-~/.pi/agent}/AGENTS.md` |

As with the other managed links, an existing different file at the Copilot or
Claude Code destination is moved aside to `.backup` (then numbered backups)
before linking; it is never deleted. Claude Code's `CLAUDE.md`, `~/.claude.json`
and settings are not touched by these links (the optional mirroring hook below
merges one entry into `settings.json`). Pi
loads only one of `AGENTS.override.md`, `AGENTS.md` or `CLAUDE.md` from its agent
directory, so the Pi link is made only when none of them exists (or `AGENTS.md`
already links here); otherwise the personal file is left unchanged and the
installer warns you to add the guidance to it manually.

For Claude web and desktop, paste
[`ai-tools/claude/claude-app-instructions.md`](ai-tools/claude/claude-app-instructions.md)
into Settings → Your Claude → Instructions yourself. That is an account setting,
so the installer does not install it. The FluxHaus memory connector those
instructions use is provided separately
([FluxHaus-Server#411](https://github.com/djensenius/FluxHaus-Server/issues/411));
installing these dotfiles does not make it available.

Pi's `hindsight` MCP server is registered only when both owner-only files
exist (regular files, mode `600`, owned by you) in
`${HINDSIGHT_CONFIG_DIR:-~/.config/hindsight}`: `pi.key` (the API key) and
`mcp-url` (an `https://…/mcp/<bank>/` URL; plain `http` only for localhost).
Neither file belongs in the repository. The installer replaces any existing
`hindsight` entry in Pi's `mcp.json` with the managed shape, keeps other servers,
and keeps the file at mode `600`. The key is not written to `mcp.json`: its
`Authorization` header is a Pi `!command` that reads `pi.key` when Pi connects.
The installer never prints the key or URL; if either file is missing it says
Hindsight was not configured, and insecure or invalid files, or a symlinked or
non-regular `mcp.json`, are skipped with a warning and left unchanged.

The installer also registers the `hindsight` MCP server for Copilot CLI and
Claude Code when that client's owner-only key file (`copilot.key` or
`claude.key`) and `mcp-url` exist in the same directory, so a new machine needs
no separate command. It ensures
`mcpServers.hindsight = {"type": "http", "url": <url>, "headers":
{"Authorization": "Bearer <key>"}}` in `${COPILOT_HOME:-~/.copilot}/mcp-config.json`
(created at mode `600` if missing) and in `~/.claude.json`
(`$CLAUDE_CONFIG_DIR/.claude.json` when `CLAUDE_CONFIG_DIR` is set). These clients
need the key in their config, so it is read from the key file inside the helper,
never passed on a command line, and never printed. Every other key in those files
is kept; an identical entry is left alone, while a different existing `hindsight`
entry is never replaced (the installer warns instead). The file is replaced
atomically only if it did not change meanwhile and is kept at mode `600`. A
symlinked, non-regular or invalid file, a non-object `mcpServers`, or a missing
`~/.claude.json` (start Claude Code once first) is skipped with a warning. After
adding the entry, restart running Copilot CLI or Claude Code sessions; a running
client may rewrite its config, and re-running the installer adds it again.
`hindsight/install-clients.py` in the `docker-images` repository remains an
alternative (for example, with `--replace` to change an existing entry).

##### Automatic native memory mirroring

Native memory saves are mirrored one way into Hindsight, so a fact an agent
saves natively reaches the shared memory even if it forgets to pair it:

| Harness | What is mirrored | Hook |
| --- | --- | --- |
| Copilot CLI | `store_memory` facts (tagged with their scope) | `${COPILOT_HOME:-~/.copilot}/hooks/hindsight-mirror.json` (`postToolUse`, matcher `store_memory`) |
| Claude Code | `Write` text, or the full lines of the edited file containing each `Edit`/`MultiEdit` replacement, in topic `.md` files in `${CLAUDE_CONFIG_DIR:-~/.claude}/projects/*/memory/` (not the `MEMORY.md` index) | a `PostToolUse` entry merged into `${CLAUDE_CONFIG_DIR:-~/.claude}/settings.json` |
| Pi | successful `memory_write` appends with `target: long_term` (not `mode: overwrite`, which replaces the whole file) | the repository-owned extension [`hindsight-mirror.ts`](ai-tools/extensions/hindsight-mirror.ts), linked into `${PI_CODING_AGENT_DIR:-~/.pi/agent}/extensions/` |

Each hook runs the [`hindsight-mirror` launcher](ai-tools/bin/hindsight-mirror)
(linked into `${BIN_DIR:-$HOME/.local/bin}`), which runs the dependency-free
[Node helper](ai-tools/bin/hindsight-mirror.mjs) with this checkout's
mise-managed Node, like `jev-route`. The helper retains the saved text through
Hindsight's HTTP API with the harness's own owner-only key in
`${HINDSIGHT_CONFIG_DIR:-~/.config/hindsight}` (`copilot.key`, `claude.key` or
`pi.key`) and the shared `mcp-url` file, which must pass the same checks as
Pi's MCP registration. The installer adds the Copilot CLI and Claude Code hooks
only when that harness's key file and `mcp-url` exist and pass those checks,
and otherwise says mirroring was not configured or warns and skips the hook; the Pi extension is always linked but does
nothing without `pi.key`. Re-running the installer is idempotent: the Claude
Code entry is added once and updated in place, every other setting and hook is
kept, and a symlinked, non-regular, invalid or unexpectedly shaped
`settings.json` (or symlinked Copilot hook file), or one changed by another
process during installation, is left unchanged with a warning. When the installer runs with a non-default `HINDSIGHT_CONFIG_DIR`,
later sessions keep using that directory: the Copilot CLI and Claude Code hook
commands set it for the launcher, and Pi's extension reads it from
`${PI_CODING_AGENT_DIR:-~/.pi/agent}/hindsight-mirror.json` (mode 600, holding
only the directory path). With the default directory no such file is written,
and a stale one is removed. A selected custom directory is used even while
a harness's key or `mcp-url` there is missing or unusable: Pi's record is written and an
existing Copilot CLI or Claude Code hook is repointed at it (none is added),
so no harness falls back to the default directory's bank; mirroring stays off
until usable files exist.

Each item is tagged `source:<harness>` and `mirror:native-memory`, and its
`document_id` is derived from the content hash, so repeating the same save
updates rather than duplicates it. Lines that look like credentials (private
keys, including inline and headerless key material; password, pass or
passcode, PIN, token, Wi-Fi key or PSK, door or alarm code, recovery code or
key and seed phrase assignments, including forms like `password for wifi:`; a
value on the line or indented block after a bare label such as `password:`;
prose such as "my token is …"; well-known token formats and JWTs) are removed
before sending. This errs on the side of dropping harmless lines such as
`GPIO pin: 18` or `Tests pass: 12/12`, or the line or nested list after a
heading like `Credentials:`. For Claude Code
edits, redaction runs over the whole edited file and only surviving lines that
an edit touched are sent (without `replace_all`, the first matching line in the
file, which for a short replacement may be an earlier line), and content is capped at 8000 characters. Hooks never block
the agent and never print the key, URL or memory content; if a relevant save
cannot be mirrored (an HTTP or network failure, or for Pi a launcher that
fails, cannot start or is killed by its 15-second timeout), the agent is told
to retain it to Hindsight manually.

Limits: there is no backfill of memories saved before installation; Pi daily
logs and scratchpad items are not mirrored; an edited native memory is
retained as new text without replacing the earlier Hindsight item, and native
deletions are not synced; mirroring from Hindsight back to
native memory stays manual guidance. Claude web and desktop have no hooks.
The helper, installer and Pi extension are tested by
`bash ai-tools/tests/install-hindsight-mirror.sh` (temporary directories and a
local stub server only).

#### Optional Jev delegation advice

The installer links the source-owned [`jev-route` launcher](ai-tools/bin/jev-route) into
`${BIN_DIR:-$HOME/.local/bin}` on supported platforms. It runs the
[Node 20+ helper](ai-tools/bin/jev-route.mjs) with this checkout's mise-managed
runtime, not caller-PATH Node, even outside the checkout. Mise must be on PATH or
in a standard bootstrap location (`~/.local/bin`, `/opt/homebrew/bin`, or
`/usr/local/bin`); the launcher does not install or trust tools.
It resolves only already-installed Node offline, with mise auto-install disabled,
then directly executes that binary. Missing managed Node fails closed with
`runtime_unavailable`; unrelated configured tools are not prepared or installed.
It has no package dependencies and never executes agents. Use only when ambiguous
delegation warrants a narrow semantic judgment, not for trivial/deterministic
cases or cheap writing/planning/chat. Copilot remains the full LLM;
[Jev is not a native Copilot `/model` replacement](https://docs.typesafe.ai/introduction/coding-agents.md).

Default invocation (or `--dry-run`) makes no network request:

```sh
jev-route --summary 'Review an existing synthetic change'
```

`--send` explicitly declares this exact short summary owner-approved and
non-sensitive. Never send code, credentials, passphrases, issues, transcripts or
session history; nothing is automatically ingested. Supply `TYPESAFE_API_KEY`
out-of-band through an approved environment, for example with separately approved
1Password access (the installer does not install `op` or retrieve secrets):

```sh
op run --environment <approved-id> -- jev-route --send --summary 'Review an existing synthetic change'
```

Stdin is supported when `--summary` is omitted. Explicit `--summary` is
authoritative and ignores stdin without waiting for EOF. Missing/blank
keys or unresolved `op://` references defer without a request. The helper sends
one batched [Choice and companion Noul](https://docs.typesafe.ai/patterns/companion-noul.md)
to pinned `jev-1.14.0`: suggest scout/planner/worker/reviewer only when both chosen
option probability and delegation applicability are at least 0.9. These initial
advisory thresholds are **unvalidated policy**, not guaranteed accuracy;
[Choice confidence](https://docs.typesafe.ai/confidence.md) is not independent
corroboration. JSON advice includes validated probabilities and token usage for
future calibration, with no payload log/cache. Invalid, uncertain, error or
deadline results defer to Copilot; never auto-run every turn/tick. Input is limited
to 16 KiB UTF-8, response to 64 KiB, and fetch plus body to 10 seconds, with no
redirects or retries. Resource/dependency math, permissions, owner authorization,
and exact-current-head CI/review/merge gates remain deterministic and unchanged.
Offline tests prove the contract and fallback, not model quality or savings;
no local live API measurement has been made.

The [coordinator tick](ai-tools/copilot/prompts/coordinator-tick.md) is reusable
**opt-in text**, not native prompt discovery or a custom slash command. First
explicitly authorize the repositories/objective and record its task dependencies,
owned roots/optional objective lock paths and an initialized returned-ID registry.
Enable experimental mode (`copilot --experimental` or `/settings` experimental
on), then type an ordinary prompt using the actual absolute personal path:

```text
/every 10m Read <absolute COPILOT_HOME>/prompts/coordinator-tick.md and execute one tick for the authorized repositories and objective recorded in this session.
```

`/every [interval] [prompt]` reconciles known IDs/completed outputs once per tick,
launches only dependency-ready work with about five safe independent agents max,
targets >=15 GiB free disk and pauses new heavy jobs below 5 GiB. It serializes
heavy builds, inspects only configured objective locks, cleans only owned
inactive generated artifacts/clean merged worktrees, and stops its known schedule
when done or genuinely blocked. It never kills others' builds, discards dirty
work, rewrites history, weakens checks or broadens scope. No schedule is installed
or started by this setup; `/tasks` can inspect running work.

The stack also keeps a small shared Pi coding-agent config under `ai-tools/` and
merges it into the user files instead of replacing them or symlinking them, so
machine-local settings such as `lastChangelogVersion`, existing `packages`,
local MCP servers, and other keys are preserved. Shared settings set the Pi
defaults to GitHub Copilot `gpt-6.1-sol`, medium thinking, the Pi `system` theme,
fullscreen TUI mode, and Pi 1.0's `quietStartup: "header"` mode so launches keep the
version/key-hint header without the longer loaded-resource listing. Other Pi 1.0
features such as Radius sign-in, image generation from codemode, and custom MCP
OAuth metadata are account- or server-specific, so they are left for each user
or MCP server instead of being forced by the shared dotfiles config. The stack
also sets these builtin subagent model overrides:

| Agent | Model |
| --- | --- |
| `scout` | `github-copilot/gpt-6-luna` |
| `researcher` | `github-copilot/gemini-4-argon` |
| `worker` | `github-copilot/claude-sonnet-5.5` |
| `reviewer` | `github-copilot/claude-opus-5.5` |
| `oracle` | `github-copilot/gpt-6.2-astra` |

Re-run `./ai-tools/install.sh` to merge these settings into Pi's user
configuration; models are selected at runtime and do not require separate
model-package installation.

The installer also installs `npm:@tobilu/qmd` through mise so the
`pi-memory` `memory_search` command has its qmd CLI dependency. Like Pi and
Herdr (both `latest` in mise), `pi-subagents` is deliberately unpinned: the
installer installs `npm:pi-subagents` and runs `pi update --extension npm:pi-subagents`
on every re-run, so the extension keeps pace with Herdr API changes. Other
shared Pi packages are also unpinned
and installed only when absent from the `User packages:` section of `pi list`:
`npm:pi-catppuccin-footer`, `npm:@plannotator/pi-extension`,
`npm:pi-web-access`, `npm:pi-browser-harness`, `npm:pi-memory`, and
`npm:@narumitw/pi-herdr`. When upgrading from the superseded
`npm:pi-memctx` memory extension, the installer removes `npm:pi-memctx` after
installing `npm:pi-memory` so both memory extensions do not load. The
`pi-herdr` package replaces Herdr's standalone Pi lifecycle integration and
Pi's use of the standalone global Herdr skill, so the installer removes
`~/.pi/agent/extensions/herdr-agent-state.ts`, any legacy
`~/.pi/agent/skills/herdr` link, and the canonical `~/.agents/skills/herdr`
skill. When Copilot CLI is installed, the installer first prepares valid,
version-matched Herdr guidance and then publishes it under
`${COPILOT_HOME:-~/.copilot}/skills/herdr` so Copilot keeps its skill without
making the duplicate visible to Pi. Copilot's Herdr lifecycle integration also
remains in place.

The `pi-subagents` extension config lives at
`~/.pi/agent/extensions/subagent/config.json`. The shared config keeps
FleetView enabled (`fleetView: true`) as the single under-editor view of
subagent work, turns off the duplicate async widget (`asyncWidget: false`), and
leaves inspector opening on the documented automatic policy (`authorityPolicy.inspectorOpen: "auto"`). The bundled inspector
dispatcher tries Herdr first, then Ghostty, then external providers, so Herdr is
the default inspector surface when Pi is running inside Herdr.

MCP servers are configured through Pi's built-in MCP config at
`~/.pi/agent/mcp.json` (or `$PI_CODING_AGENT_DIR/mcp.json`). The installer
merges in two stdio servers and preserves any other servers:

- `playwright`: `npx -y @playwright/mcp@latest --browser firefox`, described
  as browser automation and page inspection through Playwright using Firefox.
- `context7`: `npx -y @upstash/context7-mcp@latest`, described as current
  library documentation lookup through Context7.

It also adds a `hindsight` server when its local key and URL files exist; see
[Shared Hindsight memory guidance](#shared-hindsight-memory-guidance). If
`mcp.json` is a symlink or another non-regular path, the installer leaves it
untouched and skips the legacy adapter migration and every MCP merge, with a
warning.

On upgrade from the old `npm:pi-mcp-adapter` package, the installer copies any
servers from `~/.pi/agent/mcp-adapter.json` into the built-in `mcp.json` when
that can be done safely, then renames the legacy file to
`mcp-adapter.json.migrated` and removes the adapter package so Pi does not start
both MCP paths. Adapter-specific settings such as footer/status toggles are not
copied because built-in MCP does not read them; if a legacy server conflicts
with an existing built-in server, the built-in entry is kept and the old
configuration remains in the `.migrated` backup for manual review.

Built-in MCP exposes configured servers to Pi directly; run `/mcp` in Pi or
`pi mcp list` from the shell to check server availability. The shared footer
config (`ai-tools/catppuccin-footer.json`) hides the `browser` status
item and drops the `git`, `gitDiff`, `lastTokens`, `cost` and `time` sections;
Herdr's sidebar already shows each workspace's branch.
Herdr's agent sidebar includes `state_text`, so while background subagents run
the Pi pane shows the label pi-subagents publishes (workflow label, agent name
or active count, with `⚠` when a subagent needs attention).
In Pi itself, the repository-owned `subagent-status.ts` extension adds a
footer status item such as `⚙ 3 subagents` (or `⚠ 3 subagents` when one needs
you) while background subagents run, so a coordinator shown as `idle` is
visibly waiting on subagent work. It uses only pi-subagents' public events and
event-bus RPC, and is tested by `ai-tools/tests/subagent-status.test.ts`
(`node ai-tools/tests/subagent-status.test.ts`).

Playwright needs its own Firefox build. Because the server runs as
`@latest`, a Playwright update can require a newer build, so re-run
`npx playwright install firefox` whenever the MCP server reports a missing or
outdated browser. To use Edge instead, change the Playwright
server args from `--browser firefox` to `--browser msedge`. GitHub MCP is not
configured here because `gh` already covers that workflow.

The AI tools installer does not create the Herdr config links; set up Herdr
first (for example with `./install-mac --only links`, or see *Special setup for
Herdr*) so pane helpers and plugin configuration are in place.

The reviewer has no shell tool. Its `review_git` capability resolves the Git
worktree from the reviewer's current directory and exposes only bounded,
read-only `show`, `diff`, `log`, and `rev-parse` operations over committed
objects. Commit inputs must be full 40-character hexadecimal IDs. `show`,
`diff`, and `log` return one bounded page at a time with total-page and
continuation metadata, and the reviewer must retrieve every page before
approval. Page windows are counted in decoded Unicode code points; invalid or
incomplete UTF-8 bytes become `U+FFFD`, while valid multibyte characters are
never split between pages. Paths are validated repository-relative literals,
lazy fetching is disabled both globally and through the environment, inherited
`GIT_*` configuration injection is scrubbed, system Git configuration is
disabled, and the model cannot supply Git flags, environment, argv, or another
repository path.

The stack previously used `maxedapps/pi-subagents-herdr`, which is
incompatible with Herdr 0.9.1 (`agent.start` now requires an agent `kind` and
an existing pane). The installer removes that package and its old profiles from
`~/.pi/agent/herdr-subagents/` automatically, and replaces any version-pinned
`npm:pi-subagents@x.y.z` entry with the unpinned package.

To enable the coordinator workflow in a repository, copy or merge the template:

```bash
cp ~/.dotfiles/ai-tools/templates/AGENTS.md ./AGENTS.md
```

The repository template is deliberately opt-in, separate from automatically
loaded personal defaults. It requires research before
implementation, worktree workers, reviewer approval before opening a PR, PR-only
source changes, GitHub Issues-only tracking,
and pushed issue branches. Its coordinator rules support Copilot and Pi, keep
delegated roles scoped, and use the same per-push review and exact-head merge
gates as the personal defaults.

GitHub Issues are the only authoritative work-tracking source; no parallel local
task files/databases or mirrored task stores. Search existing open issues before
creating work (`gh issue list --state open --search "words"`) and reuse them,
including `inbox` issues. Describe why, testable acceptance criteria and a plan
after research; record explicit dependencies, sub-issues and fully qualified
cross-repository issue links. Comment In Progress updates, decisions, results
and blockers. No required labels, Projects or invented assignees are needed.

Use persistent `issue-N-short-slug` branches/worktrees and PR titles such as
`issue508: Short title`, with `Closes #508` in the body. Workers report evidence;
the coordinator owns finalization after merged delivery and canonical checks,
leaving unsupported criteria unchecked. Follow-up work needs owner approval,
except unchanged-code Copilot findings, which become linked GitHub Issues.

Land these setup files through a PR before relying on the workflow; Copilot reads
instructions from the base branch. Enable automatic Copilot code review and a
ruleset or branch protection that requires CI before merge.

Scheduling remains opt-in: explicitly read the installed
`$COPILOT_HOME/prompts/coordinator-tick.md` in an authorized experimental
`/every [interval] [prompt]` session. It reconciles Issues/dependencies and an
ephemeral running-agent registry; copying the template starts no schedule.

On macOS, `xbuild` is a drop-in `xcodebuild` wrapper that serializes builds
with the native `lockf` utility. Test runs default to two parallel workers and
shut down simulators afterward. Set `XBUILD_KEEP_SIMS=1` to keep them running,
or `XBUILD_DERIVED_DATA_ROOT` to put per-checkout DerivedData elsewhere.
On shared hosts, use `XBUILD_KEEP_SIMS=1`: cleanup otherwise shuts down **all**
simulators, not just those owned by the coordinator.

To explicitly inspect abandoned DerivedData (never run automatically on install
or build):

```bash
xbuild cleanup-derived-data             # dry-run: reports WOULD DELETE / KEEP
xbuild cleanup-derived-data --dry-run   # same, no deletion
xbuild cleanup-derived-data --delete    # revalidates and removes eligible entries
```

Cleanup requires `python3` 3.11+ on `PATH` with symlink-safe standard-library
filesystem support; this dependency is checked only for cleanup and `xbuild run`, not
ordinary builds or non-macOS installations. It scans direct children of
`~/Library/Developer/Xcode/DerivedData`, or the explicit
`XBUILD_DERIVED_DATA_ROOT` when set. It never removes the root or a workspace.
Only XML/binary `info.plist` files with an absolute `WorkspacePath` identifying a
missing `.xcworkspace`, `.xcodeproj`, or the implicit
`.xcodeproj/project.xcworkspace` qualify. The containing project must also be
missing for an implicit workspace.

An eligible entry must have **no modification anywhere within it for at least
seven days**, including its own directory, nested directories/files, and
`info.plist`. This is not the time since the workspace disappeared. Recent or
future mtimes, shared caches (including `*.noindex`), malformed metadata,
symlinks/hard links/special files, filesystem boundaries, and uncertain I/O or
permission errors are preserved. Sticky-bit cleanup roots and any sticky-bit
directory within a candidate are also rejected. Before deleting, cleanup checks
the removal permissions and supported immutable/locked flags throughout the
entry; if any preflight check is uncertain, it preserves that entire entry and
continues.
Paths must be normalized and absolute; symlinked roots/ancestors and roots equal
to or above home/the current directory are rejected using filesystem identity,
including case aliases. The standard DerivedData location beneath home remains
allowed. Workspace paths must be outside the cleanup root and have an accessible
immediate parent on the same filesystem. Missing parent directories (including
removed checkouts), linked parents/workspaces (even dangling links), and
`/Volumes`, `/Network`, or `/net` paths are conservatively kept rather than
mistaken for orphaned workspaces on an unavailable volume.

Selection and deletion hold the **same native `xbuild` lock** as builds
(`${TMPDIR:-/tmp}/xbuild-${USER}.lock`), and cleanup invokes neither `xcodebuild`
nor simulator shutdown. The lock only coordinates callers using the same user
and `TMPDIR`; Xcode's GUI, direct builds, and other processes do not honor it.
Stop those writers before cleanup. Metadata, workspace state, identity, age, and
relevant removal checks are repeated before deletion, and descriptor-relative
removal does not follow symlinks. Recursive deletion is not transactional:
permission or filesystem changes, or other races after preflight, can still cause
partial deletion before an error.

##### Shared lock rules and `xbuild run`

The lock is one persistent file, `${TMPDIR:-/tmp}/xbuild-${USER}.lock`, locked
with BSD `flock(2)` semantics. Ordinary `xbuild` opens it on descriptor 9 and runs
`lockf 9`; descriptor mode implies `-k`, so the file is kept. Any other
cooperating caller that locks it **by pathname** must use
`lockf -k "${TMPDIR:-/tmp}/xbuild-${USER}.lock" COMMAND...`. Without `-k`, `lockf`
unlinks the file on exit even while others hold or wait on the old inode, and a
later caller then locks a new inode and overlaps. Nobody may unlink, rename or
replace the file as cleanup or retry.

There are two levels of protection; do not conflate them:

| | Ordinary `xbuild ARGS` / `cleanup-derived-data` ("legacy") | `xbuild run ... -- COMMAND` ("strict") |
| --- | --- | --- |
| Needs | bash, `/usr/bin/stat`, `lockf` (no Python) | Python 3.11+, macOS kqueue |
| Lock identity | **point checks** after acquiring the lock and after the command | **lifetime supervision** while queued and running, plus the same point checks |
| On a mismatch | error, nonzero exit, no simulator shutdown (cannot stop work already running) | stops the command's own process group, exit 70 (see the completion boundary below for events after the command exited) |
| Budgets | none (waits indefinitely, as before) | required finite `--max-wait`/`--max-run` |
| Ownership check | any regular file reachable through the path | must also be owned by the current user |

**Legacy checks.** Ordinary `xbuild` opens the lock with `9<>` (never truncating
it) after refusing a path that is already a symlink. That check is not atomic
with the open, so a symlink swapped in between is followed by the open; the
post-acquisition check then refuses to run because the path is a symlink or no
longer names descriptor 9's file. After acquiring the lock and again after the
command it checks that descriptor 9 and the pathname are the same regular,
non-symlink file. A mismatch prints an error, exits nonzero (the command's own
nonzero status when it has one) and skips simulator shutdown, so a changed lock
is never reported as a clean success. These checks do not prove the lock stayed
intact in between. Signals: from the moment the lock is held (and, without a
terminal on stdin, while waiting for it), SIGINT/SIGTERM/SIGHUP are recorded.
A recorded signal always means no simulator shutdown and exit `128+N` once the
work has settled, even if the tool handled the signal and exited normally. When
stdin is **not** a terminal (agents, CI, pipes) the work runs as its own job
(own process group, default signal dispositions, caller's stdin kept) and each
signal is forwarded at once to that group only, never to the wrapper's or the
caller's group, and reaped before exiting. When stdin **is** a terminal the work
stays a legacy foreground job: Ctrl-C reaches it through the terminal as
before, but bash defers the wrapper's traps until the work exits, so a
TERM/HUP sent only to the wrapper's pid is acted on after the work finishes
(it is not forwarded promptly), and a wrapper-only TERM while queued behind
another build ends the wrapper immediately with the default action. A signal
that kills the wrapper with SIGKILL cannot be handled, and a SIGINT that was
already ignored when the wrapper started (for example a background job in a
non-interactive shell) stays ignored, as bash cannot trap it.

*Wrapper death (non-tty path).* Because the work has its own process group, a
SIGKILL of the wrapper or of the caller's whole group (`timeout -k`, agent
harnesses) would not reach it. A small watchdog therefore runs **inside the work's
own group**: only the wrapper holds the writer of a private FIFO (under
`${TMPDIR:-/tmp}/xbuild-guard.*`, unlinked as soon as it is armed), so when the
wrapper dies for any reason the watchdog sees EOF and SIGKILLs its own group,
which is the work's group and never the caller's or a terminal's (before arming
it checks that its group is led by its parent, and the work does not start
until it reports armed; otherwise nothing is run, exit 125). The work's
stdout/stderr and the lock descriptor are released with it; a command that
ignores TERM is still cancelled. The same guard covers the wait for the lock.
The watchdog ignores the forwarded INT/TERM/HUP. It is a blocking read, not
polling, and uses only system utilities (`/usr/bin/mktemp`, `mkfifo`, `/bin/sh`,
`ps`, `cat`, `rm`). After a normal exit the wrapper closes the writer, so
**background children the command left in its own work group are cancelled**
(processes that detached into another group/session are never touched, and are
the only thing that can still hold the lock). Forwarded signals are followed by
SIGCONT to that group so a stopped work group can act on them. Bash 3.2's `wait`
does not report a stopped job, so work stopped by someone else simply waits as it
always did unless signalled; bash 5 reports the stop and the wrapper cancels
the work (exit 125, no simulator shutdown) instead of spinning, killing its
own group directly because a wholly stopped group also stops the watchdog. File
descriptors 6, 8 and 9 are reserved by the wrapper (guard handshake, FIFO
writer, lock); callers must not pass their own descriptors 6 or 8 to the build. Limits: the
terminal path has no watchdog (its group is the terminal's, so a group kill
already reaches it); a wrapper killed in the microseconds before the guard is
armed can leave an idle helper or a small private temp directory; if the whole
work group, watchdog included, is SIGSTOPped and the wrapper then dies, nothing
can cancel it until it is continued.

**Strict mode.** For a long guarded batch use the explicit mode, which needs
`python3` 3.11+ and macOS kqueue (a missing prerequisite fails before any work;
ordinary builds are unaffected):

```bash
xbuild run --max-wait 4500 --max-run 7200 [--grace 10] -- COMMAND [ARGS...]
```

It uses the same path and the same native descriptor lock (it runs
`/usr/bin/lockf` on a descriptor it opened without truncation or symlink
following), then runs `COMMAND` directly (no shell, exact arguments, no default
`-derivedDataPath`/worker arguments, never simulator shutdown) in its own
session/process group. `--max-wait` (queue budget, `0` = one immediate attempt)
and `--max-run` (command budget) are required, finite, and at most 7 days;
`--grace` (default 10, at most 300) is the time given to the command after the
first signal. Waiting is event-driven by kqueue (lock-file and directory vnode
events, child exit, signals, deadlines), with no polling.

A signal mask survives exec, so the runner unblocks SIGINT/SIGTERM/SIGHUP itself
once its handlers exist: an owner signal that was blocked or already pending when
it started cancels the run before the command starts (128+signal), and it fails
closed (exit 1) if the mask cannot be changed. The command inherits that
unblocked mask. A signal that arrives after the runner's last observation is not
guaranteed to be seen (see Limits).

While queued **and** while the command runs, deletion, rename, revocation,
replacement or symlinking of the lock file or a rename/deletion of its
directory is fatal. The runner then signals only the command's process group:
the received SIGINT/SIGTERM/SIGHUP is forwarded as is (SIGTERM for lock loss
or an expired `--max-run`); a further signal skips the remaining grace (also one already delivered before
the abort began; the initiating signal alone does not, and queued signals are kept
for integrity, timeout and error aborts too); when the
command exits or `--grace` expires the runner sends SIGKILL to the group, waits
for the command to be reaped and for the group's lifeline pipe to close, and
only then releases the lock. The runner never recreates or unlinks the lock.

*Completion boundary.* When the command exits, its leader is still unreaped
(so its process-group id stays reserved) while the runner drains queued signal
and lock events. That check is the commit point: a signal or lock loss queued by
then is handled as above, including killing leftover workers in the owned group
(they are signalled and then SIGKILLed at once, with no grace, because the
leader is already gone), and **integrity outranks a signal** when both are
queued (exit 70). After the leader is reaped the group id is no longer
reserved, so the runner never signals the group again: an event that is first
seen after that point still fails the result (exit 70, or 128+signal) and
never becomes a success, leftover background processes are reported first and
left alone, and the lock may stay held until they exit. For a late lock loss the
result detail also says it was seen *after the command exited*; a late signal
keeps the plain signal detail (for example `SIGTERM`), and the exit status and
the leftover warning are what identify it. An event arriving after the runner's
last check cannot be observed and does not change the reported result.

Every exit of the runner itself ends with the stderr line
`xbuild-run: result=<name> exit=<n>`, including usage errors, missing
prerequisites, command pre-checks and unexpected internal errors (only the
exception class name is shown, never arguments, paths or messages); use it to
classify, since a command may legitimately exit with the same number. Refusals
by the `xbuild` wrapper before the runner starts (no Python 3.11+, nested use)
print only an `xbuild:` message, and a runner killed by SIGKILL, or hit by a
signal before its handlers exist (Python may then print a traceback), prints no
result footer, so **a missing result line means failure**:

| result | exit | meaning |
| --- | --- | --- |
| `command-exit` / `command-signal` | the command's status / 128+signal | normal completion (queued events and the lock path are checked before and after reaping) |
| `queue-timeout` | 75 | `--max-wait` expired; the command never started |
| `run-timeout` | 124 | `--max-run` expired; the command group was stopped |
| `integrity-abort` | 70 | lock path lost or replaced; never reported as success. The group was stopped unless the detail says the loss was seen after the command exited |
| `signal` | 128+signal | the runner was signalled; the command group was stopped, unless the signal was first seen after the leader was reaped (leftovers are then warned about and left alone) |
| `spawn-failed` | 126/127 | command not executable / not found (checked before queueing too) |
| `usage` | 2 | invalid options or arguments; nothing was opened or run |
| `error` | 1 | missing prerequisite or other failure (an unexpected internal error adds `detail=unexpected <ExceptionClass>`); children started by the runner are stopped first |

Precondition: the runner sets its own SIGCHLD disposition to the default before
it starts anything, because a SIGCHLD that is ignored when the runner starts
(inherited from the caller) makes the kernel reap children on exit, which would
turn a failed lock attempt or command into status 0 and release their pids from
reservation. It fails closed (exit 1, no lock opened, no work) if it cannot do
that, and also if a child's status is ever found already collected elsewhere.
This changes only the runner's own process state.

If the runner's own event monitoring (kqueue wait) fails while a command is
active, the runner stops using it: it SIGKILLs the still-owned process group
before collecting the leader (so the group id is still reserved), waits for the
leader with a single blocking wait bounded by `--grace` (an interval timer, no
polling), warns with the exception class only, and keeps the original
classification (otherwise `error`). Afterwards one nonblocking look at the
lifeline pipe reports whether processes holding the command's descriptors
remain (group members still exiting, or processes outside the command's session,
which are never signalled). If the leader was already collected, its group can
no longer be signalled safely and leftovers are only reported; a process the
kernel cannot kill (uninterruptible) can still keep the lock.

Limits: the command inherits the lock descriptor and a private lifeline pipe,
so if the runner is killed with SIGKILL the lock stays held while its tree runs.
Processes the command moves to a new session/group (or daemons it leaves
behind) are outside the owned group and are never signalled. After a normal exit
the command's leftover background processes are not killed; if any still hold the
lifeline the runner warns that **the build lock may stay held until they exit**,
and it gives the same warning after an abort when processes remain. Descendants
that closed the lifeline are killed with the group but cannot be confirmed gone.
Same-user processes that mutate an ancestor directory of the lock, or
non-cooperating tools, can still defeat an advisory lock. Inside `xbuild run`,
`XBUILD_RUN_ACTIVE=1` is set; any `xbuild` invocation that sees it refuses with
exit 1 instead of deadlocking on the held lock. This is an anti-nesting refusal
only: it never skips or proves anything about the lock. Because the marker is
inherited, a long-lived service started inside a batch (for example a tmux
server or agent) keeps it and will refuse `xbuild` later; start such services
outside the batch or unset the variable for them.

#### Plugin prerequisites

Install these before the plugins, since they are needed at build time or at
runtime and a missing one either aborts the install or makes the bound key fail
silently:

| Requirement | Needed by |
| --- | --- |
| `cargo` (Rust toolchain) | `herdr-floax`, `herdr-navigator`, `herdr-plugin-renamer` — built from source |
| `node` 20+ and `npm` | `agent-slack-notify`, `heeler` |
| `python3` (3.11+) | `termscope`, `kuwa72.focus-attention` |
| `jq` | `vim-herdr-navigation`, `herdr-floax`, `jt.command-palette` |
| `fzf` | `jt.command-palette` |
| `fd` | `termscope` file picker (Linux: mise; macOS: `mac/Brewfile`) |
| [Television](https://github.com/alexpasmantier/television) 0.15+ | [`termscope`](https://github.com/iurysza/termscope#requirements) — an existing `tv` on `PATH`, at the absolute `TERMSCOPE_TV` path, or in its Homebrew search paths works; otherwise its installer needs Homebrew to install or upgrade it. Linux `./install-linux` installs `tv` with mise; macOS uses `mac/Brewfile` |
| Clipboard command (`pbcopy` on macOS, `wl-copy` on Wayland, `xclip`/`xsel` on X11) | `herdr-pluck` |
| OpenSSH server with host keys | `heeler` pairing (`Remote Login` on macOS; run `sudo ssh-keygen -A` if host keys are missing) |

Codespaces `./install.sh` and Linux `./install-linux` (via
`linux/herdr-plugins.sh`, only when `${XDG_CONFIG_HOME:-~/.config}/herdr/config.toml`
is the repo's)
install the same subset of plugins with `--yes`, refreshing them on reruns
(`install` is also Herdr's update path), and remove the legacy
`herdr-picker-plus`. Without `herdr` on `PATH`, Codespaces warns and skips the
plugin phase, while Linux fails when its repo Herdr config is linked (use
`--skip-plugins` to bypass). Codespaces does **not** install Herdr itself;
Linux gets it from mise.
`./install-mac` installs missing plugins from the full
[`herdr/plugins.txt`](herdr/plugins.txt) list. To install other plugins from
that list by hand:

```bash
herdr plugin list
herdr plugin install wyattjoh/herdr-plugin-renamer --yes
```

### [k9s](https://k9scli.io) ([repo](https://github.com/derailed/k9s))
K9s is a terminal UI to interact with your Kubernetes clusters.
- **Directory**: `k9s/`

### [Kitty](https://sw.kovidgoyal.net/kitty) ([repo](https://github.com/kovidgoyal/kitty))
Kitty is a GPU-accelerated terminal emulator, configured to match Rio and WezTerm with Monaspace fonts and the OLED Catppuccin Mocha theme.
- **Directory**: `kitty/`
- **Option key**: Left Option acts as Alt so herdr's `prefix alt+1..9` agent-focus shortcuts work, while right Option keeps macOS Unicode composition.
- **macOS icon**: `kitty.app.icns`, adapted from the MIT-licensed Icon Composer design in [sodapopcan/kitty-icon](https://github.com/sodapopcan/kitty-icon) with an optical inset for Golden Gate's Dock and app switcher; its license is in `kitty-icon.LICENSE`

### [lazygit](https://github.com/jesseduffield/lazygit)
Lazygit is a simple terminal UI for git commands with keyboard shortcuts.
- **Installation**: Downloaded binary to `/usr/local/bin`

### [NeoVim](https://neovim.io) ([repo](https://github.com/neovim/neovim))
NeoVim is a hyperextensible Vim-based text editor.
- **Directory**: `nvim/`
- **See**: [nvim/README.md](nvim/README.md) for comprehensive plugin documentation

### [pay-respects](https://github.com/LudwigZeller/pay-respects)
Pay-respects is a modern replacement for thefuck, fixing command line errors with AI assistance.
- **Installation**: Via cargo

### [ripgrep](https://github.com/BurntSushi/ripgrep)
Ripgrep is a line-oriented search tool that recursively searches directories for a regex pattern.
- **Installation**: Via cargo

### [rio](https://rioterm.com) ([repo](https://github.com/raphamorim/rio))
Rio is a GPU-accelerated terminal emulator, configured here with the Catppuccin Mocha theme.
- **Directory**: `rio/`
- **Option key**: `option-as-alt = "left"` so `alt` chords (e.g. herdr's `prefix alt+1..9` agent focus) reach the app. This matches wezterm's default, where left Option is Alt and right Option still composes Unicode. Ghostty needs no setting on U.S. layouts, but its default maps *both* Option keys to Alt — set `macos-option-as-alt = left` there if you want right Option to keep composing.

### [Starship](https://starship.rs) ([repo](https://github.com/starship/starship))
Starship is a cross-shell prompt that displays information about the current directory, git status, and more.
- **File**: `starship.toml`

### [tmux](https://github.com/tmux/tmux/wiki) ([repo](https://github.com/tmux/tmux))
Tmux is a terminal multiplexer that allows multiple terminal sessions to be accessed and controlled from a single screen.
- **Directory**: `tmux/`
- **Features**: Catppuccin Mocha theme, vim-style navigation, floating windows, session management
- **Battery Status**: Uses [battery_hearts](https://github.com/djensenius/battery_hearts) plugin to display battery level with heart icons in the status bar

#### Installing battery_hearts
The battery_hearts tool displays battery status using heart icons and is integrated into the tmux status bar. Install it using one of these methods:

**From crates.io (Recommended):**
```bash
cargo install battery_hearts
```

**From releases:**
```bash
# Download the latest binary for your platform from:
# https://github.com/djensenius/battery_hearts/releases
chmod +x battery_hearts-*
# Move to PATH, e.g., /usr/local/bin/
```

**From source:**
```bash
git clone https://github.com/djensenius/battery_hearts.git
cd battery_hearts
cargo build --release
# Copy ./target/release/battery_hearts to your PATH
```

Once installed, the tmux configuration will automatically use it to display battery status with heart icons (❤️ 🧡 🤍) in the status bar.

### [tmuxinator](https://github.com/tmuxinator/tmuxinator)
Tmuxinator is a tool to manage complex tmux sessions easily.
- **Directory**: `tmuxinator/`

### [vale](https://vale.sh) ([repo](https://github.com/errata-ai/vale))
Vale is a syntax-aware linter for prose built with speed and extensibility in mind.
- **File**: `vale.ini`

### [yazi](https://github.com/yazi-shell/yazi)
Yazi is a terminal file manager.
- **Directory**: `yazi/`


### [zoxide](https://github.com/ajeetdsouza/zoxide)
Zoxide is a smarter cd command that learns your habits and jumps to frequently used directories.
- **Installation**: Via cargo

## Codespaces `install.sh` Script Summary

The `install.sh` script is designed to set up and configure a development environment, particularly for use in GitHub Codespaces. It performs the following tasks:

### 1. Link Configuration Files

- Creates necessary directories and creates symbolic links for various configuration files:
  - `tmux.conf`
  - `gitconfig`
  - `fish`
  - `starship.toml`
  - `nvim`
  - `bat`
  - `vale.ini`
  - `prettierrc.json`
  - `gitmux.conf`
  - `tmuxinator`
  - `neofetch`
  - `atuin`
  - `yazi`
  - `bottom`
  - `kitty`
  - `rio`
  - `herdr/config.toml`, `herdr/scripts`
  - `herdr-app/settings.json` only (desktop app; its directory/state are not linked)

- If running within a GitHub Codespace, it links executables (e.g., `rubocop`, `srb`, `bundle`, `solargraph`, `safe-ruby`) to `/usr/local/bin` and updates locale settings.

### 2. Install Software

- Installs various software packages required for the development environment, including:
  - `build-essential`
  - `python3-venv`
  - `socat`
  - `ncat`
  - `ruby-dev`
  - `jq`
  - `pay-respects` (replacement for thefuck)
  - `tmux`
  - `libfuse2`
  - `fuse`
  - `software-properties-common`
  - `most`

- Removes potentially conflicting packages (`bat`, `ripgrep`).

- Installs additional tools via `curl`, `wget`, `cargo`, `go`, `gem`, and `npm`:
  - `starship`
  - `delta`
  - `protobuf`
  - `eza`
  - `zoxide`
  - `ripgrep`
  - `fd-find`
  - `bat`
  - `atuin`
  - `gitmux`
  - `tmuxinator`
  - `neovim-ruby-host`
  - `prettierd`
  - `yaml-language-server`
  - `vscode-langservers-extracted`
  - `eslint_d`
  - `prettier`
  - `tree-sitter`
  - `neovim`
  - `fzf`
  - `lazygit`

### 3. Setup Software

- Logs into `atuin` using provided credentials.
- Installs `tmux` plugins.
- Synchronizes and installs `nvim` plugins.
- If running within a GitHub Codespace
  - Changes the default shell to `fish` for the `vscode` user.
  - Checks the status of the repository.

### 4. Logging

- Logs the progress of file linking, software installation, and software setup to `~/install.log`.

---

This script automates the setup process to ensure a consistent and efficient development environment, particularly optimized for GitHub Codespaces.
