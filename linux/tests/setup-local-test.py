#!/usr/bin/env python3
import os
import json
import re
import configparser
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

OLD_MISE_PROFILE = """# Isolated mise Go/Rust paths for the Linux AI sandbox.
set -l sandbox "$HOME/.local/share/dotfiles-sandbox"
set -l mise_bin "$sandbox/mise"
if not test -x "$mise_bin"
    echo "Sandbox mise is unavailable at $mise_bin; rerun setup-local." >&2
else
    set -l go_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE=/dev/null MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false "$mise_bin" -C "$HOME" where go)
    if test $status -eq 0; and test -d "$go_dir/bin"
        fish_add_path --path "$go_dir/bin"
    else
        echo "Sandbox Go is unavailable; rerun setup-local to install it." >&2
    end
end
set -l cargo_bin "$HOME/.cargo/bin"
if set -q CARGO_HOME; and test -n "$CARGO_HOME"
    set cargo_bin "$CARGO_HOME/bin"
end
if test -x "$cargo_bin/rustup"; and test -x "$cargo_bin/cargo"; and test -x "$cargo_bin/rustc"
    fish_add_path --path --move "$cargo_bin"
else if not command -sq rustup; or not command -sq cargo; or not command -sq rustc
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
"""

PROFILE_5178 = OLD_MISE_PROFILE.replace(
    """set -l cargo_bin "$HOME/.cargo/bin"
if set -q CARGO_HOME; and test -n "$CARGO_HOME"
    set cargo_bin "$CARGO_HOME/bin"
end
if test -x "$cargo_bin/rustup"; and test -x "$cargo_bin/cargo"; and test -x "$cargo_bin/rustc"
    fish_add_path --path --move "$cargo_bin"
else if not command -sq rustup; or not command -sq cargo; or not command -sq rustc
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
""",
    """if not command -sq rustup; or not command -sq cargo; or not command -sq rustc
    set -l cargo_bin "$HOME/.cargo/bin"
    if set -q CARGO_HOME; and test -n "$CARGO_HOME"
        set cargo_bin "$CARGO_HOME/bin"
    end
    if test -x "$cargo_bin/rustup"; and test -x "$cargo_bin/cargo"; and test -x "$cargo_bin/rustc"
        fish_add_path --path "$cargo_bin"
    else
        echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
    end
end
""",
)

PRE_543_MISE_PROFILE = OLD_MISE_PROFILE.split('set -l cargo_bin')[0].replace(
    'fish_add_path --path "$go_dir/bin"', 'fish_add_path --path --move "$go_dir/bin"'
) + """set -l proxy_dir "$sandbox/rust-proxies"
set -l unexpected invalid
if test -d "$proxy_dir"; and not test -L "$proxy_dir"
    set unexpected (command find "$proxy_dir" -mindepth 1 -maxdepth 1 ! -name rustup ! -name cargo ! -name rustc -print -quit)
    if test $status -ne 0
        set unexpected invalid
    end
end
if test (count $unexpected) -eq 0; and test -L "$proxy_dir/rustup"; and test -L "$proxy_dir/cargo"; and test -L "$proxy_dir/rustc"; and test -x "$proxy_dir/rustup"; and test -x "$proxy_dir/cargo"; and test -x "$proxy_dir/rustc"; and test "$proxy_dir/rustup" -ef "$proxy_dir/cargo"; and test "$proxy_dir/rustup" -ef "$proxy_dir/rustc"
    fish_add_path --path --move "$proxy_dir"
else
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
"""

RECENT_MISE_PROFILE = OLD_MISE_PROFILE.split('set -l cargo_bin')[0] + """set -l candidates
if test -x "$mise_bin"
    set -l rust_dir (env -i HOME="$HOME" PATH="$PATH" MISE_CONFIG_DIR="$sandbox/mise-config" MISE_GLOBAL_CONFIG_FILE="$sandbox/mise.toml" MISE_SYSTEM_CONFIG_FILE=/dev/null MISE_SYSTEM_CONFIG_DIR="$sandbox/mise-config" MISE_CEILING_PATHS="$HOME" MISE_AUTO_INSTALL=false MISE_NOT_FOUND_AUTO_INSTALL=false "$mise_bin" -C "$HOME" where rust)
    if test $status -eq 0; and test -n "$rust_dir"
        set -a candidates "$rust_dir" "$rust_dir/bin"
    end
end
set -l cargo_bin "$HOME/.cargo/bin"
if set -q CARGO_HOME; and test -n "$CARGO_HOME"
    set cargo_bin "$CARGO_HOME/bin"
end
set -a candidates "$cargo_bin"
set -l path_rustup (command -s rustup)
if test -n "$path_rustup"
    set -a candidates (dirname "$path_rustup")
end
set -l found_proxy false
for candidate in $candidates
    if test -x "$candidate/rustup"; and test -x "$candidate/cargo"; and test -x "$candidate/rustc"; and test "$candidate/rustup" -ef "$candidate/cargo"; and test "$candidate/rustup" -ef "$candidate/rustc"
        fish_add_path --path --move "$candidate"
        set found_proxy true
        break
    end
end
if test "$found_proxy" = false
    echo "Sandbox Rust proxies are unavailable; check rustup or rerun setup-local." >&2
end
"""


class LocalSetupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tempdir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tempdir.cleanup)
        cls.fixture = Path(tempdir.name)

    def setUp(self):
        self.case = self.fixture / self._testMethodName
        self.home = self.case / "home"
        self.bin = self.case / "bin"
        self.home.mkdir(parents=True)
        self.bin.mkdir()
        self.log = self.case / "mise-env"
        self.release = self.case / "release"
        self.release.write_text('ID=ubuntu\nPRETTY_NAME="Ubuntu"\n')
        self.env = os.environ.copy()
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
                    "COPILOT_HOME", "CODEX_HOME", "CODESPACES",
                    "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT",
                    "PI_CODING_AGENT_DIR", "CLAUDE_CONFIG_DIR",
                    "KILO_CONFIG", "KILO_CONFIG_DIR", "KILO_CONFIG_CONTENT", "KILO_DB",
                    "KILO_TEST_HOME", "KILO_TEST_MANAGED_CONFIG_DIR"):
            self.env.pop(key, None)
        self.env.update(HOME=str(self.home), PATH=f"{self.bin}:/usr/bin:/bin",
                        INSTALL_LINUX_OS_RELEASE=str(self.release),
                        MISE_ENV="hostile", MISE_GO_VERSION="old",
                        MISE_AUTO_INSTALL="true", MISE_SYSTEM_CONFIG_FILE="/hostile",
                        XDG_DATA_HOME=str(self.case / "hostile-data"),
                        HTTPS_PROXY="http://proxy.example:8080",
                        SSL_CERT_FILE="/custom/ca.pem",
                        CARGO_HOME=str(self.case / "cargo"))
        self.mock("id", 'if [ "$1" = -u ]; then echo 1000; else exec /usr/bin/id "$@"; fi')
        self.mock("copilot", 'echo 999.0.0')
        self.mock("codex", 'echo codex 1.0')
        self.mock("opencode", 'echo 1.19.6')
        self.mock("pi", 'echo 1.7.0')
        self.mock("claude", 'echo "2.1.335 (Claude Code)"')
        self.mock("kilo", 'echo "7.8.40"')
        self.mock("mise", f'if [ "$1" = --version ]; then echo "mise 2026"; exit; fi\n'
                          f'env | sort >>"{self.log}"\nprintf "%s\\n" "$*" >>"{self.log}"')
        self.mock("rustup", 'echo "stable (default)"')
        (self.bin / "cargo").symlink_to("rustup")
        (self.bin / "rustc").symlink_to("rustup")
        self.mock("sudo", 'if [ "$1" = -n ]; then exit 0; fi; exec "$@"')
        self.mock("apt-get", f'echo "$*" >>"{self.case / "packages"}"')
        self.mock("pacman", f'echo "$*" >>"{self.case / "packages"}"')

    def mock(self, name, body):
        path = self.bin / name
        if path.is_symlink():
            path.unlink()
        if name == "mise":
            body = """if [ "${1:-}" != --version ]; then
    case "${MISE_SYSTEM_CONFIG_FILE:-}" in
        "$MISE_CONFIG_DIR/system.toml") ;;
        *) echo "invalid mise system config path" >&2; exit 1;;
    esac
    [ ! -e "$MISE_SYSTEM_CONFIG_FILE" ] && [ ! -L "$MISE_SYSTEM_CONFIG_FILE" ] || exit 1
fi
""" + body
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o755)
        if name == "pi":
            version = re.search(r"\b\d+\.\d+\.\d+\b", body)
            (self.bin / "package.json").write_text(json.dumps({
                "name": "@earendil-works/pi-coding-agent",
                "version": version.group() if version else "1.7.0", "bin": {"pi": "pi"},
            }))

    def run_setup(self, *args, success=True):
        result = subprocess.run([str(ROOT / "setup-local"), *args, "--yes"],
                                env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def mock_shell_change(self, current_shell="/bin/bash", registered=False):
        self.shell_log = self.case / "shell-commands"
        self.mock("fish", "exit 0")
        self.mock("id", 'case "$1" in -u) echo 1000;; -un) echo actual-user;; *) exit 1;; esac')
        self.mock("getent", f"""[ "$1" = passwd ] && [ "$2" = actual-user ]
printf '%s\\n' 'actual-user:x:1000:1000:User:{self.home}:{current_shell}'""")
        self.mock("sudo", f"""echo "sudo:$*" >>"{self.shell_log}"
case "$1" in -n|-v) exit 0;; esac
exec "$@"
""")
        self.mock("chsh", f'echo "chsh:$*" >>"{self.shell_log}"')
        self.mock("tee", f"""[ "$*" = "-a /etc/shells" ]
echo "register" >>"{self.shell_log}"
cat >>"{self.case}/shells"
""")
        if registered:
            self.mock("grep", """case "$*" in *"/etc/shells") exit 0;; esac
exec /usr/bin/grep "$@"
""")
        self.env.update(USER="not-the-account", SHELL=str(self.bin / "fish"))

    def test_login_shell_unchanged_by_default(self):
        self.mock_shell_change()
        self.run_setup("--skip-packages", "--skip-mise")
        self.assertFalse(self.shell_log.exists())

    def test_fish_shell_opt_in_without_packages(self):
        self.mock_shell_change()
        self.run_setup("--skip-packages", "--skip-mise", "--fish-shell")
        commands = self.shell_log.read_text().splitlines()
        self.assertEqual(commands, [
            "sudo:-n true", "sudo:tee -a /etc/shells", "register",
            f"sudo:chsh -s {self.bin}/fish actual-user",
            f"chsh:-s {self.bin}/fish actual-user",
        ])
        self.assertEqual((self.case / "shells").read_text(), f"{self.bin}/fish\n")

    def test_fish_shell_registered_does_not_append(self):
        self.mock_shell_change(registered=True)
        self.run_setup("--skip-packages", "--skip-mise", "--fish-shell")
        self.assertIn("chsh:", self.shell_log.read_text())
        self.assertFalse((self.case / "shells").exists())

    def test_fish_shell_already_selected_does_not_sudo(self):
        self.mock_shell_change(current_shell=str(self.bin / "fish"))
        self.env["SHELL"] = "/bin/bash"
        self.run_setup("--skip-packages", "--skip-mise", "--fish-shell")
        self.assertFalse(self.shell_log.exists())

    def test_fish_shell_account_alias_does_not_sudo(self):
        alias = self.case / "fish-alias"
        alias.symlink_to(self.bin / "fish")
        self.mock_shell_change(current_shell=str(alias))
        self.run_setup("--skip-packages", "--skip-mise", "--fish-shell")
        self.assertFalse(self.shell_log.exists())

    def test_install_linux_supports_fish_shell_opt_in(self):
        self.mock_shell_change(registered=True)
        subprocess.run([str(ROOT / "install-linux"), "--skip-packages", "--skip-links",
                        "--skip-mise", "--fish-shell", "--yes"], cwd=ROOT, env=self.env,
                       text=True, capture_output=True, check=True)
        self.assertIn(f"chsh:-s {self.bin}/fish actual-user\n", self.shell_log.read_text())

    def test_fish_shell_dry_run_never_authenticates_or_changes_shell(self):
        self.mock_shell_change()
        self.mock("sudo", f'echo "sudo:$*" >>"{self.shell_log}"; exit 1')
        result = self.run_setup("--skip-packages", "--skip-mise", "--fish-shell", "--dry-run")
        self.assertIn(f"[dry-run] append {self.bin}/fish to /etc/shells", result)
        self.assertIn(f"[dry-run] sudo chsh -s {self.bin}/fish actual-user", result)
        self.assertEqual(self.shell_log.read_text(), "sudo:-n true\n")
        self.assertFalse((self.case / "shells").exists())

    def test_fish_shell_sudo_authentication_failure(self):
        self.mock_shell_change()
        self.mock("sudo", f'echo "sudo:$*" >>"{self.shell_log}"; exit 1')
        result = self.run_setup("--skip-packages", "--skip-mise", "--fish-shell", success=False)
        self.assertIn("Could not obtain sudo privileges", result)
        self.assertEqual(self.shell_log.read_text(), "sudo:-n true\nsudo:-v\n")
        self.assertFalse((self.case / "shells").exists())

    def test_fish_shell_chsh_failure_is_reported(self):
        self.mock_shell_change(registered=True)
        self.mock("chsh", "exit 1")
        result = self.run_setup("--skip-packages", "--skip-mise", "--fish-shell", success=False)
        self.assertIn("Could not change the login shell for actual-user", result)

    def test_help_documents_fish_shell_opt_in(self):
        for entry in ("setup-local", "install-linux"):
            with self.subTest(entry=entry):
                result = subprocess.run([str(ROOT / entry), "--help"], cwd=ROOT, env=self.env,
                                        text=True, capture_output=True, check=True)
                self.assertIn("--fish-shell", result.stdout)
                self.assertIn("unchanged by default", result.stdout)
        self.assertFalse((self.case / "packages").exists())

    def test_isolated_tools_and_rerun(self):
        for username in ("ubuntu", "alice"):
            with self.subTest(username=username):
                self.env["USER"] = username
                self.run_setup("--aperture")
        package_cmd = (self.case / "packages").read_text()
        self.assertIn("ca-certificates curl fish python3 git build-essential", package_cmd)
        self.assertIn("python3-tomlkit", package_cmd)
        self.assertNotIn("node", package_cmd)
        env = self.log.read_text()
        sandbox = self.home / ".local/share/dotfiles-sandbox"
        self.assertIn(f"MISE_GLOBAL_CONFIG_FILE={sandbox}/mise.toml\n", env)
        self.assertIn(f"MISE_CONFIG_DIR={sandbox}/mise-config\n", env)
        self.assertIn(f"MISE_CEILING_PATHS={self.home}\n", env)
        self.assertIn(f"MISE_SYSTEM_CONFIG_FILE={sandbox}/mise-config/system.toml\n", env)
        self.assertIn("MISE_AUTO_INSTALL=false\n", env)
        self.assertIn("MISE_NOT_FOUND_AUTO_INSTALL=false\n", env)
        self.assertNotIn("MISE_ENV=", env)
        self.assertNotIn("MISE_GO_VERSION=", env)
        self.assertNotIn("XDG_DATA_HOME=", env)
        self.assertIn("HTTPS_PROXY=http://proxy.example:8080\n", env)
        self.assertIn("SSL_CERT_FILE=/custom/ca.pem\n", env)
        self.assertIn(f"CARGO_HOME={self.case}/cargo\n", env)
        self.assertIn(f"-C {self.home} install\n", env)
        data = configparser.ConfigParser()
        data.read(ROOT / "linux/sandbox-mise.toml")
        self.assertEqual(dict(data["tools"]), {"go": '"latest"', "rust": '"latest"'})
        self.assertFalse(data.getboolean("settings", "auto_install"))
        self.assertFalse(data.getboolean("settings", "not_found_auto_install"))
        self.assertTrue((self.home / ".copilot/mcp-config.json").is_file())
        self.assertFalse((self.home / ".config/mise").exists())

    def test_claude_standalone_install_aperture_and_rerun(self):
        (self.bin / "claude").unlink()
        archive = self.case / "claude.tar.gz"
        script = b'#!/bin/sh\necho "2.1.335 (Claude Code)"\n'
        with tarfile.open(archive, "w:gz") as release:
            member = tarfile.TarInfo("claude")
            member.size = len(script)
            release.addfile(member, io.BytesIO(script))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        wrapper = self.bin / "python3"
        wrapper.write_text(f"""#!/usr/bin/python3
import os, runpy, sys
if len(sys.argv) > 2 and sys.argv[2] == "--install-claude":
    module = runpy.run_path(sys.argv[1])
    machine = os.uname().machine
    module["CLAUDE_ASSETS"][machine] = ("fixture.tar.gz", "{digest}")
    sys.argv = sys.argv[1:]
    module["main"]()
else:
    os.execv("/usr/bin/python3", ["/usr/bin/python3", *sys.argv[1:]])
""")
        wrapper.chmod(0o755)
        downloads = self.case / "downloads"
        self.mock("curl", f'echo "$*" >>"{downloads}"\ncp "{archive}" "$3"')
        settings = self.home / ".claude/settings.json"
        settings.parent.mkdir()
        settings.write_text('{"theme":"dark"}')
        self.run_setup("--skip-mise", "--aperture")
        target = self.home / ".local/bin/claude"
        self.assertEqual(target.read_bytes(), script)
        self.assertIn("v2.1.335/fixture.tar.gz", downloads.read_text())
        self.assertEqual(json.loads(settings.read_text()), {
            "theme": "dark", "apiKeyHelper": "echo '-'",
            "env": {"ANTHROPIC_BASE_URL": "https://ai.corp.ts.net", "ENABLE_TOOL_SEARCH": "auto"}})
        user = self.home / ".claude.json"
        self.assertEqual(json.loads(user.read_text())["mcpServers"]["aperture"], {
            "type": "http", "url": "https://ai.corp.ts.net/v1/mcp"})
        before = {path: (path.read_bytes(), path.stat().st_ino) for path in (settings, user, target)}
        self.assertIn("Using existing Claude Code", self.run_setup("--skip-mise", "--aperture"))
        self.assertEqual(len(downloads.read_text().splitlines()), 1)
        self.assertEqual({path: (path.read_bytes(), path.stat().st_ino) for path in before}, before)

    def test_claude_conflict_stops_setup_before_packages(self):
        settings = self.home / ".claude/settings.json"
        settings.parent.mkdir()
        original = '{"apiKeyHelper":"keep"}'
        settings.write_text(original)
        self.assertIn("Conflicting Claude Code", self.run_setup("--aperture", success=False))
        self.assertEqual(settings.read_text(), original)
        self.assertFalse((self.case / "packages").exists())
        self.assertFalse((self.home / ".local").exists())
        self.assertFalse((self.home / ".claude.json").exists())

    def test_claude_non_directory_stops_setup_before_packages(self):
        ancestor = self.home / ".claude"
        ancestor.write_text("keep")
        copilot = self.home / ".copilot/mcp-config.json"
        copilot.parent.mkdir()
        copilot.write_text("{}")
        output = self.run_setup("--aperture", success=False)
        self.assertIn(f"Expected a directory: {ancestor}", output)
        self.assertEqual(ancestor.read_text(), "keep")
        self.assertEqual(copilot.read_text(), "{}")
        self.assertFalse((self.case / "packages").exists())
        for path in (".local", ".claude.json", ".config", ".codex", ".pi"):
            self.assertFalse((self.home / path).exists(), path)

    def test_conflicts_before_packages(self):
        target = self.home / ".local/share/dotfiles-sandbox"
        target.mkdir(parents=True)
        (target / "mise.toml").write_text("user config")
        output = self.run_setup(success=False)
        self.assertIn("Conflicting sandbox mise config", output)
        self.assertEqual((target / "mise.toml").read_text(), "user config")
        self.assertFalse((self.case / "packages").exists())

    def test_existing_copilot_and_conflict(self):
        target = self.home / ".local/bin/copilot"
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\necho 2.0.0\n")
        target.chmod(0o755)
        output = self.run_setup("--skip-packages", "--skip-mise")
        self.assertIn("Using existing Copilot CLI", output)
        target.write_text("not executable")
        target.chmod(0o644)
        output = self.run_setup("--skip-packages", "--skip-mise", success=False)
        self.assertIn("not usable", output)
        self.assertEqual(target.read_text(), "not executable")

    def test_mise_failure_propagates(self):
        self.mock("mise", 'if [ "$1" = --version ]; then echo "mise 2026"; exit; fi; exit 7')
        self.run_setup("--skip-packages", success=False)

    def test_arch_and_skip_tools(self):
        self.release.write_text('ID=arch\nPRETTY_NAME="Arch"\n')
        self.run_setup("--skip-mise-tools")
        self.assertIn("ca-certificates curl fish python git base-devel",
                      (self.case / "packages").read_text())
        self.assertFalse(self.log.exists())
        self.assertTrue((self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish").is_file())

    def test_profile_conflict(self):
        profile = self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text("custom")
        self.assertIn("Conflicting sandbox mise Fish profile", self.run_setup(success=False))
        self.assertEqual(profile.read_text(), "custom")
        self.assertFalse((self.case / "packages").exists())

    def test_old_profile_symlink_is_not_migrated(self):
        profile = self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish"
        profile.parent.mkdir(parents=True)
        external = self.case / "external-profile"
        external.write_text(PRE_543_MISE_PROFILE)
        profile.symlink_to(external)
        self.assertIn("Conflicting sandbox mise Fish profile", self.run_setup(success=False))
        self.assertTrue(profile.is_symlink())
        self.assertEqual(external.read_text(), PRE_543_MISE_PROFILE)
        self.assertFalse((self.case / "packages").exists())

    def test_system_config_directory_stays_empty_and_not_symlinked(self):
        config = self.home / ".local/share/dotfiles-sandbox/mise-config"
        config.mkdir(parents=True)
        system = config / "system.toml"
        system.write_text('[tools]\nruby = "latest"\n')
        self.assertIn("must be empty", self.run_setup(success=False))
        self.assertEqual(system.read_text(), '[tools]\nruby = "latest"\n')
        system.unlink()
        system.symlink_to(self.case / "missing")
        self.assertIn("must be empty", self.run_setup(success=False))
        self.assertTrue(system.is_symlink())
        system.unlink()
        config.rmdir()
        external = self.case / "external-config"
        external.mkdir()
        config.symlink_to(external)
        self.assertIn("Sandbox mise path is a symlink", self.run_setup(success=False))
        self.assertEqual(list(external.iterdir()), [])
        self.assertFalse((self.case / "packages").exists())

    def test_upgrades_only_exact_previous_profile(self):
        self.run_setup("--skip-packages", "--skip-mise-tools")
        profile = self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish"
        expected = profile.read_text()
        for old in (OLD_MISE_PROFILE, PROFILE_5178, RECENT_MISE_PROFILE, PRE_543_MISE_PROFILE):
            with self.subTest(old=old):
                profile.write_text(old)
                profile.chmod(0o640)
                self.run_setup("--skip-packages", "--skip-mise-tools")
                self.assertEqual(profile.read_text(), expected)
                self.assertEqual(profile.stat().st_mode & 0o777, 0o640)
        for old in (OLD_MISE_PROFILE, PROFILE_5178, RECENT_MISE_PROFILE, PRE_543_MISE_PROFILE):
            with self.subTest(modified=old):
                profile.write_text(old + "\n")
                self.assertIn("Conflicting sandbox mise Fish profile",
                              self.run_setup("--skip-packages", success=False))
                self.assertEqual(profile.read_text(), old + "\n")

    def test_partial_install_recovers_and_migrates_pre_543_profile(self):
        original_mise = (self.bin / "mise").read_text()
        self.mock("mise", 'if [ "$1" = --version ]; then exit; fi\nexit 7')
        self.run_setup("--skip-packages", success=False)
        profile = self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish"
        self.assertTrue(profile.is_file())
        profile.write_text(PRE_543_MISE_PROFILE)
        (self.bin / "mise").write_text(original_mise)
        self.run_setup("--skip-packages")
        self.assertNotIn("/dev/null", profile.read_text())
        self.assertIn('MISE_SYSTEM_CONFIG_FILE="$sandbox/mise-config/system.toml"', profile.read_text())
        self.run_setup("--skip-packages")

    def test_unowned_mise_path_conflicts_without_config(self):
        target = self.home / ".local/share/dotfiles-sandbox"
        target.mkdir(parents=True)
        link = target / "mise"
        for destination in (self.bin / "mise", self.case / "missing"):
            with self.subTest(destination=destination):
                link.symlink_to(destination)
                self.assertIn("Conflicting or unavailable sandbox mise executable",
                              self.run_setup(success=False))
                self.assertFalse((self.case / "packages").exists())
                link.unlink()
        link.write_text("user file")
        self.assertIn("Conflicting or unavailable sandbox mise executable",
                      self.run_setup(success=False))
        self.assertEqual(link.read_text(), "user file")

    def test_unowned_proxy_paths_fail_before_packages(self):
        sandbox = self.home / ".local/share/dotfiles-sandbox"
        sandbox.mkdir(parents=True)
        proxies = sandbox / "rust-proxies"
        proxies.mkdir()
        (proxies / "precious").write_text("user file")
        self.assertIn("Conflicting sandbox Rust proxy", self.run_setup(success=False))
        self.assertEqual((proxies / "precious").read_text(), "user file")
        self.assertFalse((self.case / "packages").exists())

    def test_tampered_proxy_directory_is_preserved(self):
        self.run_setup("--skip-packages")
        proxies = self.home / ".local/share/dotfiles-sandbox/rust-proxies"
        (proxies / "user-file").write_text("keep")
        self.assertIn("Unexpected sandbox Rust proxy entry", self.run_setup("--skip-packages", success=False))
        self.assertEqual((proxies / "user-file").read_text(), "keep")

    def test_sets_rust_default_only_when_missing(self):
        proxy_dir = self.case / "cargo/bin"
        proxy_dir.mkdir(parents=True)
        mise_rust = self.case / "mise-rust"
        mise_rust.symlink_to(proxy_dir)
        toolchain = "1.94.0-x86_64-unknown-linux-gnu"
        self.mock("mise", f"""if [ "$1" = --version ]; then echo "mise 2026"; exit; fi
case "$*" in
    *"where rust") echo "{mise_rust}";;
    *"current rust") echo "1.94.0";;
esac""")
        self.mock("rustup", f"""case "$*" in
    default) echo "error: no default toolchain is configured" >&2; exit 1;;
    "toolchain list") echo "{toolchain}";;
    "default {toolchain}") echo "$*" >"{self.case}/default";;
    *) exit 1;;
esac""")
        self.run_setup("--skip-packages")
        self.assertEqual((self.case / "default").read_text().strip(), f"default {toolchain}")

    def test_rust_default_error_is_not_overwritten(self):
        self.mock("rustup", 'echo "error: settings corrupted" >&2; exit 1')
        output = self.run_setup("--skip-packages", success=False)
        self.assertIn("Cannot determine rustup default: error: settings corrupted", output)

    def test_existing_rust_default_is_preserved(self):
        self.mock("rustup", f"""if [ "$*" = default ]; then echo "nightly (default)"; exit 0; fi
echo "$*" >"{self.case}/unexpected-rustup"; exit 1""")
        self.assertIn("Keeping existing rustup default", self.run_setup("--skip-packages"))
        self.assertFalse((self.case / "unexpected-rustup").exists())

    def test_does_not_install_unlisted_rust_default(self):
        self.mock("mise", f"""if [ "$1" = --version ]; then exit; fi
case "$*" in *"current rust") echo "1.94.0";; esac""")
        self.mock("rustup", f"""case "$*" in
    default) echo "error: no default toolchain is configured" >&2; exit 1;;
    "toolchain list") echo "different";;
    *) echo called >"{self.case}/unexpected-rustup"; exit 1;;
esac""")
        output = self.run_setup("--skip-packages", success=False)
        self.assertIn("refusing to set a default", output)
        self.assertFalse((self.case / "unexpected-rustup").exists())

    def test_refuses_ambiguous_installed_rust_toolchains(self):
        self.mock("mise", """if [ "$1" = --version ]; then exit; fi
case "$*" in *"current rust") echo "1.94.0";; esac""")
        self.mock("rustup", f"""case "$*" in
    default) echo "error: no default toolchain is configured" >&2; exit 1;;
    "toolchain list") printf '%s\\n' 1.94.0-x86_64-unknown-linux-gnu 1.94.0-aarch64-unknown-linux-gnu;;
    *) echo called >"{self.case}/unexpected-rustup"; exit 1;;
esac""")
        output = self.run_setup("--skip-packages", success=False)
        self.assertIn("2 matching installed rustup toolchains", output)
        self.assertFalse((self.case / "unexpected-rustup").exists())

    def test_selects_stable_mirror_toolchain(self):
        self.mock("mise", """if [ "$1" = --version ]; then exit; fi
case "$*" in *"current rust") echo stable;; esac""")
        self.mock("rustup", f"""case "$*" in
    default) echo "error: no default toolchain is configured" >&2; exit 1;;
    "toolchain list") echo "stable-x86_64-unknown-linux-gnu";;
    "default stable-x86_64-unknown-linux-gnu") echo "$*" >"{self.case}/default";;
    *) exit 1;;
esac""")
        self.run_setup("--skip-packages")
        self.assertEqual((self.case / "default").read_text().strip(),
                         "default stable-x86_64-unknown-linux-gnu")

    def test_refuses_invalid_or_multiple_mise_versions(self):
        for version in ("", "latest", "1.94.0 1.93.0", "1.94.0\n1.93.0"):
            with self.subTest(version=version):
                self.mock("mise", f"""if [ "$1" = --version ]; then exit; fi
case "$*" in *"current rust") printf '%s\\n' '{version}';; esac""")
                self.mock("rustup", 'echo "error: no default toolchain is configured" >&2; exit 1')
                self.assertIn("Unexpected sandbox Rust version", self.run_setup("--skip-packages", success=False))

    @unittest.skipUnless(shutil.which("rustup"), "rustup unavailable")
    def test_real_rustup_sets_missing_default_without_download(self):
        rustup = shutil.which("rustup")
        rust_home = self.case / "rustup-home"
        cargo_home = self.case / "real-cargo"
        (cargo_home / "bin").mkdir(parents=True)
        (cargo_home / "bin/rustup").symlink_to(rustup)
        (cargo_home / "bin/cargo").symlink_to("rustup")
        (cargo_home / "bin/rustc").symlink_to("rustup")
        self.env.update(RUSTUP_HOME=str(rust_home), CARGO_HOME=str(cargo_home))
        self.env.pop("RUSTUP_TOOLCHAIN", None)
        name = "1.94.0-x86_64-unknown-linux-gnu"
        toolchain = self.case / "toolchains" / name
        (toolchain / "bin").mkdir(parents=True)
        (toolchain / "lib").mkdir()
        rustc = toolchain / "bin/rustc"
        rustc.write_text('#!/bin/sh\necho "rustc 1.94.0"\n')
        rustc.chmod(0o755)
        (rust_home / "toolchains").mkdir(parents=True)
        (rust_home / "toolchains" / name).symlink_to(toolchain)
        mise_rust = self.case / "mise-rust"
        mise_rust.symlink_to(cargo_home / "bin")
        self.mock("mise", f"""if [ "$1" = --version ]; then exit; fi
case "$*" in
    *"where rust") echo "{mise_rust}";;
    *"current rust") echo "1.94.0";;
esac""")
        self.run_setup("--skip-packages")
        result = subprocess.run([rustup, "default"], env=self.env, cwd=self.case,
                                text=True, capture_output=True, check=True)
        self.assertIn(name, result.stdout)

    @unittest.skipUnless(shutil.which("fish"), "fish unavailable")
    def test_fish_loads_isolated_tool_paths(self):
        for tool in ("go", "rust"):
            (self.case / tool / "bin").mkdir(parents=True)
        for name in ("cargo", "rustc"):
            binary = self.case / "rust/bin" / name
            binary.write_text("#!/bin/sh\necho direct-toolchain\n")
            binary.chmod(0o755)
        cargo_bin = self.case / "cargo/bin"
        cargo_bin.mkdir(parents=True)
        proxy = cargo_bin / "rustup"
        proxy.write_text('#!/bin/sh\nprintf "proxy:%s\\n" "$PWD"\n')
        proxy.chmod(0o755)
        for name in ("cargo", "rustc"):
            (cargo_bin / name).symlink_to("rustup")
        for name in ("cargo", "rustc"):
            self.mock(name, f'echo system-{name}')
        self.env["PATH"] += f":{cargo_bin}"
        self.mock("mise", f"""if [ "$1" = --version ]; then echo "mise 2026"; exit; fi
env | sort >"{self.log}"
case "$*" in
    *"where go") echo "{self.case}/go";;
    *"where rust") echo "{self.case}/rust";;
esac""")
        self.run_setup("--skip-packages")
        alternate = self.home / ".local/bin/mise"
        alternate.parent.mkdir(parents=True, exist_ok=True)
        alternate.write_text(f'#!/bin/sh\necho invoked >"{self.case}/wrong-mise"\nexit 1\n')
        alternate.chmod(0o755)
        project = self.case / "project"
        project.mkdir()
        (project / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "nightly"\n')
        result = subprocess.run(["fish", "-c", "printf '%s\\n' $PATH; command rustc"],
                                env=self.env, cwd=project, capture_output=True, text=True, check=True)
        self.assertIn(str(self.case / "go/bin"), result.stdout.splitlines())
        private_bin = self.home / ".local/share/dotfiles-sandbox/rust-proxies"
        self.assertIn(str(private_bin), result.stdout.splitlines())
        self.assertNotIn(str(self.case / "rust/bin"), result.stdout.splitlines())
        self.assertIn(f"proxy:{project}", result.stdout.splitlines())
        self.assertFalse((self.case / "wrong-mise").exists())
        env = self.log.read_text()
        self.assertNotIn("MISE_ENV=", env)
        self.assertNotIn("MISE_GO_VERSION=", env)
        self.assertIn(f"MISE_CEILING_PATHS={self.home}\n", env)
        self.assertIn("MISE_AUTO_INSTALL=false\n", env)

    @unittest.skipUnless(shutil.which("fish"), "fish unavailable")
    def test_external_mise_rustup_proxies_take_priority(self):
        external = self.case / "external/bin"
        external.mkdir(parents=True)
        rustup = external / "rustup"
        rustup.write_text('#!/bin/sh\ncase "$*" in default) echo external-default;; '
                          '*) echo "external:$(basename "$0")";; esac\n')
        rustup.chmod(0o755)
        (external / "cargo").symlink_to("rustup")
        (external / "rustc").symlink_to("rustup")
        for name in ("go", "custom-tool"):
            binary = external / name
            binary.write_text(f"#!/bin/sh\necho external-{name}\n")
            binary.chmod(0o755)
        go_bin = self.case / "managed-go/bin"
        go_bin.mkdir(parents=True)
        (go_bin / "go").write_text("#!/bin/sh\necho managed-go\n")
        (go_bin / "go").chmod(0o755)
        custom_bin = self.case / "custom/bin"
        custom_bin.mkdir(parents=True)
        (custom_bin / "custom-tool").write_text("#!/bin/sh\necho custom-tool\n")
        (custom_bin / "custom-tool").chmod(0o755)
        self.env["PATH"] = f"{external}:{custom_bin}:{self.env['PATH']}"
        mise_rust = self.case / "rust-install"
        mise_rust.symlink_to(external)
        self.mock("mise", f"""if [ "$1" = --version ]; then exit; fi
case "$*" in *"where rust") echo "{mise_rust}";; *"where go") echo "{go_bin.parent}";; esac""")
        for name in ("cargo", "rustc"):
            self.mock(name, f'echo system-{name}')
        self.assertIn("Keeping existing rustup default", self.run_setup("--skip-packages"))
        self.env["PATH"] = f"{self.home / '.local/share/dotfiles-sandbox/rust-proxies'}:{self.env['PATH']}"
        self.env["PATH"] = self.env["PATH"].replace(f"{external}:", "", 1)
        self.run_setup("--skip-packages")
        result = subprocess.run(["fish", "-c", "command cargo; command rustc; command go; command custom-tool; printf '%s\\n' $PATH"],
                                env=self.env, cwd=ROOT, capture_output=True, text=True, check=True)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:4], ["external:cargo", "external:rustc", "managed-go", "custom-tool"])
        self.assertNotIn(str(external), lines[4:])
        self.assertNotIn(str(mise_rust), lines[4:])
        proxies = self.home / ".local/share/dotfiles-sandbox/rust-proxies"
        self.assertEqual({p.name for p in proxies.iterdir()}, {"rustup", "cargo", "rustc"})

    @unittest.skipUnless(shutil.which("fish"), "fish unavailable")
    def test_missing_selected_mise_warns_instead_of_falling_back(self):
        self.run_setup("--skip-packages", "--skip-mise-tools")
        (self.bin / "mise").unlink()
        result = subprocess.run(["fish", "-c", "true"], env=self.env, cwd=ROOT,
                                text=True, capture_output=True, check=True)
        self.assertIn("Sandbox mise is unavailable", result.stderr)

    @unittest.skipUnless(shutil.which("fish"), "fish unavailable")
    def test_fish_reports_go_resolution_failure(self):
        self.mock("mise", 'if [ "$1" = --version ]; then echo "mise 2026"; exit; fi\n'
                          'case "$*" in *"where go") exit 7;; esac')
        self.run_setup("--skip-packages")
        result = subprocess.run(["fish", "-c", "true"], env=self.env, cwd=ROOT,
                                text=True, capture_output=True, check=True)
        self.assertIn("Sandbox Go is unavailable", result.stderr)

    def test_rerun_reuses_original_mise(self):
        self.run_setup("--skip-packages")
        alternate = self.case / "other-bin"
        alternate.mkdir()
        (alternate / "mise").write_text("#!/bin/sh\nexit 1\n")
        (alternate / "mise").chmod(0o755)
        self.env["PATH"] = f"{alternate}:{self.env['PATH']}"
        self.run_setup("--skip-packages")

    @unittest.skipUnless(shutil.which("fish") and shutil.which("rustup"), "fish or rustup unavailable")
    def test_real_rustup_respects_project_toolchain(self):
        rustup = shutil.which("rustup")
        installed = subprocess.run([rustup, "toolchain", "list"], text=True,
                                   capture_output=True, check=True).stdout
        if not any(line.startswith("stable-") for line in installed.splitlines()):
            self.skipTest("stable rustup toolchain not installed")
        self.env["CARGO_HOME"] = os.environ.get("CARGO_HOME", str(Path.home() / ".cargo"))
        self.env["RUSTUP_HOME"] = os.environ.get("RUSTUP_HOME", str(Path.home() / ".rustup"))
        self.env.pop("RUSTUP_TOOLCHAIN", None)
        self.run_setup("--skip-packages")
        project = self.case / "rust-project"
        project.mkdir()
        (project / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "stable"\n')
        result = subprocess.run(["fish", "-c", "rustup show active-toolchain"],
                                env=self.env, cwd=project, text=True, capture_output=True, check=True)
        self.assertIn("stable-", result.stdout)
        self.assertIn("rust-toolchain.toml", result.stdout)

    @unittest.skipUnless(shutil.which("mise"), "real mise unavailable")
    def test_real_mise_effective_configuration(self):
        real_mise = shutil.which("mise")
        (self.home / ".config/mise").mkdir(parents=True)
        (self.home / ".config/mise/config.toml").write_text('[tools]\nruby = "latest"\n')
        (self.home / "mise.toml").write_text('[tools]\nzig = "latest"\n')
        system = self.case / "system.toml"
        system.write_text('[tools]\nkubectl = "latest"\n')
        self.env["MISE_SYSTEM_CONFIG_FILE"] = str(system)
        captured = self.case / "actual-mise-env.json"
        self.mock("mise", f"""if [ "$1" = --version ]; then exit; fi
case "$*" in *" install")
    /usr/bin/python3 -c 'import json, os; print(json.dumps(dict(os.environ)))' >"{captured}";;
esac""")
        self.run_setup("--skip-packages")
        env = json.loads(captured.read_text())
        sandbox = self.home / ".local/share/dotfiles-sandbox"
        self.assertEqual(env["MISE_SYSTEM_CONFIG_FILE"], str(sandbox / "mise-config/system.toml"))
        self.assertEqual(list((sandbox / "mise-config").iterdir()), [])
        cmd = [real_mise, "-C", str(self.home)]
        result = subprocess.run([*cmd, "config", "ls", "--json"], cwd=ROOT, env=env,
                                text=True, capture_output=True, check=True)
        self.assertEqual(result.stderr, "")
        config = json.dumps(json.loads(result.stdout))
        self.assertIn(str(sandbox / "mise.toml"), config)
        self.assertIn("go", config)
        self.assertIn("rust", config)
        for tool in ("ruby", "zig", "kubectl"):
            self.assertNotIn(tool, config)
        for setting in ("auto_install", "not_found_auto_install"):
            value = subprocess.run([*cmd, "settings", "get", setting], cwd=ROOT, env=env,
                                   text=True, capture_output=True, check=True)
            self.assertEqual(value.stdout.strip(), "false")
            self.assertEqual(value.stderr, "")
        if shutil.which("fish"):
            go_dir = self.case / "go"
            (go_dir / "bin").mkdir(parents=True)
            fish_config = self.case / "fish-mise-config.json"
            self.mock("mise", f"""if [ "$1" = --version ]; then exit; fi
case "$*" in *"where go")
    "{real_mise}" -C "$HOME" config ls --json >"{fish_config}" || exit
    echo "{go_dir}";;
esac
""")
            result = subprocess.run(["fish", "-c", "true"], cwd=ROOT, env=self.env,
                                    text=True, capture_output=True, check=True)
            self.assertEqual(result.stderr, "")
            config = json.dumps(json.loads(fish_config.read_text()))
            self.assertIn(str(sandbox / "mise.toml"), config)
            self.assertIn("go", config)
            self.assertIn("rust", config)
            for tool in ("ruby", "zig", "kubectl"):
                self.assertNotIn(tool, config)


if __name__ == "__main__":
    unittest.main()
