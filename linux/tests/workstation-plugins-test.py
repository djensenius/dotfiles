#!/usr/bin/env python3
"""Exercise Linux plugin dispatch with disposable configs and mock executables."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class WorkstationPluginsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="workstation-plugins-")
        self.addCleanup(temporary.cleanup)
        self.case = Path(temporary.name).resolve()
        self.repo = self.case / "repo"
        self.bin = self.case / "bin"
        self.log = self.case / "events"
        self.bin.mkdir()
        for directory in ("linux", "scripts/lib", "fish", "nvim", "tmux", "mise", "herdr", "herdr-app"):
            (self.repo / directory).mkdir(parents=True)
        for path in ("linux/install.sh", "linux/sandbox-config.py", "scripts/lib/herdr-app-settings.sh",
                     "scripts/lib/terminfo.sh"):
            (self.repo / path).symlink_to(ROOT / path)
        (self.repo / "nvim/init.lua").write_text("-- disposable config\n")
        (self.repo / "tmux/tmux.conf").write_text("# disposable config\n")
        (self.repo / "herdr/config.toml").write_text("# disposable config\n")
        (self.repo / "mise/config.toml").write_text("[tools]\n")
        (self.repo / "herdr-app/settings.json").write_text("{}\n")
        self.write_executable(self.repo / "mise/check-config.sh", "#!/bin/sh\nexit 0\n")

        # Do not expose host nvim, tmux, Git, curl, or other user executables.
        for name in ("bash", "basename", "cat", "cmp", "cp", "dirname", "env", "grep", "ln",
                     "ls", "mkdir", "mktemp", "mv", "printenv", "readlink", "realpath", "rm", "tail", "tr"):
            executable = shutil.which(name)
            if not executable:
                self.fail(f"fixture requires {name}")
            (self.bin / name).symlink_to(executable)
        (self.bin / "python3").symlink_to(Path(sys.executable).resolve())
        self.shell_mock("uname", 'case "${1:-}" in -m) echo x86_64;; *) echo Linux;; esac')
        self.shell_mock("id", 'if [ "${1:-}" = -u ]; then echo 1000; else exec /usr/bin/id "$@"; fi')
        self.shell_mock("fish", 'echo "fish, version 4.9.3"')
        for name, output in (
            ("copilot", "999.0.0"), ("codex", "codex 1.0"), ("opencode", "opencode v2.6.7"),
            ("pi", "1.7.0"), ("claude", "2.1.335 (Claude Code)"), ("kilo", "7.8.40"),
        ):
            self.shell_mock(name, f"printf '%s\\n' {shlex.quote(output)}")
        (self.bin / "package.json").write_text(
            '{"name":"@earendil-works/pi-coding-agent","version":"1.7.0","bin":{"pi":"pi"}}\n'
        )
        self.fake_hermes()
        self.shell_mock("rustup", 'echo "stable (default)"')
        for name in ("cargo", "rustc"):
            (self.bin / name).symlink_to("rustup")
        self.python_mock(self.bin / "mise", f"""
import sys
args = sys.argv[1:]
if args and args[0] == "--version":
    print("mise 2026.11.15")
    sys.exit(0)
if args and args[0] == "-C":
    args = args[2:]
if args and args[0] in ("trust", "install"):
    with open({str(self.log)!r}, "a") as log:
        log.write("mise:" + args[0] + "\\n")
    sys.exit(0)
sys.exit(1)
""")
        self.python_mock(self.bin / "nvim", """
import os, sys
if sys.argv[1:] == ["--version"]:
    assert os.environ.get("MISE_AUTO_INSTALL") == "false"
    assert os.environ.get("MISE_NOT_FOUND_AUTO_INSTALL") == "false"
    assert os.environ.get("MISE_EXEC_AUTO_INSTALL") == "false"
    print("NVIM fixture")
    sys.exit(0)
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("unexpected:nvim:" + " ".join(sys.argv[1:]) + "\\n")
sys.exit(93)
""")
        for name in ("tmux", "git", "curl", "herdr"):
            self.python_mock(self.bin / name, f"""
import os, sys
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("unexpected:{name}:" + " ".join(sys.argv[1:]) + "\\n")
sys.exit(93)
""")
        self.write_plugin_mocks()
        self.release = self.case / "os-release"
        self.release.write_text('ID=ubuntu\nPRETTY_NAME="Ubuntu fixture"\n')
        self.env = {
            "PATH": str(self.bin),
            "INSTALL_LINUX_OS_RELEASE": str(self.release),
            "INSTALL_LINUX_FISH_PATH": str(self.case / "missing-fish"),
            "FIXTURE_REPO": str(self.repo),
            "FIXTURE_LOG": str(self.log),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.new_home("initial")

    @staticmethod
    def write_executable(path, content):
        path.write_text(content)
        path.chmod(0o755)

    def shell_mock(self, name, body):
        self.write_executable(self.bin / name, "#!/bin/sh\nset -eu\n" + body + "\n")

    def python_mock(self, path, body):
        self.write_executable(path, "#!/usr/bin/env python3\n" + body.lstrip())

    def fake_hermes(self):
        checkout = self.case / "existing-hermes"
        inner = checkout / ".hermes/bin/hermes"
        inner.parent.mkdir(parents=True)
        code = ("import os, re, sys\nimport contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n"
                f"sys.path.insert(0, {str(checkout)!r})\nprint('Hermes Agent v0.23.6')\n")
        command = shlex.join([str(Path(sys.executable).resolve()), "-I", "-c", code])
        self.write_executable(inner, '#!/bin/sh\nexec ' + command + ' "$@"\n')
        self.write_executable(self.bin / "hermes", '#!/bin/sh\nexec ' + shlex.quote(str(inner)) + ' "$@"\n')

    def write_plugin_mocks(self):
        self.python_mock(self.repo / "linux/nvim-plugins.sh", """
