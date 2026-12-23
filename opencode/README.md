# Personal OpenCode Configuration (Opt-In)

Tracked personal OpenCode V2 configuration (`opencode/opencode.json`) and a
standalone single-file linker (`opencode/install.sh`) for linking only
`~/.config/opencode/opencode.json` to your canonical `dotfiles` checkout.

For manual OpenCode V2 installation, isolated `XDG_*_HOME` + `TMPDIR` profiles,
read-only network verification, and manual GitHub Copilot `/connect` setup, see
[`../ai-tools/opencode/README.md`](../ai-tools/opencode/README.md).

## What Is Tracked

- [`opencode.json`](./opencode.json):
  - **7 native agents**: `coordinator` (default, primary), `plan` (read-only
    primary), and read-only/bounded subagents `explore`, `general`, `worker`,
    `reviewer`, and `oracle`.
  - **2 personal Aperture providers & 6 models**:
    - `aperture-personal-anthropic`: `claude-sonnet-5.6`, `claude-opus-5.5`
    - `aperture-personal-openai`: `gpt-6.2-sol` (default model), `gpt-6-luna`,
      `gpt-6.2-astra`, `gemini-4-neon`
  - **Reviewed safety defaults**: `automations: false`, `share: "disabled"`,
    `warming: false`, `update: "notify"`, `external_directory` `*` -> `ask`,
    `classify` `*` -> `deny`, `experimental.server.pair` `*` -> `deny`, and
    `provider.use` allowlisting only `aperture-personal-anthropic`,
    `aperture-personal-openai`, and native `github-copilot`.
  - **No secrets**: `"apiKey": "not-required"` is a public no-auth placeholder
    only.

## Warnings and Boundaries

- **OpenCode writes may dirty this Git checkout or replace the symlink**:
  linking `~/.config/opencode/opencode.json` directly to `opencode/opencode.json`
  means a write through the symlink may modify the tracked file in your
  repository, or—if OpenCode saves via atomic temp-file rename—replace the
  symlink with a regular file (causing a later `--apply` to stop with
  `CONFLICT`). Check `git status`, `git diff`, and `./opencode/install.sh --check`
  after changes.
- **Project auto-discovery under `opencode/`**: unlike
  [`../ai-tools/opencode/workstation.example.json`](../ai-tools/opencode/workstation.example.json),
  this file is named `opencode.json`, so launching OpenCode directly inside
  `<dotfiles>/opencode/` will auto-discover `opencode/opencode.json` as project
  configuration.
- **Auth, sessions, data, state, and cache stay outside Git**: `install.sh`
  links **only** the single file `opencode.json`, never the whole
  `~/.config/opencode` directory. Authentication, sessions, history, data,
  state, and caches remain private outside this repository.
- **Personal defaults only — not work, ZDR, or OS/DLP isolation**: this config
  targets personal plain-HTTP `http://ai/v1` Aperture endpoints and allows
  manually connected native GitHub Copilot. It does **not** select a network
  or provide OS sandboxing, DLP, TLS/endpoint identity proof, or ZDR
  guarantees. Never send work data.
- **Explicit opt-in only (not automatic in `./install-mac`)**: `./install-mac`,
  `./install-linux`, `./install-pi`, and `./install.sh` do **not** run
  `opencode/install.sh` automatically. Run it explicitly from your canonical
  `main` checkout (never from a temporary feature worktree).

## Usage

Inspect first (read-only; creates no files or directories):

```bash
./opencode/install.sh --check
```

Link `~/.config/opencode/opencode.json` to this checkout's `opencode/opencode.json`:

```bash
./opencode/install.sh --apply
```

### Safety, Backup, and Rollback Behavior

- **Idempotent**: if `~/.config/opencode/opencode.json` is already a symlink to
  this exact `opencode/opencode.json` path, both `--check` and `--apply` report
  `LINKED` without writing or creating extra backups.
- **Known-file backup only**: if `~/.config/opencode/opencode.json` is a regular
  file whose bytes match either `opencode/opencode.json` or the reviewed starter
  example (`ai-tools/opencode/workstation.example.json`), `--apply` atomically
  captures the actual destination file into a unique timestamped `0600` rollback
  slot (`opencode.json.bak.<timestamp>.<hex>`) in `~/.config/opencode/`,
  validates the captured file's identity and bytes, and publishes the symlink
  without clobbering any newly created destination (restoring the captured file
  when the destination is absent, or preserving both on concurrent creation).
- **Fail-closed on conflicts**: unrecognized regular files, symlinks to other
  targets, symlinked/unsafe source or `HOME` ancestors (requiring user-owned
  non-writable directories or trusted root-owned non-writable/sticky system
  directories), group/world-writable parents or source config, unsafe `HOME`
  paths, non-regular destinations (directories, FIFOs), or malformed/
  credential-bearing source configs are refused with no overwrite.
- **Rollback**: to restore a prior regular file backup, remove the symlink and
  move your chosen backup back into place:

```bash
rm ~/.config/opencode/opencode.json
mv ~/.config/opencode/opencode.json.bak.<timestamp>.<hex> ~/.config/opencode/opencode.json
```

## Offline Verification

Run the stdlib-only test suite (uses isolated temporary `HOME` and source
fixtures only; never touches your live `~/.config/opencode` or runs `opencode`):

```bash
python3 -B opencode/install.test.py -v
```
