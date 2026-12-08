# Raspberry Pi setup

One command provisions Raspberry Pi OS on a physical Raspberry Pi with these
dotfiles and the Raspberry Pi command-line toolchain:

```bash
git clone https://github.com/djensenius/dotfiles.git ~/.dotfiles
cd ~/.dotfiles
./install-pi
```

It is safe to re-run — every step is idempotent, so `git pull && ./install-pi`
is the update path.

## Requirements

- **64-bit Raspberry Pi OS (`arm64`)**, Lite or Desktop, on a Pi 4 or 5.
  Several tools in [`mise.toml`](mise.toml) publish `aarch64` Linux binaries
  only, so 32-bit `armhf` cannot reproduce the set. The script warns and keeps
  going if it detects another architecture.
- A user with `sudo`, or run it as root. The script detects which it is and
  only escalates for the steps that need it (apt, `/etc/shells`, `chsh`);
  everything else runs as you, so nothing in `~` ends up owned by root. Run
  through `sudo`, it provisions `$SUDO_USER`'s account rather than root's.
- Network access. mise downloads prebuilt binaries instead of building them,
  so the toolchain is minutes rather than the hours a source build would take.
  The exceptions are the plugins: `tmux-thumbs` and `tmux-floax` (step 5)
  cargo-build, as do the herdr marketplace plugins in step 7 that publish no
  arm64 binary — `herdr-floax`, `herdr-navigator` and `herdr-pluck` at the time
  of writing.
- **Git 2.45.0 or newer** before installing the optional AI/coding-agent
  tooling with `./install-pi --ai-tools` or [`../ai-tools/install.sh`](../ai-tools/install.sh).
  Install or upgrade Git through the operating system package manager; the AI
  tools installer does not add Git to mise.

## What it does

| # | Step | Notes |
| --- | --- | --- |
| 1 | apt packages | `git`, `build-essential`, `python3`, `btop`, `tmuxinator`, and friends. Falls back to installing one by one if a package is missing on your release. Generates a UTF-8 locale if the image has none. Installs `kitty-terminfo` and `ncurses-term`, then adds an `xterm-ghostty` alias in `/etc/terminfo` when ncurses only names the entry `ghostty`. |
| 2 | mise | Installed from [its own apt repository](https://mise.jdx.dev), keyring and all. With `--skip-apt` it falls back to `https://mise.run`. |
| 3 | Symlinks | Links this repo into `~/.config` (fish, nvim, tmux, starship, atuin, bat, bottom, btop, delta, eza, fastfetch, yazi, zellij, tmuxinator, gh, gh-dash, herdr) plus `~/.gitconfig` and friends. The Herdr link includes `terminal.kitty_graphics = true` and the `herdr-image-doctor.sh` diagnostic so remote SSH machines parse Kitty graphics the same way as the local client. Anything already there is moved to `~/.dotfiles-backup/<timestamp>/`, under its path relative to `~`, first. |
| 4 | Tools | Copies [`mise.toml`](mise.toml) to `~/.config/mise/config.toml`, trusts it, and runs `mise install` outside the clone so the workstation manifest is not merged. |
| 5 | tmux plugins | Clones tpm and installs the plugin set. `tmux-thumbs` and `tmux-floax` build with cargo, which is why the manifest includes rust. |
| 6 | Neovim | `nvim --headless "+Lazy! sync" +qa`. |
| 7 | herdr plugins | The same marketplace plugins `install.sh` installs, including its removal of the legacy `herdr-picker-plus` id. |
| 8 | optional AI/coding-agent tools | Only with `--ai-tools`: runs [`../ai-tools/install.sh`](../ai-tools/install.sh) after Raspberry Pi setup. |

Progress goes to the terminal; full command output goes to `~/install-pi.log`
(override with `INSTALL_PI_LOG`). `--dry-run` writes no log at all — every line
it would contain is already on the terminal — so previewing leaves nothing
behind, including the real log.

Step 3 also links only desktop [Herdr App settings](../README.md#herdr-app)
inside a real directory. Like the app, it uses nonempty `HERDR_APP_HOME`, else
`$XDG_CONFIG_HOME/herdr-app` when `XDG_CONFIG_HOME` is nonempty, else
`~/.config/herdr-app`. Overrides must be absolute without `..` path components.
This is separate from the Herdr TUI: keys, generated files, layouts/mods and
runtime state stay unmanaged. Existing desktop settings are backed up even with
`--force`; unrelated targets keep the existing force behavior.

## Options

```text
--skip-apt      No package installs, and mise comes from mise.run instead
--skip-mise     Leave mise and ~/.config/mise/config.toml alone
--skip-links    No ~/.config symlinks
--skip-tmux     No tmux plugins
--skip-nvim     No neovim plugin sync
--skip-herdr    No herdr plugins
--ai-tools      Install the full AI/coding-agent tooling stack after Pi setup
--fish-shell    Make the mise-managed fish the login shell (chsh)
--force         Overwrite existing configs (desktop Herdr App settings are always backed up)
--dry-run       Print every action without doing it
--yes, -y       No confirmation prompt
--help, -h      Usage
```

## Making fish the login shell

Not done by default, because a mise-managed fish lives under `~` rather than
`/usr/bin`:

```bash
./install-pi --fish-shell
```

That appends the path to `/etc/shells` and runs `chsh` as root against your
account. **Open a second SSH
session and confirm it works before closing the first** — a broken login shell
also breaks `ssh host <command>`, which is awkward on a headless Pi. The path
survives `mise upgrade`, because `latest` resolves through a symlink mise
repoints at each release. If you would rather not couple your login shell to
mise, `sudo apt install fish` gives you an older fish at `/usr/bin/fish`.

## Afterwards

- Open a new shell so mise's shims are on `PATH`.
- `atuin login -u <user>` once, to sync shell history.
- `gh auth login`, if you want the GitHub CLI and gh-dash.
- Run `./install-pi --ai-tools` if you want the full AI/coding-agent tooling
  stack (Pi, Herdr, subagents, memory, browser) on this Raspberry Pi and did not
  install it during the first run.

## Relationship to install.sh

[`install.sh`](../install.sh) provisions GitHub Codespaces: it assumes a
throwaway container, installs via cargo/npm/gem, and parallelises aggressively.
`install-pi` targets a long-lived Raspberry Pi you SSH into: it prefers mise
binaries over compiling on a Pi's CPU, backs up rather than deletes what it
finds, and can be re-run to update. For non-Raspberry-Pi Arch, Ubuntu, or
Debian-family Linux hosts, use [`../install-linux`](../install-linux) instead.

[`mise.toml`](mise.toml) here is the Pi tool manifest and is unrelated to
[`../mise/config.toml`](../mise/config.toml), which is the workstation set
(go, ruby, python, kubectl, npm packages) and would be a long, largely
source-built install on a Pi. Since mise also recognizes `mise/config.toml` as
a project manifest, the installer and Fish configuration exclude that file
when the Pi uses its separate global manifest. The Pi manifest started as
Telephone-Booth's `packaging/raspberry-pi/mise.toml`, with the extra tools
these dotfiles assume (zoxide, fzf, ripgrep, fd, tree-sitter, node, rust).