import os, pathlib, shutil, sys, time
home = pathlib.Path(os.environ["HOME"])
active = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / (os.environ.get("NVIM_APPNAME") or "nvim")
assert active.samefile(pathlib.Path(os.environ["FIXTURE_REPO"]) / "nvim")
assert os.environ.get("MISE_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_NOT_FOUND_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_EXEC_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_DATA_DIR") == os.environ.get("FIXTURE_EXPECT_MISE_DATA_DIR", os.environ.get("MISE_DATA_DIR")), os.environ.get("MISE_DATA_DIR")
assert pathlib.Path(os.environ["TMPDIR"]).is_dir()
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("nvim:start:" + os.environ.get("NVIM_APPNAME", "nvim") + ":" + str(shutil.which("nvim")) + "\\n")
    log.flush()
    time.sleep(0.02)
    status = int(os.environ.get("FIXTURE_NVIM_EXIT", "0"))
    if status:
        sys.exit(status)
    marker = home / ".fixture-nvim"
    log.write("nvim:existing\\n" if marker.exists() else "nvim:new\\n")
    marker.touch()
    log.write("nvim:done\\n")
""")
        self.python_mock(self.repo / "linux/tmux-plugins.sh", """
import os, pathlib, sys, time
home = pathlib.Path(os.environ["HOME"])
assert os.environ.get("MISE_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_NOT_FOUND_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_EXEC_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_DATA_DIR") == os.environ.get("FIXTURE_EXPECT_MISE_DATA_DIR", os.environ.get("MISE_DATA_DIR")), os.environ.get("MISE_DATA_DIR")
assert pathlib.Path(os.environ["TMPDIR"]).is_dir()
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("tmux:start\\n")
    log.flush()
    time.sleep(0.02)
    status = int(os.environ.get("FIXTURE_TMUX_EXIT", "0"))
    if status:
        sys.exit(status)
    marker = home / ".fixture-tmux"
    log.write("tmux:existing\\n" if marker.exists() else "tmux:new\\n")
    marker.touch()
    log.write("tmux:done\\n")
""")
        self.python_mock(self.repo / "linux/herdr-plugins.sh", """
import os, pathlib, sys, time
home = pathlib.Path(os.environ["HOME"])
assert os.environ.get("MISE_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_NOT_FOUND_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_EXEC_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_DATA_DIR") == os.environ.get("FIXTURE_EXPECT_MISE_DATA_DIR", os.environ.get("MISE_DATA_DIR")), os.environ.get("MISE_DATA_DIR")
assert pathlib.Path(os.environ["TMPDIR"]).is_dir()
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("herdr:start\\n")
    log.flush()
    time.sleep(0.02)
    status = int(os.environ.get("FIXTURE_HERDR_EXIT", "0"))
    if status:
        sys.exit(status)
    marker = home / ".fixture-herdr"
    log.write("herdr:existing\\n" if marker.exists() else "herdr:new\\n")
    marker.touch()
    log.write("herdr:done\\n")
""")

    def use_reviewed_tmux_helper(self):
        helper = self.repo / "linux/tmux-plugins.sh"
        helper.unlink()
        helper.symlink_to(ROOT / "linux/tmux-plugins.sh")

    def use_reviewed_herdr_helper(self):
        helper = self.repo / "linux/herdr-plugins.sh"
        helper.unlink()
        helper.symlink_to(ROOT / "linux/herdr-plugins.sh")

    def usable_tmux(self):
        self.python_mock(self.bin / "tmux", """
import os, sys
assert os.environ.get("MISE_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_NOT_FOUND_AUTO_INSTALL") == "false"
assert os.environ.get("MISE_EXEC_AUTO_INSTALL") == "false"
if sys.argv[1:] == ["-V"]:
    print("tmux fixture")
    sys.exit(0)
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("unexpected:tmux:" + " ".join(sys.argv[1:]) + "\\n")
sys.exit(93)
""")

    def missing_shim(self, name):
        shim = self.home / ".local/share/mise/shims" / name
        shim.parent.mkdir(parents=True, exist_ok=True)
        self.python_mock(shim, f"""
import os, pathlib, sys
if os.environ.get("MISE_AUTO_INSTALL") != "false" or os.environ.get("MISE_NOT_FOUND_AUTO_INSTALL") != "false":
    pathlib.Path(os.environ["HOME"], ".unexpected-auto-install").touch()
    sys.exit(0)
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("shim:missing:{name}\\n")
sys.exit(127)
""")
        return shim

    def new_home(self, name):
        self.home = self.case / ("home-" + name)
        self.home.mkdir()
        self.scratch = self.case / ("scratch-" + name)
        self.scratch.mkdir()
        self.env.update(HOME=str(self.home), TMPDIR=str(self.scratch))
        for key in ("XDG_CONFIG_HOME", "NVIM_APPNAME", "FIXTURE_NVIM_EXIT", "FIXTURE_TMUX_EXIT",
                    "FIXTURE_HERDR_EXIT"):
            self.env.pop(key, None)
        self.log.unlink(missing_ok=True)

    def active_repo_configs(self):
        config = self.home / ".config"
        config.mkdir(exist_ok=True)
        for name in ("nvim", "tmux", "mise"):
            (config / name).symlink_to(self.repo / name, target_is_directory=True)

    def run_installer(self, *args, agents=False, status=0):
        command = [str(self.repo / "linux/install.sh"), "--skip-packages"]
        if agents:
            command += ["--agents", "--skip-shell"]
        result = subprocess.run(command + [*args, "--yes"], env=self.env, cwd=self.case,
                                text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def events(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def assert_phases(self, events, state="new", appname="nvim", nvim=None):
        nvim = nvim or self.bin / "nvim"
        phases = [line for line in events if line.startswith(("nvim:", "tmux:", "herdr:"))]
        self.assertEqual(phases, [
            f"nvim:start:{appname}:{nvim}", f"nvim:{state}", "nvim:done",
            "tmux:start", f"tmux:{state}", "tmux:done",
            "herdr:start", f"herdr:{state}", "herdr:done",
        ])
        self.assertFalse(any(line.startswith("unexpected:") for line in events), events)

    def test_ordinary_first_install_and_synchronous_rerun(self):
        self.env.pop("TMPDIR")
        first = self.run_installer()
        events = self.events()
        self.assertLess(events.index("mise:install"), events.index(f"nvim:start:nvim:{self.bin / 'nvim'}"))
        self.assert_phases(events)
        self.assertNotIn("Close all other Neovim sessions", first)
        self.assertIn("==> Done", first)
        self.assertTrue((self.home / ".config/nvim").samefile(self.repo / "nvim"))
        self.assertTrue((self.home / ".config/tmux").samefile(self.repo / "tmux"))
        self.assertTrue((self.home / ".config/mise").samefile(self.repo / "mise"))
        self.assertFalse(list(self.home.glob(".dotfiles-build.*")))
        self.log.unlink()
        second = self.run_installer()
        self.assertIn("Already linked:", second)
        self.assert_phases(self.events(), "existing")
        self.assertFalse(list(self.home.glob(".dotfiles-build.*")))

    def test_agents_first_install_and_synchronous_rerun(self):
        self.run_installer(agents=True)
        events = self.events()
        self.assertLess(events.index("mise:install"), events.index(f"nvim:start:nvim:{self.bin / 'nvim'}"))
        self.assert_phases(events)
        self.assertTrue((self.home / ".config/fish").samefile(self.repo / "fish"))
        self.assertTrue((self.home / ".config/mise").samefile(self.repo / "mise"))
        self.assertTrue((self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish").is_file())
        self.log.unlink()
        self.run_installer(agents=True)
        self.assert_phases(self.events(), "existing")

    def test_skip_flags_remain_independent_for_both_workstation_paths(self):
        for agents in (False, True):
            for index, flags in enumerate((
                ("--skip-links", "--force"), ("--skip-mise",),
                ("--skip-mise-tools",), ("--skip-links", "--skip-mise", "--force"),
            )):
                if agents and "--skip-links" in flags:
                    continue
                with self.subTest(agents=agents, flags=flags):
                    self.new_home(f"independent-{agents}-{index}")
                    self.active_repo_configs()
                    if "--skip-links" in flags:
                        custom = self.home / ".config/fish/conf.d/personal.fish"
                        custom.parent.mkdir(parents=True)
                        custom.write_text("unchanged\n")
                    self.run_installer(*flags, agents=agents)
                    self.assert_phases(self.events())
                    if "--skip-mise" in flags or "--skip-mise-tools" in flags:
                        self.assertFalse(any(line.startswith("mise:") for line in self.events()))
                    if "--skip-links" in flags:
                        self.assertEqual(custom.read_text(), "unchanged\n")
                        self.assertFalse((self.home / ".config/fish.backup").exists())

    def test_skip_mise_finds_an_existing_nvim_shim(self):
        self.active_repo_configs()
        shim = self.home / ".local/share/mise/shims/nvim"
        shim.parent.mkdir(parents=True)
        (self.bin / "nvim").rename(shim)
        self.run_installer("--skip-links", "--skip-mise")
        self.assert_phases(self.events(), nvim=shim)

    def test_nvim_shim_follows_setup_mise_data_dir(self):
        # Full (--agents) setup clears MISE_* for mise, so shims live under
        # XDG_DATA_HOME; ordinary setup inherits MISE_DATA_DIR when set.
        cases = (
            ("ordinary-xdg", False, {"XDG_DATA_HOME": "xdg-data"}, "xdg-data/mise"),
            ("ordinary-mise-dir", False,
             {"XDG_DATA_HOME": "xdg-data", "MISE_DATA_DIR": "mise-data"}, "mise-data"),
            ("agents-xdg", True,
             {"XDG_DATA_HOME": "xdg-data", "MISE_DATA_DIR": "mise-data"}, "xdg-data/mise"),
        )
        for name, agents, env, data_dir in cases:
            with self.subTest(case=name):
                self.new_home(name)
                self.active_repo_configs()
                saved = dict(self.env)
                for key, value in env.items():
                    self.env[key] = str(self.home / value)
                # Helpers must see the same mise data root that provided the shims.
                self.env["FIXTURE_EXPECT_MISE_DATA_DIR"] = str(self.home / data_dir)
                shim = self.home / data_dir / "shims/nvim"
                shim.parent.mkdir(parents=True)
                shutil.copy2(self.bin / "nvim", shim)
                (self.bin / "nvim").unlink()
                try:
                    self.run_installer("--skip-mise", agents=agents)
                    self.assert_phases(self.events(), nvim=shim)
                finally:
                    shutil.copy2(shim, self.bin / "nvim")
                    self.env = saved

    def test_agents_skip_links_remains_rejected_before_any_setup(self):
        for extra in ((), ("--skip-mise",), ("--skip-plugins",)):
            with self.subTest(extra=extra):
                self.new_home("rejected-" + "-".join(extra))
                output = self.run_installer("--skip-links", *extra, agents=True, status=1)
                self.assertIn("--agents requires shared links; omit --skip-links.", output)
                self.assertNotIn("==> Starting Linux setup", output)
                self.assertEqual(list(self.home.iterdir()), [])
                self.assertEqual(self.events(), [])

    def test_skip_plugins_and_dry_run_do_not_invoke_helpers(self):
        for helper in ("nvim", "tmux", "herdr"):
            (self.repo / f"linux/{helper}-plugins.sh").unlink()
        for agents in (False, True):
            with self.subTest(agents=agents):
                self.new_home(f"skip-{agents}")
                output = self.run_installer("--skip-plugins", agents=agents)
                self.assertIn("Skipping workstation plugins (--skip-plugins)", output)
                self.assertFalse(any(line.startswith(("nvim:", "tmux:", "herdr:", "unexpected:"))
                                     for line in self.events()))
                self.assertFalse((self.home / ".fixture-nvim").exists())
                self.assertFalse((self.home / ".fixture-tmux").exists())
                self.assertFalse((self.home / ".fixture-herdr").exists())
        self.write_plugin_mocks()
        for agents in (False, True):
            with self.subTest(dry_run_agents=agents):
                self.new_home(f"dry-run-{agents}")
                self.env.pop("TMPDIR")
                output = self.run_installer("--dry-run", agents=agents)
                self.assertIn("[dry-run] If the repository Neovim config is active, would install plugins", output)
                self.assertIn("[dry-run] If the repository tmux config is active and compatible, would install plugins", output)
                self.assertIn("[dry-run] If the repository Herdr config is active, would install plugins", output)
                self.assertEqual(self.events(), [])
                self.assertEqual(list(self.home.iterdir()), [])
                self.assertEqual(list(self.scratch.iterdir()), [])

        for agents in (False, True):
            with self.subTest(dry_run_skip_plugins_agents=agents):
                self.new_home(f"dry-skip-{agents}")
                self.env.pop("TMPDIR")
                output = self.run_installer("--dry-run", "--skip-plugins", agents=agents)
                self.assertIn("Skipping workstation plugins (--skip-plugins)", output)
                self.assertNotIn("would install plugins", output)
                self.assertEqual(self.events(), [])
                self.assertEqual(list(self.home.iterdir()), [])
                self.assertEqual(list(self.scratch.iterdir()), [])

    def test_skip_links_dry_run_reports_conditional_plugins_without_probing_shims(self):
        self.env["MISE_AUTO_INSTALL"] = "true"
        self.env["MISE_NOT_FOUND_AUTO_INSTALL"] = "true"
        for config_type in ("missing", "custom", "custom-xdg"):
            with self.subTest(config_type=config_type):
                self.new_home(f"dry-skip-links-{config_type}")
                if config_type != "missing":
                    config = self.home / (".config" if config_type == "custom" else "custom-config")
                    (config / "nvim").mkdir(parents=True)
                    (config / "tmux").mkdir()
                    (config / "nvim/init.lua").write_text("personal nvim\n")
                    (config / "tmux/tmux.conf").write_text("personal tmux\n")
                    if config_type == "custom-xdg":
                        self.env["XDG_CONFIG_HOME"] = str(config)
                for tool in ("nvim", "tmux", "git"):
                    self.missing_shim(tool)
                before = {path.relative_to(self.home): path.read_bytes() if path.is_file() else None
                          for path in self.home.rglob("*")}
                output = self.run_installer("--skip-links", "--skip-mise", "--dry-run")
                self.assertIn("[dry-run] If the repository Neovim config is active, would install plugins", output)
                self.assertIn("[dry-run] If the repository tmux config is active and compatible, would install plugins", output)
                self.assertIn("[dry-run] If the repository Herdr config is active, would install plugins", output)
                self.assertIn("Plugin prerequisites will be checked during setup", output)
                self.assertEqual(self.events(), [])
                self.assertFalse((self.home / ".unexpected-auto-install").exists())
                self.assertFalse((self.home / ".fixture-nvim").exists())
                self.assertFalse((self.home / ".fixture-tmux").exists())
                self.assertEqual(list(self.scratch.iterdir()), [])
                after = {path.relative_to(self.home): path.read_bytes() if path.is_file() else None
                         for path in self.home.rglob("*")}
                self.assertEqual(after, before)
                if config_type == "missing":
                    self.assertFalse((self.home / ".config").exists())
                else:
                    self.assertEqual((config / "nvim/init.lua").read_text(), "personal nvim\n")
                    self.assertEqual((config / "tmux/tmux.conf").read_text(), "personal tmux\n")

    def test_minimal_sandboxes_never_run_plugins_even_with_active_configs(self):
        for sandbox_mise in (False, True):
            with self.subTest(sandbox_mise=sandbox_mise):
                self.new_home(f"sandbox-{sandbox_mise}")
                self.active_repo_configs()
                flags = ["--ai-sandbox"]
                if sandbox_mise:
                    flags.append("--sandbox-mise")
                output = self.run_installer(*flags)
                self.assertNotIn("Installing workstation plugins", output)
                self.assertFalse(any(line.startswith(("nvim:", "tmux:", "herdr:", "unexpected:"))
                                     for line in self.events()))
                if sandbox_mise:
                    self.assertIn("mise:install", self.events())

    def test_custom_xdg_configs_are_preserved_without_executables(self):
        self.use_reviewed_tmux_helper()
        self.use_reviewed_herdr_helper()
        self.active_repo_configs()
        custom = self.case / "xdg"
        (custom / "nvim").mkdir(parents=True)
        (custom / "tmux").mkdir()
        (custom / "nvim/init.lua").write_text("personal nvim\n")
        (custom / "tmux/tmux.conf").write_text("personal tmux\n")
        self.env["XDG_CONFIG_HOME"] = str(custom)
        for tool in ("nvim", "tmux", "git", "herdr"):
            (self.bin / tool).unlink()
        output = self.run_installer("--skip-links", "--skip-mise")
        self.assertIn("Skipping Neovim plugins: active config is not the repository config", output)
        self.assertIn("Skipping tmux plugins: active XDG config is not the repository config", output)
        self.assertIn("Skipping Herdr plugins: active config is not the repository config", output)
        self.assertEqual((custom / "nvim/init.lua").read_text(), "personal nvim\n")
        self.assertEqual((custom / "tmux/tmux.conf").read_text(), "personal tmux\n")
        self.assertEqual(self.events(), [])

    def test_agents_custom_configs_are_preserved_without_executables(self):
        self.use_reviewed_tmux_helper()
        self.use_reviewed_herdr_helper()
        self.active_repo_configs()
        custom = self.home / ".config/custom-nvim"
        custom.mkdir()
        (custom / "init.lua").write_text("personal nvim\n")
        (self.home / ".tmux.conf").write_text("personal tmux\n")
        herdr_config = self.home / ".config/herdr/config.toml"
        herdr_config.parent.mkdir()
        herdr_config.write_text("personal herdr\n")
        self.env["NVIM_APPNAME"] = "custom-nvim"
        for tool in ("nvim", "tmux", "git", "herdr"):
            (self.bin / tool).unlink()
        output = self.run_installer("--skip-mise", agents=True)
        self.assertIn("Skipping Neovim plugins: active config is not the repository config", output)
        self.assertIn("Skipping tmux plugins: preserving other tmux config", output)
        self.assertIn("Skipping Herdr plugins: active config is not the repository config", output)
        self.assertEqual((custom / "init.lua").read_text(), "personal nvim\n")
        self.assertEqual((self.home / ".tmux.conf").read_text(), "personal tmux\n")
        self.assertEqual(herdr_config.read_text(), "personal herdr\n")
        self.assertEqual(self.events(), [])

    def test_missing_or_unusable_herdr_fails_for_linked_repo_config(self):
        self.use_reviewed_herdr_helper()
        self.env["MISE_AUTO_INSTALL"] = "true"
        self.env["MISE_NOT_FOUND_AUTO_INSTALL"] = "true"
        (self.bin / "herdr").unlink()
        for agents in (False, True):
            for case in ("missing", "shim"):
                with self.subTest(agents=agents, case=case):
                    self.new_home(f"missing-herdr-{agents}-{case}")
                    if case == "shim":
                        self.missing_shim("herdr")
                    flags = ["--skip-mise"] if agents else ["--skip-mise-tools"]
                    output = self.run_installer(*flags, agents=agents, status=1)
                    self.assertTrue((self.home / ".config/herdr/config.toml").samefile(
                        self.repo / "herdr/config.toml"))
                    self.assertIn("Herdr plugin setup requires a usable herdr executable", output)
                    self.assertIn("install it or use --skip-plugins", output)
                    self.assertIn("Herdr plugin setup failed (exit 1)", output)
                    self.assertNotIn("==> Done", output)
                    self.assertFalse((self.home / ".unexpected-auto-install").exists())
                    expected = ["shim:missing:herdr"] if case == "shim" else []
                    self.assertEqual([line for line in self.events() if not line.startswith(("nvim:", "tmux:"))],
                                     expected)
                    output = self.run_installer(*flags, "--skip-plugins", agents=agents)
                    self.assertIn("Skipping workstation plugins (--skip-plugins)", output)

    def test_agents_still_checks_config_home_before_linking_mise(self):
        redirected = self.case / "redirected-config"
        redirected.mkdir()
        (redirected / "keep").write_text("unchanged\n")
        (self.home / ".config").symlink_to(redirected, target_is_directory=True)
        output = self.run_installer("--skip-mise-tools", agents=True, status=1)
        self.assertIn("Refusing symlink in configuration path", output)
        self.assertEqual((redirected / "keep").read_text(), "unchanged\n")
        self.assertFalse((redirected / "mise").exists())
        self.assertEqual(self.events(), [])

    def test_nvim_appname_respects_custom_and_repo_linked_configs(self):
        self.active_repo_configs()
        app = self.home / ".config/work/nvim"
        app.mkdir(parents=True)
        (app / "init.lua").write_text("personal\n")
        self.env["NVIM_APPNAME"] = "work/nvim"
        output = self.run_installer("--skip-links", "--skip-mise")
        self.assertIn("Skipping Neovim plugins: active config is not the repository config", output)
        self.assertEqual((app / "init.lua").read_text(), "personal\n")
        self.assertEqual(self.events(), ["tmux:start", "tmux:new", "tmux:done",
                                         "herdr:start", "herdr:new", "herdr:done"])
        shutil.rmtree(app)
        app.symlink_to(self.repo / "nvim", target_is_directory=True)
        self.log.unlink()
        self.run_installer("--skip-links", "--skip-mise")
        events = self.events()
        self.assertEqual(events[:3], [
            f"nvim:start:work/nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done",
        ])
        self.assertEqual(events[3:], ["tmux:start", "tmux:existing", "tmux:done",
                                      "herdr:start", "herdr:existing", "herdr:done"])

    def test_repo_linked_xdg_config_is_respected_with_skip_links(self):
        self.use_reviewed_tmux_helper()
        (self.bin / "tmux").unlink()
        self.active_repo_configs()
        custom = self.case / "linked-xdg"
        custom.mkdir()
        for name in ("nvim", "tmux"):
            (custom / name).symlink_to(self.repo / name, target_is_directory=True)
        self.env["XDG_CONFIG_HOME"] = str(custom)
        output = self.run_installer("--skip-links", "--skip-mise", status=1)
        self.assertIn("Tmux plugin setup requires a usable tmux executable", output)
        self.assertEqual(self.events(), [
            f"nvim:start:nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done",
        ])
        for name in ("nvim", "tmux"):
            self.assertTrue((custom / name).is_symlink())

    def test_reviewed_tmux_helper_preserves_legacy_config(self):
        self.use_reviewed_tmux_helper()
        self.active_repo_configs()
        legacy = self.home / ".tmux.conf"
        legacy.write_text("personal tmux\n")
        output = self.run_installer("--skip-links", "--skip-mise")
        self.assertIn("Skipping tmux plugins: preserving other tmux config", output)
        self.assertEqual(legacy.read_text(), "personal tmux\n")
        self.assertEqual(self.events(), [
            f"nvim:start:nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done",
            "herdr:start", "herdr:new", "herdr:done",
        ])

    def test_missing_nvim_fails_for_active_config_under_skip_flags(self):
        (self.bin / "nvim").unlink()
        for agents in (False, True):
            for flag in ("--skip-mise", "--skip-mise-tools"):
                with self.subTest(agents=agents, flag=flag):
                    self.new_home(f"missing-nvim-{agents}-{flag}")
                    self.active_repo_configs()
                    flags = [flag] if agents else ["--skip-links", flag]
                    output = self.run_installer(*flags, agents=agents, status=1)
                    self.assertIn("Neovim plugin setup requires a usable nvim executable", output)
                    self.assertNotIn("==> Done", output)
                    self.assertEqual(self.events(), [])

    def test_missing_tmux_and_git_fail_for_both_paths_under_skip_flags(self):
        self.use_reviewed_tmux_helper()
        for tool in ("tmux", "git"):
            if tool == "tmux":
                (self.bin / "tmux").unlink()
            else:
                self.usable_tmux()
                (self.bin / "git").unlink()
            for agents in (False, True):
                for flag in ("--skip-mise", "--skip-mise-tools"):
                    with self.subTest(tool=tool, agents=agents, flag=flag):
                        self.new_home(f"missing-{tool}-{agents}-{flag}")
                        self.active_repo_configs()
                        flags = [flag] if agents else ["--skip-links", flag]
                        output = self.run_installer(*flags, agents=agents, status=1)
                        label = "Git" if tool == "git" else "tmux"
                        self.assertIn(f"Tmux plugin setup requires a usable {label} executable", output)
                        self.assertNotIn("==> Done", output)
                        self.assertEqual(self.events(), [
                            f"nvim:start:nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done",
                        ])

    def test_missing_mise_shims_fail_without_auto_install_for_both_paths(self):
        self.use_reviewed_tmux_helper()
        self.usable_tmux()
        self.env["MISE_AUTO_INSTALL"] = "true"
        self.env["MISE_NOT_FOUND_AUTO_INSTALL"] = "true"
        for tool in ("nvim", "tmux", "git"):
            for agents in (False, True):
                for flag in ("--skip-mise", "--skip-mise-tools"):
                    with self.subTest(tool=tool, agents=agents, flag=flag):
                        self.new_home(f"missing-shim-{tool}-{agents}-{flag}")
                        self.active_repo_configs()
                        self.missing_shim(tool)
                        flags = [flag] if agents else ["--skip-links", flag]
                        output = self.run_installer(*flags, agents=agents, status=1)
                        if tool == "nvim":
                            self.assertIn("Neovim plugin setup requires a usable nvim executable", output)
                            self.assertEqual(self.events(), ["shim:missing:nvim"])
                        else:
                            label = "Git" if tool == "git" else "tmux"
                            self.assertIn(f"Tmux plugin setup requires a usable {label} executable", output)
                            self.assertEqual(self.events(), [
                                f"nvim:start:nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done",
                                f"shim:missing:{tool}",
                            ])
                        self.assertFalse((self.home / ".unexpected-auto-install").exists())
                        self.assertNotIn("==> Done", output)

    def test_dry_run_and_skip_plugins_never_invoke_missing_shims(self):
        self.env["MISE_AUTO_INSTALL"] = "true"
        self.env["MISE_NOT_FOUND_AUTO_INSTALL"] = "true"
        for agents in (False, True):
            for flag in ("--skip-mise", "--skip-mise-tools"):
                for mode in ("--dry-run", "--skip-plugins"):
                    with self.subTest(agents=agents, flag=flag, mode=mode):
                        self.new_home(f"no-shim-probe-{agents}-{flag}-{mode}")
                        self.active_repo_configs()
                        for tool in ("nvim", "tmux", "git"):
                            self.missing_shim(tool)
                        flags = [flag, mode] if agents else ["--skip-links", flag, mode]
                        output = self.run_installer(*flags, agents=agents)
                        if mode == "--dry-run":
                            self.assertIn("Plugin prerequisites will be checked during setup", output)
                        else:
                            self.assertIn("Skipping workstation plugins (--skip-plugins)", output)
                        self.assertEqual(self.events(), [])
                        self.assertFalse((self.home / ".unexpected-auto-install").exists())
                        self.assertFalse((self.home / ".fixture-nvim").exists())
                        self.assertFalse((self.home / ".fixture-tmux").exists())
                        self.assertFalse((self.home / ".fixture-herdr").exists())
                        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_missing_configs_skip_without_executables(self):
        self.use_reviewed_tmux_helper()
        self.use_reviewed_herdr_helper()
        for tool in ("nvim", "tmux", "git", "herdr"):
            (self.bin / tool).unlink()
        output = self.run_installer("--skip-links", "--skip-mise")
        self.assertIn("Skipping Neovim plugins: active config is not the repository config", output)
        self.assertIn("Skipping tmux plugins: active XDG config is not the repository config", output)
        self.assertIn("Skipping Herdr plugins: active config is not the repository config", output)
        self.assertEqual(self.events(), [])

    def test_reviewed_herdr_helper_installs_only_for_linked_repo_config(self):
        self.use_reviewed_herdr_helper()
        self.python_mock(self.bin / "herdr", """
import os, sys
if sys.argv[1:] == ["--version"]:
    sys.exit(0)
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("herdr-cli:" + " ".join(sys.argv[1:]) + "\\n")
""")
        self.run_installer("--skip-mise", agents=True)
        self.assertTrue((self.home / ".config/herdr/config.toml").samefile(self.repo / "herdr/config.toml"))
        herdr = [line for line in self.events() if line.startswith("herdr-cli:")]
        self.assertEqual(herdr[0], "herdr-cli:plugin list")
        self.assertEqual(len(herdr), 7)
        self.assertIn("herdr-cli:plugin install thanhdat77/herdr-navigator --yes", herdr)
        self.new_home("herdr-not-linked")
        self.active_repo_configs()
        output = self.run_installer("--skip-links", "--skip-mise")
        self.assertIn("Skipping Herdr plugins: active config is not the repository config", output)
        self.assertFalse(any(line.startswith("herdr-cli:") for line in self.events()))

    def test_missing_git_is_reported_by_reviewed_tmux_helper(self):
        self.use_reviewed_tmux_helper()
        self.active_repo_configs()
        self.usable_tmux()
        (self.bin / "git").unlink()
        output = self.run_installer("--skip-links", "--skip-mise", status=1)
        self.assertIn("Tmux plugin setup requires a usable Git executable", output)
        self.assertEqual(self.events(), [
            f"nvim:start:nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done",
        ])

    def test_shell_function_is_not_an_executable_nvim(self):
        self.active_repo_configs()
        (self.bin / "nvim").unlink()
        self.env["BASH_FUNC_nvim%%"] = "() { :; }"
        output = self.run_installer("--skip-links", "--skip-mise", status=1)
        self.assertIn("Neovim plugin setup requires a usable nvim executable", output)
        self.assertEqual(self.events(), [])

    def test_missing_nvim_helper_fails_only_when_prerequisites_exist(self):
        self.active_repo_configs()
        (self.repo / "linux/nvim-plugins.sh").unlink()
        output = self.run_installer("--skip-links", "--skip-mise", status=1)
        self.assertIn("Neovim plugin helper is missing or not executable", output)
        self.assertEqual(self.events(), [])
        self.new_home("missing-entry-custom-config")
        config = self.home / ".config"
        (config / "nvim").mkdir(parents=True)
        (config / "nvim/init.lua").write_text("personal\n")
        (config / "tmux").symlink_to(self.repo / "tmux", target_is_directory=True)
        output = self.run_installer("--skip-links", "--skip-mise")
        self.assertIn("Skipping Neovim plugins: active config is not the repository config", output)
        self.assertEqual((config / "nvim/init.lua").read_text(), "personal\n")
        self.assertEqual(self.events(), ["tmux:start", "tmux:new", "tmux:done",
                                         "herdr:start", "herdr:new", "herdr:done"])
        self.new_home("missing-entry-no-nvim")
        self.active_repo_configs()
        (self.bin / "nvim").unlink()
        output = self.run_installer("--skip-links", "--skip-mise", status=1)
        self.assertIn("Neovim plugin setup requires a usable nvim executable", output)
        self.assertEqual(self.events(), [])

    def test_attempted_helper_failures_propagate_for_both_workstation_paths(self):
        for agents in (False, True):
            for phase, exit_code in (("NVIM", 29), ("TMUX", 37), ("HERDR", 41)):
                with self.subTest(agents=agents, phase=phase):
                    self.new_home(f"failure-{agents}-{phase}")
                    self.active_repo_configs()
                    self.env.pop("TMPDIR")
                    self.env[f"FIXTURE_{phase}_EXIT"] = str(exit_code)
                    flags = ["--skip-mise"] if agents else ["--skip-links", "--skip-mise"]
                    output = self.run_installer(*flags, agents=agents, status=exit_code)
                    self.assertNotIn("==> Done", output)
                    self.assertFalse(list(self.home.glob(".dotfiles-build.*")))
                    if phase == "NVIM":
                        self.assertIn("Neovim plugin setup failed (exit 29)", output)
                        self.assertEqual(self.events(), [f"nvim:start:nvim:{self.bin / 'nvim'}"])
                    elif phase == "HERDR":
                        self.assertIn("Herdr plugin setup failed (exit 41)", output)
                        self.assertEqual(self.events(), [
                            f"nvim:start:nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done",
                            "tmux:start", "tmux:new", "tmux:done", "herdr:start",
                        ])
                    else:
                        self.assertIn("Tmux plugin setup failed (exit 37)", output)
                        self.assertEqual(self.events(), [
                            f"nvim:start:nvim:{self.bin / 'nvim'}", "nvim:new", "nvim:done", "tmux:start",
                        ])

    def test_sourced_installer_propagates_helper_failure(self):
        source = 'status=0; source "$1" "${@:2}" || status=$?; printf "source-status:%s\\n" "$status"; exit "$status"'
        for agents, phase, code in ((False, "NVIM", 29), (True, "TMUX", 37), (True, "HERDR", 41)):
            with self.subTest(agents=agents, phase=phase):
                self.new_home(f"sourced-{agents}-{phase}")
                self.active_repo_configs()
                self.env.pop("TMPDIR")
                self.env[f"FIXTURE_{phase}_EXIT"] = str(code)
                args = ["--skip-packages", "--skip-mise", "--yes"]
                if agents:
                    args += ["--agents", "--skip-shell"]
                else:
                    args += ["--skip-links"]
                result = subprocess.run(
                    [str(self.bin / "bash"), "-c", source, "source-test",
                     str(self.repo / "linux/install.sh"), *args],
                    env=self.env, cwd=self.case, text=True, capture_output=True, timeout=60,
                )
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertIn(f"source-status:{code}", result.stdout)
                self.assertNotIn("==> Done", result.stdout)
                self.assertFalse(list(self.home.glob(".dotfiles-build.*")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
