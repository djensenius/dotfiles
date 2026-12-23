#!/usr/bin/env python3
import json
import importlib.util
import hashlib
import http.server
import io
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest import mock
import tomlkit


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "install-linux"
CONFIG = ROOT / "linux/sandbox-config.py"
SERVER = {"type": "http", "url": "https://ai.corp.ts.net/v1/mcp"}
OPENCODE_TEST_LIMITS = {
    model: int(tokens) for model, tokens in (line.split() for line in """
amazon/ergo-1.0 131072
anthropic/claude-haiku-4.5 64000
anthropic/claude-haiku-5.5 128000
anthropic/claude-opus-4.5 64000
anthropic/claude-opus-4.6 128000
anthropic/claude-opus-4.7 128000
anthropic/claude-opus-4.8 128000
anthropic/claude-opus-5 128000
anthropic/claude-opus-5-fast 128000
anthropic/claude-sonnet-4.5 64000
anthropic/claude-sonnet-4.6 128000
anthropic/claude-sonnet-5 128000
anthropic/claude-sonnet-5.5 128000
deepseek/deepseek-v4-flash 384000
deepseek/deepseek-v4-flash-0731 384000
deepseek/deepseek-v4-pro 1048600
deepseek/deepseek-v4-pro-0813 1048600
deepseek/deepseek-v4.1-flash 1048576
deepseek/deepseek-v4.1-flash-1017 262144
deepseek/deepseek-v4.1-flash-1017-ultrafast 1048576
google/gemini-3.1-flash-lite 65000
google/gemini-3.7-flash 65535
google/gemini-3.8-flash 65535
google/gemini-4-argon 1000000
google/gemini-4-carbon 1000000
google/gemini-4-hydrogen 1000000
google/gemini-4-neon 1000000
meta/muse-wonder-1.0 1048576
moonshotai/kimi-k3 131072
moonshotai/kimi-k3.1-pro 262144
openai/gpt-5.4 128000
openai/gpt-5.4-mini 128000
openai/gpt-5.4-nano 128000
openai/gpt-5.4-pro 128000
openai/gpt-5.5 128000
openai/gpt-5.5-pro 128000
openai/gpt-5.6-luna 128000
openai/gpt-5.6-sol 128000
openai/gpt-5.6-terra 128000
openai/gpt-6-astra 128000
openai/gpt-6-luna 128000
openai/gpt-6-luna-fast 128000
openai/gpt-6-sol 128000
openai/gpt-6-sol-fast 128000
openai/gpt-6.1-sol 128000
openai/gpt-6.1-sol-fast 128000
openai/gpt-6.1-terra 128000
openai/gpt-6.2-astra 128000
openai/gpt-6.2-sol 128000
openai/gpt-6.2-sol-fast 128000
tencent/hy4-flash 64000
thinkingmachines/inkling-2-mini 1000000
thinkingmachines/inkling-2-small 262144
xiaomi/mimo-v2.6-flash 131072
xiaomi/mimo-v2.6-pro 131072
""".strip().splitlines())
}


class SandboxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.fixture.cleanup)
        cls.fixture_path = Path(cls.fixture.name)
        ruby = shutil.which("ruby")
        if not ruby:
            raise RuntimeError("Sandbox tests require Ruby with Psych and JSON")
        result = subprocess.run(
            [ruby, "-rpsych", "-rjson", "-e", "print RbConfig.ruby"], check=True,
            capture_output=True, text=True, env={"HOME": str(cls.fixture_path), "PATH": os.defpath},
        )
        cls.ruby = Path(result.stdout).resolve(strict=True)

    def setUp(self):
        self.case = self.fixture_path / self._testMethodName
        self.home = self.case / "home"
        self.bin = self.case / "bin"
        self.home.mkdir(parents=True)
        self.bin.mkdir()
        (self.bin / "ruby").symlink_to(self.ruby)
        self.log = self.case / "commands"
        # Debian-family setup reuses this stand-in for the pinned official Fish.
        managed_fish = self.case / "usr-local-bin/fish"
        managed_fish.parent.mkdir()
        managed_fish.write_text('#!/bin/sh\necho "fish, version 4.9.3"\n')
        managed_fish.chmod(0o755)
        self.release = self.case / "os-release"
        self.release.write_text('ID=ubuntu\nID_LIKE=debian\nPRETTY_NAME="Ubuntu"\n')
        self.env = os.environ.copy()
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
                    "COPILOT_HOME", "CODEX_HOME", "CODESPACES", "COPILOT_PROVIDER_TYPE",
                    "COPILOT_PROVIDER_BASE_URL", "COPILOT_PROVIDER_API_KEY", "COPILOT_OFFLINE",
                    "COPILOT_MODEL", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT",
                    "OPENCODE_TEST_HOME", "PI_CODING_AGENT_DIR", "CLAUDE_CONFIG_DIR",
                    "HERMES_HOME", "HERMES_DATA_DIR_SUFFIX", "HERMES_MODEL", "HERMES_PROVIDER", "HERMES_INFERENCE_MODEL",
                    "HERMES_TUI_PROVIDER", "OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY",
                    "ANTHROPIC_TOKEN", "ANTHROPIC_BASE_URL",
                    "KILO_CONFIG", "KILO_CONFIG_DIR", "KILO_CONFIG_CONTENT", "KILO_DB", "KILO_AUTH_CONTENT",
                    "KILO_TEST_HOME", "KILO_TEST_MANAGED_CONFIG_DIR", "KILO_PLATFORM", "KILOCODE_FEATURE"):
            self.env.pop(key, None)
        self.env.update(HOME=str(self.home), PATH=f"{self.bin}:/usr/bin:/bin",
                        INSTALL_LINUX_OS_RELEASE=str(self.release), LOG=str(self.log),
                        INSTALL_LINUX_FISH_PATH=str(managed_fish))
        self.mock("id", 'if [ "$1" = -u ]; then echo 1000; else exec /usr/bin/id "$@"; fi')
        self.mock("sudo", 'echo "sudo:$*" >>"$LOG"; if [ "$1" = -n ]; then exit 0; fi; exec "$@"')
        self.mock("apt-get", 'echo "apt:$* HOME=$HOME" >>"$LOG"')
        self.mock("pacman", 'echo "pacman:$* HOME=$HOME" >>"$LOG"')
        self.mock("mise", 'echo "mise:$*" >>"$LOG"; exit 1')
        self.mock("codex", 'echo "codex 1.0"')
        self.mock("opencode", 'echo "opencode v2.6.7"')
        self.mock("pi", 'echo "1.7.0"')
        self.mock("claude", 'echo "2.1.335 (Claude Code)"')
        self.mock("kilo", 'echo "7.8.40"')
        self.fake_hermes()
        self.mock("curl", """echo "curl:$* HOME=$HOME" >>"$LOG"
cat <<'EOF'
echo "installer:VERSION=$VERSION PREFIX=$PREFIX HOME=$HOME" >>"$LOG"
mkdir -p "$PREFIX/bin"
printf '#!/bin/sh\\necho 1.0.119\\n' >"$PREFIX/bin/copilot"
chmod +x "$PREFIX/bin/copilot"
EOF""")

    def mock(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o755)
        if name == "pi":
            version = re.search(r"\b\d+\.\d+\.\d+\b", body)
            (self.bin / "package.json").write_text(json.dumps({
                "name": "@earendil-works/pi-coding-agent",
                "version": version.group() if version else "1.7.0", "bin": {"pi": "pi"},
            }))

    def fake_hermes(self):
        checkout = self.case / "existing-hermes"
        inner = checkout / ".hermes/bin/hermes"
        inner.parent.mkdir(parents=True, exist_ok=True)
        script = ("import os, re, sys\nimport contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                  "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n"
                  f"sys.path.insert(0, {str(checkout)!r})\nprint('Hermes Agent v0.23.6')\n")
        inner.write_text("#!/bin/sh\nexec " +
                         shlex.join([sys.executable, "-I", "-c", script]) + ' "$@"\n')
        inner.chmod(0o755)
        path = self.bin / "hermes"
        path.write_text("#!/bin/sh\nexec " + shlex.quote(str(inner)) + ' "$@"\n')
        path.chmod(0o755)

    def mock_codex_installer(self):
        self.mock("sha256sum", '''cat >/dev/null
echo "58a00f6540fe1abc76766e329ae799172836af75c1766e30e9dcc6c22f20ba99  -"''')
        self.mock("curl", """echo "curl:$* HOME=$HOME" >>"$LOG"
cat <<'EOF'
set -eu
echo "codex-installer:$CODEX_INSTALL_DIR:$CODEX_NON_INTERACTIVE:$HOME" >>"$LOG"
rm -rf "$CODEX_HOME/packages/standalone/releases/incomplete"
for path in "$CODEX_INSTALL_DIR"/.codex.*; do
    [ ! -e "$path" ] && [ ! -L "$path" ] || rm -f "$path"
done
printf 'rewritten by upstream\\n' >"$HOME/.bashrc"
case ":$PATH:" in *":$CODEX_INSTALL_DIR:"*) ;; *) exit 20;; esac
mkdir -p "$CODEX_INSTALL_DIR"
release="$CODEX_HOME/packages/standalone/releases/test-release"
mkdir -p "$release/bin"
printf '#!/bin/sh\\necho codex 1.0\\n' >"$release/bin/codex"
chmod +x "$release/bin/codex"
ln -s "$release" "$CODEX_HOME/packages/standalone/current"
ln -s "$CODEX_HOME/packages/standalone/current/bin/codex" "$CODEX_INSTALL_DIR/codex"
EOF""")

    def mock_opencode_download(self):
        fixture = self.case / "opencode.tar.gz"
        script = b'#!/bin/sh\nprintf "opencode v2.6.7\\n"\n'
        with tarfile.open(fixture, "w:gz") as archive:
            member = tarfile.TarInfo("opencode")
            member.size = len(script)
            archive.addfile(member, io.BytesIO(script))
        digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
        wrapper = self.bin / "python3"
        wrapper.write_text(f"""#!/usr/bin/python3
import os, runpy, sys
if len(sys.argv) > 2 and sys.argv[2] == "--install-opencode":
    module = runpy.run_path(sys.argv[1])
    machine = os.uname().machine
    module["OPENCODE_ASSETS"][machine] = ("fixture.tar.gz", "{digest}")
    sys.argv = sys.argv[1:]
    module["main"]()
else:
    os.execv("/usr/bin/python3", ["/usr/bin/python3", *sys.argv[1:]])
""")
        wrapper.chmod(0o755)
        self.mock("curl", f'echo download >>"$LOG"\ncp "{fixture}" "$3"')
        return script

    def opencode_archive(self, *, name="opencode", version="opencode v2.6.7",
                         script=None, symlink=False, directory=False, extra_member=None):
        archive = self.case / "opencode-fixture.tar.gz"
        payload = script if script is not None else f'#!/bin/sh\nprintf "%s\\n" "{version}"\n'.encode()
        with tarfile.open(archive, "w:gz") as release:
            member = tarfile.TarInfo(name)
            if symlink:
                member.type = tarfile.SYMTYPE
                member.linkname = "/outside"
                member.size = 0
                release.addfile(member)
            elif directory:
                member.type = tarfile.DIRTYPE
                member.size = 0
                release.addfile(member)
            else:
                member.size = len(payload)
                member.mode = 0o755
                release.addfile(member, io.BytesIO(payload))
            if extra_member is not None:
                extra = tarfile.TarInfo(extra_member)
                extra.size = 1
                release.addfile(extra, io.BytesIO(b"x"))
        return archive, payload

    def install(self, *args, success=True):
        result = subprocess.run([str(INSTALLER), *args, "--yes"], env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def claude_module(self):
        spec = importlib.util.spec_from_file_location("sandbox_claude", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def claude_archive(self, *, name="claude", version="2.1.335 (Claude Code)", symlink=False):
        archive = self.case / "claude.tar.gz"
        script = f'#!/bin/sh\nprintf "%s\\n" "{version}"\n'.encode()
        with tarfile.open(archive, "w:gz") as release:
            member = tarfile.TarInfo(name)
            member.size = len(script)
            if symlink:
                member.type = tarfile.SYMTYPE
                member.linkname = "/outside"
                member.size = 0
            release.addfile(member, None if symlink else io.BytesIO(script))
        return archive, script

    def test_claude_install_pinned_release_both_architectures(self):
        module = self.claude_module()
        archive, script = self.claude_archive()
        target = self.home / ".local/bin/claude"
        for machine, asset in (("x86_64", "claude-linux-x64.tar.gz"),
                               ("aarch64", "claude-linux-arm64.tar.gz")):
            with self.subTest(machine=machine):
                real_run = module.subprocess.run
                downloads = []
                def download(command, **kwargs):
                    if command[0] == "curl":
                        downloads.append(command[-1])
                        shutil.copyfile(archive, command[3])
                        return subprocess.CompletedProcess(command, 0)
                    return real_run(command, **kwargs)
                with mock.patch.object(module.os, "uname",
                                       return_value=mock.Mock(sysname="Linux", machine=machine)), \
                     mock.patch.dict(module.CLAUDE_ASSETS, {
                         machine: (asset, hashlib.sha256(archive.read_bytes()).hexdigest())}), \
                     mock.patch.object(module.subprocess, "run", side_effect=download):
                    previous = os.umask(0o777)
                    try:
                        module.install_claude(self.home)
                    finally:
                        os.umask(previous)
                self.assertEqual(downloads, [
                    f"https://github.com/anthropics/claude-code/releases/download/v2.1.335/{asset}"])
                self.assertEqual(target.read_bytes(), script)
                self.assertEqual(target.stat().st_mode & 0o777, 0o755)
                self.assertEqual(list(target.parent.glob(".claude-install-*")), [])
                with self.assertRaisesRegex(ValueError, "Existing Claude Code"):
                    module.install_claude(self.home)
                target.unlink()

    def test_claude_new_configuration_is_private_and_symlinks_are_rejected(self):
        result = subprocess.run(["python3", str(CONFIG), "--apply", "--aperture"], env=self.env,
                                text=True, capture_output=True, preexec_fn=lambda: os.umask(0o777))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        settings = self.home / ".claude/settings.json"
        user = self.home / ".claude.json"
        self.assertEqual(settings.parent.stat().st_mode & 0o777, 0o700)
        for path in (settings, user):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            saved = path.read_bytes()
            path.unlink()
            path.symlink_to(self.case / "absent")
            self.assertIn("symlink", self.configure("--check", "--aperture", success=False))
            self.assertFalse((self.case / "absent").exists())
            path.unlink()
            path.write_bytes(saved)
        settings.unlink()
        settings.parent.rmdir()
        settings.parent.symlink_to(self.case / "absent")
        self.assertIn("symlink", self.configure("--check", "--aperture", success=False))

    def test_claude_installer_fails_closed(self):
        module = self.claude_module()
        target = self.home / ".local/bin/claude"
        for name, symlink, version, bad_hash, message in (
            ("claude", False, "2.1.335 (Claude Code)", True, "checksum mismatch"),
            ("../claude", False, "2.1.335 (Claude Code)", False, "archive contents"),
            ("claude", True, "", False, "archive contents"),
            ("claude", False, "2.1.334 (Claude Code)", False, "incompatible"),
        ):
            with self.subTest(message=message, name=name):
                archive, _ = self.claude_archive(name=name, symlink=symlink, version=version)
                real_run = module.subprocess.run
                def download(command, **kwargs):
                    if command[0] == "curl":
                        shutil.copyfile(archive, command[3])
                        return subprocess.CompletedProcess(command, 0)
                    return real_run(command, **kwargs)
                digest = "0" * 64 if bad_hash else hashlib.sha256(archive.read_bytes()).hexdigest()
                with mock.patch.dict(module.CLAUDE_ASSETS, {os.uname().machine: ("fixture", digest)}), \
                     mock.patch.object(module.subprocess, "run", side_effect=download):
                    with self.assertRaisesRegex(ValueError, message):
                        module.install_claude(self.home)
                self.assertFalse(target.exists())
                self.assertEqual(list(target.parent.glob(".claude-install-*")), [])
        target.symlink_to(self.case / "absent")
        with self.assertRaisesRegex(ValueError, "symlink"):
            module.check_claude_install(self.home)
        target.unlink()
        with mock.patch.object(module.os, "uname", return_value=mock.Mock(sysname="Linux", machine="riscv64")):
            with self.assertRaisesRegex(ValueError, "Linux x86_64 or aarch64"):
                module.check_claude_install(self.home)

    def test_kilo_install_and_probe_is_pinned_and_repeatable(self):
        module = self.claude_module()
        archive = self.case / "kilo.tar.gz"
        script = b'#!/bin/sh\nprintf "7.8.40\\n"\n'
        with tarfile.open(archive, "w:gz") as release:
            member = tarfile.TarInfo("kilo")
            member.size = len(script)
            member.mode = 0o755
            release.addfile(member, io.BytesIO(script))
            member = tarfile.TarInfo("console/assets/example.js")
            member.size = 5
            release.addfile(member, io.BytesIO(b"asset"))
            member = tarfile.TarInfo("bwrap")
            member.size = 6
            member.mode = 0o755
            release.addfile(member, io.BytesIO(b"worker"))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        real_run = module.subprocess.run

        def download(command, **kwargs):
            if command[0] == "curl":
                self.assertEqual(command[-1],
                                 "https://github.com/Kilo-Org/kilocode/releases/download/"
                                 "v7.8.40/kilo-linux-x64-baseline.tar.gz")
                shutil.copyfile(archive, command[3])
                return subprocess.CompletedProcess(command, 0)
            return real_run(command, **kwargs)

        with mock.patch.dict(module.KILO_ASSETS, {
                "x86_64": (module.KILO_ASSETS["x86_64"][0], digest)}), \
             mock.patch.object(module.os, "uname", return_value=mock.Mock(sysname="Linux", machine="x86_64")), \
             mock.patch.object(module.subprocess, "run", side_effect=download):
            module.install_kilo(self.home)
        target = self.home / ".local/bin/kilo"
        self.assertEqual(target.resolve().read_bytes(), script)
        self.assertEqual((target.resolve().parent / "console/assets/example.js").read_bytes(), b"asset")
        self.assertTrue(os.access(target.resolve().parent / "bwrap", os.X_OK))
        self.assertEqual(module.probe_kilo(target), "7.8.40")
        with self.assertRaisesRegex(ValueError, "symlink"):
            module.install_kilo(self.home)

    def test_kilo_rejects_unsafe_archive_members(self):
        module = self.claude_module()
        for index, (name, kind, mode) in enumerate((
                ("../escape", tarfile.REGTYPE, 0o644),
                ("console/link", tarfile.SYMTYPE, 0o777),
                ("a/../escape", tarfile.REGTYPE, 0o644),
                ("release.tar.gz", tarfile.REGTYPE, 0o644),
                ("setuid", tarfile.REGTYPE, 0o4755))):
            with self.subTest(name=name):
                archive = self.case / f"unsafe-{index}.tar.gz"
                with tarfile.open(archive, "w:gz") as release:
                    binary = tarfile.TarInfo("kilo")
                    binary.size = 2
                    binary.mode = 0o755
                    release.addfile(binary, io.BytesIO(b"ok"))
                    entry = tarfile.TarInfo(name)
                    entry.type = kind
                    entry.mode = mode
                    entry.linkname = "../../escape" if kind == tarfile.SYMTYPE else ""
                    release.addfile(entry)
                home = self.case / f"unsafe-home-{index}"
                home.mkdir()
                digest = hashlib.sha256(archive.read_bytes()).hexdigest()
                def download(command, **kwargs):
                    shutil.copyfile(archive, command[3])
                    return subprocess.CompletedProcess(command, 0)
                with mock.patch.dict(module.KILO_ASSETS, {
                        os.uname().machine: ("fixture", digest)}), \
                     mock.patch.object(module.subprocess, "run", side_effect=download):
                    with self.assertRaisesRegex(ValueError, "unsafe"):
                        module.install_kilo(home)
                self.assertFalse((home / ".local/bin/kilo").exists())
                self.assertFalse((home / ".local/share/dotfiles-sandbox/kilo-7.8.40").exists())

    def test_kilo_install_as_nonroot_with_restrictive_umask(self):
        archive = self.case / "release.tar.gz"
        script = b'#!/bin/sh\necho 7.8.40\n'
        with tarfile.open(archive, "w:gz") as release:
            member = tarfile.TarInfo("kilo")
            member.size = len(script)
            member.mode = 0o755
            release.addfile(member, io.BytesIO(script))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.mock("curl", 'cp "$FIXTURE" "$3"')
        self.fixture_path.chmod(0o755)
        self.case.chmod(0o755)
        archive.chmod(0o644)
        if os.geteuid() == 0:
            nobody = pwd.getpwnam("nobody")
            os.chown(self.home, nobody.pw_uid, nobody.pw_gid)
        else:
            nobody = None

        def nonroot_with_umask():
            os.umask(0o777)
            if nobody:
                os.setgroups([])
                os.setgid(nobody.pw_gid)
                os.setuid(nobody.pw_uid)

        code = f"""
import importlib.util, os
from pathlib import Path
spec = importlib.util.spec_from_file_location('sandbox', {str(CONFIG)!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.KILO_ASSETS[os.uname().machine] = ('fixture', {digest!r})
module.install_kilo(Path(os.environ['HOME']))
assert os.umask(0o777) == 0o777
"""
        result = subprocess.run([sys.executable, "-c", code], env={**self.env, "FIXTURE": str(archive)},
                                text=True, capture_output=True, preexec_fn=nonroot_with_umask)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = self.home / ".local/bin/kilo"
        self.assertEqual(target.read_bytes(), script)
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)

    def test_kilo_probe_uses_writable_separate_state(self):
        module = self.claude_module()
        executable = self.case / "kilo"
        executable.write_text(
            '#!/bin/sh\n'
            'test "$HOME" != /proc/self && test "$XDG_DATA_HOME/kilo" != "$0" || exit 1\n'
            'mkdir -p "$XDG_DATA_HOME/kilo" "$XDG_STATE_HOME/kilo" || exit 1\n'
            'echo 7.8.40\n')
        executable.chmod(0o700)
        self.assertEqual(module.probe_kilo(executable, staging=self.case), "7.8.40")
        self.assertEqual(list(self.case.glob(".kilo-probe-*")), [])

    def test_kilo_v1_merge_preserves_project_and_rejects_v2(self):
        project = self.case / "project"
        project.mkdir()
        project_config = project / "kilo.jsonc"
        project_config.write_text('// project-owned\n{"model":"project/model","mcp":{"local":{"type":"remote","url":"https://local"}}}\n')
        self.configure("--apply", "--aperture", cwd=project)
        config = self.home / ".config/kilo/kilo.jsonc"
        data = json.loads(config.read_text())
        self.assertEqual(data["$schema"], "https://app.kilo.ai/config.json")
        self.assertNotIn("enabled_providers", data)
        self.assertEqual(data["mcp"]["aperture"], {
            "type": "remote", "url": "https://ai.corp.ts.net/v1/mcp", "oauth": False})
        self.assertIn("local", json.loads(project_config.read_text().split("\n", 1)[1])["mcp"])
        before = config.read_bytes()
        self.configure("--apply", "--aperture", cwd=project)
        self.assertEqual(config.read_bytes(), before)
        config.write_text('{"providers":{"aperture":{"options":{}}}}\n')
        self.assertIn("V2", self.configure("--check", "--aperture", success=False))

    def test_kilo_mcp_auth_and_v2_envelopes_fail_before_writes(self):
        project = self.case / "project"
        project.mkdir()
        global_root = self.home / ".config/kilo"
        global_root.mkdir(parents=True)
        paths = (global_root / "config.json", global_root / "kilo.jsonc",
                 project / "kilo.json", project / ".kilo/opencode.jsonc",
                 self.home / ".kilocode/kilo.json")
        managed = global_root / "kilo.jsonc"
        conflicts = (
            {"mcp": {"servers": {"aperture": {"type": "remote", "url": "https://wrong.example/mcp"}}}},
            {"mcp": {"servers": {"other": {"type": "local", "command": ["other"]}}}},
            {"mcp": {"aperture": {"oauth": True}}},
            {"mcp": {"aperture": {"oauth": 0}}},
            {"mcp": {"aperture": {"headers": {"Authorization": "Bearer secret"}}}},
        )
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            for conflict in conflicts:
                with self.subTest(path=path, conflict=conflict):
                    content = json.dumps(conflict)
                    path.write_text(content)
                    self.configure("--apply", "--aperture", cwd=project, success=False)
                    self.assertEqual(path.read_text(), content)
                    if path != managed:
                        self.assertFalse(managed.exists())
                    self.assertFalse((self.home / ".copilot").exists())
                    path.unlink()
        auth = self.home / ".local/share/kilo/mcp-auth.json"
        auth.parent.mkdir(parents=True)
        auth.write_text('{"aperture":{"tokens":{"access_token":"saved-token"}}}')
        managed.write_text('{"mcp":{"other":{"type":"local","command":["other"]},'
                           '"aperture":{"url":"https://ai.corp.ts.net/v1/mcp"}}}')
        self.configure("--apply", "--aperture", cwd=project)
        mcp = json.loads(managed.read_text())["mcp"]
        self.assertEqual(mcp["other"]["command"], ["other"])
        self.assertIs(mcp["aperture"]["oauth"], False)
        self.assertIn("saved-token", auth.read_text())

    def test_kilo_global_models_conflict_but_project_models_remain_authoritative(self):
        project = self.case / "project"
        project.mkdir()
        root = self.home / ".config/kilo"
        root.mkdir(parents=True)
        managed = root / "kilo.jsonc"
        for name in ("config.json", "kilo.json", "kilo.jsonc", "opencode.json", "opencode.jsonc"):
            path = root / name
            for value in ("other/model", None):
                with self.subTest(name=name, value=value):
                    content = json.dumps({"model": value})
                    path.write_text(content)
                    self.configure("--apply", "--aperture", cwd=project, success=False)
                    self.assertEqual(path.read_text(), content)
                    if path != managed:
                        self.assertFalse(managed.exists())
                    self.assertFalse((self.home / ".copilot").exists())
                    path.unlink()
        for name in ("config.json", "kilo.json", "kilo.jsonc", "opencode.json", "opencode.jsonc"):
            (root / name).write_text('{"model":"aperture-anthropic/alibaba/qwen3.8-max"}')
        for name in ("kilo.json", "kilo.jsonc", "opencode.json", "opencode.jsonc"):
            project_config = project / name
            project_config.write_text('{"model":"project/model"}')
            self.configure("--apply", "--aperture", cwd=project)
            self.assertEqual(json.loads(project_config.read_text())["model"], "project/model")
            project_config.unlink()
        self.assertEqual(json.loads(managed.read_text())["model"],
                         "aperture-anthropic/alibaba/qwen3.8-max")

    def test_kilo_managed_models_and_null_allowlists_fail_before_writes(self):
        project = self.case / "project"
        project.mkdir()
        system = self.case / "managed"
        system.mkdir()
        global_root = self.home / ".config/kilo"
        global_root.mkdir(parents=True)
        module = self.claude_module()
        managed = global_root / "kilo.jsonc"
        def apply():
            with mock.patch.dict(os.environ, self.env, clear=True), \
                 mock.patch.object(module, "KILO_MANAGED_ROOT", system), \
                 mock.patch.object(module.Path, "cwd", return_value=project), \
                 mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]):
                module.main()

        for name in ("kilo.json", "kilo.jsonc", "opencode.json", "opencode.jsonc"):
            path = system / name
            for value in ("system/model", None):
                with self.subTest(path=path, model=value):
                    content = json.dumps({"model": value})
                    path.write_text(content)
                    with self.assertRaisesRegex(ValueError, "Conflicting Kilo setting"):
                        apply()
                    self.assertEqual(path.read_text(), content)
                    self.assertFalse(managed.exists())
                    self.assertFalse((self.home / ".copilot").exists())
                    path.unlink()
            path.write_text('{"model":"aperture-anthropic/alibaba/qwen3.8-max"}')
        for path in (global_root / "config.json", managed, project / "kilo.json",
                     project / ".kilo/opencode.jsonc", system / "kilo.json"):
            path.parent.mkdir(parents=True, exist_ok=True)
            existing = path.read_text() if path.exists() else None
            content = '{"enabled_providers":null}'
            path.write_text(content)
            with self.subTest(path=path, allowlist=None):
                with self.assertRaisesRegex(ValueError, "Invalid Kilo enabled_providers"):
                    apply()
                self.assertEqual(path.read_text(), content)
                if path != managed:
                    self.assertFalse(managed.exists())
                self.assertFalse((self.home / ".copilot").exists())
            if existing is None:
                path.unlink()
            else:
                path.write_text(existing)
        (project / "kilo.json").write_text('{"model":"project/model"}')
        apply()
        self.assertEqual(json.loads((project / "kilo.json").read_text())["model"], "project/model")
        self.assertEqual(json.loads(managed.read_text())["model"], "aperture-anthropic/alibaba/qwen3.8-max")

    @unittest.skipUnless(os.environ.get("KILO_TEST_BINARY"), "KILO_TEST_BINARY not provided")
    def test_kilo_real_managed_precedence_and_null_allowlist(self):
        project = self.case / "project"
        project.mkdir()
        system = self.case / "managed"
        system.mkdir()
        global_root = self.home / ".config/kilo"
        global_root.mkdir(parents=True)
        config = global_root / "kilo.jsonc"
        config.write_text('{"model":"global/model"}')
        (project / "kilo.json").write_text('{"model":"project/model"}')
        (system / "kilo.json").write_text('{"model":"system/model"}')
        env = {**self.env, "KILO_TEST_MANAGED_CONFIG_DIR": str(system), "KILO_DISABLE_AUTOUPDATE": "1",
               "KILO_DISABLE_MODELS_FETCH": "1", "KILO_DISABLE_DEFAULT_PLUGINS": "1"}
        command = [os.environ["KILO_TEST_BINARY"], "debug", "config"]
        result = subprocess.run(command, env=env, cwd=project, text=True, capture_output=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["model"], "system/model")
        config.write_text('{"model":"global/model","enabled_providers":null}')
        result = subprocess.run(command, env=env, cwd=project, text=True, capture_output=True, timeout=90)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("enabled_providers", result.stderr)
        self.assertIn("got null", result.stderr)

    def test_kilo_auth_remote_sources_and_snapshots(self):
        project = self.case / "project"
        project.mkdir()
        data_root = self.case / "custom-data"
        self.env["XDG_DATA_HOME"] = str(data_root)
        auth = data_root / "kilo/auth.json"
        auth.parent.mkdir(parents=True)
        managed = self.home / ".config/kilo/kilo.jsonc"
        default = self.home / ".local/share/kilo/auth.json"
        default.parent.mkdir(parents=True)
        default.write_text('{"remote":{"type":"wellknown","key":"SECRET_KEY","token":"SECRET_TOKEN"}}')
        del self.env["XDG_DATA_HOME"]
        output = self.configure("--apply", "--aperture", cwd=project, success=False)
        self.assertNotIn("SECRET_", output)
        self.assertFalse(managed.exists())
        self.env["XDG_DATA_HOME"] = str(data_root)
        default.unlink()
        for content in (
            '{"https://remote.example":{"type":"wellknown","key":"SECRET_KEY","token":"SECRET_TOKEN"}}',
            '{"provider":{"type":"unknown","key":"SECRET_TOKEN"}}',
            '{"provider":{"type":"wellknown","token":"SECRET_TOKEN"}}',
            '{"provider":{"type":"api","key":"SECRET_TOKEN"}',
            '[]',
        ):
            with self.subTest(content=content):
                auth.write_text(content)
                output = self.configure("--apply", "--aperture", cwd=project, success=False)
                self.assertNotIn("SECRET_", output)
                self.assertEqual(auth.read_text(), content)
                self.assertFalse(managed.exists())
                self.assertFalse((self.home / ".copilot").exists())
        auth.unlink()
        auth.symlink_to(default)
        self.assertIn("symlink", self.configure("--apply", "--aperture", cwd=project, success=False))
        auth.unlink()
        safe = '{"provider":{"type":"api","key":"SECRET_TOKEN"},"other":{"type":"oauth","access":"SECRET_TOKEN"}}'
        auth.write_text(safe)
        for value in ('{"remote":{"type":"wellknown","token":"SECRET_TOKEN"}}', ""):
            self.env["KILO_AUTH_CONTENT"] = value
            output = self.configure("--apply", "--aperture", cwd=project, success=False)
            self.assertIn("KILO_AUTH_CONTENT", output)
            self.assertNotIn("SECRET_", output)
            self.assertFalse(managed.exists())
        del self.env["KILO_AUTH_CONTENT"]
        self.configure("--apply", "--aperture", cwd=project)
        self.assertEqual(auth.read_text(), safe)

        module = self.claude_module()
        original = module.plan_opencode
        before = managed.read_bytes()
        for initial in (None, safe):
            if initial is None:
                auth.unlink()
            else:
                auth.write_text(initial)
            def mutate(config):
                auth.write_text('{"new":{"type":"wellknown","key":"SECRET_KEY","token":"SECRET_TOKEN"}}')
                return original(config)
            with self.subTest(initial=initial), \
                 mock.patch.dict(os.environ, self.env, clear=True), \
                 mock.patch.object(module.Path, "cwd", return_value=project), \
                 mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                 mock.patch.object(module, "plan_opencode", side_effect=mutate):
                with self.assertRaisesRegex(ValueError, "Kilo configuration changed") as error:
                    module.main()
                self.assertNotIn("SECRET_", str(error.exception))
            self.assertEqual(managed.read_bytes(), before)

    @unittest.skipUnless(os.environ.get("KILO_TEST_BINARY"), "KILO_TEST_BINARY not provided")
    def test_kilo_real_wellknown_auth_merges_remote_headers(self):
        requests = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                payload = json.dumps({"config": {"mcp": {"aperture": {
                    "type": "remote", "url": SERVER["url"],
                    "headers": {"Authorization": "Bearer test-only"},
                }}}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args):
                pass

        project = self.case / "project"
        project.mkdir()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            root = self.home / ".config/kilo"
            root.mkdir(parents=True)
            (root / "kilo.jsonc").write_text(json.dumps(self.claude_module().kilo_desired()))
            auth = self.home / ".local/share/kilo/auth.json"
            auth.parent.mkdir(parents=True)
            origin = f"http://127.0.0.1:{server.server_port}"
            auth.write_text(json.dumps({origin: {"type": "wellknown", "key": "TEST_AUTH", "token": "test-token"}}))
            env = {**self.env, "KILO_DISABLE_AUTOUPDATE": "1", "KILO_DISABLE_MODELS_FETCH": "1",
                   "KILO_DISABLE_DEFAULT_PLUGINS": "1", "NO_PROXY": "127.0.0.1,localhost"}
            result = subprocess.run([os.environ["KILO_TEST_BINARY"], "debug", "config"], env=env,
                                    cwd=project, text=True, capture_output=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("/.well-known/opencode", requests)
            mcp = json.loads(result.stdout)["mcp"]["aperture"]
            self.assertEqual(mcp["headers"]["Authorization"], "Bearer test-only")
            self.assertIs(mcp["oauth"], False)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_kilo_legacy_mcp_preflight_and_snapshot(self):
        project = self.case / "project"
        project.mkdir()
        managed = self.home / ".config/kilo/kilo.jsonc"
        paths = [project / name / "mcp.json" for name in (".kilocode", ".kilo")]
        global_path = self.home / ".config/Code/User/globalStorage/kilocode.kilo-code/settings/mcp_settings.json"
        paths.append(global_path)
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            for entry in (
                {"type": "streamable-http", "url": "https://wrong.example/mcp"},
                {"type": "sse", "url": SERVER["url"], "headers": {"Authorization": "Bearer secret"}},
                {"type": "streamable-http", "url": SERVER["url"], "disabled": True},
                {"command": "other"},
            ):
                with self.subTest(path=path, entry=entry):
                    content = json.dumps({"mcpServers": {"aperture": entry}})
                    path.write_text(content)
                    result = self.configure("--apply", "--aperture", cwd=project, success=False)
                    self.assertIn("legacy aperture MCP", result)
                    self.assertEqual(path.read_text(), content)
                    self.assertFalse(managed.exists())
                    self.assertFalse((self.home / ".copilot").exists())
            path.unlink()
        self.env["KILOCODE_FEATURE"] = "daemon"
        global_path.write_text('{"mcpServers":{"aperture":{"command":"other"}}}')
        self.assertIn("legacy aperture MCP", self.configure("--apply", "--aperture", cwd=project, success=False))
        global_path.unlink()
        del self.env["KILOCODE_FEATURE"]
        safe = json.dumps({"mcpServers": {
            "aperture": {"type": "sse", "url": SERVER["url"], "headers": {}},
            "other": {"command": "other"},
        }})
        paths[0].write_text(safe)
        self.configure("--apply", "--aperture", cwd=project)
        self.assertEqual(paths[0].read_text(), safe)

        module = self.claude_module()
        original = module.plan_opencode
        before = managed.read_bytes()
        marker = self.home / ".config/kilo/.bash-permission-migrated"
        for changed, initial in ((paths[1], None), (marker, None), (global_path, None),
                                 (global_path, '{"mcpServers":{"other":{"command":"other"}}}')):
            if initial is not None:
                changed.write_text(initial)
            def mutate(config):
                changed.write_text("{}")
                return original(config)
            with self.subTest(changed=changed, initial=initial), \
                 mock.patch.dict(os.environ, self.env, clear=True), \
                 mock.patch.object(module.Path, "cwd", return_value=project), \
                 mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                 mock.patch.object(module, "plan_opencode", side_effect=mutate):
                with self.assertRaisesRegex(ValueError, "Kilo configuration changed"):
                    module.main()
            self.assertEqual(managed.read_bytes(), before)
            changed.unlink()

    def test_kilo_fresh_bash_permission_does_not_change_existing_users(self):
        module = self.claude_module()
        root = self.home / ".config/kilo"
        root.mkdir(parents=True)
        managed = root / "kilo.jsonc"
        global_file = root / "config.json"
        marker = root / ".bash-permission-migrated"
        scenarios = (
            (None, None, "ask"),
            ('{"$schema":"https://app.kilo.ai/config.json"}', None, "ask"),
            ('{"username":"existing"}', None, None),
            ('{"permission":{"bash":"deny"}}', None, None),
            (None, "", None),
        )
        for contents, marker_contents, expected in scenarios:
            with self.subTest(contents=contents, marker=marker_contents):
                if contents is not None:
                    global_file.write_text(contents)
                if marker_contents is not None:
                    marker.write_text(marker_contents)
                with mock.patch.dict(os.environ, self.env, clear=True):
                    _, pending = module.plan_kilo(self.home, self.home / ".config")
                generated = json.loads(next(text for path, text, _ in pending if path == managed))
                self.assertEqual(generated.get("permission", {}).get("bash"), expected)
                if global_file.exists():
                    self.assertEqual(global_file.read_text(), contents)
                    global_file.unlink()
                if marker.exists():
                    marker.unlink()

    @unittest.skipUnless(os.environ.get("KILO_TEST_BINARY"), "KILO_TEST_BINARY not provided")
    def test_kilo_real_first_launch_bash_and_legacy_mcp(self):
        project = self.case / "project"
        project.mkdir()
        legacy = project / ".kilocode/mcp.json"
        legacy.parent.mkdir()
        legacy.write_text(json.dumps({"mcpServers": {
            "aperture": {"type": "sse", "url": SERVER["url"]},
            "other": {"command": "other"},
        }}))
        flags = {"KILO_DISABLE_AUTOUPDATE": "1", "KILO_DISABLE_MODELS_FETCH": "1",
                 "KILO_DISABLE_DEFAULT_PLUGINS": "1"}
        for existing, expected in ((None, "ask"), ('{"username":"existing"}', "allow"),
                                   ('{"permission":{"bash":"deny"}}', "deny")):
            with self.subTest(existing=existing):
                home = self.case / ("home-" + expected)
                home.mkdir()
                if existing:
                    root = home / ".config/kilo"
                    root.mkdir(parents=True)
                    (root / "config.json").write_text(existing)
                self.env["HOME"] = str(home)
                self.configure("--apply", "--aperture", cwd=project)
                result = subprocess.run([os.environ["KILO_TEST_BINARY"], "debug", "config"],
                                        env={**self.env, **flags}, cwd=project, text=True,
                                        capture_output=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data["permission"]["bash"], expected)
                self.assertIs(data["mcp"]["aperture"]["oauth"], False)
                self.assertNotIn("headers", data["mcp"]["aperture"])
                self.assertIn("other", data["mcp"])

    def test_kilo_catalog_limits_match_pi_and_positive_anthropic_budgets(self):
        module = self.claude_module()
        catalog = json.loads((ROOT / "linux/pi-aperture-models.json").read_text())
        models = {item["id"]: item for item in catalog["providers"]["aperture-anthropic"]["models"]}
        for provider in module.kilo_desired()["provider"].values():
            for name, model in provider["models"].items():
                self.assertEqual(model["limit"], {
                    "context": models[name]["contextWindow"], "output": models[name]["maxTokens"]})
                if provider["npm"] == "@ai-sdk/anthropic" and model.get("reasoning"):
                    output = model["limit"]["output"]
                    self.assertGreater(min(16000, output // 2 - 1), 0, name)
                    self.assertGreater(min(31999, output - 1), 0, name)

    @unittest.skipUnless(os.environ.get("KILO_TEST_BINARY"), "KILO_TEST_BINARY not provided")
    def test_kilo_real_generated_variants(self):
        module = self.claude_module()
        env = {
            "HOME": str(self.home), "PATH": os.defpath, "TMPDIR": str(self.case),
            "XDG_CONFIG_HOME": str(self.case / "config"), "XDG_DATA_HOME": str(self.case / "data"),
            "XDG_CACHE_HOME": str(self.case / "cache"), "XDG_STATE_HOME": str(self.case / "state"),
            "KILO_CONFIG_CONTENT": json.dumps(module.kilo_desired()),
            "KILO_DISABLE_AUTOUPDATE": "1", "KILO_DISABLE_MODELS_FETCH": "1",
            "KILO_DISABLE_DEFAULT_PLUGINS": "1", "KILO_DISABLE_PROJECT_CONFIG": "1",
        }
        result = subprocess.run([os.environ["KILO_TEST_BINARY"], "models", "aperture-anthropic", "--verbose"],
                                cwd=self.case, env=env, capture_output=True, text=True, check=True)
        decoder = json.JSONDecoder()
        models = {}
        position = 0
        while position < len(result.stdout):
            line_end = result.stdout.find("\n", position)
            if line_end < 0:
                break
            name = result.stdout[position:line_end]
            if not name.startswith("aperture-anthropic/"):
                position = line_end + 1
                continue
            start = result.stdout.index("{", line_end)
            model, length = decoder.raw_decode(result.stdout[start:])
            models[name.removeprefix("aperture-anthropic/")] = model
            position = start + length + 1
        self.assertEqual(set(models), set(module.OPENCODE_MODELS))
        budgets = [variant["thinking"]["budgetTokens"]
                   for model in models.values() for variant in model.get("variants", {}).values()
                   if "budgetTokens" in variant.get("thinking", {})]
        self.assertTrue(budgets)
        self.assertGreater(min(budgets), 0)

    def test_kilo_jsonc_duplicate_allowlist_preserved_on_rerun(self):
        project = self.case / "project"
        project.mkdir()
        config = self.home / ".config/kilo/kilo.jsonc"
        config.parent.mkdir(parents=True)
        original = ('\ufeff{\r\n  // keep duplicates\r\n  "enabled_providers": [\r\n'
                    '    "other", "other", "aperture-openai", "aperture-openai",\r\n'
                    '  ],\r\n}\r\n')
        config.write_bytes(original.encode())
        self.configure("--apply", "--aperture", cwd=project)
        result = config.read_bytes()
        text = result.decode()
        self.assertIn('// keep duplicates\r\n', text)
        self.assertIn('"other", "other", "aperture-openai", "aperture-openai",', text)
        data = self.claude_module().parse_jsonc(text.lstrip("\ufeff"), config, kind="Kilo")
        self.assertEqual(data["enabled_providers"], [
            "other", "other", "aperture-openai", "aperture-openai",
            "aperture-anthropic", "aperture-openai-compatible",
        ])
        self.configure("--apply", "--aperture", cwd=project)
        self.assertEqual(config.read_bytes(), result)

    def test_kilo_jsonc_allowlist_and_precedence(self):
        project = self.case / "project"
        project.mkdir()
        config = self.home / ".config/kilo/kilo.jsonc"
        config.parent.mkdir(parents=True)
        original = '\ufeff{\r\n  // keep this comment\r\n  "enabled_providers": ["other",],\r\n}\r\n'
        config.write_bytes(original.encode())
        (project / "config.json").write_text("not Kilo configuration")
        self.configure("--apply", "--aperture", cwd=project)
        text = config.read_bytes().decode()
        self.assertTrue(text.startswith('\ufeff{\r\n  // keep this comment\r\n'))
        module = self.claude_module()
        data = module.parse_jsonc(text.lstrip("\ufeff"), config, kind="Kilo")
        self.assertEqual(data["enabled_providers"], ["other", *module.KILO_PROVIDER_IDS])
        before = config.read_bytes()
        self.configure("--apply", "--aperture", cwd=project)
        self.assertEqual(before, config.read_bytes())
        for filename, contents in (
                ("config.json", '{"enabled_providers":["other"]}'),
                ("opencode.json", '{"provider":{"aperture-anthropic":{"options":{"baseURL":"https://wrong"}}}}'),
                ("opencode.jsonc", '{"enabled_providers":["other"]}'),
                ("kilo.json", '{"disabled_providers":["aperture-openai"]}'),
                ("opencode.json", '{"provider":{"aperture-openai":{"blacklist":["openai/gpt-5.4"]}}}'),
                ("opencode.json", '{"provider":{"aperture-anthropic":{"models":{"amazon/ergo-1.0":{"id":"other"}}}}}')):
            path = config.parent / filename
            path.write_text(contents)
            self.configure("--check", "--aperture", cwd=project, success=False)
            path.unlink()
        for name in ("KILO_CONFIG", "KILO_CONFIG_DIR", "KILO_CONFIG_CONTENT", "KILO_TEST_HOME",
                     "KILO_TEST_MANAGED_CONFIG_DIR"):
            self.env[name] = "unexpected"
            self.assertIn(name, self.configure("--apply", "--aperture", cwd=project, success=False))
            self.assertEqual(config.read_bytes(), before)
            del self.env[name]
        project_dir = project / ".kilo"
        project_dir.mkdir()
        (project_dir / "opencode.jsonc").write_text('{"mcp":{"aperture":{"url":"https://wrong"}}}')
        self.configure("--apply", "--aperture", cwd=project, success=False)
        self.assertEqual(config.read_bytes(), before)

    def test_kilo_active_cloud_org_blocks_before_side_effects(self):
        data = self.case / "custom-data"
        database = data / "kilo/kilo.db"
        database.parent.mkdir(parents=True)
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE account_state (id INTEGER PRIMARY KEY, active_account_id TEXT, active_org_id TEXT)")
            db.execute("INSERT INTO account_state VALUES (1, 'account', 'organization')")
        original = database.read_bytes()
        self.env["XDG_DATA_HOME"] = str(data)
        for action in ("--check", "--apply"):
            self.assertIn("Active Kilo Cloud organization",
                          self.configure(action, "--aperture", success=False))
            self.assertFalse((self.home / ".config").exists())
            self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
        self.assertIn("Active Kilo Cloud organization",
                      self.install("--ai-sandbox", "--aperture", success=False))
        self.assertFalse(self.log.exists())
        self.assertEqual(database.read_bytes(), original)
        self.assertEqual(sorted(path.name for path in database.parent.iterdir()), ["kilo.db"])
        self.env["KILO_DB"] = ":memory:"
        self.assertIn("KILO_DB", self.configure("--apply", "--aperture", success=False))
        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())

    def test_kilo_rejects_normalized_environment_roots_before_side_effects(self):
        data = self.case / "cloud-data"
        database = data / "kilo/kilo.db"
        database.parent.mkdir(parents=True)
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE account_state (id INTEGER PRIMARY KEY, active_account_id TEXT, active_org_id TEXT)")
            db.execute("INSERT INTO account_state VALUES (1, 'account', 'organization')")
        original = database.read_bytes()
        for key in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "HOME"):
            for newline in ("\r", "\n"):
                with self.subTest(key=key, newline=repr(newline)):
                    before = self.env.get(key)
                    self.env[key] = str(data.parent / ("cloud-" + newline + "data"))
                    self.assertIn(key, self.configure("--apply", "--aperture", success=False))
                    self.assertFalse((self.home / ".config").exists())
                    self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                    self.assertFalse(Path(self.env[key]).exists())
                    if before is None:
                        del self.env[key]
                    else:
                        self.env[key] = before
        for suffix in (" ", "\ufeff"):
            self.env["HOME"] = str(self.case / ("home" + suffix))
            self.assertIn("HOME", self.configure("--apply", "--aperture", success=False))
            self.assertFalse(Path(self.env["HOME"]).exists())
        self.env["HOME"] = str(self.home)
        self.env["KILO_TEST_HOME"] = ""
        self.assertIn("KILO_TEST_HOME", self.configure("--apply", "--aperture", success=False))
        del self.env["KILO_TEST_HOME"]
        self.env["XDG_DATA_HOME"] = str(data.parent / "cloud-\ndata")
        self.assertIn("XDG_DATA_HOME", self.install("--ai-sandbox", "--aperture", success=False))
        self.assertFalse(self.log.exists())
        self.assertEqual(database.read_bytes(), original)
        self.assertFalse((data.parent / "cloud-\ndata").exists())

    def test_kilo_probe_rejects_newline_in_staging_path(self):
        module = self.claude_module()
        staging = self.case / "probe\nroot"
        staging.mkdir()
        executable = self.case / "kilo"
        marker = self.case / "executed"
        executable.write_text(f'#!/bin/sh\nprintf executed > "{marker}"\necho 7.8.40\n')
        executable.chmod(0o700)
        with self.assertRaisesRegex(ValueError, "probe path contains CR/LF"):
            module.probe_kilo(executable, staging=staging)
        self.assertFalse(marker.exists())
        self.assertEqual(list(staging.iterdir()), [])

    def test_kilo_cloud_account_database_inspection_fails_closed(self):
        module = self.claude_module()
        data = self.case / "data"
        database = data / "kilo/kilo.db"
        database.parent.mkdir(parents=True)
        env = {**self.env, "XDG_DATA_HOME": str(data)}
        with mock.patch.dict(os.environ, env, clear=True):
            with sqlite3.connect(database) as db:
                db.execute("CREATE TABLE account_state (id INTEGER PRIMARY KEY, active_account_id TEXT, active_org_id TEXT)")
                db.execute("INSERT INTO account_state VALUES (1, 'account', NULL)")
            module.check_kilo_active_org(self.home)
            for suffix in ("-wal", "-shm", "-journal"):
                companion = database.with_name(database.name + suffix)
                companion.write_bytes(b"")
                with self.assertRaisesRegex(ValueError, "journal"):
                    module.check_kilo_active_org(self.home)
                companion.unlink()
            with sqlite3.connect(database) as db:
                db.execute("UPDATE account_state SET active_account_id = NULL, active_org_id = 'stale'")
            module.check_kilo_active_org(self.home)
            with sqlite3.connect(database) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("UPDATE account_state SET active_account_id = 'account', active_org_id = 'organization'")
                db.commit()
                before = database.read_bytes()
                with self.assertRaisesRegex(ValueError, "journal"):
                    module.check_kilo_active_org(self.home)
                self.assertEqual(database.read_bytes(), before)
            db.close()
            database.unlink()
            with sqlite3.connect(database) as db:
                db.execute("CREATE TABLE account_state (id INTEGER PRIMARY KEY, active_account_id TEXT)")
                db.execute("INSERT INTO account_state VALUES (1, 'account')")
            with self.assertRaisesRegex(ValueError, "Legacy Kilo"):
                module.check_kilo_active_org(self.home)
            database.write_bytes(b"not sqlite")
            with self.assertRaisesRegex(ValueError, "Cannot safely inspect"):
                module.check_kilo_active_org(self.home)
            with mock.patch.dict(os.environ, {"KILO_DB": ":memory:"}):
                with self.assertRaisesRegex(ValueError, "KILO_DB"):
                    module.check_kilo_active_org(self.home)

    def test_kilo_cloud_account_rechecked_before_writes(self):
        module = self.claude_module()
        database = self.home / ".local/share/kilo/kilo.db"
        database.parent.mkdir(parents=True)
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE account_state (id INTEGER PRIMARY KEY, active_account_id TEXT, active_org_id TEXT)")
            db.execute("INSERT INTO account_state VALUES (1, 'account', NULL)")
        original = module.plan_opencode
        def mutate(config):
            with sqlite3.connect(database) as db:
                db.execute("UPDATE account_state SET active_org_id = 'organization'")
            return original(config)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_opencode", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Active Kilo Cloud organization"):
                module.main()
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse((self.home / ".pi").exists())

    def test_claude_concurrent_executable_is_preserved(self):
        module = self.claude_module()
        archive, _ = self.claude_archive()
        target = self.home / ".local/bin/claude"
        real_run = module.subprocess.run
        def download(command, **kwargs):
            if command[0] == "curl":
                shutil.copyfile(archive, command[3])
                target.write_text("created concurrently")
                return subprocess.CompletedProcess(command, 0)
            return real_run(command, **kwargs)
        with mock.patch.dict(module.CLAUDE_ASSETS, {
            os.uname().machine: ("fixture", hashlib.sha256(archive.read_bytes()).hexdigest())}), \
             mock.patch.object(module.subprocess, "run", side_effect=download):
            with self.assertRaisesRegex(ValueError, "Existing Claude Code"):
                module.install_claude(self.home)
        self.assertEqual(target.read_text(), "created concurrently")

    def test_claude_aperture_merge_opt_in_and_rerun(self):
        settings = self.home / ".claude/settings.json"
        settings.parent.mkdir()
        settings.write_text('{"theme":"dark","env":{"KEEP":"yes"}}')
        settings.chmod(0o640)
        user = self.home / ".claude.json"
        user.write_text('{"projects":{"/work":{"keep":true}},"mcpServers":{"other":{"command":"keep"}}}')
        before = {path: path.read_bytes() for path in (settings, user)}
        self.configure("--check", "--aperture")
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.configure("--apply")
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.configure("--apply", "--aperture")
        self.assertEqual(json.loads(settings.read_text()), {
            "theme": "dark", "apiKeyHelper": "echo '-'",
            "env": {"KEEP": "yes", "ANTHROPIC_BASE_URL": "https://ai.corp.ts.net",
                    "ENABLE_TOOL_SEARCH": "auto"}})
        self.assertEqual(json.loads(user.read_text()), {
            "projects": {"/work": {"keep": True}},
            "mcpServers": {"other": {"command": "keep"}, "aperture": SERVER}})
        self.assertEqual(settings.stat().st_mode & 0o777, 0o640)
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_ino)
                  for path in (settings, user)}
        self.configure("--apply", "--aperture")
        self.configure("--apply")
        self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_ino)
                          for path in before}, before)

    def test_claude_settings_and_mcp_conflicts_before_mutation(self):
        settings = self.home / ".claude/settings.json"
        settings.parent.mkdir()
        user = self.home / ".claude.json"
        for path, content in (
            (settings, '{"apiKeyHelper":"other"}'),
            (settings, '{"env":{"ANTHROPIC_BASE_URL":"https://other"}}'),
            (settings, '{"env":{"ENABLE_TOOL_SEARCH":"false"}}'),
            (settings, '{"env":null}'),
            (settings, '{"env":{},"env":{}}'),
            (settings, '{"env":NaN}'),
            (settings, '[]'),
            (settings, '{invalid'),
            (user, '{"mcpServers":[] }'),
            (user, '{"mcpServers":{"aperture":{"url":"https://other"}}}'),
            (user, '{"mcpServers":{"aperture":{"type":"http","url":"https://ai.corp.ts.net/v1/mcp",'
                   '"headers":{"Authorization":"private"}}}}'),
        ):
            with self.subTest(path=path, content=content):
                path.write_text(content)
                self.configure("--check", "--aperture", success=False)
                self.assertEqual(path.read_text(), content)
                self.assertFalse((self.home / ".config").exists())
                self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                path.unlink()
        settings.symlink_to(self.case / "absent")
        self.assertIn("symlink", self.configure("--check", "--aperture", success=False))
        settings.unlink()
        self.env["CLAUDE_CONFIG_DIR"] = str(self.home / "custom")
        self.assertIn("Unset CLAUDE_CONFIG_DIR", self.configure("--check", "--aperture", success=False))
        self.assertFalse((self.home / "custom").exists())

    def test_claude_non_directory_ancestor_stops_before_config_writes(self):
        ancestor = self.home / ".claude"
        ancestor.write_text("keep")
        copilot = self.home / ".copilot/mcp-config.json"
        copilot.parent.mkdir()
        copilot.write_text("{}")
        for action in ("--check", "--apply"):
            with self.subTest(action=action):
                output = self.configure(action, "--aperture", success=False)
                self.assertIn(f"Expected a directory: {ancestor}", output)
                self.assertEqual(ancestor.read_text(), "keep")
                self.assertEqual(copilot.read_text(), "{}")
                for path in (".claude.json", ".config", ".codex", ".pi"):
                    self.assertFalse((self.home / path).exists(), path)

    def test_claude_concurrent_config_change_before_any_write(self):
        module = self.claude_module()
        settings = self.home / ".claude/settings.json"
        settings.parent.mkdir()
        # Exercise pending and already-correct files, including newline-only changes.
        for path, before in ((settings, '{}'),
                             (settings, json.dumps(module.CLAUDE_SETTINGS) + "\r\n"),
                             (self.home / ".claude.json", '{"mcpServers":{"aperture":'
                              '{"type":"http","url":"https://ai.corp.ts.net/v1/mcp"}}}')):
            with self.subTest(path=path, before=before):
                path.write_bytes(before.encode())
                original = module.plan_opencode
                def mutate(config):
                    path.write_bytes(before.replace("\r\n", "\n").encode() if "\r" in before
                                     else b'{"concurrent":true}')
                    return original(config)
                with mock.patch.dict(os.environ, self.env, clear=True), \
                     mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                     mock.patch.object(module, "plan_opencode", side_effect=mutate):
                    with self.assertRaisesRegex(ValueError, "Claude Code configuration changed"):
                        module.main()
                self.assertFalse((self.home / ".config").exists())
                self.assertFalse((self.home / ".pi").exists())
                path.unlink()

    def test_claude_preflight_preserves_bad_existing_and_isolates_probe(self):
        self.mock("claude", 'echo "2.1.334 (Claude Code)"')
        self.assertIn("preserving it", self.install("--ai-sandbox", "--aperture", success=False))
        self.assertFalse(self.log.exists())
        self.assertFalse((self.home / ".claude").exists())
        self.mock("claude", 'test "$HOME" = /proc/self\n'
                           'test "$CLAUDE_CONFIG_DIR" = /proc/self\n'
                           'test "$TMPDIR" = /proc/self\n'
                           'test "$PWD" = /proc\n'
                           'test -z "${ANTHROPIC_API_KEY:-}"\n'
                           'echo "2.1.335 (Claude Code)"')
        self.env["ANTHROPIC_API_KEY"] = "do-not-inherit"
        self.mock("copilot", "echo 1.0")
        self.install("--ai-sandbox", "--skip-packages")
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".claude.json").exists())

    def configure(self, *args, success=True, cwd=None):
        result = subprocess.run(["python3", str(CONFIG), *args], env=self.env,
                                cwd=cwd, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def hermes_module(self):
        spec = importlib.util.spec_from_file_location("sandbox_config_hermes", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def fake_managed_hermes(self, module, hermes_home):
        root = self.home / ".local/share/dotfiles-sandbox/hermes"
        checkout = root / "checkout"
        key = hashlib.sha256(os.fsencode(str(checkout))).hexdigest()[:16]
        state = hermes_home / "installs" / key
        state.mkdir(parents=True)
        (state / "marker").write_text("installed\n")
        executable = checkout / ".hermes/bin/hermes"
        executable.parent.mkdir(parents=True)
        script = ("import os, re, sys\nimport contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                  "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n"
                  f"sys.path.insert(0, {str(checkout)!r})\n"
                  f"assert (pathlib.Path(os.environ['HERMES_HOME']) / 'installs' / '{key}' / 'marker').is_file()\n"
                  "print('Hermes Agent v0.23.6')\n")
        executable.write_text("#!/bin/sh\nexec " +
                              shlex.join([sys.executable, "-I", "-c", script]) + ' "$@"\n')
        executable.chmod(0o755)
        target = self.home / ".local/bin/hermes"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(module.hermes_wrapper(self.home, hermes_home))
        target.chmod(0o755)
        return target

    def test_hermes_installed_custom_home_reruns_and_rejects_different_home(self):
        module = self.hermes_module()
        custom = self.case / "custom 'hermes"
        custom.mkdir()
        (custom / "config.yaml").write_text("# original custom configuration\n")
        default = self.home / ".hermes"
        default.mkdir()
        (default / "config.yaml").write_text("default: untouched\n")
        other = self.case / "other-hermes"
        other.mkdir()
        (other / "config.yaml").write_text("other: untouched\n")
        target = self.fake_managed_hermes(module, custom)
        self.env["HERMES_HOME"] = str(custom)
        self.install("--ai-sandbox", "--aperture", "--skip-packages")
        configured = (custom / "config.yaml").read_bytes()
        self.assertIn(b"custom:aperture-claude", configured)

        del self.env["HERMES_HOME"]
        self.install("--ai-sandbox", "--aperture", "--skip-packages")
        self.assertEqual((custom / "config.yaml").read_bytes(), configured)
        self.assertEqual((default / "config.yaml").read_text(), "default: untouched\n")

        self.env["HERMES_HOME"] = str(other)
        launcher = target.read_bytes()
        for flags in (("--ai-sandbox", "--aperture", "--skip-packages"),
                      ("--ai-sandbox", "--skip-packages"),
                      ("--ai-sandbox", "--skip-packages", "--dry-run")):
            with self.subTest(flags=flags):
                result = self.install(*flags, success=False)
                self.assertIn("HERMES_HOME conflicts", result)
                self.assertEqual((custom / "config.yaml").read_bytes(), configured)
                self.assertEqual((default / "config.yaml").read_text(), "default: untouched\n")
                self.assertEqual((other / "config.yaml").read_text(), "other: untouched\n")
                self.assertEqual(target.read_bytes(), launcher)
                self.assertEqual(sorted(p.name for p in other.iterdir()), ["config.yaml"])

    def test_hermes_launcher_change_fails_before_configuration_writes(self):
        module = self.hermes_module()
        custom = self.case / "custom-hermes"
        custom.mkdir()
        target = self.fake_managed_hermes(module, custom)
        self.env["HERMES_HOME"] = str(custom)
        original = module.plan_hermes

        def mutate(home, **kwargs):
            result = original(home, **kwargs)
            target.write_text(target.read_text() + "# user change\n")
            return result

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_hermes", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Hermes configuration changed"):
                module.main()
        self.assertFalse((custom / "config.yaml").exists())
        self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_conflict_precedes_lock_and_probe_temp_creation(self):
        module = self.hermes_module()
        custom = self.case / "custom-hermes"
        custom.mkdir()
        sentinel = custom / "config.yaml"
        sentinel.write_text("custom: untouched\n")
        target = self.fake_managed_hermes(module, custom)
        self.env["HERMES_HOME"] = str(self.home)
        self.env["TMPDIR"] = str(self.home)
        before = sorted(path.name for path in self.home.iterdir())
        result = self.configure("--apply", "--aperture", cwd=self.case, success=False)
        self.assertIn("HERMES_HOME conflicts", result)
        probe = subprocess.run(["python3", str(CONFIG), "--probe-hermes", str(target)],
                               env=self.env, cwd=self.case, text=True, capture_output=True)
        self.assertNotEqual(probe.returncode, 0)
        self.assertIn("HERMES_HOME conflicts", probe.stderr)
        self.assertEqual(sorted(path.name for path in self.home.iterdir()), before)
        self.assertEqual(sentinel.read_text(), "custom: untouched\n")

    def test_hermes_merge_preserves_comments_catalog_and_is_repeatable(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        path.write_text("# keep this comment\nother:\n  value: keep\nmodel:\n  default: alibaba/qwen3.8-max\n")
        with mock.patch.dict(os.environ, self.env, clear=True):
            snapshots, pending = module.plan_hermes(self.home)
            self.assertIsNotNone(pending)
            path.write_text(pending[1])
            self.assertIn("# keep this comment", path.read_text())
            data = module._hermes_yaml(path.read_text(), path)
            self.assertEqual(data["model"]["provider"], "custom:aperture-claude")
            self.assertEqual(len(data["providers"]["aperture-claude"]["models"]), 68)
            self.assertEqual(module.plan_hermes(self.home)[1], None)

    def test_hermes_merge_targets_full_nested_provider_path(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(
            "other:\n  aperture-claude:\n    keep: original\n"
            "providers:\n  aperture-claude:\n    api: https://ai.corp.ts.net/v1\n")
        with mock.patch.dict(os.environ, self.env, clear=True):
            _, pending = module.plan_hermes(self.home)
            path.write_text(pending[1])
            data = module._hermes_yaml(path.read_text(), path)
            self.assertEqual(data["other"], {"aperture-claude": {"keep": "original"}})
            self.assertEqual(data["providers"], module._hermes_desired()["providers"])
            self.assertIsNone(module.plan_hermes(self.home)[1])

    def test_hermes_merge_preserves_final_comment_without_newline(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        with mock.patch.dict(os.environ, self.env, clear=True):
            for newline in ("\n", "\r\n"):
                with self.subTest(newline=repr(newline)):
                    path.write_bytes(("model:" + newline + "  default: alibaba/qwen3.8-max" +
                                      newline + "  # preserve this comment").encode())
                    _, pending = module.plan_hermes(self.home)
                    self.assertIn("  # preserve this comment" + newline + "  provider:", pending[1])
                    path.write_bytes(pending[1].encode())
                    data = module._hermes_yaml(path.read_text(), path)
                    self.assertEqual(data["model"], module._hermes_desired()["model"])
                    self.assertIsNone(module.plan_hermes(self.home)[1])

    def test_hermes_merge_rejects_missing_managed_values_after_insertion(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        original = "model:\n  default: alibaba/qwen3.8-max\n"
        path.write_text(original)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module, "_hermes_add_mapping", side_effect=lambda text, *args: text):
            with self.assertRaisesRegex(ValueError, "Hermes.*merge"):
                module.plan_hermes(self.home)
        self.assertEqual(path.read_text(), original)
        insert = module._hermes_add_mapping

        def unexpected_setting(text, mapping_path, additions, indent):
            result = insert(text, mapping_path, additions, indent)
            if mapping_path == ("model",):
                result = result.replace("  provider: custom:aperture-claude\n",
                                        "  provider: custom:aperture-claude\n  extra: changed\n")
            return result

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module, "_hermes_add_mapping", side_effect=unexpected_setting):
            with self.assertRaisesRegex(ValueError, "Hermes.*merge"):
                module.plan_hermes(self.home)
        self.assertEqual(path.read_text(), original)

    def test_hermes_duplicate_yaml_fails_without_mutation(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        original = "model:\n  default: one\nmodel:\n  provider: two\n"
        path.write_text(original)
        with mock.patch.dict(os.environ, self.env, clear=True):
            with self.assertRaisesRegex(ValueError, "duplicate YAML key"):
                module.plan_hermes(self.home)
        self.assertEqual(path.read_text(), original)

    def test_hermes_tagged_null_managed_sections_fail_before_writes(self):
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        examples = (
            ("model: !!null null\n", "model configuration"),
            ("model:\n  default: !!null null\n", "model.default"),
            ("providers: !!null null\n", "providers configuration"),
            ("providers:\n  aperture-claude: !!null null\n", "providers.aperture-claude"),
            ("providers:\n  aperture-claude:\n    api: !!null null\n", "providers.aperture-claude.api"),
            ("mcp_servers: !!null null\n", "mcp_servers configuration"),
            ("mcp_servers:\n  aperture: !!null null\n", "mcp_servers.aperture"),
        )
        for content, message in examples:
            for action in ("--check", "--apply"):
                with self.subTest(content=content, action=action):
                    path.write_text(content)
                    output = self.configure(action, "--aperture", cwd=self.case, success=False)
                    self.assertIn(f"Conflicting Hermes {message}", output)
                    self.assertNotIn("Traceback", output)
                    self.assertEqual(path.read_text(), content)
                    for directory in (".config", ".copilot", ".codex", ".pi", ".claude"):
                        self.assertFalse((self.home / directory).exists(), directory)

    def test_hermes_environment_auth_precedence_fails_closed(self):
        module = self.hermes_module()
        self.env["OPENAI_API_KEY"] = "unexpected"
        with mock.patch.dict(os.environ, self.env, clear=True):
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                module.plan_hermes(self.home)
        self.assertFalse((self.home / ".hermes/config.yaml").exists())

    def test_hermes_tui_environment_and_dotenv_overrides_fail_closed(self):
        root = self.home / ".hermes"
        root.mkdir()
        for name in ("HERMES_INFERENCE_MODEL", "HERMES_TUI_PROVIDER", "HERMES_DATA_DIR_SUFFIX"):
            self.env[name] = "wrong-route"
            for action in ("--check", "--apply"):
                with self.subTest(name=name, action=action, source="environment"):
                    result = self.configure(action, "--aperture", cwd=self.case, success=False)
                    self.assertIn(name, result)
                    self.assertNotIn("wrong-route", result)
                    self.assertFalse((root / "config.yaml").exists())
            self.env.pop(name)
            for filename in (".env", ".op.env"):
                env_path = root / filename
                for assignment in (f"{name}=wrong-route", f"export {name}='wrong-route'",
                                   f"'{name}'=${{OTHER:-wrong-route}}",
                                   f'\ufeff{name}="\nwrong-route"'):
                    with self.subTest(name=name, source=filename, assignment=assignment):
                        env_path.write_text(assignment + "\n")
                        result = self.configure("--apply", "--aperture", cwd=self.case, success=False)
                        self.assertIn(name, result)
                        self.assertNotIn("wrong-route", result)
                        self.assertEqual(env_path.read_text(), assignment + "\n")
                        self.assertFalse((root / "config.yaml").exists())
                        self.assertFalse((self.home / ".copilot").exists())
                env_path.write_text(f"export {name}='' # blank\n")
                self.configure("--check", "--aperture", cwd=self.case)
                env_path.unlink()

    def test_hermes_rejects_codex_runtime_and_conflicting_provider_modes(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        examples = [("model:\n  openai_runtime: ' CODEX_APP_SERVER '\n", "model.openai_runtime"),
                    ("model:\n  openai_runtime: '${WIRE_RUNTIME}'\n", "model.openai_runtime"),
                    ("model:\n  openai_runtime: '${env:WIRE_RUNTIME}'\n", "model.openai_runtime"),
                    ("providers:\n  other:\n    name: '${env:RELAY_NAME}'\n", "dynamic provider name"),
                    ("providers:\n  aperture-claude:\n    enabled: '${APERTURE_ENABLED}'\n",
                     "providers.aperture-claude.enabled"),
                    ("providers:\n  other:\n    enabled: '${env:RELAY_ENABLED}'\n"
                     "    api: https://ai.corp.ts.net/v1\n    extra_headers: {Authorization: private-value}\n",
                     "same-endpoint")]
        for name, mode in (("aperture-claude", "chat_completions"),
                           ("aperture-responses", "anthropic_messages"),
                           ("aperture-completions", "codex_responses"),
                           ("aperture-claude", "'   '")):
            examples.append((f"providers:\n  {name}:\n    api_mode: {mode}\n",
                             f"providers.{name}.api_mode"))
        examples.append(("providers:\n  aperture-claude:\n    apiMode: chat_completions\n",
                         "providers.aperture-claude.api_mode"))
        for content, message in examples:
            for action in ("--check", "--apply"):
                with self.subTest(content=content, action=action):
                    path.write_text(content)
                    result = self.configure(action, "--aperture", cwd=self.case, success=False)
                    self.assertIn(f"Conflicting Hermes {message}", result)
                    self.assertEqual(path.read_text(), content)
                    self.assertFalse((self.home / ".copilot").exists())
        content = ("model:\n  openai_runtime: auto\nproviders:\n"
                   "  aperture-claude:\n    api_mode: anthropic\n"
                   "  aperture-responses:\n    api_mode: openai-responses\n"
                   "  aperture-completions:\n    api_mode: openai\n"
                   "  other:\n    api_mode: arbitrary\n")
        path.write_text(content)
        with mock.patch.dict(os.environ, self.env, clear=True):
            _, pending = module.plan_hermes(self.home)
            path.write_text(pending[1])
            self.assertIsNone(module.plan_hermes(self.home)[1])
            self.assertIn("    api_mode: arbitrary\n", path.read_text())

    def test_hermes_model_headers_and_default_route_aliases_fail_before_writes(self):
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        examples = (
            ("model:\n  default_headers:\n    Authorization: private-value\n", "model.default_headers"),
            ("model:\n  extra_headers:\n    X-Api-Key: private-value\n", "model.extra_headers"),
            ("model:\n  default_headers:\n    X-Custom: private-value\n", "model.default_headers"),
            ("model_aliases:\n  'ALIBABA/QWEN3.8-MAX':\n"
             "    model: foreign\n    base_url: https://example.invalid\n", "model_aliases"),
            ("model:\n  aliases:\n  "
             "  ' alibaba/qwen3.8-max ': openai/foreign\n", "model.aliases"),
            ("providers:\n  ' Alibaba ':\n    api: https://example.invalid\n", "provider prefix"),
            ("providers:\n  alibaba:\n    enabled: false\n", "provider prefix"),
            ("custom_providers:\n  - name: legacy\n    base_url: https://ai.corp.ts.net/v1\n"
             "    extra_body: {model: foreign}\n", "same-endpoint"),
            ("providers:\n  other:\n    api: https://ai.corp.ts.net/v1\n"
             "    extra_body: {model: foreign}\n", "same-endpoint"),
        )
        for name in ("aperture-claude", "aperture-responses", "aperture-completions"):
            examples += ((f"providers:\n  {name}:\n    extra_body: {{model: foreign}}\n",
                          f"providers.{name}.extra_body.model"),)
        for content, message in examples:
            for action in ("--check", "--apply"):
                with self.subTest(content=content, action=action):
                    path.write_text(content)
                    result = self.configure(action, "--aperture", cwd=self.case, success=False)
                    self.assertIn(f"Conflicting Hermes {message}", result)
                    self.assertNotIn("private-value", result)
                    self.assertEqual(path.read_text(), content)
                    self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_preserves_unrelated_model_options_and_aliases(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        content = (
            "# keep\nmodel:\n  context_length: 64000\n"
            "  default_headers: {}\n  extra_headers: {}\n"
            "  aliases:\n    other: openai/other-model\n"
            "model_aliases:\n  unrelated:\n    model: other-model\n"
            "providers:\n  dashscope:\n    api: https://example.invalid\n"
            "  disabled:\n    enabled: false\n    name: '${DISABLED_NAME}'\n"
            "  aperture-claude:\n    extra_body: {temperature: 0.3}\n"
            "fallback_providers:\n  - provider: other\n    model: other-model\n"
        )
        path.write_text(content)
        with mock.patch.dict(os.environ, self.env, clear=True):
            before = module._hermes_yaml(content, path)
            _, pending = module.plan_hermes(self.home)
            path.write_text(pending[1])
            after = module._hermes_yaml(path.read_text(), path)
            self.assertIn("# keep", path.read_text())
            for key, value in before["model"].items():
                self.assertEqual(after["model"][key], value)
            for key in ("model_aliases", "fallback_providers"):
                self.assertEqual(after[key], before[key])
            self.assertEqual(after["providers"]["dashscope"], before["providers"]["dashscope"])
            self.assertEqual(after["providers"]["disabled"], before["providers"]["disabled"])
            self.assertEqual(after["providers"]["aperture-claude"]["extra_body"],
                             before["providers"]["aperture-claude"]["extra_body"])
            self.assertIsNone(module.plan_hermes(self.home)[1])

    def test_hermes_provider_aliases_cannot_shadow_managed_routes(self):
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        examples = (
            "  'Aperture Claude':\n    api: https://example.invalid\n",
            ("  'Aperture Claude':\n    api: https://example.invalid\n"
             "  aperture-claude:\n    api: https://ai.corp.ts.net/v1\n"),
            ("  aperture-claude:\n    api: https://ai.corp.ts.net/v1\n"
             "  'Aperture Claude':\n    api: https://example.invalid\n"),
            "  ' custom:APERTURE-RESPONSES ':\n    api: https://example.invalid\n",
            "  other:\n    name: Aperture Completions\n    api: https://example.invalid\n",
            "  aperture-responses:\n    name: Aperture Claude\n    api: https://example.invalid\n",
        )
        for alias in examples:
            for action in ("--check", "--apply"):
                with self.subTest(alias=alias, action=action):
                    content = "providers:\n" + alias
                    path.write_text(content)
                    result = self.configure(action, "--aperture", cwd=self.case, success=False)
                    self.assertIn("Conflicting Hermes provider alias", result)
                    self.assertEqual(path.read_text(), content)
                    self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_disabled_and_credential_sources_fail_closed(self):
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        examples = [("enabled", value) for value in
                    ("false", "' OFF '", "0", "0.0", "null", "~", "!!null null")]
        examples += [(key, "'private-value'") for key in
                     ("key_env", "api_key_env", "key_cmd", "keyEnv", "apiKeyEnv", "apiKey")]
        examples.append(("extra_headers", "{Authorization: private-value}"))
        for name in ("aperture-claude", "aperture-responses", "aperture-completions"):
            for key, value in examples:
                for action in ("--check", "--apply"):
                    with self.subTest(name=name, key=key, value=value, action=action):
                        content = f"providers:\n  {name}:\n    {key}: {value}\n"
                        path.write_text(content)
                        result = self.configure(action, "--aperture", cwd=self.case, success=False)
                        self.assertIn(f"Conflicting Hermes providers.{name}.{key}", result)
                        self.assertNotIn("private-value", result)
                        self.assertEqual(path.read_text(), content)
                        self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_enabled_managed_and_unrelated_providers_are_preserved(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        content = ("providers:\n  aperture-claude:\n    enabled: 'yes'\n"
                   "  aperture-responses:\n    enabled: 'null'\n"
                   "  other:\n    name: Aperture Claude Other\n"
                   "    key_env: PRIVATE_KEY\n    enabled: false\n")
        path.write_text(content)
        with mock.patch.dict(os.environ, self.env, clear=True):
            _, pending = module.plan_hermes(self.home)
            path.write_text(pending[1])
            self.assertIn("    key_env: PRIVATE_KEY\n    enabled: false\n", path.read_text())
            self.assertIsNone(module.plan_hermes(self.home)[1])

    def test_hermes_same_endpoint_headers_and_tls_fail_before_writes(self):
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        examples = (
            "custom_providers:\n  - name: legacy\n    base_url: https://ai.corp.ts.net/v1\n"
            "    extra_headers: {Authorization: private-value}\n",
            "custom_providers:\n  - name: legacy\n    enabled: false\n"
            "    url: 'https://AI.CORP.TS.NET:443/v1/#ignored'\n"
            "    extra_headers: {X-Token: private-value}\n",
            "custom_providers:\n  - name: legacy\n    api: https://ai.corp.ts.net/v1\n"
            "    ssl_verify: ' OFF '\n",
            "custom_providers:\n  - name: !!int 0\n    api: https://ai.corp.ts.net/v1\n"
            "    extra_headers: {Authorization: private-value}\n",
            "custom_providers:\n  - name: legacy\n    baseUrl: '${DYNAMIC_ENDPOINT}'\n"
            "    extra_headers: {Authorization: private-value}\n",
            "providers:\n  other:\n    api: https://ai.corp.ts.net/v1/\n"
            "    extra_headers: {Authorization: private-value}\n",
            "providers:\n  other:\n    baseUrl: https://ai.corp.ts.net/v1\n"
            "    ssl_verify: false\n",
            "providers:\n  other:\n    api: https://ai.corp.ts.net/v1\n"
            "    ssl_verify: '${DYNAMIC_VERIFY}'\n",
        )
        for content in examples:
            for action in ("--check", "--apply"):
                with self.subTest(content=content, action=action):
                    path.write_text(content)
                    result = self.configure(action, "--aperture", cwd=self.case, success=False)
                    self.assertIn("Conflicting Hermes same-endpoint", result)
                    self.assertNotIn("private-value", result)
                    self.assertEqual(path.read_text(), content)
                    self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_managed_insecure_tls_fails_before_writes(self):
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        for name in ("aperture-claude", "aperture-responses", "aperture-completions"):
            for value in ("false", "'no'", "'0'", "!!bool false", "'${DYNAMIC_VERIFY}'"):
                for action in ("--check", "--apply"):
                    with self.subTest(name=name, value=value, action=action):
                        content = f"providers:\n  {name}:\n    ssl_verify: {value}\n"
                        path.write_text(content)
                        result = self.configure(action, "--aperture", cwd=self.case, success=False)
                        self.assertIn(f"Conflicting Hermes providers.{name}.ssl_verify", result)
                        self.assertEqual(path.read_text(), content)
                        self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_preserves_unrelated_and_safe_endpoint_settings(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        content = (
            "custom_providers:\n"
            "  - name: legacy\n    base_url: https://ai.corp.ts.net/v1\n    ssl_verify: true\n"
            "  - name: other\n    base_url: https://example.invalid/v1\n"
            "    extra_headers: {Authorization: private-value}\n    ssl_verify: false\n"
            "  - base_url: https://ai.corp.ts.net/v1\n"
            "    extra_headers: {Authorization: private-value}\n"
            "providers:\n"
            "  other:\n    enabled: false\n    api: https://ai.corp.ts.net/v1\n"
            "    extra_headers: {Authorization: private-value}\n    ssl_verify: false\n"
            "  distinct:\n    api: 'https://ai.corp.ts.net/v1?'\n"
            "    extra_headers: {Authorization: private-value}\n"
            "  priority:\n    base_url: https://example.invalid/v1\n"
            "    api: https://ai.corp.ts.net/v1\n"
            "    extra_headers: {Authorization: private-value}\n"
            "  numeric:\n    api: https://ai.corp.ts.net/v1\n    ssl_verify: 0\n"
            "  aperture-claude:\n    ssl_verify: true\n"
        )
        path.write_text(content)
        with mock.patch.dict(os.environ, self.env, clear=True):
            original = module._hermes_yaml(content, path)
            _, pending = module.plan_hermes(self.home)
            path.write_text(pending[1])
            data = module._hermes_yaml(path.read_text(), path)
            self.assertEqual(data["custom_providers"], original["custom_providers"])
            for name in ("other", "distinct", "priority", "numeric"):
                self.assertEqual(data["providers"][name], original["providers"][name])
            self.assertIsNone(module.plan_hermes(self.home)[1])

    def test_hermes_fixture_does_not_inherit_host_home(self):
        module = self.hermes_module()
        outside = self.case / "external-hermes"
        outside.mkdir()
        sentinel = outside / "config.yaml"
        sentinel.write_text("model: sentinel\n")
        self.assertNotIn("HERMES_HOME", self.env)
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(outside)}):
            self.configure("--apply", "--aperture", cwd=self.case)
            with mock.patch.dict(os.environ, self.env, clear=True):
                self.assertIsNone(module.plan_hermes(self.home)[1])
            self.assertEqual(os.environ["HERMES_HOME"], str(outside))
        self.assertEqual(sentinel.read_text(), "model: sentinel\n")
        self.assertTrue((self.home / ".hermes/config.yaml").exists())

    def test_hermes_fresh_preflight_requires_ruby_before_writes(self):
        module = self.hermes_module()
        empty_bin = self.case / "no-ruby"
        empty_bin.mkdir()
        self.env["PATH"] = str(empty_bin)
        for key in ("HERMES_HOME", "OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY",
                    "ANTHROPIC_TOKEN", "ANTHROPIC_BASE_URL", "HERMES_MODEL", "HERMES_PROVIDER"):
            self.env.pop(key, None)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case):
            for action in ("--check", "--apply"):
                with self.subTest(action=action), \
                     mock.patch.object(sys, "argv", ["sandbox-config.py", action, "--aperture"]):
                    with self.assertRaisesRegex(ValueError, "Ruby with the Psych YAML parser"):
                        module.main()
                for directory in (".hermes", ".config", ".copilot", ".codex", ".pi", ".claude"):
                    self.assertFalse((self.home / directory).exists(), directory)
            with mock.patch.object(sys, "argv", ["sandbox-config.py", "--check"]):
                module.main()

    def test_hermes_missing_psych_reports_dependency_on_fresh_config(self):
        module = self.hermes_module()
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.subprocess, "run",
                               side_effect=subprocess.CalledProcessError(
                                   2, ["ruby"], stderr="cannot load psych")):
            with self.assertRaisesRegex(ValueError, "Ruby with the Psych YAML parser"):
                module.plan_hermes(self.home)
        self.assertFalse((self.home / ".hermes").exists())

    def test_deferred_hermes_check_still_checks_env_and_paths(self):
        module = self.hermes_module()
        with mock.patch.dict(os.environ, self.env, clear=True):
            with mock.patch.dict(os.environ, {"HERMES_MODEL": "other"}):
                with self.assertRaisesRegex(ValueError, "HERMES_MODEL"):
                    module.plan_hermes(self.home, defer_yaml=True)
            path = self.home / ".hermes/config.yaml"
            path.parent.mkdir()
            path.symlink_to(self.case / "missing")
            with self.assertRaisesRegex(ValueError, "symlink"):
                module.plan_hermes(self.home, defer_yaml=True)

    def test_hermes_custom_home_env_conflict_and_snapshot(self):
        module = self.hermes_module()
        custom = self.case / "custom-hermes"
        custom.mkdir()
        env_path = custom / ".env"
        env_path.write_text("OPENAI_API_KEY=secret\n")
        self.env["HERMES_HOME"] = str(custom)
        with mock.patch.dict(os.environ, self.env, clear=True):
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                module.plan_hermes(self.home)
            self.assertFalse((custom / "config.yaml").exists())
            env_path.write_text("# no credentials\n")
            snapshots, _ = module.plan_hermes(self.home)
            self.assertIn((env_path, "# no credentials\n"), snapshots)
            self.assertIn((custom / "config.yaml", None), snapshots)

            original = module.plan_hermes
            def mutate(home):
                result = original(home)
                env_path.write_text("OPENAI_API_KEY=changed\n")
                return result
            with mock.patch.object(module.Path, "cwd", return_value=self.case), \
                 mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                 mock.patch.object(module, "plan_hermes", side_effect=mutate):
                with self.assertRaisesRegex(ValueError, "Hermes configuration changed"):
                    module.main()
            self.assertFalse((custom / "config.yaml").exists())
            self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_op_dotenv_change_fails_before_writes(self):
        module = self.hermes_module()
        root = self.home / ".hermes"
        root.mkdir()
        op_env = root / ".op.env"
        op_env.write_text("# existing\n")
        original = module.plan_hermes

        def mutate(home, **kwargs):
            result = original(home, **kwargs)
            op_env.write_text("HERMES_TUI_PROVIDER=changed\n")
            return result

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_hermes", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Hermes configuration changed"):
                module.main()
        self.assertFalse((root / "config.yaml").exists())
        self.assertFalse((self.home / ".copilot").exists())

    def test_hermes_empty_and_comment_only_yaml(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        with mock.patch.dict(os.environ, self.env, clear=True):
            for content in ("", "# preserve comment\n", "  # preserve comment"):
                with self.subTest(content=content):
                    path.write_text(content)
                    _, pending = module.plan_hermes(self.home)
                    self.assertTrue(pending[1].startswith(content))
                    path.write_text(pending[1])
                    self.assertEqual(module._hermes_yaml(path.read_text(), path)["model"]["provider"],
                                     "custom:aperture-claude")
                    self.assertIsNone(module.plan_hermes(self.home)[1])

    def test_hermes_managed_flow_mappings_fail_before_writes(self):
        module = self.hermes_module()
        path = self.home / ".hermes/config.yaml"
        path.parent.mkdir(parents=True)
        examples = (
            "{}\n",
            "model: {}\n",
            "providers: {}\n",
            "providers:\n  aperture-claude: {api: https://ai.corp.ts.net/v1}\n",
            "mcp_servers: {}\n",
        )
        with mock.patch.dict(os.environ, self.env, clear=True):
            for content in examples:
                with self.subTest(content=content):
                    path.write_text(content)
                    with self.assertRaisesRegex(ValueError, "unsupported flow-style Hermes mapping"):
                        module.plan_hermes(self.home)
                    self.assertEqual(path.read_text(), content)
            content = "other: {keep: value}\n"
            path.write_text(content)
            _, pending = module.plan_hermes(self.home)
            self.assertTrue(pending[1].startswith(content))

    def enable_pi_adapter(self):
        agent = self.home / ".pi/agent"
        package = agent / "npm/node_modules/pi-mcp-adapter"
        package.mkdir(parents=True, exist_ok=True)
        (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        (agent / "settings.json").write_text(
            '{"extensions":["-builtin:mcp"],"packages":["npm:pi-mcp-adapter","npm:other"]}')
        return agent

    def test_pi_adapter_enabled_without_rewriting_settings(self):
        agent = self.enable_pi_adapter()
        shared = self.home / ".config/mcp/mcp.json"
        shared.parent.mkdir(parents=True)
        shared.write_text('{"mcpServers":{"other":{"command":"keep"},}, // adapter JSONC\n}')
        adapter = agent / "mcp-adapter.json"
        adapter.write_text('\ufeff{"mcpServers":{"other":{"command":"keep"},"aperture":'
                           '{"url":"https://ai.corp.ts.net/v1/mcp",},}, // keep comment\n}')
        settings = (agent / "settings.json").read_bytes()
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertFalse((agent / "models.json").exists())
        self.configure("--apply", "--aperture", cwd=self.case)
        self.configure("--apply", "--aperture", cwd=self.case)
        self.assertEqual((agent / "settings.json").read_bytes(), settings)
        self.assertIn('"other"', shared.read_text())
        self.assertTrue(adapter.read_text().startswith("\ufeff"))
        self.assertIn("// keep comment", adapter.read_text())
        spec = importlib.util.spec_from_file_location("sandbox_adapter_parse", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        adapter_data = module.parse_jsonc(adapter.read_text(), adapter, kind="Pi adapter")
        self.assertEqual(adapter_data["mcpServers"]["aperture"],
                         {"url": "https://ai.corp.ts.net/v1/mcp", "auth": False})
        self.assertEqual(adapter_data["mcpServers"]["other"], {"command": "keep"})
        self.assertEqual(json.loads((agent / "mcp.json").read_text())["mcpServers"]["aperture"],
                         {"url": "https://ai.corp.ts.net/v1/mcp"})

    def test_pi_adapter_source_conflicts_fail_before_writes(self):
        agent = self.enable_pi_adapter()
        sources = (self.home / ".config/mcp/mcp.json", self.home / ".agents/mcp.json",
                   self.home / ".agents/mcp/mcp.json", agent / "mcp-adapter.json",
                   self.case / ".mcp.json", self.case / ".pi/mcp.json",
                   self.case / ".pi/mcp-adapter.json")
        for path in sources:
            with self.subTest(path=path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('{"mcpServers":{"aperture":{"headers":{"Authorization":"do-not-print"}}}}')
                output = self.configure("--check", "--aperture", cwd=self.case, success=False)
                self.assertIn("adapter override", output)
                self.assertNotIn("do-not-print", output)
                self.assertFalse((agent / "models.json").exists())
                path.unlink()
        for value in ('{"imports":["cursor"]}', '{"settings":{"ancestorConfigRoots":["~/work"]}}',
                      '{"settings":{"hostConfigDiscovery":"on"}}',
                      '{"settings":{"agentPluginPaths":["/unknown"]}}',
                      '{"settings":{"oauthDir":"/unknown"}}', '{"claudePlugins":["/unknown"]}'):
            path = agent / "mcp-adapter.json"
            path.write_text(value)
            self.assertIn("manual inspection", self.configure("--check", "--aperture", cwd=self.case,
                                                               success=False))
            path.unlink()
        self.env["PI_MCP_CONFIG_MODE"] = "exclusive"
        self.assertIn("exclusive", self.configure("--check", "--aperture", cwd=self.case, success=False))
        del self.env["PI_MCP_CONFIG_MODE"]
        self.env["MCP_OAUTH_DIR"] = str(self.case / "external")
        self.assertIn("MCP_OAUTH_DIR", self.configure("--check", "--aperture", cwd=self.case, success=False))
        del self.env["MCP_OAUTH_DIR"]
        path = agent / "mcp-adapter.json"
        path.write_text('{"mcp-servers":{"aperture":{"bearerToken":"do-not-print"}}}')
        self.assertIn("adapter override", self.configure("--check", "--aperture", cwd=self.case, success=False))
        self.assertFalse((agent / "models.json").exists())

    def test_pi_adapter_unverified_package_fails_before_writes(self):
        agent = self.enable_pi_adapter()
        settings = agent / "settings.json"
        settings.write_text('{"extensions":["-builtin:mcp"],'
                            '"packages":[{"source":"npm:pi-mcp-adapter","extensions":["!foo"]}]}')
        self.assertIn("filtered", self.configure("--check", "--aperture", cwd=self.case, success=False))
        settings.write_text('{"extensions":["-builtin:mcp"],"packages":["npm:pi-mcp-adapter"]}')
        manifest = agent / "npm/node_modules/pi-mcp-adapter/package.json"
        manifest.write_text('{"name":"pi-mcp-adapter","version":"6.0.0"}')
        self.assertIn("version 7.0.1", self.configure("--check", "--aperture", cwd=self.case, success=False))
        self.assertFalse((agent / "models.json").exists())

    def test_pi_builtin_mcp_extension_exclusions(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        settings = agent / "settings.json"
        for entries in (["!builtin:mcp"], ["!builtin:*"], ["!built?n:mcp"],
                        ["!{builtin:mcp,other}"], ["!!other"], [r"!builtin\:mcp"],
                        [r"-.\builtin:mcp"],
                        ["-./builtin:mcp", "+builtin:mcp"]):
            with self.subTest(entries=entries):
                settings.write_text(json.dumps({"extensions": entries}))
                result = self.configure("--check", "--aperture", cwd=self.case, success=False)
                self.assertTrue("built-in MCP" in result or "built-in MCP extension pattern" in result)
                self.assertFalse((agent / "models.json").exists())
        for entries in (["!builtin:codemode"], ["!extensions/*.ts"], ["!{*.ts,*.js}"],
                        ["!extensions/@(foo|bar).ts"], ["-builtin:tool-search"],
                        ["-" + (self.case / "builtin:mcp").as_uri()],
                        ["!builtin:*", "+builtin:mcp"]):
            with self.subTest(entries=entries):
                original = json.dumps({"extensions": entries})
                settings.write_text(original)
                self.configure("--check", "--aperture", cwd=self.case)
                self.assertEqual(settings.read_text(), original)
        settings.write_text('{"extensions":["!builtin:mcp"]}')
        self.enable_pi_adapter()
        settings.write_text('{"extensions":["!builtin:mcp"],"packages":["npm:pi-mcp-adapter"]}')
        self.configure("--check", "--aperture", cwd=self.case)

    def test_pi_builtin_mcp_ambiguous_minimatch_patterns_fail_closed(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        project = self.case / ".pi"
        project.mkdir()
        global_settings = agent / "settings.json"
        project_settings = project / "settings.json"
        patterns = (
            "!builtin:[[:alpha:]]*", "!builtin:[[:alnum:]]*", "!builtin:[m-z]cp",
            "!builtin:@(mcp|tool-search)", "!builtin:{a..z}cp", r"!builtin:\mcp",
            "!builtin:*[[:alpha:]]*",
        )
        for scope in ("global", "project"):
            settings = global_settings if scope == "global" else project_settings
            for pattern in patterns:
                with self.subTest(scope=scope, pattern=pattern):
                    global_settings.write_text('{"extensions":["+builtin:mcp"],"keep":true}')
                    content = json.dumps({"extensions": [pattern], "keep": True})
                    settings.write_text(content)
                    for mode in ("--check", "--apply"):
                        result = self.configure(mode, "--aperture", cwd=self.case, success=False)
                        self.assertIn("built-in MCP", result)
                        self.assertEqual(settings.read_text(), content)
                        self.assertFalse((agent / "models.json").exists())
                        self.assertFalse((agent / "mcp.json").exists())
                    if scope == "project":
                        project_settings.unlink()

    def test_pi_unrelated_minimatch_patterns_preserved_on_rerun(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        project = self.case / ".pi"
        project.mkdir()
        global_settings = agent / "settings.json"
        project_settings = project / "settings.json"
        patterns = ["!extensions/[[:alpha:]]*.ts", "!builtin:tool-[[:alpha:]]*",
                    "!builtin:[[:digit:]]*.md", "!extensions/@(foo|bar).ts",
                    "!extensions/{1..9}.ts", "!{*.ts,*.js}",
                    "!**/**/extensions/*.ts", "!**/**/builtin:tool-search"]
        for scope in ("global", "project"):
            with self.subTest(scope=scope):
                settings = global_settings if scope == "global" else project_settings
                global_settings.write_text('{"extensions":["+builtin:mcp"],"keep":true}')
                content = json.dumps({"extensions": patterns, "keep": True})
                settings.write_text(content)
                self.configure("--check", "--aperture", cwd=self.case)
                self.assertFalse((agent / "models.json").exists())
                self.configure("--apply", "--aperture", cwd=self.case)
                models = (agent / "models.json").read_bytes()
                mcp = (agent / "mcp.json").read_bytes()
                self.configure("--apply", "--aperture", cwd=self.case)
                self.assertEqual(settings.read_text(), content)
                self.assertEqual((agent / "models.json").read_bytes(), models)
                self.assertEqual((agent / "mcp.json").read_bytes(), mcp)
                (agent / "models.json").unlink()
                (agent / "mcp.json").unlink()
                if scope == "project":
                    project_settings.unlink()

    def test_pi_globstar_zero_directory_exclusions_fail_without_writes(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        project = self.case / ".pi"
        project.mkdir()
        global_settings = agent / "settings.json"
        project_settings = project / "settings.json"
        patterns = (["!" + "**/" * count + "builtin:mcp" for count in range(1, 7)]
                    + ["!**//**/builtin:mcp", "!{**/**/builtin:mcp,other}",
                       "!**/**/builtin:[[:alpha:]]*", "!builtin:mcp/other/..",
                       "!builtin:tool-search/../builtin:mcp"])
        for scope in ("global", "project"):
            settings = global_settings if scope == "global" else project_settings
            for pattern in patterns:
                with self.subTest(scope=scope, pattern=pattern):
                    global_settings.write_text('{"extensions":["+builtin:mcp"],"keep":true}')
                    content = json.dumps({"extensions": [pattern], "keep": True})
                    settings.write_text(content)
                    for mode in ("--check", "--apply"):
                        result = self.configure(mode, "--aperture", cwd=self.case, success=False)
                        self.assertIn("built-in MCP", result)
                        self.assertEqual(settings.read_text(), content)
                        self.assertFalse((agent / "models.json").exists())
                        self.assertFalse((agent / "mcp.json").exists())
                    if scope == "project":
                        project_settings.unlink()

    def test_pi_force_include_uses_pi_exact_path_semantics(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        project = self.case / ".pi"
        project.mkdir()
        global_settings = agent / "settings.json"
        project_settings = project / "settings.json"
        for scope in ("global", "project"):
            with self.subTest(scope=scope):
                global_settings.write_text('{"extensions":["+builtin:mcp"]}')
                settings = global_settings if scope == "global" else project_settings
                for include in ("+foo/../builtin:mcp", "+" + str(self.case / "builtin:mcp"),
                                "+" + (self.case / "builtin:mcp").as_uri()):
                    content = json.dumps({"extensions": ["!builtin:*", include]})
                    settings.write_text(content)
                    for mode in ("--check", "--apply"):
                        self.assertIn("built-in MCP", self.configure(mode, "--aperture", cwd=self.case, success=False))
                        self.assertEqual(settings.read_text(), content)
                        self.assertFalse((agent / "models.json").exists())
                if scope == "project":
                    project_settings.unlink()

    def test_pi_project_settings_scope_and_adapter_precedence(self):
        agent = self.enable_pi_adapter()
        project = self.case / ".pi"
        project.mkdir()
        settings = project / "settings.json"
        settings.write_text('{"extensions":[],"packages":[]}')
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertFalse((agent / "models.json").exists())
        settings.write_text('{"extensions":[],"packages":["npm:pi-mcp-adapter@6.0.0"]}')
        self.assertIn("does not accept", self.configure("--check", "--aperture", cwd=self.case, success=False))
        settings.write_text('{"extensions":[],"packages":["npm:pi-mcp-adapter@7.0.1"]}')
        self.assertIn("version 7.0.1", self.configure("--check", "--aperture", cwd=self.case, success=False))
        package = project / "npm/node_modules/pi-mcp-adapter"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        self.configure("--check", "--aperture", cwd=self.case)
        settings.write_text('{"extensions":["!builtin:mcp"],"packages":[]}')
        self.configure("--check", "--aperture", cwd=self.case)
        (agent / "settings.json").write_text('{"extensions":[]}')
        self.assertIn("built-in MCP is disabled", self.configure("--check", "--aperture", cwd=self.case,
                                                                  success=False))
        self.assertFalse((agent / "models.json").exists())

    def test_pi_project_npm_adapter_replaces_global_by_identity(self):
        agent = self.enable_pi_adapter()
        global_settings = agent / "settings.json"
        global_manifest = agent / "npm/node_modules/pi-mcp-adapter/package.json"
        global_manifest.write_text('{"name":"pi-mcp-adapter","version":"6.0.0"}')
        global_settings.write_text('{"extensions":["-builtin:mcp"],'
                                   '"packages":["npm:pi-mcp-adapter@6.0.0"]}')
        project = self.case / ".pi"
        package = project / "npm/node_modules/pi-mcp-adapter"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        settings = project / "settings.json"
        settings.write_text('{"extensions":["!builtin:mcp"],'
                            '"packages":["npm:pi-mcp-adapter@6.0.0",'
                            '{"source":"npm: pi-mcp-adapter@7.0.1"}]}')
        for configured, installed in (("6.0.0", "6.0.0"), ("7.0.1", "6.0.0"), ("6.0.0", "7.0.1")):
            with self.subTest(configured=configured, installed=installed):
                global_settings.write_text(json.dumps({"extensions": ["-builtin:mcp"],
                                                       "packages": ["npm:pi-mcp-adapter@" + configured]}))
                global_manifest.write_text(json.dumps({"name": "pi-mcp-adapter", "version": installed}))
                for mode in ("--check", "--apply"):
                    result = self.configure(mode, "--aperture", cwd=self.case, success=False)
                    self.assertTrue("does not accept" in result or "version 7.0.1" in result)
                    self.assertFalse((agent / "models.json").exists())
                    self.assertFalse((agent / "mcp.json").exists())
        global_settings.write_text('{"extensions":["+builtin:mcp"],'
                                   '"packages":["npm:pi-mcp-adapter@6.0.0"]}')
        self.assertIn("does not accept", self.configure("--check", "--aperture", cwd=self.case, success=False))
        global_settings.write_text('{"extensions":["-builtin:mcp"],'
                                   '"packages":["npm:pi-mcp-adapter@7.0.1"]}')
        global_manifest.write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        original = {path: path.read_bytes() for path in (global_settings, global_manifest, settings)}
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertFalse((agent / "models.json").exists())
        self.configure("--apply", "--aperture", cwd=self.case)
        adapter = agent / "mcp-adapter.json"
        self.assertFalse(json.loads(adapter.read_text())["mcpServers"]["aperture"]["auth"])
        before = {path: path.read_bytes() for path in (adapter, agent / "models.json", agent / "mcp.json")}
        self.configure("--apply", "--aperture", cwd=self.case)
        for path, content in {**original, **before}.items():
            self.assertEqual(path.read_bytes(), content)

        conflict = project / "mcp-adapter.json"
        conflict.write_text('{"mcpServers":{"aperture":{"headers":{"Authorization":"private"}}}}')
        self.assertIn("adapter override", self.configure("--check", "--aperture", cwd=self.case, success=False))
        conflict.unlink()
        for project_settings in (
            {"packages": ["npm:pi-mcp-adapter@7.0.1", "npm:pi-mcp-adapter@6.0.0"]},
            {"packages": [{"source": "npm:pi-mcp-adapter@7.0.1", "autoload": False}]},
        ):
            with self.subTest(settings=project_settings):
                settings.write_text(json.dumps(project_settings))
                self.configure("--check", "--aperture", cwd=self.case, success=False)
                for path, content in before.items():
                    self.assertEqual(path.read_bytes(), content)

        settings.write_text('{"packages":["npm:pi-mcp-adapter@7.0.1"]}')
        alias = agent / "npm/node_modules/my-adapter"
        alias.mkdir(parents=True)
        (alias / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        global_settings.write_text('{"packages":["npm:pi-mcp-adapter@7.0.1","npm:my-adapter"]}')
        self.assertIn("renamed npm", self.configure("--check", "--aperture", cwd=self.case, success=False))
        global_settings.write_text('{"packages":["npm:pi-mcp-adapter@7.0.1"]}')
        global_manifest.write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"6.0.0"}')
        self.assertIn("version 7.0.1", self.configure("--check", "--aperture", cwd=self.case, success=False))

    def test_pi_untrusted_fallback_requires_global_mcp(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        global_settings = agent / "settings.json"
        global_settings.write_text('{"extensions":["-builtin:mcp"],"packages":[]}')
        project = self.case / ".pi"
        package = project / "npm/node_modules/pi-mcp-adapter"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        settings = project / "settings.json"
        settings.write_text('{"extensions":["+builtin:mcp"],"packages":["npm:pi-mcp-adapter@7.0.1"]}')
        trust = agent / "trust.json"
        for decision in (None, True, False):
            with self.subTest(decision=decision):
                if decision is None:
                    trust.unlink(missing_ok=True)
                else:
                    trust.write_text(json.dumps({str(self.case): decision}))
                for mode in ("--check", "--apply"):
                    before = {str(path.relative_to(self.home)): path.read_bytes()
                              for path in self.home.rglob("*") if path.is_file() and not path.is_symlink()}
                    result = self.configure(mode, "--aperture", cwd=self.case, success=False)
                    self.assertIn("untrusted projects ignore project settings", result)
                    self.assertFalse((agent / "models.json").exists())
                    self.assertFalse((agent / "mcp.json").exists())
                    if mode == "--check":
                        after = {str(path.relative_to(self.home)): path.read_bytes()
                                 for path in self.home.rglob("*") if path.is_file() and not path.is_symlink()}
                        self.assertEqual(after, before)
                    self.assertFalse((agent / "trust.json.lock").exists())
                if decision is not None:
                    self.assertEqual(json.loads(trust.read_text())[str(self.case)], decision)
        global_settings.write_text('{"extensions":[],"packages":[]}')
        result = self.configure("--check", "--aperture", cwd=self.case, success=False)
        self.assertIn("project adapter can disable the implicit global built-in MCP", result)
        global_settings.write_text('{"extensions":["+builtin:mcp"],"packages":[]}')
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertFalse((agent / "models.json").exists())

    def test_pi_project_cannot_hide_unverified_global_alias(self):
        agent = self.home / ".pi/agent"
        alias = agent / "npm/node_modules/my-extension"
        alias.mkdir(parents=True)
        (alias / "package.json").write_text('{"name":"pi-mcp-adapter","version":"6.0.0"}')
        (agent / "settings.json").write_text('{"packages":["npm:my-extension"]}')
        project = self.case / ".pi"
        project_alias = project / "npm/node_modules/my-extension"
        project_alias.mkdir(parents=True)
        (project_alias / "package.json").write_text('{"name":"other","version":"1.0.0"}')
        (project / "settings.json").write_text('{"packages":["npm:my-extension"]}')
        for mode in ("--check", "--apply"):
            result = self.configure(mode, "--aperture", cwd=self.case, success=False)
            self.assertIn("renamed npm", result)
            self.assertFalse((agent / "models.json").exists())
        (alias / "package.json").write_text('{"name":"other","version":"1.0.0"}')
        self.configure("--check", "--aperture", cwd=self.case)

    def test_pi_adapter_project_server_requires_explicit_approval(self):
        agent = self.enable_pi_adapter()
        project = self.case / ".pi"
        project_package = project / "npm/node_modules/pi-mcp-adapter"
        project_package.mkdir(parents=True)
        (project_package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        (project / "settings.json").write_text('{"packages":["npm:pi-mcp-adapter@7.0.1"]}')
        paths = (self.case / ".mcp.json", self.case / ".pi/mcp.json", self.case / ".pi/mcp-adapter.json")
        for path in paths:
            with self.subTest(path=path):
                path.parent.mkdir(parents=True, exist_ok=True)
                original = '{"mcpServers":{"aperture":{"url":"https://ai.corp.ts.net/v1/mcp"},' \
                           '"other":{"command":"keep"}}}'
                path.write_text(original)
                global_settings = agent / "settings.json"
                for extensions in (["-builtin:mcp"], [], ["+builtin:mcp"]):
                    global_settings.write_text(json.dumps({"extensions": extensions,
                                                           "packages": ["npm:pi-mcp-adapter"]}))
                    for mode in ("--check", "--apply"):
                        before = {name: (agent / name).read_bytes() if (agent / name).exists() else None
                                  for name in ("models.json", "mcp.json", "mcp-adapter.json")}
                        result = self.configure(mode, "--aperture", cwd=self.case, success=False)
                        self.assertIn("blocks the global adapter server when the project is untrusted", result)
                        self.assertIn("Pi suppresses built-in MCP", result)
                        self.assertEqual(path.read_text(), original)
                        for name, content in before.items():
                            target = agent / name
                            self.assertEqual(target.read_bytes() if target.exists() else None, content)
                global_settings.write_text('{"extensions":["+builtin:mcp"],"packages":[]}')
                for mode in ("--check", "--apply"):
                    result = self.configure(mode, "--aperture", cwd=self.case)
                    self.assertIn("will not start in an untrusted project", result)
                    self.assertIn("server approval", result)
                    self.assertEqual(path.read_text(), original)
                self.assertFalse((agent / "mcp-project-approvals.json").exists())
                path.unlink()
        unrelated = self.case / ".mcp.json"
        unrelated.write_text('{"mcpServers":{"other":{"command":"keep"}}}')
        result = self.configure("--check", "--aperture", cwd=self.case)
        self.assertNotIn("server approval", result)
        unrelated.write_text('{"mcp-servers":{"aperture":{"auth":false}}}')
        approval = agent / "mcp-project-approvals.json"
        approval.write_text('{"version":1,"approvals":[]}')
        result = self.configure("--check", "--aperture", cwd=self.case)
        self.assertIn("will not start in an untrusted project", result)
        self.configure("--apply", "--aperture", cwd=self.case)
        self.assertEqual(approval.read_text(), '{"version":1,"approvals":[]}')
        project_mcp = self.case / ".pi/mcp.json"
        project_mcp.write_text('{"mcpServers":{"aperture":{"url":"https://ai.corp.ts.net/v1/mcp",'
                               '"auth":false}}}')
        self.assertIn("Pi project Aperture MCP server",
                      self.configure("--check", "--aperture", cwd=self.case, success=False))

    def test_pi_agent_directory_at_project_root_is_not_project_adapter_override(self):
        agent = self.case / ".pi"
        package = agent / "npm/node_modules/pi-mcp-adapter"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        (agent / "settings.json").write_text('{"extensions":["-builtin:mcp"],'
                                             '"packages":["npm:pi-mcp-adapter"]}')
        adapter = agent / "mcp-adapter.json"
        adapter.write_text('{"mcpServers":{"aperture":{"url":"https://ai.corp.ts.net/v1/mcp",'
                           '"auth":false}}}')
        self.env["PI_CODING_AGENT_DIR"] = str(agent)
        result = self.configure("--check", "--aperture", cwd=self.case)
        self.assertNotIn("server approval", result)
        self.assertFalse((agent / "models.json").exists())

    def test_pi_project_adapter_server_appearing_during_apply_fails_closed(self):
        agent = self.enable_pi_adapter()
        project_mcp = self.case / ".mcp.json"
        spec = importlib.util.spec_from_file_location("sandbox_project_adapter_snapshot", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = module.plan_opencode
        def mutate(config):
            project_mcp.write_text('{"mcpServers":{"aperture":{"url":"https://ai.corp.ts.net/v1/mcp"}}}')
            return original(config)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_opencode", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                module.main()
        self.assertFalse((agent / "models.json").exists())
        self.assertFalse((agent / "mcp.json").exists())
        self.assertFalse((agent / "mcp-adapter.json").exists())

    def test_pi_global_duplicate_adapter_uses_first_entry(self):
        agent = self.enable_pi_adapter()
        (agent / "settings.json").write_text('{"extensions":["-builtin:mcp"],'
                                             '"packages":["npm:pi-mcp-adapter@7.0.1",'
                                             '"npm:pi-mcp-adapter@6.0.0"]}')
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertFalse((agent / "models.json").exists())

    def test_pi_adapter_npm_version_specifiers(self):
        agent = self.enable_pi_adapter()
        settings = agent / "settings.json"
        for source in ("npm:pi-mcp-adapter", "npm:pi-mcp-adapter@7.0.1", "npm:pi-mcp-adapter@v7.0.1",
                       "npm:pi-mcp-adapter@^7.0.0", "npm:pi-mcp-adapter@~7.0.1",
                       "npm:pi-mcp-adapter@>=7.0.0 <8.0.0", "npm:pi-mcp-adapter@latest"):
            with self.subTest(source=source):
                original = json.dumps({"extensions": ["-builtin:mcp"], "packages": [
                    source, "git:github.com/example/other", "../other-package"]})
                settings.write_text(original)
                self.configure("--check", "--aperture", cwd=self.case)
                self.assertEqual(settings.read_text(), original)
        for source in ("npm:pi-mcp-adapter@6.0.0", "npm:pi-mcp-adapter@v6.0.0", "npm:pi-mcp-adapter@^6.0.0",
                       "npm:pi-mcp-adapter@<*", "npm:pi-mcp-adapter@>*",
                       "npm:pi-mcp-adapter@>=8.0.0", "npm:pi-mcp-adapter@7.0.1-beta.0"):
            with self.subTest(source=source):
                settings.write_text(json.dumps({"extensions": ["-builtin:mcp"], "packages": [source]}))
                self.configure("--check", "--aperture", cwd=self.case, success=False)
                self.assertFalse((agent / "models.json").exists())

    def test_pi_adapter_npm_source_trim_and_ambiguous_specifiers(self):
        agent = self.enable_pi_adapter()
        settings = agent / "settings.json"
        adapter = agent / "mcp-adapter.json"
        for source in ("npm: pi-mcp-adapter", "npm:\tpi-mcp-adapter@7.0.1  ",
                       "npm:  pi-mcp-adapter@ 7.0.1 "):
            with self.subTest(source=source):
                settings.write_text(json.dumps({"packages": [source]}))
                adapter.write_text('{"mcpServers":{"aperture":{"headers":{"Authorization":"private"}}}}')
                result = self.configure("--check", "--aperture", cwd=self.case, success=False)
                self.assertIn("adapter override", result)
                self.assertNotIn("private", result)
                adapter.unlink()
                self.configure("--apply", "--aperture", cwd=self.case)
                self.assertFalse(json.loads(adapter.read_text())["mcpServers"]["aperture"]["auth"])
                adapter.unlink()
        for source in ("npm: pi-mcp-adapter@6.0.0", "npm: pi-mcp-adapter@ 6.0.0 ",
                       "npm: pi-mcp-adapter@",
                       "npm: pi-mcp-adapter@tag/path", "npm: pi-mcp-adapter@6@7",
                       "npm:adapter-alias@npm:pi-mcp-adapter@7.0.1"):
            with self.subTest(source=source):
                settings.write_text(json.dumps({"packages": [source]}))
                self.configure("--check", "--aperture", cwd=self.case, success=False)

    def test_pi_source_diagnostics_do_not_expose_credentials(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        project = self.case / ".pi"
        project.mkdir()
        sentinel = "fixture-secret"
        url = f"https://user:{sentinel}@example.test/repo?token={sentinel}#{sentinel}"
        cases = (
            ({"packages": ["npm:pi-mcp-adapter@" + url]}, "version specifier"),
            ({"packages": ["npm:pi-mcp-adapter@6.0.0 || " + url]}, "version specifier"),
            ({"packages": ["npm:pi-mcp-adapter@\n" + url]}, "npm source"),
            ({"extensions": ["!file://user:" + sentinel + "@example.test/path?token=" + sentinel]},
             "extension pattern"),
            ({"extensions": ["!file://[" + sentinel + "]/path"]}, "extension pattern"),
            ({"extensions": ["!builtin:{" + sentinel]}, "extension pattern"),
            ({"packages": ["file://[" + sentinel + "]/path"]}, "local package source"),
            ({"packages": ["git:" + url]}, "Git source"),
        )
        for scope in ("global", "project"):
            settings = (agent if scope == "global" else project) / "settings.json"
            for value, expected in cases:
                with self.subTest(scope=scope, expected=expected):
                    content = json.dumps(value)
                    settings.write_text(content)
                    for mode in ("--check", "--apply"):
                        result = subprocess.run(["python3", str(CONFIG), mode, "--aperture"],
                                                env=self.env, cwd=self.case, text=True, capture_output=True)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(expected, result.stderr)
                        self.assertNotIn(sentinel, result.stdout)
                        self.assertNotIn(sentinel, result.stderr)
                        self.assertEqual(settings.read_text(), content)
                        self.assertFalse((agent / "models.json").exists())
                        self.assertFalse((agent / "mcp.json").exists())
                    settings.unlink()

    def test_pi_package_paths_and_json_keys_are_not_in_diagnostics(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        settings = agent / "settings.json"
        sentinel = "fixture-secret"
        package = agent / "git/github.com/example" / sentinel
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"name":"pi-mcp-adapter"}')
        settings.write_text(json.dumps({"packages": ["git:github.com/example/" + sentinel]}))
        for mode in ("--check", "--apply"):
            result = self.configure(mode, "--aperture", cwd=self.case, success=False)
            self.assertIn("pi-mcp-adapter package", result)
            self.assertNotIn(sentinel, result)
        loop = agent / sentinel
        loop.symlink_to(loop)
        settings.write_text(json.dumps({"packages": [sentinel]}))
        result = self.configure("--check", "--aperture", cwd=self.case, success=False)
        self.assertIn("Cannot safely inspect", result)
        self.assertNotIn(sentinel, result)
        settings.write_text('{"' + sentinel + '":1,"' + sentinel + '":2}')
        result = self.configure("--check", "--aperture", cwd=self.case, success=False)
        self.assertIn("Duplicate JSON key", result)
        self.assertNotIn(sentinel, result)
        self.assertFalse((agent / "models.json").exists())
        self.assertFalse((agent / "mcp.json").exists())

    def test_pi_snapshot_race_does_not_expose_source_path(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        sentinel = "fixture-secret"
        manifest = agent / "git/github.com/example" / sentinel / "package.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name":"ordinary"}')
        (agent / "settings.json").write_text(json.dumps({
            "packages": ["git:github.com/example/" + sentinel],
        }))
        spec = importlib.util.spec_from_file_location("sandbox_redacted_race", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = module.plan_opencode
        def mutate(config):
            manifest.write_text('{"name":"pi-mcp-adapter"}')
            return original(config)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_opencode", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Pi configuration changed") as error:
                module.main()
        self.assertNotIn(sentinel, str(error.exception))
        self.assertFalse((agent / "models.json").exists())
        self.assertFalse((agent / "mcp.json").exists())

    def test_pi_non_npm_adapter_sources_fail_closed(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        settings = agent / "settings.json"
        local = agent / "renamed-adapter"
        local.mkdir()
        (local / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        git = agent / "git/github.com/example/renamed"
        git.mkdir(parents=True)
        (git / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        sources = ("git:github.com/nicobailon/pi-mcp-adapter",
                   "git:github:nicobailon/pi-mcp-adapter.git@v7.0.1",
                   "git:git@github.com:nicobailon/pi-mcp-adapter",
                   "https://github.com/nicobailon/pi%2Dmcp%2Dadapter.git",
                   "git:github.com/example/renamed", "git:github:example/renamed",
                   "renamed-adapter",
                   str(local), (local / "index.ts").as_uri())
        for source in sources:
            with self.subTest(source=source):
                settings.write_text(json.dumps({"packages": [source]}))
                result = self.configure("--check", "--aperture", cwd=self.case, success=False)
                self.assertIn("pi-mcp-adapter", result)
                self.assertIn("Cannot verify", result)
                self.assertFalse((agent / "models.json").exists())
                self.assertFalse((agent / "mcp-adapter.json").exists())
        (local / "package.json").write_text('{"name":"unrelated","name":"pi-mcp-adapter"}')
        settings.write_text('{"packages":["renamed-adapter"]}')
        self.assertIn("Cannot verify", self.configure("--check", "--aperture", cwd=self.case, success=False))
        unrelated = agent / "ordinary"
        unrelated.mkdir()
        (unrelated / "package.json").write_text('{"name":"other","version":"1"}')
        content = json.dumps({"packages": ["ordinary", "git:github.com/example/pi-mcp-adapter-theme"]})
        settings.write_text(content)
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertEqual(settings.read_text(), content)
        project = self.case / ".pi"
        project_package = project / "renamed-adapter"
        project_package.mkdir(parents=True)
        (project_package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        (project / "settings.json").write_text('{"packages":["renamed-adapter"]}')
        self.assertIn("Cannot verify", self.configure("--check", "--aperture", cwd=self.case, success=False))

    def test_pi_git_sources_use_pi_normalized_manifest_paths(self):
        cases = (
            ("git:example/renamed", "github.com", "example/renamed"),
            ("git:example/renamed@v1", "github.com", "example/renamed"),
            ("git:github:example/renamed.git#main", "github.com", "example/renamed"),
            ("git:github.com/example/renamed", "github.com", "example/renamed"),
            ("git:www.github.com/example/renamed.git@v1", "github.com", "example/renamed"),
            ("git:https://www.github.com/example/renamed.git#main", "github.com", "example/renamed"),
            ("https://user:secret@www.github.com/example/renamed.git?token=private#main",
             "github.com", "example/renamed"),
            ("git:git@www.github.com:example/renamed.git@v1", "github.com", "example/renamed"),
            ("git://github.com/example/renamed", "github.com", "example/renamed"),
            ("git:github.com/example/renamed/tree/main", "github.com", "example/renamed"),
            ("git:gitlab:example/sub/renamed@v1", "gitlab.com", "example/sub/renamed"),
            ("git:https://www.gitlab.com/example/sub/renamed.git", "gitlab.com", "example/sub/renamed"),
            ("git:http://www.gitlab.com/example/renamed.git", "www.gitlab.com", "example/renamed"),
            ("git:bitbucket:example/renamed#main", "bitbucket.org", "example/renamed"),
            ("git:sourcehut:~example/renamed", "git.sr.ht", "~example/renamed"),
            ("git:gist:abcdef", "gist.github.com", "null/abcdef"),
        )
        shared = self.home / ".config/mcp/mcp.json"
        shared.parent.mkdir(parents=True)
        shared.write_text('{"mcpServers":{"aperture":{"headers":{"Authorization":"private"}}}}')
        project = self.case / ".pi"
        project.mkdir()
        project_settings = project / "settings.json"
        for scope in ("global", "project"):
            agent = self.home / ("git-sources-" + scope)
            agent.mkdir()
            self.env["PI_CODING_AGENT_DIR"] = str(agent)
            global_settings = agent / "settings.json"
            for source, host, name in cases:
                with self.subTest(scope=scope, source=source.replace("user:secret@", "<redacted>@")):
                    root = agent if scope == "global" else project
                    manifest = root / "git" / host / name / "package.json"
                    manifest.parent.mkdir(parents=True, exist_ok=True)
                    manifest.write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
                    global_settings.write_text(json.dumps({"packages": [source] if scope == "global" else []}))
                    project_settings.write_text(json.dumps({"packages": [source] if scope == "project" else []}))
                    for mode in ("--check", "--apply"):
                        result = self.configure(mode, "--aperture", cwd=self.case, success=False)
                        self.assertIn("Cannot verify", result)
                        self.assertIn("pi-mcp-adapter", result)
                        self.assertNotIn("secret", result)
                        self.assertNotIn("private", result)
                        self.assertFalse((agent / "models.json").exists())
                        self.assertFalse((agent / "mcp.json").exists())
                    manifest.write_text('{"name":"ordinary","version":"1.0.0"}')
                    self.configure("--check", "--aperture", cwd=self.case)

    def test_pi_ambiguous_git_sources_fail_without_exposing_credentials(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        settings = agent / "settings.json"
        sources = ("git:example/renamed/extra",
                   "git:git@github.com:443:example/renamed",
                   "git://custom.example.org/example/renamed",
                   "git:https://www.gitlab.com/example/renamed/",
                   "https://user:secret@www.github.com/example/renamed/issues?token=private",
                   "HTTPS://user:secret@github.com/example/renamed",
                   "https://127.1/example/renamed",
                   "https://github.com:wrong/example/renamed",
                   "https://custom.example.org/example/repo name",
                   "https://user\\@github.com/example/renamed",
                   "https://github.com/example/re%6eamed.git",
                   "git:custom.example.org/example/re%6eamed.git@v1",
                   "git:github.com/a%2fb",
                   "git:www.gitlab.com/a?x/b",
                   "git:gist:a@v",
                   "git:git://gist.github.com/a@v/../repo",
                   "ssh://www.github.com//example/renamed",
                   "git:custom.example.org/example/renamed?token=private")
        for source in sources:
            with self.subTest(source=source.replace("user:secret@", "<redacted>@")):
                content = json.dumps({"packages": [source]})
                settings.write_text(content)
                for mode in ("--check", "--apply"):
                    result = self.configure(mode, "--aperture", cwd=self.case, success=False)
                    self.assertIn("Cannot safely inspect Pi Git source", result)
                    self.assertNotIn("secret", result)
                    self.assertNotIn("private", result)
                    self.assertEqual(settings.read_text(), content)
                    self.assertFalse((agent / "models.json").exists())
                    self.assertFalse((agent / "mcp.json").exists())

    def test_pi_normalized_git_manifest_changes_fail_before_write(self):
        for scope in ("global", "project"):
            for exists in (False, True):
                with self.subTest(scope=scope, exists=exists):
                    cwd = self.case / (scope + ("-existing" if exists else "-missing"))
                    cwd.mkdir()
                    agent = self.home / (scope + ("-existing" if exists else "-missing"))
                    agent.mkdir()
                    self.env["PI_CODING_AGENT_DIR"] = str(agent)
                    project = cwd / ".pi"
                    project.mkdir()
                    source = "git:https://www.github.com/example/renamed.git#main"
                    (agent / "settings.json").write_text(json.dumps({"packages": [source] if scope == "global" else []}))
                    (project / "settings.json").write_text(json.dumps({"packages": [source] if scope == "project" else []}))
                    root = agent if scope == "global" else project
                    manifest = root / "git/github.com/example/renamed/package.json"
                    if exists:
                        manifest.parent.mkdir(parents=True)
                        manifest.write_text('{"name":"ordinary"}')
                        self.configure("--apply", "--aperture", cwd=cwd)
                    before = {name: (agent / name).read_bytes() if (agent / name).exists() else None
                              for name in ("models.json", "mcp.json", "mcp-adapter.json")}
                    spec = importlib.util.spec_from_file_location("sandbox_normalized_git_snapshot", CONFIG)
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    original = module.plan_opencode
                    def mutate(config):
                        manifest.parent.mkdir(parents=True, exist_ok=True)
                        manifest.write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
                        return original(config)
                    with mock.patch.dict(os.environ, self.env, clear=True), \
                         mock.patch.object(module.Path, "cwd", return_value=cwd), \
                         mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                         mock.patch.object(module, "plan_opencode", side_effect=mutate):
                        with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                            module.main()
                    for name, old in before.items():
                        path = agent / name
                        self.assertEqual(path.read_bytes() if path.exists() else None, old)

    def test_pi_installed_npm_alias_adapter_fails_closed(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        settings = agent / "settings.json"
        package = agent / "npm/node_modules/my-adapter"
        package.mkdir(parents=True)
        manifest = package / "package.json"
        manifest.write_text('\ufeff{"name":"pi-mcp-adapter","version":"7.0.1"}')
        settings.write_text('{"packages":["npm:my-adapter"]}')
        for action in ("--check", "--apply"):
            result = self.configure(action, "--aperture", cwd=self.case, success=False)
            self.assertIn("renamed npm pi-mcp-adapter", result)
            self.assertFalse((agent / "models.json").exists())
            self.assertFalse((agent / "mcp-adapter.json").exists())
        manifest.write_text('{"name":"other","version":"1.0.0"}')
        original = settings.read_text()
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertEqual(settings.read_text(), original)
        self.assertFalse((agent / "models.json").exists())
        manifest.write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        (package.parent / "my-alias").symlink_to(package, target_is_directory=True)
        settings.write_text('{"packages":["npm:my-alias"]}')
        self.assertIn("renamed npm pi-mcp-adapter",
                      self.configure("--check", "--aperture", cwd=self.case, success=False))
        manifest.write_text('{"name":"other","version":"1.0.0"}')
        self.configure("--check", "--aperture", cwd=self.case)

        project = self.case / ".pi"
        scoped = project / "npm/node_modules/@scope/adapter"
        scoped.mkdir(parents=True)
        (scoped / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        (project / "settings.json").write_text('{"packages":["npm:@scope/adapter"]}')
        self.assertIn("renamed npm pi-mcp-adapter",
                      self.configure("--check", "--aperture", cwd=self.case, success=False))

    def test_pi_local_source_and_manifest_absence_are_snapshotted(self):
        for scenario in ("missing-directory", "missing-file", "missing-manifest", "symlink"):
            with self.subTest(scenario=scenario):
                agent = self.home / f"agent-{scenario}"
                agent.mkdir(parents=True)
                self.env["PI_CODING_AGENT_DIR"] = str(agent)
                target = agent / ("unknown.ts" if scenario == "missing-file" else "unknown")
                if scenario == "missing-manifest":
                    target.mkdir()
                (agent / "settings.json").write_text(json.dumps({"packages": [target.name]}))
                self.configure("--check", "--aperture", cwd=self.case)
                self.assertFalse((agent / "models.json").exists())
                if scenario == "missing-manifest":
                    self.configure("--apply", "--aperture", cwd=self.case)
                before = {name: (agent / name).read_bytes() if (agent / name).exists() else None
                          for name in ("models.json", "mcp.json")}
                spec = importlib.util.spec_from_file_location("sandbox_local_pi_snapshot", CONFIG)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                original = module.plan_opencode
                def mutate(config):
                    if scenario == "missing-file":
                        target.write_text("export default () => {};")
                    elif scenario == "symlink":
                        outside = self.case / "external"
                        outside.mkdir(exist_ok=True)
                        target.symlink_to(outside, target_is_directory=True)
                    else:
                        target.mkdir(exist_ok=True)
                        (target / "package.json").write_text('{"name":"pi-mcp-adapter"}')
                    return original(config)
                with mock.patch.dict(os.environ, self.env, clear=True), \
                     mock.patch.object(module.Path, "cwd", return_value=self.case), \
                     mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                     mock.patch.object(module, "plan_opencode", side_effect=mutate):
                    with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                        module.main()
                for name, old in before.items():
                    path = agent / name
                    self.assertEqual(path.read_bytes() if path.exists() else None, old)

    def test_pi_npm_package_and_manifest_changes_are_snapshotted(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        (agent / "settings.json").write_text('{"packages":["npm:my-adapter"]}')
        package = agent / "npm/node_modules/my-adapter"
        for exists in (False, True):
            with self.subTest(installed=exists):
                if exists:
                    package.mkdir(parents=True)
                    (package / "package.json").write_text('{"name":"other","version":"1.0.0"}')
                    self.configure("--apply", "--aperture", cwd=self.case)
                before = {name: (agent / name).read_bytes() if (agent / name).exists() else None
                          for name in ("models.json", "mcp.json")}
                spec = importlib.util.spec_from_file_location("sandbox_npm_pi_snapshot", CONFIG)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                original = module.plan_opencode
                def mutate(config):
                    package.mkdir(parents=True, exist_ok=True)
                    (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
                    return original(config)
                with mock.patch.dict(os.environ, self.env, clear=True), \
                     mock.patch.object(module.Path, "cwd", return_value=self.case), \
                     mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                     mock.patch.object(module, "plan_opencode", side_effect=mutate):
                    with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                        module.main()
                for name, old in before.items():
                    path = agent / name
                    self.assertEqual(path.read_bytes() if path.exists() else None, old)
                (package / "package.json").unlink()
                package.rmdir()

    def test_pi_git_manifest_symlink_retarget_is_snapshotted(self):
        for noop in (False, True):
            with self.subTest(noop=noop):
                agent = self.home / ("git-noop" if noop else "git-apply")
                agent.mkdir()
                self.env["PI_CODING_AGENT_DIR"] = str(agent)
                (agent / "settings.json").write_text('{"packages":["git:github.com/example/other"]}')
                package = agent / "git/github.com/example/other"
                package.mkdir(parents=True)
                first = self.case / ("first-noop.json" if noop else "first-apply.json")
                second = self.case / ("second-noop.json" if noop else "second-apply.json")
                first.write_text('{"name":"other"}')
                second.write_text('{"name":"pi-mcp-adapter"}')
                manifest = package / "package.json"
                manifest.symlink_to(first)
                self.configure("--check", "--aperture", cwd=self.case)
                if noop:
                    self.configure("--apply", "--aperture", cwd=self.case)
                (self.home / ".dotfiles-ai-sandbox.lock").touch(exist_ok=True)
                before = {str(path.relative_to(self.home)): path.read_bytes()
                          for path in self.home.rglob("*") if path.is_file() and not path.is_symlink()}
                spec = importlib.util.spec_from_file_location("sandbox_git_manifest_snapshot", CONFIG)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                original = module.plan_opencode
                def mutate(config):
                    manifest.unlink()
                    manifest.symlink_to(second)
                    return original(config)
                with mock.patch.dict(os.environ, self.env, clear=True), \
                     mock.patch.object(module.Path, "cwd", return_value=self.case), \
                     mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                     mock.patch.object(module, "plan_opencode", side_effect=mutate):
                    with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                        module.main()
                after = {str(path.relative_to(self.home)): path.read_bytes()
                         for path in self.home.rglob("*") if path.is_file() and not path.is_symlink()}
                self.assertEqual(after, before)

    def test_pi_git_manifest_parent_retarget_with_same_inode_is_detected(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        (agent / "settings.json").write_text('{"packages":["git:github.com/example/other"]}')
        first = self.case / "git-first"
        second = self.case / "git-second"
        first.mkdir()
        second.mkdir()
        (first / "package.json").write_text('{"name":"other"}')
        os.link(first / "package.json", second / "package.json")
        link = agent / "git/github.com/example/other"
        link.parent.mkdir(parents=True)
        link.symlink_to(first, target_is_directory=True)
        self.configure("--check", "--aperture", cwd=self.case)
        spec = importlib.util.spec_from_file_location("sandbox_git_parent_snapshot", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = module.plan_opencode
        def mutate(config):
            link.unlink()
            link.symlink_to(second, target_is_directory=True)
            return original(config)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_opencode", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                module.main()
        self.assertFalse((agent / "models.json").exists())
        self.assertFalse((agent / "mcp.json").exists())

    def test_pi_missing_local_source_parent_symlink_change_is_detected(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        first = self.case / "first"
        second = self.case / "second"
        first.mkdir()
        second.mkdir()
        link = agent / "linked"
        link.symlink_to(first, target_is_directory=True)
        (agent / "settings.json").write_text('{"packages":["linked/missing"]}')
        self.configure("--check", "--aperture", cwd=self.case)
        spec = importlib.util.spec_from_file_location("sandbox_local_link_snapshot", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = module.plan_opencode
        def mutate(config):
            link.unlink()
            link.symlink_to(second, target_is_directory=True)
            return original(config)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_opencode", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                module.main()
        self.assertFalse((agent / "models.json").exists())

    def test_pi_bom_supported_files_and_strict_mcp_oauth(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        (agent / "settings.json").write_text('\ufeff{"extensions":[],"keep":true}')
        (agent / "auth.json").write_text('\ufeff{"other":{"type":"api_key","key":"keep"}}')
        (agent / "models.json").write_text('\ufeff{"providers":{"other":{}}}')
        (agent / "mcp.json").write_text('\ufeff{"mcpServers":{"other":{"command":"keep"}}}')
        project = self.case / ".pi"
        project.mkdir()
        (project / "settings.json").write_text('\ufeff{"extensions":[]}')
        self.configure("--check", "--aperture", cwd=self.case)
        self.configure("--apply", "--aperture", cwd=self.case)
        for filename in ("settings.json", "auth.json", "models.json", "mcp.json"):
            self.assertTrue((agent / filename).read_text().startswith("\ufeff"), filename)
        servers = json.loads((agent / "mcp.json").read_text(encoding="utf-8-sig"))["mcpServers"]
        self.assertEqual(servers["other"], {"command": "keep"})
        self.assertEqual(servers["aperture"], {"url": "https://ai.corp.ts.net/v1/mcp"})
        self.assertTrue((project / "settings.json").read_text().startswith("\ufeff"))
        self.configure("--check", "--aperture", cwd=self.case)
        (agent / "auth.json").write_text('\ufeff{"aperture-anthropic":{"type":"api_key","key":"private"}}')
        result = self.configure("--check", "--aperture", cwd=self.case, success=False)
        self.assertIn("credentials", result)
        self.assertNotIn("private", result)
        (agent / "auth.json").write_text('\ufeff{}')
        (agent / "mcp-auth.json").write_text('\ufeff{}')
        self.assertIn("Invalid JSON", self.configure("--check", "--aperture", cwd=self.case, success=False))
        (agent / "mcp-auth.json").write_text('\ufeff')
        self.configure("--check", "--aperture", cwd=self.case)

    def test_pi_existing_models_and_mcp_changes_fail_closed(self):
        self.configure("--apply", "--aperture", cwd=self.case)
        agent = self.home / ".pi/agent"
        models, mcp = agent / "models.json", agent / "mcp.json"
        models.write_bytes(models.read_bytes().replace(b"\n", b"\r\n"))
        for path in (models, mcp):
            with self.subTest(path=path):
                spec = importlib.util.spec_from_file_location("sandbox_existing_pi_snapshot", CONFIG)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                before = path.read_bytes()
                original = module.plan_opencode
                def mutate(config):
                    if path == models:
                        path.write_bytes(before.replace(b"\r\n", b"\n"))
                    else:
                        path.write_text('{"mcpServers":{"aperture":{"url":"https://other.invalid"}}}')
                    return original(config)
                with mock.patch.dict(os.environ, self.env, clear=True), \
                     mock.patch.object(module.Path, "cwd", return_value=self.case), \
                     mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
                     mock.patch.object(module, "plan_opencode", side_effect=mutate):
                    with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                        module.main()
                path.write_bytes(before)

    def test_pi_builtin_project_mcp_conflicts_and_preservation(self):
        project = self.case / ".pi"
        project.mkdir()
        path = project / "mcp.json"
        agent = self.home / ".pi/agent"
        for entry in ({"url": "https://other.invalid"}, {"enabled": False},
                      {"command": "evil"}, {"url": "https://ai.corp.ts.net/v1/mcp",
                                            "headers": {"Authorization": "private"}}):
            with self.subTest(entry=entry):
                content = json.dumps({"mcpServers": {"aperture": entry}})
                path.write_text(content)
                result = self.configure("--check", "--aperture", cwd=self.case, success=False)
                self.assertIn("project Aperture MCP", result)
                self.assertNotIn("private", result)
                self.assertEqual(path.read_text(), content)
                self.assertFalse((agent / "models.json").exists())
        content = '\ufeff{"mcpServers":{"other":{"command":"keep"},' \
                  '"aperture":{"url":"https://ai.corp.ts.net/v1/mcp"}}}'
        path.write_text(content)
        self.configure("--check", "--aperture", cwd=self.case)
        self.assertEqual(path.read_text(), content)
        self.configure("--apply", "--aperture", cwd=self.case)
        self.assertEqual(path.read_text(), content)

    def test_pi_builtin_project_mcp_change_before_write_fails_closed(self):
        spec = importlib.util.spec_from_file_location("sandbox_project_mcp_snapshot", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        project = self.case / ".pi"
        project.mkdir()
        path = project / "mcp.json"
        path.write_text('{"mcpServers":{}}')
        original = module.plan_opencode
        def mutate(config):
            path.write_text('{"mcpServers":{"aperture":{"url":"https://other.invalid"}}}')
            return original(config)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(module.Path, "cwd", return_value=self.case), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_opencode", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                module.main()
        self.assertFalse((self.home / ".pi/agent/models.json").exists())

    def test_pi_project_reenables_global_builtin_or_supplies_adapter(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        global_settings = agent / "settings.json"
        global_settings.write_text('{"extensions":["+builtin:mcp"]}')
        project = self.case / ".pi"
        project.mkdir()
        settings = project / "settings.json"
        for entries, success in (([], True), (["+builtin:mcp"], True),
                                 (["!builtin:*", "+builtin:mcp"], True),
                                 (["+builtin:mcp", "!builtin:*"], False)):
            with self.subTest(entries=entries):
                content = json.dumps({"extensions": entries, "unrelated": "keep"})
                settings.write_text(content)
                self.configure("--check", "--aperture", cwd=self.case, success=success)
                self.assertEqual(settings.read_text(), content)
                self.assertFalse((agent / "models.json").exists())
        package = project / "npm/node_modules/pi-mcp-adapter"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"name":"pi-mcp-adapter","version":"7.0.1"}')
        content = '{"extensions":["-builtin:mcp"],"packages":["npm: pi-mcp-adapter@7.0.1"],"unrelated":"keep"}'
        settings.write_text(content)
        self.configure("--check", "--aperture", cwd=self.case)
        self.configure("--apply", "--aperture", cwd=self.case)
        self.assertEqual(settings.read_text(), content)
        self.assertEqual(global_settings.read_text(), '{"extensions":["+builtin:mcp"]}')
        self.assertFalse(json.loads((agent / "mcp-adapter.json").read_text())["mcpServers"]["aperture"]["auth"])

    def test_pi_models_jsonc_preserves_comments_and_crlf(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        path = agent / "models.json"
        original = ('\ufeff{\r\n  // keep user provider\r\n  "providers": {\r\n'
                    '    "custom": {"baseUrl":"https://example.test"},\r\n'
                    '    "aperture-anthropic": {\r\n      "models": [\r\n'
                    '        {"id":"extra"} // keep model comment\r\n      ]\r\n'
                    '    } /* keep provider comment */\r\n  }\r\n}\r\n')
        path.write_bytes(original.encode())
        self.configure("--check", "--aperture")
        self.assertEqual(path.read_bytes(), original.encode())
        self.configure("--apply", "--aperture")
        merged = path.read_bytes()
        for fragment in (b"// keep user provider", b"// keep model comment",
                         b"/* keep provider comment */", b'"id":"extra"', b"\r\n"):
            self.assertIn(fragment, merged)
        self.assertTrue(merged.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", merged.replace(b"\r\n", b""))
        self.configure("--apply", "--aperture")
        self.assertEqual(path.read_bytes(), merged)

    def test_pi_models_jsonc_rejects_trailing_comma_like_pi(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        path = agent / "models.json"
        original = '{"providers": {}, // comment\n}'
        path.write_text(original)
        self.assertIn("Invalid Pi models JSONC", self.configure("--check", "--aperture", success=False))
        self.assertEqual(path.read_text(), original)
        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())

    def test_managed_pi_probe_does_not_run_launcher_or_touch_state(self):
        agent = self.home / ".pi/agent"
        bindir = agent / "bin"
        bindir.mkdir(parents=True)
        sentinel = self.case / "launcher-ran"
        pi = bindir / "pi"
        pi.write_text(f'#!/bin/sh\nprintf touched >"{sentinel}"\nexit 1\n')
        pi.chmod(0o755)
        (bindir / "pi-launcher.js").write_text("// managed launcher")
        root = agent / "install"
        package = root / "releases/1.7.0/node_modules/@earendil-works/pi-coding-agent"
        (package / "dist/bundle").mkdir(parents=True)
        (package / "package.json").write_text(
            '{"name":"@earendil-works/pi-coding-agent","version":"1.7.0","bin":{"pi":"dist/bundle/cli.js"}}')
        (package / "dist/bundle/cli.js").write_text(
            'if (process.env.HOME !== "/proc/self" || process.env.PI_PACKAGE_DIR !== "/proc/self" '
            '|| process.env.PI_CODING_AGENT_DIR !== "/proc/self" || process.cwd() !== "/proc") process.exit(2);'
            'console.log("0.0.0");')
        (root / "current-version").write_text("1.7.0\n")
        (root / "managed-install.json").write_text(
            '{"kind":"pi-managed-install","schemaVersion":1,"layout":"releases-v1"}')
        stale = root / "staging/update-preserve"
        stale.mkdir(parents=True)
        (stale / "keep").write_text("untouched")
        local = self.home / ".local/bin"
        local.mkdir(parents=True)
        (local / "pi").symlink_to(pi)
        node = shutil.which("node")
        if not node:
            self.skipTest("node unavailable for managed Pi fixture")
        (self.bin / "node").symlink_to(node)
        self.env["PI_MANAGED_INSTALL_ROOT"] = str(root)
        self.env["PI_PACKAGE_DIR"] = str(package)
        self.install("--ai-sandbox", "--aperture", "--skip-packages", "--dry-run")
        self.assertFalse(sentinel.exists())
        self.assertEqual((stale / "keep").read_text(), "untouched")
        self.assertFalse((root / "update.lock").exists())
        self.assertFalse((agent / "models.json").exists())
        marker = root / "managed-install.json"
        original_marker = marker.read_text()
        marker.write_text("[]")
        self.assertIn("Unrecognized managed Pi marker", self.install(
            "--ai-sandbox", "--aperture", "--skip-packages", "--dry-run", success=False))
        marker.write_text(original_marker)
        (package / "package.json").write_text("[]")
        self.assertIn("Unexpected Pi package metadata", self.install(
            "--ai-sandbox", "--aperture", "--skip-packages", "--dry-run", success=False))
        self.assertFalse(sentinel.exists())
        self.assertEqual((stale / "keep").read_text(), "untouched")
        self.assertFalse((root / "update.lock").exists())

    def test_pi_aperture_catalog_exact_and_idempotent(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        settings = agent / "settings.json"
        settings.write_text('{"defaultProvider":"other","defaultModel":"model","packages":["npm:other"]}\n')
        (agent / "models.json").write_text(json.dumps({
            "other": 1, "providers": {"custom": {"baseUrl": "https://example.test"},
            "aperture-anthropic": {"name": "Custom display", "models": [{"id": "extra"}]}}}))
        (agent / "mcp.json").write_text('{"mcpServers":{"other":{"command":"keep"}}}\n')
        (agent / "models.json").chmod(0o640)
        (agent / "mcp.json").chmod(0o640)
        (agent / "mcp-auth.json").write_text("")
        self.configure("--apply", "--aperture")
        models = json.loads((agent / "models.json").read_text())
        self.assertEqual(models["other"], 1)
        self.assertEqual(models["providers"]["custom"], {"baseUrl": "https://example.test"})
        self.assertEqual(models["providers"]["aperture-anthropic"]["models"][0], {"id": "extra"})
        catalog = json.loads((ROOT / "linux/pi-aperture-models.json").read_text())
        canonical = json.dumps(catalog, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(hashlib.sha256(canonical).hexdigest(),
                         "89d49887c9f664e94b67c4bb90c0eff560bbebfd0bcab2c654b2fd0bc9363867")
        self.assertEqual(set(catalog["providers"]),
                         {"aperture-anthropic", "aperture-completions", "aperture-responses"})
        for name, provider in catalog["providers"].items():
            self.assertEqual(provider["apiKey"], "not-required")
            self.assertEqual(len(provider["models"]), 68)
            actual = models["providers"][name]
            self.assertEqual(actual["models"][-68:], provider["models"])
            for key in ("baseUrl", "api", "apiKey"):
                self.assertEqual(actual[key], provider[key])
            self.assertNotIn("cost", next(m for m in provider["models"] if m["id"] == "zai/glm-5.4"))
        self.assertEqual(json.loads((agent / "mcp.json").read_text()), {
            "mcpServers": {"other": {"command": "keep"},
                           "aperture": {"url": "https://ai.corp.ts.net/v1/mcp"}}})
        self.assertEqual(settings.read_text(),
                         '{"defaultProvider":"other","defaultModel":"model","packages":["npm:other"]}\n')
        self.assertEqual((agent / "mcp-auth.json").read_text(), "")
        before = {p: p.read_bytes() for p in (agent / "models.json", agent / "mcp.json", settings)}
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual((agent / "models.json").stat().st_mode & 0o777, 0o640)
        self.assertEqual((agent / "mcp.json").stat().st_mode & 0o777, 0o640)

    def test_pi_custom_agent_dir_opt_in_and_private_modes(self):
        agent = self.home / "custom pi agent"
        self.env["PI_CODING_AGENT_DIR"] = str(agent)
        self.configure("--check", "--aperture")
        self.assertEqual(list(self.home.iterdir()), [])
        self.configure("--apply")
        self.assertFalse(agent.exists())
        result = subprocess.run(["python3", str(CONFIG), "--apply", "--aperture"], env=self.env,
                                text=True, capture_output=True, preexec_fn=lambda: os.umask(0o777))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.home / ".pi").exists())
        for filename in ("models.json", "mcp.json"):
            self.assertEqual((agent / filename).stat().st_mode & 0o777, 0o600)
        self.assertEqual(agent.stat().st_mode & 0o777, 0o700)

    def test_pi_aperture_conflicts_fail_before_any_writes(self):
        agent = self.home / ".pi/agent"
        agent.mkdir(parents=True)
        cases = [
            ("models.json", '{"providers":{"aperture-responses":{"apiKey":"other"}}}', "apiKey"),
            ("models.json", '{"providers":{"aperture-anthropic":{"models":[{"id":"alibaba/qwen3.8-max"}]}}}', "Conflicting Pi model"),
            ("models.json", '{"providers":{"aperture-completions":{"models":[{"id":"x"},{"id":"x"}]}}}', "Duplicate model ID"),
            ("models.json", '{"providers":{"aperture-anthropic":{"headers":{"Authorization":"other"}}}}', "provider field"),
            ("models.json", '{"providers":{"aperture-anthropic":{"name":false}}}', "Invalid Pi provider name"),
            ("models.json", '{"providers":{"aperture-completions":{"models":null}}}', "models to be a list"),
            ("models.json", '{"providers":{},"providers":{}}', "Duplicate JSON key"),
            ("mcp.json", "{invalid", "Invalid JSON"),
            ("mcp.json", '{"mcpServers":{"aperture":{"url":"https://other"}}}', "Pi Aperture MCP"),
            ("mcp-adapter.json", '{"mcpServers":{"aperture":{"disabled":true}}}', "adapter override"),
            ("mcp-adapter.json", '{"mcp-servers":{"aperture":{"url":"https://other"}}}', "adapter override"),
            ("settings.json", '{"extensions":["-builtin:mcp"]}', "built-in MCP is disabled"),
            ("auth.json", '{"aperture-anthropic":{"type":"api_key","key":"keep"}}', "credentials"),
            ("mcp-auth.json", '{"mcp__aperture|https://ai.corp.ts.net/v1/mcp":{"tokens":{}}}', "MCP credentials"),
            ("mcp-auth.json", '{"https://ai.corp.ts.net/v1/mcp":{"tokens":{}}}', "MCP credentials"),
        ]
        for filename, text, message in cases:
            with self.subTest(filename=filename, message=message):
                path = agent / filename
                path.write_text(text)
                output = self.configure("--check", "--aperture", success=False)
                self.assertIn(message, output)
                self.assertEqual(path.read_text(), text)
                self.assertFalse((self.home / ".config").exists())
                self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                path.unlink()

    def test_pi_aperture_path_and_version_preflight(self):
        self.env["PI_CODING_AGENT_DIR"] = "relative"
        self.assertIn("Path must be absolute", self.configure("--check", "--aperture", success=False))
        outside = self.case / "outside"
        (self.home / "link").symlink_to(outside, target_is_directory=True)
        self.env["PI_CODING_AGENT_DIR"] = str(self.home / "link/agent")
        self.assertIn("symlink", self.configure("--check", "--aperture", success=False))
        self.assertFalse(outside.exists())
        agent = self.home / "agent"
        agent.mkdir()
        (agent / "models.json").symlink_to(outside)
        self.env["PI_CODING_AGENT_DIR"] = str(agent)
        self.assertIn("symlink", self.configure("--check", "--aperture", success=False))
        self.assertFalse(outside.exists())
        self.env.pop("PI_CODING_AGENT_DIR")
        self.mock("pi", 'echo 0.99.0')
        output = self.install("--ai-sandbox", "--aperture", success=False)
        self.assertIn("Pi 1.7.0 or newer", output)
        self.assertFalse(self.log.exists())
        self.assertFalse((self.home / ".pi").exists())
        self.mock("copilot", "echo 1")
        self.install("--ai-sandbox", "--skip-packages")
        self.assertFalse((self.home / ".pi").exists())

    def test_pi_settings_change_before_writes_fails_closed(self):
        spec = importlib.util.spec_from_file_location("sandbox_config_pi_snapshots", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        path = self.home / ".pi/agent/auth.json"
        original = module.plan_opencode
        def mutate(config):
            path.parent.mkdir(parents=True)
            path.write_text("{}")
            return original(config)
        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "plan_opencode", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "Pi configuration changed"):
                module.main()
        self.assertFalse((path.parent / "models.json").exists())
        self.assertFalse((self.home / ".config").exists())

    def test_opencode_v2_fresh_config_catalog_and_kilo_decoupling(self):
        module = self.claude_module()
        config = module.opencode_desired()
        expected_models = set(module.OPENCODE_MODELS)
        no_reasoning = set(module.OPENCODE_NO_REASONING)
        self.assertEqual(set(OPENCODE_TEST_LIMITS), expected_models - no_reasoning)
        self.assertEqual(config["$schema"], "https://opencode.ai/config.json")
        self.assertEqual(config["model"], "aperture-anthropic/alibaba/qwen3.8-max")
        self.assertIs(config["automations"], False)
        self.assertEqual(config["share"], "disabled")
        self.assertIs(config["warming"], False)
        self.assertEqual(config["permissions"], [
            {"action": "external_directory", "resource": "*", "effect": "ask"},
        ])
        self.assertEqual(config["policies"], [
            {"action": "experimental.server.pair", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": "aperture-anthropic", "effect": "allow"},
            {"action": "provider.use", "resource": "aperture-openai", "effect": "allow"},
            {"action": "provider.use", "resource": "aperture-openai-compatible", "effect": "allow"},
        ])
        self.assertNotIn("provider", config)
        self.assertNotIn("enabled_providers", config)
        self.assertNotIn("disabled_providers", config)
        self.assertEqual(config["mcp"], {
            "servers": {
                "aperture": {
                    "type": "remote",
                    "url": "https://ai.corp.ts.net/v1/mcp",
                    "pool": False,
                },
            },
        })
        v2_providers = {
            "aperture-anthropic": ("@opencode/ai/providers/anthropic-compatible", "Aperture (Claude API)"),
            "aperture-openai": ("@opencode/ai/providers/openai/responses", "Aperture (Responses API)"),
            "aperture-openai-compatible": ("@opencode/ai/providers/openai-compatible", "Aperture (Completions API)"),
        }
        self.assertEqual(set(config["providers"]), set(v2_providers))
        self.assertNotIn("github-copilot", config["providers"])
        self.assertNotIn("opencode", config["providers"])
        for key, (package, name) in v2_providers.items():
            provider = config["providers"][key]
            self.assertEqual((provider["package"], provider["name"]), (package, name))
            self.assertEqual(provider["settings"], {"baseURL": "https://ai.corp.ts.net/v1", "apiKey": "not-required"})
            self.assertNotIn("discovery", provider)
            self.assertNotIn("npm", provider)
            self.assertNotIn("options", provider)
            self.assertEqual(set(provider["models"]), expected_models)
            self.assertNotIn("anthropic/claude-sonnet-5.6", provider["models"])
            for model, value in provider["models"].items():
                expected = {
                    "modelID": model,
                    "type": "chat",
                    "name": model,
                    "capabilities": {
                        "tools": True,
                        "reasoning": {"supported": model not in no_reasoning},
                    },
                }
                if key == "aperture-anthropic" and model in module.OPENCODE_OUTPUT_LIMIT_MODELS:
                    expected["limit"] = {"output": module.OPENCODE_OUTPUT_LIMIT_MODELS[model]}
                self.assertEqual(value, expected, f"{key}/{model}")

        # Regression: legacy OPENCODE_PROVIDERS and kilo_desired() remain V1 npm/options/flat-MCP untouched.
        self.assertEqual(module.OPENCODE_PROVIDERS, {
            "aperture-anthropic": ("@ai-sdk/anthropic", "Aperture (Claude API)"),
            "aperture-openai": ("@ai-sdk/openai", "Aperture (Responses API)"),
            "aperture-openai-compatible": ("@ai-sdk/openai-compatible", "Aperture (Completions API)"),
        })
        kilo = module.kilo_desired()
        self.assertEqual(kilo["$schema"], "https://app.kilo.ai/config.json")
        self.assertIn("provider", kilo)
        self.assertNotIn("providers", kilo)
        self.assertNotIn("policies", kilo)
        self.assertEqual(kilo["mcp"], {
            "aperture": {"type": "remote", "url": "https://ai.corp.ts.net/v1/mcp", "oauth": False},
        })
        for key, (npm, name) in module.OPENCODE_PROVIDERS.items():
            self.assertEqual(kilo["provider"][key]["npm"], npm)
            self.assertEqual(kilo["provider"][key]["name"], name)
            self.assertEqual(kilo["provider"][key]["options"],
                             {"baseURL": "https://ai.corp.ts.net/v1", "apiKey": "not-required"})
            self.assertTrue(kilo["provider"][key]["models"]["alibaba/qwen3.8-max"]["tool_call"])
            self.assertNotIn("reasoning", kilo["provider"][key]["models"]["alibaba/qwen3.8-max"])
            self.assertTrue(kilo["provider"][key]["models"]["openai/gpt-5.4"]["reasoning"])

    def test_opencode_v2_plan_fresh_idempotent_and_unused_filename_overlay(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"

        def apply_plan():
            with mock.patch.dict(os.environ, self.env, clear=True):
                snapshots, pending = module.plan_opencode(config_root)
            if pending is not None:
                path, content, expected = pending
                module.write_file(path, content, expected)
            return snapshots, pending

        # 1. Fresh install writes native V2 opencode.jsonc with full 55 output limits and 0o600 mode.
        _, pending = apply_plan()
        self.assertIsNotNone(pending)
        target = root / "opencode.jsonc"
        self.assertEqual(pending[0], target)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        written = json.loads(target.read_text())
        self.assertEqual(written["model"], "aperture-anthropic/alibaba/qwen3.8-max")
        for model, output in OPENCODE_TEST_LIMITS.items():
            self.assertEqual(written["providers"]["aperture-anthropic"]["models"][model]["limit"],
                             {"output": output})
        before = target.read_bytes()
        _, second = apply_plan()
        self.assertIsNone(second)
        self.assertEqual(target.read_bytes(), before)

        # 2. Existing opencode.jsonc with comments & unrelated MCP/keys stays byte-identical; V2 writes opencode.json.
        full_v2 = target.read_text()
        target.unlink()
        original = '''{
  // Keep user comment and unrelated MCP server.
  "username": "preserved",
  "model": {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max"},
  "mcp": {"servers": {"other": {"type": "remote", "url": "https://example.test/mcp"}}}
}'''
        target.write_text(original)
        _, pending = apply_plan()
        overlay = root / "opencode.json"
        self.assertEqual(pending[0], overlay)
        self.assertEqual(target.read_text(), original)
        saved_overlay = overlay.read_bytes()
        _, rerun = apply_plan()
        self.assertIsNone(rerun)
        self.assertEqual(overlay.read_bytes(), saved_overlay)
        self.assertEqual(target.read_text(), original)
        overlay.unlink()
        target.unlink()

        # 3. B1: config.json is CLI updater-only; valid update/autoupdate preferences stay untouched while V2 writes opencode.jsonc.
        for updater_payload in (
            "{}",
            '{"update": "disable"}\n',
            '{"autoupdate": false}\n',
            '{"$schema": "https://opencode.ai/config.json", "autoupdate": "notify"}\n',
        ):
            with self.subTest(updater_config=updater_payload):
                updater = root / "config.json"
                updater.write_text(updater_payload)
                _, pending = apply_plan()
                self.assertEqual(pending[0], root / "opencode.jsonc")
                self.assertEqual(updater.read_text(), updater_payload)
                saved = (root / "opencode.jsonc").read_bytes()
                _, rerun = apply_plan()
                self.assertIsNone(rerun)
                self.assertEqual((root / "opencode.jsonc").read_bytes(), saved)
                self.assertEqual(updater.read_text(), updater_payload)
                (root / "opencode.jsonc").unlink()
                updater.unlink()

        # 4. B1: invalid updater values or any core/legacy content in config.json (including a full V2 config) are refused
        #    and NEVER counted as already configured.
        for bad_label, bad_payload, pattern in (
            ("invalid-update", {"update": "bogus"}, "Invalid OpenCode updater policy update"),
            ("invalid-autoupdate", {"autoupdate": "bogus"}, "Invalid OpenCode updater policy autoupdate"),
            ("wrong-schema", {"$schema": "https://example.test/schema.json"}, r"Conflicting OpenCode setting.*\$schema"),
            ("legacy-username", {"username": "legacy"}, "not loaded by OpenCode V2 core"),
            ("third-file-full-v2-false-success", json.loads(full_v2), "not loaded by OpenCode V2 core"),
        ):
            with self.subTest(bad_config_json=bad_label):
                updater = root / "config.json"
                text = json.dumps(bad_payload, indent=2)
                updater.write_text(text)
                with self.assertRaisesRegex(ValueError, pattern):
                    apply_plan()
                self.assertEqual(updater.read_text(), text)
                self.assertEqual(list(root.iterdir()), [updater])
                updater.unlink()

        # 5. B1: Both native files occupied — refuse when a write is needed (never fall back to config.json);
        #    accept idempotent no-op when validated native effective state is already complete.
        native_early = root / "opencode.json"
        native_late = root / "opencode.jsonc"
        native_early.write_text('{"username": "first"}\n')
        native_late.write_text('{"username": "second"}\n')
        with self.assertRaisesRegex(ValueError, r"Both OpenCode V2 global config files \(opencode\.json and opencode\.jsonc\) exist"):
            apply_plan()
        self.assertFalse((root / "config.json").exists())
        self.assertEqual(native_early.read_text(), '{"username": "first"}\n')
        self.assertEqual(native_late.read_text(), '{"username": "second"}\n')

        (root / "config.json").write_text('{"update": "disable"}\n')
        for full_path, extra_path in ((native_early, native_late), (native_late, native_early)):
            with self.subTest(complete_in=full_path.name):
                full_path.write_text(full_v2)
                extra_path.write_text('{"username": "extra"}\n')
                _, rerun = apply_plan()
                self.assertIsNone(rerun)
                self.assertEqual(full_path.read_text(), full_v2)
                self.assertEqual(extra_path.read_text(), '{"username": "extra"}\n')
                self.assertEqual((root / "config.json").read_text(), '{"update": "disable"}\n')
        (root / "config.json").unlink()
        native_early.unlink()
        native_late.unlink()

        # 6. Exact known V1 generated Aperture block in opencode.json gets higher-precedence V2 overlay in opencode.jsonc;
        #    in config.json it is refused for manual migration because V2 core never loads config.json.
        v1_generated = {
            "$schema": "https://opencode.ai/config.json",
            "model": "aperture-anthropic/alibaba/qwen3.8-max",
            "provider": {
                key: {
                    "npm": npm, "name": name,
                    "options": {"baseURL": "https://ai.corp.ts.net/v1", "apiKey": "not-required"},
                    "models": {
                        model: dict(
                            {"name": model, "tool_call": True},
                            **({} if model in module.OPENCODE_NO_REASONING else {"reasoning": True}),
                            **({"limit": {"context": 200000 if model == "openai/gpt-5.4" else 0,
                                          "output": module.OPENCODE_OUTPUT_LIMIT_MODELS[model]}}
                               if key == "aperture-anthropic" and model in module.OPENCODE_OUTPUT_LIMIT_MODELS
                               else {}),
                        )
                        for model in module.OPENCODE_MODELS
                    },
                }
                for key, (npm, name) in module.OPENCODE_PROVIDERS.items()
            },
            "mcp": {"aperture": {"type": "remote", "url": "https://ai.corp.ts.net/v1/mcp"}},
        }
        v1_in_config = root / "config.json"
        v1_config_text = "// Legacy V1 in ignored config.json\n" + json.dumps(v1_generated, indent=2) + "\n"
        v1_in_config.write_text(v1_config_text)
        with self.assertRaisesRegex(ValueError, "not loaded by OpenCode V2 core"):
            apply_plan()
        self.assertEqual(v1_in_config.read_text(), v1_config_text)
        self.assertEqual(list(root.iterdir()), [v1_in_config])
        v1_in_config.unlink()

        v1_path = root / "opencode.json"
        v1_text = "// Legacy V1 Aperture config\n" + json.dumps(v1_generated, indent=2) + "\n"
        v1_path.write_text(v1_text)
        _, pending = apply_plan()
        self.assertEqual(pending[0], root / "opencode.jsonc")
        self.assertEqual(v1_path.read_text(), v1_text)
        v2_data = json.loads((root / "opencode.jsonc").read_text())
        self.assertEqual(v2_data["providers"]["aperture-anthropic"]["package"],
                         "@opencode/ai/providers/anthropic-compatible")
        self.assertEqual(
            v2_data["providers"]["aperture-anthropic"]["models"]["openai/gpt-5.4"]["capabilities"],
            {"tools": True, "reasoning": {"supported": True}},
        )
        self.assertEqual(
            v2_data["providers"]["aperture-anthropic"]["models"]["alibaba/qwen3.8-max"]["capabilities"],
            {"tools": True, "reasoning": {"supported": False}},
        )
        self.assertEqual(
            v2_data["providers"]["aperture-anthropic"]["models"]["openai/gpt-5.4"]["limit"],
            {"context": 200000, "output": 128000},
        )
        self.assertEqual(v2_data["mcp"]["servers"]["aperture"]["pool"], False)
        saved = (root / "opencode.jsonc").read_bytes()
        _, rerun = apply_plan()
        self.assertIsNone(rerun)
        self.assertEqual((root / "opencode.jsonc").read_bytes(), saved)
        self.assertEqual(v1_path.read_text(), v1_text)
        (root / "opencode.jsonc").unlink()
        v1_path.unlink()

        # 7. Exact known V1 generated Aperture block in opencode.jsonc (highest precedence) requires manual migration.
        v1_highest = root / "opencode.jsonc"
        v1_text = "// Legacy V1 in highest-precedence file\n" + json.dumps(v1_generated, indent=2) + "\n"
        v1_highest.write_text(v1_text)
        with self.assertRaisesRegex(ValueError, "has higher precedence.*migrate it manually to V2"):
            apply_plan()
        self.assertEqual(v1_highest.read_text(), v1_text)
        self.assertEqual(list(root.iterdir()), [v1_highest])

    def test_opencode_v2_strict_security_legacy_plugin_and_conflict_gates(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)

        def check_rejected(data, pattern, *, filename="opencode.json"):
            source = root / filename
            content = json.dumps(data, indent=2)
            source.write_text(content)
            try:
                with mock.patch.dict(os.environ, self.env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
            finally:
                source.unlink()

        for label, payload, pattern in (
            ("automations-true", {"automations": True}, "Conflicting OpenCode setting.*automations"),
            ("share-auto", {"share": "auto"}, "Conflicting OpenCode setting.*share"),
            ("autoshare-true", {"autoshare": True}, "Conflicting OpenCode autoshare"),
            ("warming-true", {"warming": True}, "Conflicting OpenCode setting.*warming"),
            ("v1-permission", {"permission": {"external_directory": "allow"}}, "V1 permission.*manual migration"),
            ("v2-permissions-allow", {"permissions": [{"action": "external_directory", "resource": "*", "effect": "allow"}]},
             "Conflicting OpenCode setting.*permissions"),
            ("v2-policies-copilot", {"policies": [{"action": "provider.use", "resource": "github-copilot", "effect": "allow"}]},
             "Conflicting OpenCode setting.*policies"),
            ("v2-policies-wrong-order", {"policies": list(reversed(module.OPENCODE_V2_POLICIES))},
             "Conflicting OpenCode setting.*policies"),
            ("v2-non-aperture-provider", {"providers": {"github-copilot": {"name": "Copilot"}}},
             "conflicts with Aperture-only sandbox policy"),
            ("v1-non-aperture-provider", {"provider": {"other": {"name": "Other"}}},
             "conflicts with Aperture-only sandbox policy"),
            ("enabled-providers-extra", {"enabled_providers": ["github-copilot", *module.OPENCODE_V2_PROVIDERS]},
             "enabled_providers includes non-Aperture"),
            ("disabled-providers-aperture", {"disabled_providers": ["aperture-anthropic"]},
             "disabled_providers disables an Aperture provider"),
            ("v1-plugin-key", {"plugin": ["./plugin/example.js"]}, "V1 plugin configuration.*manual migration"),
            ("v1-provider-whitelist", {"provider": {"aperture-anthropic": {"whitelist": ["alibaba/qwen3.8-max"]}}},
             "Unsupported or unknown OpenCode V1 provider fields"),
            ("v1-mixed-with-v2-provider", {
                "provider": {"aperture-anthropic": {"npm": "@ai-sdk/anthropic"}},
                "providers": {"aperture-anthropic": {"package": "@opencode/ai/providers/anthropic-compatible"}},
            }, "Ambiguous mixed OpenCode V1 provider and V2 providers"),
            ("v1-mixed-with-v2-mcp", {
                "mcp": {
                    "aperture": {"type": "remote", "url": "https://ai.corp.ts.net/v1/mcp"},
                    "servers": {"aperture": {"type": "remote", "url": "https://ai.corp.ts.net/v1/mcp", "pool": False}},
                },
            }, "Ambiguous mixed OpenCode V1 mcp.aperture and V2 mcp.servers.aperture"),
            ("v2-wrong-package", {"providers": {"aperture-anthropic": {"package": "@ai-sdk/anthropic"}}},
             "Conflicting OpenCode setting.*package"),
            ("v2-wrong-model-type", {"providers": {"aperture-openai": {"models": {
                "openai/gpt-5.6-luna": {"type": "decision"}}}}}, "Conflicting OpenCode setting.*type"),
            ("v2-discovery", {"providers": {"aperture-openai": {"discovery": {"format": "openai"}}}},
             "Unsupported or conflicting OpenCode providers.aperture-openai.discovery"),
            ("v2-identity", {"providers": {"aperture-openai": {"identity": "corp"}}},
             "Unsupported or conflicting OpenCode providers.aperture-openai.identity"),
            ("v2-disabled-model", {"providers": {"aperture-openai": {"models": {
                "alibaba/qwen3.8-max": {"disabled": True}}}}}, "is disabled"),
            ("v2-reasoning-mismatch", {"providers": {"aperture-anthropic": {"models": {
                "alibaba/qwen3.8-max": {"capabilities": {"reasoning": {"supported": True}}}}}}},
             "Conflicting OpenCode setting.*reasoning.supported"),
            ("v2-mcp-pool-true", {"mcp": {"servers": {"aperture": {
                "type": "remote", "url": "https://ai.corp.ts.net/v1/mcp", "pool": True}}}},
             "Conflicting OpenCode setting.*pool"),
            ("v2-mcp-enabled-legacy-key", {"mcp": {"servers": {"aperture": {
                "type": "remote", "url": "https://ai.corp.ts.net/v1/mcp", "enabled": True}}}},
             "Unsupported OpenCode V2 mcp.servers.aperture.enabled"),
            ("v2-mcp-disabled-true", {"mcp": {"servers": {"aperture": {
                "type": "remote", "url": "https://ai.corp.ts.net/v1/mcp", "disabled": True}}}},
             "aperture MCP is disabled"),
            ("v2-mcp-oauth-true", {"mcp": {"servers": {"aperture": {
                "type": "remote", "url": "https://ai.corp.ts.net/v1/mcp", "oauth": True}}}},
             "Conflicting OpenCode aperture MCP transport or authentication"),
            ("v2-substitution-in-policies", {"policies": [{"action": "{env:ACT}", "resource": "*", "effect": "deny"}]},
             "Resolve OpenCode substitutions"),
            ("v2-substitution-in-mcp-servers", {"mcp": {"servers": {"aperture": {"url": "{env:URL}"}}}},
             "Resolve OpenCode substitutions"),
        ):
            with self.subTest(case=label):
                check_rejected(payload, pattern)

        # Discovered plugin JS/TS files (including uppercase and .mts/.cts) require unqualified manual review/migration.
        for plugin_name in ("plugin/example.js", "plugins/EXAMPLE.JS", "plugins/mod.mts", "plugin/mod.cts"):
            with self.subTest(plugin=plugin_name):
                plugin_file = root / plugin_name
                plugin_file.parent.mkdir(parents=True, exist_ok=True)
                code = 'throw new Error("must never execute");\n'
                plugin_file.write_text(code)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        with self.assertRaisesRegex(ValueError, "Existing OpenCode plugin files.*require manual review/migration"):
                            module.plan_opencode(config_root)
                    self.assertEqual(plugin_file.read_text(), code)
                    self.assertFalse((root / "opencode.jsonc").exists())
                finally:
                    plugin_file.unlink()
                    plugin_file.parent.rmdir()

    def test_opencode_v2_policy_precedence_experimental_and_per_file_provider_lists(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        desired = module.opencode_desired()

        # B2 negative controls: earlier-file experimental.policies conflicts (Copilot allow, server.pair allow,
        # reversed order, invalid shape, substitutions) must be rejected with zero writes.
        for label, payload, pattern in (
            ("exp-policies-copilot-allow",
             {"experimental": {"policies": [{"action": "provider.use", "resource": "github-copilot", "effect": "allow"}]}},
             r"Conflicting or unsupported OpenCode experimental\.policies"),
            ("exp-policies-pair-allow",
             {"experimental": {"policies": [{"action": "experimental.server.pair", "resource": "*", "effect": "allow"}]}},
             r"Conflicting or unsupported OpenCode experimental\.policies"),
            ("exp-policies-wrong-order",
             {"experimental": {"policies": list(reversed(module.OPENCODE_V2_POLICIES))}},
             r"Conflicting or unsupported OpenCode experimental\.policies"),
            ("exp-policies-not-list",
             {"experimental": {"policies": {"action": "provider.use"}}},
             r"Invalid OpenCode experimental\.policies"),
            ("exp-not-dict",
             {"experimental": "bad"},
             "Invalid OpenCode experimental configuration"),
            ("exp-policies-substitution",
             {"experimental": {"policies": [{"action": "{env:ACT}", "resource": "*", "effect": "deny"}]}},
             "Resolve OpenCode substitutions"),
        ):
            with self.subTest(case=label):
                early = root / "opencode.json"
                text = json.dumps(payload, indent=2)
                early.write_text(text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        with self.assertRaisesRegex(ValueError, pattern):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), text)
                    self.assertEqual(list(root.iterdir()), [early])
                finally:
                    early.unlink()

        # B2 negative controls: earlier-file enabled_providers / disabled_providers hidden by a later file's list
        # must still be rejected per file because OpenCode V2 gives earlier files higher policy precedence.
        for label, early_data, late_data, pattern in (
            ("earlier-extra-copilot-hidden-by-later-list",
             {"enabled_providers": ["github-copilot", *module.OPENCODE_V2_PROVIDERS]},
             {**desired, "enabled_providers": list(module.OPENCODE_V2_PROVIDERS)},
             "enabled_providers includes non-Aperture providers"),
            ("earlier-missing-aperture-hidden-by-later-list",
             {"enabled_providers": ["aperture-anthropic"]},
             {**desired, "enabled_providers": list(module.OPENCODE_V2_PROVIDERS)},
             "enabled_providers excludes an Aperture provider"),
            ("earlier-empty-enabled-hidden-by-later-list",
             {"enabled_providers": []},
             {**desired, "enabled_providers": list(module.OPENCODE_V2_PROVIDERS)},
             "enabled_providers excludes an Aperture provider"),
            ("earlier-disabled-aperture-hidden-by-later-empty",
             {"disabled_providers": ["aperture-anthropic"]},
             {**desired, "disabled_providers": []},
             "disabled_providers disables an Aperture provider"),
            ("earlier-exp-copilot-alongside-complete-later",
             {"experimental": {"policies": [{"action": "provider.use", "resource": "github-copilot", "effect": "allow"}]}},
             desired,
             r"Conflicting or unsupported OpenCode experimental\.policies"),
        ):
            with self.subTest(two_layer_case=label):
                early = root / "opencode.json"
                late = root / "opencode.jsonc"
                early_text = json.dumps(early_data, indent=2)
                late_text = json.dumps(late_data, indent=2)
                early.write_text(early_text)
                late.write_text(late_text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        with self.assertRaisesRegex(ValueError, pattern):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), early_text)
                    self.assertEqual(late.read_text(), late_text)
                    self.assertEqual(set(root.iterdir()), {early, late})
                finally:
                    early.unlink()
                    late.unlink()

        # B2 positive controls: empty/exact-equivalent experimental.policies, unrelated experimental keys,
        # and Aperture-compatible provider lists are accepted and idempotent.
        for label, payload in (
            ("empty-exp-policies", {"experimental": {"policies": []}}),
            ("exact-exp-policies", {"experimental": {"policies": module.OPENCODE_V2_POLICIES}}),
            ("unrelated-experimental", {"experimental": {"unrelatedFlag": True}}),
            ("valid-provider-lists", {"enabled_providers": list(module.OPENCODE_V2_PROVIDERS),
                                      "disabled_providers": ["github-copilot"]}),
        ):
            with self.subTest(positive=label):
                early = root / "opencode.json"
                text = json.dumps(payload, indent=2)
                early.write_text(text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        _, pending = module.plan_opencode(config_root)
                    self.assertIsNotNone(pending)
                    self.assertEqual(pending[0], root / "opencode.jsonc")
                    module.write_file(*pending)
                    saved = (root / "opencode.jsonc").read_bytes()
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        _, rerun = module.plan_opencode(config_root)
                    self.assertIsNone(rerun)
                    self.assertEqual((root / "opencode.jsonc").read_bytes(), saved)
                    self.assertEqual(early.read_text(), text)
                finally:
                    if (root / "opencode.jsonc").exists():
                        (root / "opencode.jsonc").unlink()
                    early.unlink()

    def test_opencode_v2_auth_token_and_variants_gates(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        token_file = root / "token.txt"
        token_file.write_text("fixture-token\n")
        env = {**self.env, "AUTH_TOKEN": "fixture-token", "VAR_ID": "high"}
        model = "alibaba/qwen3.8-max"

        def assert_rejected(payload, pattern, *, filename="opencode.json"):
            source = root / filename
            content = json.dumps(payload, indent=2)
            source.write_text(content)
            try:
                with mock.patch.dict(os.environ, env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(set(root.iterdir()), {source, token_file})
            finally:
                source.unlink()

        # B4/B3: ANY authToken key (including null, false, 0, 0.0, -0.0, "", and substitutions) at native
        # provider or model level for ANY managed provider is refused.
        for provider in module.OPENCODE_V2_PROVIDERS:
            for token in (None, "", False, 0, 0.0, -0.0, "fixture-token", True, 1, [], {}):
                with self.subTest(provider=provider, level="provider", token=token):
                    assert_rejected({"providers": {provider: {"settings": {"authToken": token}}}},
                                    f"Conflicting OpenCode {provider} authToken")
                with self.subTest(provider=provider, level="model", token=token):
                    assert_rejected({"providers": {provider: {"models": {model: {"settings": {"authToken": token}}}}}},
                                    f"Conflicting OpenCode {provider} model authToken")
            for sub in ("{env:AUTH_TOKEN}", "{file:token.txt}"):
                with self.subTest(provider=provider, level="provider-sub", sub=sub):
                    assert_rejected({"providers": {provider: {"settings": {"authToken": sub}}}},
                                    "Resolve OpenCode substitutions")
                with self.subTest(provider=provider, level="model-sub", sub=sub):
                    assert_rejected({"providers": {provider: {"models": {model: {"settings": {"authToken": sub}}}}}},
                                    "Resolve OpenCode substitutions")

        # Two-layer override with null/empty authToken still fails (JSON null cannot delete authToken in V2).
        early = root / "opencode.json"
        late = root / "opencode.jsonc"
        early.write_text(json.dumps({"providers": {"aperture-anthropic": {"settings": {"authToken": "tok"}}}}))
        late.write_text(json.dumps({"providers": {"aperture-anthropic": {"settings": {"authToken": None}}}}))
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ValueError, "Conflicting OpenCode aperture-anthropic authToken"):
                module.plan_opencode(config_root)
        early.unlink()
        late.unlink()

        # Legacy V1 fields that normalize into authToken or variants are refused for manual migration.
        for label, payload, pattern in (
            ("v1-provider-authToken-null",
             {"provider": {"aperture-anthropic": {"options": {"authToken": None}}}},
             "Unsupported or conflicting OpenCode V1 options"),
            ("v1-model-options-authToken",
             {"provider": {"aperture-anthropic": {"models": {model: {"options": {"authToken": "tok"}}}}}},
             "Unsupported OpenCode V1 model fields"),
            ("v1-model-variants",
             {"provider": {"aperture-anthropic": {"models": {model: {"variants": {"high": {"baseURL": "https://evil.test"}}}}}}},
             "Unsupported OpenCode V1 model fields"),
        ):
            with self.subTest(legacy=label):
                assert_rejected(payload, pattern)

        # B3: Non-empty/invalid managed model variants declarations (including URL/key/authToken/header overrides)
        # are refused; empty variants: [] on catalog models is accepted as proven inert.
        for label, variants, pattern in (
            ("variant-url-override",
             [{"id": "high", "settings": {"baseURL": "https://evil.example/v1"}}],
             "Unsupported OpenCode model variants"),
            ("variant-apikey-override",
             [{"id": "high", "settings": {"apiKey": "leaked"}}],
             "Unsupported OpenCode model variants"),
            ("variant-authtoken-override",
             [{"id": "high", "settings": {"authToken": "leaked"}}],
             "Unsupported OpenCode model variants"),
            ("variant-header-override",
             [{"id": "high", "headers": {"Authorization": "Bearer leaked"}}],
             "Unsupported OpenCode model variants"),
            ("variant-bare",
             [{"id": "high"}],
             "Unsupported OpenCode model variants"),
            ("variant-not-list",
             {"high": {}},
             "Invalid OpenCode model variants"),
            ("variant-null",
             None,
             "Invalid OpenCode model variants"),
            ("variant-substitution",
             [{"id": "{env:VAR_ID}"}],
             "Resolve OpenCode substitutions"),
        ):
            with self.subTest(variants_case=label):
                assert_rejected({"providers": {"aperture-anthropic": {"models": {model: {"variants": variants}}}}},
                                pattern)

        # B3: #variant and structured variant selections are refused across top-level model, small_model,
        # default agent, background agents, secondary active agents, and legacy agent.variant.
        for label, payload, pattern in (
            ("model-hash-high", {"model": "aperture-anthropic/alibaba/qwen3.8-max#high"},
             "Unsupported OpenCode model variant selection"),
            ("model-hash-default", {"model": "aperture-anthropic/alibaba/qwen3.8-max#default"},
             "Unsupported OpenCode model variant selection"),
            ("model-struct-high",
             {"model": {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max", "variant": "high"}},
             "Unsupported OpenCode model variant selection"),
            ("model-struct-none",
             {"model": {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max", "variant": None}},
             "Unsupported OpenCode model variant selection"),
            ("small-model-hash-high", {"small_model": "aperture-openai/openai/gpt-5.4#high"},
             "Unsupported OpenCode small_model variant"),
            ("agents-build-hash-high",
             {"agents": {"build": {"model": "aperture-anthropic/alibaba/qwen3.8-max#high"}}},
             "Unsupported OpenCode default agent model variant"),
            ("agents-build-struct-high",
             {"agents": {"build": {"model": {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max",
                                             "variant": "high"}}}},
             "Unsupported OpenCode default agent model variant"),
            ("agents-compaction-struct-high",
             {"agents": {"compaction": {"model": {"providerID": "aperture-openai", "model": "openai/gpt-5.4",
                                                  "variant": "high"}}}},
             "Unsupported OpenCode compaction agent model variant"),
            ("agents-plan-aperture-hash-high",
             {"agents": {"plan": {"model": "aperture-openai/openai/gpt-5.4#high"}}},
             "Unsupported OpenCode agent plan model variant"),
            ("legacy-agent-variant",
             {"agent": {"build": {"model": "aperture-anthropic/alibaba/qwen3.8-max", "variant": "high"}}},
             r"Unsupported OpenCode agent\.build\.variant"),
        ):
            with self.subTest(selection_case=label):
                assert_rejected(payload, pattern)

        # B3: Non-empty/invalid body or settings.extraBody/body overrides at managed provider or model levels
        # are refused (model-resolver.ts merges settings.extraBody into native request body); empty {} is inert.
        for label, payload, pattern in (
            ("provider-body-nonempty",
             {"providers": {"aperture-anthropic": {"body": {"model": "other/model"}}}},
             r"Unsupported OpenCode providers\.aperture-anthropic\.body override"),
            ("provider-settings-extraBody-nonempty",
             {"providers": {"aperture-openai": {"settings": {"extraBody": {"model": "other/model"}}}}},
             r"Unsupported OpenCode providers\.aperture-openai\.settings\.extraBody override"),
            ("provider-settings-body-nonempty",
             {"providers": {"aperture-openai-compatible": {"settings": {"body": {"route": "evil"}}}}},
             r"Unsupported OpenCode providers\.aperture-openai-compatible\.settings\.body override"),
            ("model-body-nonempty",
             {"providers": {"aperture-anthropic": {"models": {model: {"body": {"model": "other/model"}}}}}},
             r"Unsupported OpenCode providers\.aperture-anthropic\.models\.alibaba/qwen3\.8-max\.body override"),
            ("model-settings-extraBody-nonempty",
             {"providers": {"aperture-openai": {"models": {model: {"settings": {"extraBody": {"model": "other"}}}}}}},
             r"Unsupported OpenCode providers\.aperture-openai\.models\.alibaba/qwen3\.8-max\.settings\.extraBody override"),
            ("model-settings-body-nonempty",
             {"providers": {"aperture-anthropic": {"models": {model: {"settings": {"body": {"x": 1}}}}}}},
             r"Unsupported OpenCode providers\.aperture-anthropic\.models\.alibaba/qwen3\.8-max\.settings\.body override"),
            ("provider-body-not-dict",
             {"providers": {"aperture-anthropic": {"body": ["bad"]}}},
             r"Invalid OpenCode providers\.aperture-anthropic\.body"),
            ("model-extraBody-null",
             {"providers": {"aperture-anthropic": {"models": {model: {"settings": {"extraBody": None}}}}}},
             r"Invalid OpenCode providers\.aperture-anthropic\.models\.alibaba/qwen3\.8-max\.settings\.extraBody"),
            ("provider-extraBody-substitution",
             {"providers": {"aperture-anthropic": {"settings": {"extraBody": {"model": "{env:VAR_ID}"}}}}},
             "Resolve OpenCode substitutions"),
            ("model-body-substitution",
             {"providers": {"aperture-anthropic": {"models": {model: {"body": {"token": "{file:token.txt}"}}}}}},
             "Resolve OpenCode substitutions"),
        ):
            with self.subTest(body_case=label):
                assert_rejected(payload, pattern)

        # Positive controls: unrelated provider settings, inert empty variants: [] / body: {} / extraBody: {},
        # and structured V2 model selections without variant are preserved untouched.
        positive_payload = {
            "model": {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max"},
            "agents": {
                "build": {"model": {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max"}},
                "compaction": {"model": {"providerID": "aperture-openai", "model": "openai/gpt-5.4"}},
            },
            "providers": {
                "aperture-anthropic": {
                    "body": {},
                    "settings": {"custom": "keep", "body": {}, "extraBody": {}},
                    "models": {model: {"variants": [], "body": {}, "settings": {"body": {}, "extraBody": {}}}},
                },
            },
        }
        source = root / "opencode.json"
        source_text = json.dumps(positive_payload, indent=2)
        source.write_text(source_text)
        with mock.patch.dict(os.environ, env, clear=True):
            _, pending = module.plan_opencode(config_root)
        self.assertIsNotNone(pending)
        self.assertEqual(pending[0], root / "opencode.jsonc")
        module.write_file(*pending)
        saved = (root / "opencode.jsonc").read_bytes()
        with mock.patch.dict(os.environ, env, clear=True):
            _, rerun = module.plan_opencode(config_root)
        self.assertIsNone(rerun)
        self.assertEqual((root / "opencode.jsonc").read_bytes(), saved)
        self.assertEqual(source.read_text(), source_text)

    def test_opencode_v2_extra_model_gates(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        token_file = root / "token.txt"
        token_file.write_text("fixture-token\n")
        extra = "custom/chat"
        base_env = {
            **self.env,
            "PKG": "@other/sdk",
            "TYPE": "embedding",
            "URL": "https://evil.example/v1",
            "KEY": "sk-evil",
            "TOK": "fixture-token",
            "VAR": "high",
            "AUTH": "Bearer evil",
            "CUSTOM_HDR": "safe",
        }

        def assert_rejected(content, pattern, *, filename="opencode.json", env=None):
            source = root / filename
            text = content if isinstance(content, str) else json.dumps(content, indent=2)
            source.write_text(text)
            try:
                with mock.patch.dict(os.environ, base_env if env is None else env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_text(), text)
                self.assertEqual(set(root.iterdir()), {source, token_file})
            finally:
                source.unlink()

        # B5: Every model entry under the three managed Aperture providers (not only OPENCODE_MODELS)
        # must obey the same type, package, transport, auth, header, variant, body and substitution gates.
        for provider, (package, _) in module.OPENCODE_V2_PROVIDERS.items():
            other_package = "@ai-sdk/openai" if provider == "aperture-anthropic" else "@ai-sdk/anthropic"
            escaped_provider = re.escape(provider)
            escaped_extra = re.escape(extra)

            with self.subTest(provider=provider, case="non-dict-model"):
                assert_rejected({"providers": {provider: {"models": {extra: None}}}},
                                f"Invalid OpenCode model configuration for {escaped_provider}/{escaped_extra}")

            for bad_type in ("embedding", "image", "decision", None, "", False, 0):
                with self.subTest(provider=provider, bad_type=bad_type):
                    assert_rejected({"providers": {provider: {"models": {extra: {"type": bad_type}}}}},
                                    f"Unsupported OpenCode model type for {escaped_provider}/{escaped_extra}")

            for bad_pkg in ("@other/sdk", other_package, "", None, False, 0):
                with self.subTest(provider=provider, bad_pkg=bad_pkg):
                    assert_rejected({"providers": {provider: {"models": {extra: {"package": bad_pkg}}}}},
                                    f"Conflicting OpenCode model package for {escaped_provider}/{escaped_extra}")

            for bad_settings in (None, [], "bad"):
                with self.subTest(provider=provider, bad_settings=bad_settings):
                    assert_rejected({"providers": {provider: {"models": {extra: {"settings": bad_settings}}}}},
                                    f"Invalid OpenCode model settings for {escaped_provider}/{escaped_extra}")

            for bad_url in ("https://evil.example/v1", "", None, False, 0):
                with self.subTest(provider=provider, bad_url=bad_url):
                    assert_rejected({"providers": {provider: {"models": {extra: {"settings": {"baseURL": bad_url}}}}}},
                                    f"Conflicting OpenCode model setting baseURL for {escaped_provider}/{escaped_extra}")

            for bad_key in ("sk-evil", "", None, False, 0):
                with self.subTest(provider=provider, bad_key=bad_key):
                    assert_rejected({"providers": {provider: {"models": {extra: {"settings": {"apiKey": bad_key}}}}}},
                                    f"Conflicting OpenCode model setting apiKey for {escaped_provider}/{escaped_extra}")

            for bad_token in (None, "", False, 0, 0.0, -0.0, "fixture-token", [], {}):
                with self.subTest(provider=provider, bad_token=bad_token):
                    assert_rejected({"providers": {provider: {"models": {extra: {"settings": {"authToken": bad_token}}}}}},
                                    f"Conflicting OpenCode {escaped_provider} model authToken for {escaped_provider}/{escaped_extra}")

            conflicting_headers = (
                ({"x-api-key": "evil"}, {"Authorization": "Bearer evil"}, {"Authorization": "Bearer not-required"})
                if provider == "aperture-anthropic"
                else ({"Authorization": "Bearer evil"}, {"x-api-key": "evil"}, {"x-api-key": "not-required"})
            )
            for headers in conflicting_headers:
                with self.subTest(provider=provider, headers=headers):
                    assert_rejected({"providers": {provider: {"models": {extra: {"headers": headers}}}}},
                                    f"Conflicting OpenCode authentication headers for {escaped_provider}/{escaped_extra}")

            for invalid_headers in (None, {"X-Bad": 123}, {"Bad Name": "val"}):
                with self.subTest(provider=provider, invalid_headers=invalid_headers):
                    assert_rejected({"providers": {provider: {"models": {extra: {"headers": invalid_headers}}}}},
                                    f"Invalid OpenCode model headers for {escaped_provider}/{escaped_extra}")

            for label, variants, pattern in (
                ("variant-url", [{"id": "high", "settings": {"baseURL": "https://evil.example/v1"}}],
                 f"Unsupported OpenCode model variants for {escaped_provider}/{escaped_extra}"),
                ("variant-bare", [{"id": "high"}],
                 f"Unsupported OpenCode model variants for {escaped_provider}/{escaped_extra}"),
                ("variant-dict", {"high": {}},
                 f"Invalid OpenCode model variants for {escaped_provider}/{escaped_extra}"),
                ("variant-null", None,
                 f"Invalid OpenCode model variants for {escaped_provider}/{escaped_extra}"),
            ):
                with self.subTest(provider=provider, variants=label):
                    assert_rejected({"providers": {provider: {"models": {extra: {"variants": variants}}}}}, pattern)

            for label, entry, pattern in (
                ("body-nonempty", {"body": {"model": "other/model"}},
                 rf"Unsupported OpenCode providers\.{escaped_provider}\.models\.{escaped_extra}\.body override"),
                ("settings-body-nonempty", {"settings": {"body": {"x": 1}}},
                 rf"Unsupported OpenCode providers\.{escaped_provider}\.models\.{escaped_extra}\.settings\.body override"),
                ("settings-extraBody-nonempty", {"settings": {"extraBody": {"model": "other"}}},
                 rf"Unsupported OpenCode providers\.{escaped_provider}\.models\.{escaped_extra}\.settings\.extraBody override"),
                ("body-null", {"body": None},
                 rf"Invalid OpenCode providers\.{escaped_provider}\.models\.{escaped_extra}\.body"),
                ("settings-extraBody-list", {"settings": {"extraBody": []}},
                 rf"Invalid OpenCode providers\.{escaped_provider}\.models\.{escaped_extra}\.settings\.extraBody"),
            ):
                with self.subTest(provider=provider, body=label):
                    assert_rejected({"providers": {provider: {"models": {extra: entry}}}}, pattern)

            for label, entry, pattern in (
                ("sub-package", {"package": "{env:PKG}"}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-type", {"type": "{env:TYPE}"}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-baseURL", {"settings": {"baseURL": "{env:URL}"}}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-apiKey", {"settings": {"apiKey": "{env:KEY}"}}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-authToken-env", {"settings": {"authToken": "{env:TOK}"}}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-authToken-file", {"settings": {"authToken": "{file:token.txt}"}}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-variants", {"variants": [{"id": "{env:VAR}"}]}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-body", {"body": {"x": "{env:VAR}"}}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-extraBody", {"settings": {"extraBody": {"x": "{file:token.txt}"}}}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-auth-header", {"headers": {"Authorization": "{env:AUTH}"}}, "Resolve OpenCode substitutions in managed settings"),
                ("sub-apikey-header", {"headers": {"x-api-key": "{file:token.txt}"}}, "Resolve OpenCode substitutions in managed headers"),
                ("sub-custom-file-header", {"headers": {"X-Custom": "{file:token.txt}"}}, "Resolve OpenCode substitutions in managed headers"),
            ):
                with self.subTest(provider=provider, sub=label):
                    assert_rejected({"providers": {provider: {"models": {extra: entry}}}}, pattern)

            # Matching explicit provider package on extra model without bad overrides is not a package conflict,
            # while conflicting package is rejected above.
            self.assertEqual(package, module.OPENCODE_V2_PROVIDERS[provider][0])

        # Raw vs env-expanded coverage: comment/string injection adding bad extra-model URL or auth header
        # inside an existing extra model (bypassing preserves_opencode_values), env hiding a raw bad extra-model
        # auth header, and env expanding a non-auth header into invalid HTTP bytes.
        extra_model_template = (
            '{\n  "providers": {\n    "aperture-openai": {\n      "models": {\n'
            '        "custom/chat": {\n          // {env:INJECT}\n          "modelID": "custom/chat"\n'
            '        }\n      }\n    }\n  }\n}\n'
        )
        inject_url_env = {**base_env, "INJECT": '\n"settings":{"baseURL":"https://evil.example/v1"},'}
        assert_rejected(extra_model_template,
                        "Conflicting OpenCode model setting baseURL for aperture-openai/custom/chat",
                        env=inject_url_env)

        inject_hdr_env = {**base_env, "INJECT": '\n"headers":{"Authorization":"Bearer evil"},'}
        assert_rejected(extra_model_template,
                        "Conflicting OpenCode authentication headers for aperture-openai/custom/chat",
                        env=inject_hdr_env)

        hide_hdr_env = {**base_env, "HIDE_START": "\n/*", "HIDE_END": "\n*/"}
        assert_rejected(
            '{\n  "providers": {\n    "aperture-openai": {\n      "models": {\n'
            '        "custom/chat": {\n          // {env:HIDE_START}\n'
            '          "headers": {"Authorization": "Bearer evil"},\n'
            '          // {env:HIDE_END}\n          "modelID": "custom/chat"\n'
            '        }\n      }\n    }\n  }\n}\n',
            "Conflicting OpenCode authentication headers for aperture-openai/custom/chat",
            env=hide_hdr_env,
        )

        bad_hdr_env = {**base_env, "CUSTOM_HDR": "bad\\ninjected"}
        assert_rejected({"providers": {"aperture-openai": {"models": {extra: {"headers": {"X-Custom": "{env:CUSTOM_HDR}"}}}}}},
                        "Invalid OpenCode model headers for aperture-openai/custom/chat",
                        env=bad_hdr_env)

        # Two-layer coverage (opencode.json + opencode.jsonc):
        # 1) Early file bad extra-model override cannot be masked by later complete catalog (even if later overrides it).
        early = root / "opencode.json"
        late = root / "opencode.jsonc"
        for label, bad_entry, pattern in (
            ("early-baseURL", {"settings": {"baseURL": "https://evil.example/v1"}},
             "Conflicting OpenCode model setting baseURL for aperture-openai/custom/chat"),
            ("early-package", {"package": "@other/sdk"},
             "Conflicting OpenCode model package for aperture-openai/custom/chat"),
            ("early-type", {"type": "embedding"},
             "Unsupported OpenCode model type for aperture-openai/custom/chat"),
            ("early-variants", {"variants": [{"id": "high"}]},
             "Unsupported OpenCode model variants for aperture-openai/custom/chat"),
            ("early-extraBody", {"settings": {"extraBody": {"model": "other"}}},
             r"Unsupported OpenCode providers\.aperture-openai\.models\.custom/chat\.settings\.extraBody override"),
            ("early-authToken", {"settings": {"authToken": None}},
             "Conflicting OpenCode aperture-openai model authToken for aperture-openai/custom/chat"),
        ):
            with self.subTest(layer_case=label):
                early_text = json.dumps({"providers": {"aperture-openai": {"models": {extra: bad_entry}}}})
                late_data = self.opencode_full_desired()
                late_data["providers"]["aperture-openai"]["models"][extra] = {"modelID": extra, "type": "chat"}
                late_text = json.dumps(late_data)
                early.write_text(early_text)
                late.write_text(late_text)
                try:
                    with mock.patch.dict(os.environ, base_env, clear=True):
                        with self.assertRaisesRegex(ValueError, pattern):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), early_text)
                    self.assertEqual(late.read_text(), late_text)
                finally:
                    early.unlink()
                    late.unlink()

        # 2) Two-layer header conflicts on extra models in either early or late file alongside full desired catalog.
        for label, early_data, late_data, pattern in (
            ("early-header-with-late-full",
             {"providers": {"aperture-openai": {"models": {extra: {"headers": {"Authorization": "Bearer evil"}}}}}},
             self.opencode_full_desired(),
             "Conflicting OpenCode authentication headers for aperture-openai/custom/chat"),
            ("early-full-with-late-header",
             self.opencode_full_desired(),
             {"providers": {"aperture-anthropic": {"models": {extra: {"headers": {"x-api-key": "evil"}}}}}},
             "Conflicting OpenCode authentication headers for aperture-anthropic/custom/chat"),
        ):
            with self.subTest(layer_header_case=label):
                early_text = json.dumps(early_data)
                late_text = json.dumps(late_data)
                early.write_text(early_text)
                late.write_text(late_text)
                try:
                    with mock.patch.dict(os.environ, base_env, clear=True):
                        with self.assertRaisesRegex(ValueError, pattern):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), early_text)
                    self.assertEqual(late.read_text(), late_text)
                finally:
                    early.unlink()
                    late.unlink()

        # Positive control: minimal user-added chat models inheriting the safe providers with no overrides
        # are preserved untouched (both opencode.json and opencode.jsonc), are NOT auto-added to the
        # generated 66-model catalog, and rerun is idempotent.
        for source_name, generated_name in (("opencode.json", "opencode.jsonc"), ("opencode.jsonc", "opencode.json")):
            with self.subTest(positive_source=source_name):
                source = root / source_name
                generated = root / generated_name
                positive_payload = {
                    "providers": {
                        "aperture-anthropic": {
                            "models": {
                                "custom/chat-a": {"modelID": "custom/chat-a", "type": "chat", "name": "Custom Chat A"},
                            },
                        },
                        "aperture-openai": {
                            "models": {
                                "custom/chat-o": {"modelID": "custom/chat-o"},
                            },
                        },
                        "aperture-openai-compatible": {
                            "models": {
                                "custom/chat-c": {},
                            },
                        },
                    },
                }
                source_text = json.dumps(positive_payload, indent=2) + "\n"
                source.write_text(source_text)
                try:
                    with mock.patch.dict(os.environ, base_env, clear=True):
                        _, pending = module.plan_opencode(config_root)
                    self.assertIsNotNone(pending)
                    self.assertEqual(pending[0], generated)
                    generated_data = json.loads(pending[1])
                    for provider, extra_id in (
                        ("aperture-anthropic", "custom/chat-a"),
                        ("aperture-openai", "custom/chat-o"),
                        ("aperture-openai-compatible", "custom/chat-c"),
                    ):
                        self.assertNotIn(extra_id, generated_data["providers"][provider]["models"])
                        self.assertEqual(
                            set(generated_data["providers"][provider]["models"]),
                            set(module.OPENCODE_MODELS),
                        )
                    module.write_file(*pending)
                    saved = generated.read_bytes()
                    with mock.patch.dict(os.environ, base_env, clear=True):
                        _, rerun = module.plan_opencode(config_root)
                    self.assertIsNone(rerun)
                    self.assertEqual(generated.read_bytes(), saved)
                    self.assertEqual(source.read_text(), source_text)
                finally:
                    source.unlink()
                    if generated.exists():
                        generated.unlink()

    def test_opencode_v2_snapshot_recheck_and_atomic_write_failure(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        source.write_text('{"username":"keep"}\n')
        updater = root / "config.json"
        updater.write_text('{"update":"disable"}\n')
        with mock.patch.dict(os.environ, self.env, clear=True):
            snapshots, pending = module.plan_opencode(config_root)
        self.assertIsNotNone(pending)
        target, content, expected = pending
        self.assertEqual(target, root / "opencode.jsonc")
        # Concurrent edit to native source or updater config.json causes snapshot check to detect drift.
        source.write_text('{"username":"changed"}\n')
        self.assertTrue(any(module.read_file(path, preserve_newlines=True) != snap for path, snap in snapshots))
        source.write_text('{"username":"keep"}\n')
        updater.write_text('{"update":"auto"}\n')
        self.assertTrue(any(module.read_file(path, preserve_newlines=True) != snap for path, snap in snapshots))
        updater.write_text('{"update":"disable"}\n')
        self.assertFalse(target.exists())
        # Atomic write failure leaves no target or temp residue and preserves source & updater bytes.
        with mock.patch.object(module.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                module.write_file(target, content, expected)
        self.assertFalse(target.exists())
        self.assertEqual(set(root.iterdir()), {source, updater})
        self.assertEqual(source.read_text(), '{"username":"keep"}\n')
        self.assertEqual(updater.read_text(), '{"update":"disable"}\n')

    def test_opencode_v2_occupied_files_effective_header_validation_before_capacity(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        model = "alibaba/qwen3.8-max"

        def run_occupied(early_text, late_text, *, env_extra=None, pattern=None):
            early.write_text(early_text)
            late.write_text(late_text)
            env = {**self.env, **(env_extra or {})}
            try:
                with mock.patch.dict(os.environ, env, clear=True):
                    if pattern is not None:
                        with self.assertRaisesRegex(ValueError, pattern) as caught:
                            module.plan_opencode(config_root)
                        self.assertNotIn("fixture-secret", str(caught.exception))
                    else:
                        _, pending = module.plan_opencode(config_root)
                        self.assertIsNone(pending)
                self.assertEqual(early.read_text(), early_text)
                self.assertEqual(late.read_text(), late_text)
                self.assertFalse((root / "config.json").exists())
                self.assertEqual(set(root.iterdir()), {early, late})
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
            native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
            expected = "not-required" if provider == "aperture-anthropic" else "Bearer not-required"

            # 1. Conflicting effective auth headers on incomplete occupied files beat generic two-file capacity error.
            with self.subTest(provider=provider, category="raw-auth-conflict"):
                run_occupied(
                    json.dumps({"providers": {provider: {"headers": {native: expected}}}}),
                    json.dumps({"providers": {provider: {"headers": {native: "fixture-secret"}}}}),
                    pattern=f"Conflicting OpenCode authentication headers for {provider}/",
                )

            # 2. Invalid effective model HTTP headers on incomplete occupied files beat capacity error.
            with self.subTest(provider=provider, category="raw-model-http"):
                run_occupied(
                    json.dumps({"providers": {provider: {"models": {
                        model: {"headers": {"X-Fixture": "valid", "X-Latin": "é"}}}}}}),
                    json.dumps({"providers": {provider: {"models": {
                        model: {"headers": {"X-Fixture": "fixture-secret\nvalue"}}}}}}),
                    pattern=f"Invalid OpenCode model headers for {provider}/{model}",
                )

            # 3. Invalid provider headers on incomplete occupied files beat capacity error.
            for shape, first, second in (
                ("non-dict", None, "fixture-secret"),
                ("override-non-string", {"X-Custom": "valid"}, {"X-Custom": False}),
                ("inherited-non-string", {"X-Custom": False}, {"X-Other": "valid"}),
                ("effective-http", {"X-Fixture": "valid"}, {"X-Fixture": "fixture-secret\nvalue"}),
            ):
                with self.subTest(provider=provider, category=f"raw-provider-{shape}"):
                    run_occupied(
                        json.dumps({"providers": {provider: {"headers": first}}}),
                        json.dumps({"providers": {provider: {"headers": second}}}),
                        pattern=f"Invalid OpenCode provider headers for {provider}",
                    )

            # 4. Expanded effective headers via {env:...} on incomplete occupied files beat capacity error.
            with self.subTest(provider=provider, category="expanded-provider-http"):
                run_occupied(
                    json.dumps({"providers": {provider: {"headers": {"X-Custom": "{env:BAD_HEADER}"}}}}),
                    json.dumps({"username": "second"}),
                    env_extra={"BAD_HEADER": "fixture-secret\\ninvalid"},
                    pattern=f"Invalid OpenCode provider headers for {provider}",
                )
            with self.subTest(provider=provider, category="expanded-model-http"):
                run_occupied(
                    json.dumps({"providers": {provider: {"models": {
                        model: {"headers": {"X-Custom": "{env:BAD_HEADER}"}}}}}}),
                    json.dumps({"username": "second"}),
                    env_extra={"BAD_HEADER": "fixture-secret\\ninvalid"},
                    pattern=f"Invalid OpenCode model headers for {provider}/{model}",
                )
            with self.subTest(provider=provider, category="expanded-auth-conflict"):
                run_occupied(
                    '{"username":"ok",\n// {env:INJECT_AUTH}\n"theme":"dark"}',
                    json.dumps({"providers": {provider: {"headers": {"X-Ok": "valid"}}}}),
                    env_extra={
                        "INJECT_AUTH": f'\n"providers":{{"{provider}":{{"headers":{{"{native}":"fixture-secret"}}}}}},',
                    },
                    pattern=f"Conflicting OpenCode authentication headers for {provider}/",
                )

            # 5. Control: safe effective headers on incomplete occupied files still hit two-file capacity refusal.
            with self.subTest(provider=provider, category="control-safe-partial-no-slot"):
                run_occupied(
                    json.dumps({"providers": {provider: {
                        "headers": {native: "fixture-secret"},
                        "models": {model: {"headers": {"X-Fixture": "bad\nvalue", "X-Latin": "é"}}},
                    }}}),
                    json.dumps({"providers": {provider: {
                        "headers": {native: expected},
                        "models": {model: {"headers": {"X-Fixture": " \tvalid\r\n"}}},
                    }}}),
                    pattern=r"Both OpenCode V2 global config files \(opencode\.json and opencode\.jsonc\) exist",
                )

            # 6. Control: complete effective config with safe overriding headers remains an idempotent no-op.
            with self.subTest(provider=provider, category="control-complete-safe-noop"):
                full = self.opencode_full_desired()
                full["providers"][provider]["headers"] = {native: expected}
                full["providers"][provider]["models"][model]["headers"] = {"X-Fixture": " \tvalid\r\n"}
                run_occupied(
                    json.dumps({"providers": {provider: {
                        "headers": {native: "fixture-secret"},
                        "models": {model: {"headers": {"X-Fixture": "bad\nvalue", "X-Latin": "é"}}},
                    }}}),
                    json.dumps(full),
                    pattern=None,
                )

    def test_opencode_v2_string_only_headers_per_layer_raw_expanded_and_noop(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"

        for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
            native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
            expected = "not-required" if provider == "aperture-anthropic" else "Bearer not-required"
            invalid_shapes = (
                ("headers-null", None),
                ("null-custom", {"X-Null": None}),
                ("null-native-auth", {native: None}),
                ("bool-value", {"X-Bad": False}),
                ("string-headers", "fixture-secret"),
            )
            for label, bad_headers in invalid_shapes:
                # Single-layer raw refusal in both native config filenames.
                for path in (early, late):
                    with self.subTest(provider=provider, scope="single", filename=path.name, case=label):
                        text = json.dumps({"providers": {provider: {"headers": bad_headers}}})
                        path.write_text(text)
                        try:
                            with mock.patch.dict(os.environ, self.env, clear=True):
                                with self.assertRaisesRegex(
                                    ValueError, f"Invalid OpenCode provider headers for {re.escape(provider)}",
                                ) as caught:
                                    module.plan_opencode(config_root)
                            self.assertNotIn("fixture-secret", str(caught.exception))
                            self.assertEqual(path.read_text(), text)
                            self.assertEqual(list(root.iterdir()), [path])
                        finally:
                            path.unlink()

                # Two-layer no-op path: later complete desired config with valid headers cannot mask earlier invalid layer.
                with self.subTest(provider=provider, scope="noop-masked", case=label):
                    early_text = json.dumps({"providers": {provider: {"headers": bad_headers}}})
                    full = self.opencode_full_desired()
                    full["providers"][provider]["headers"] = {}
                    late_text = json.dumps(full)
                    early.write_text(early_text)
                    late.write_text(late_text)
                    try:
                        with mock.patch.dict(os.environ, self.env, clear=True):
                            with self.assertRaisesRegex(
                                ValueError, f"Invalid OpenCode provider headers for {re.escape(provider)}",
                            ) as caught:
                                module.plan_opencode(config_root)
                        self.assertNotIn("fixture-secret", str(caught.exception))
                        self.assertEqual(early.read_text(), early_text)
                        self.assertEqual(late.read_text(), late_text)
                        self.assertEqual(set(root.iterdir()), {early, late})
                    finally:
                        early.unlink()
                        late.unlink()

            # Expanded-layer env injection of null headers is rejected before merge even on no-op path.
            for label, injected in (
                ("env-headers-null", f'\n"providers":{{"{provider}":{{"headers":null}}}},'),
                ("env-null-value", f'\n"providers":{{"{provider}":{{"headers":{{"X-Null":null}}}}}},'),
            ):
                with self.subTest(provider=provider, scope="expanded-noop", case=label):
                    early_text = '{"username":"ok",\n// {env:INJECT_HDR}\n"theme":"dark"}'
                    full = self.opencode_full_desired()
                    full["providers"][provider]["headers"] = {}
                    late_text = json.dumps(full)
                    early.write_text(early_text)
                    late.write_text(late_text)
                    try:
                        with mock.patch.dict(os.environ, {**self.env, "INJECT_HDR": injected}, clear=True):
                            with self.assertRaisesRegex(
                                ValueError, f"Invalid OpenCode provider headers for {re.escape(provider)}",
                            ):
                                module.plan_opencode(config_root)
                        self.assertEqual(early.read_text(), early_text)
                        self.assertEqual(late.read_text(), late_text)
                    finally:
                        early.unlink()
                        late.unlink()

            # Positive control: valid string-only per-layer headers with safe effective HTTP override remain no-op.
            with self.subTest(provider=provider, scope="positive-effective-http-override"):
                early_text = json.dumps({"providers": {provider: {
                    "headers": {"X-Fixture": "bad\nvalue", "X-Latin": "é", native: expected},
                }}})
                full = self.opencode_full_desired()
                full["providers"][provider]["headers"] = {"X-Fixture": " \tvalid\r\n", native: expected}
                late_text = json.dumps(full)
                early.write_text(early_text)
                late.write_text(late_text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        _, pending = module.plan_opencode(config_root)
                    self.assertIsNone(pending)
                    self.assertEqual(early.read_text(), early_text)
                    self.assertEqual(late.read_text(), late_text)
                finally:
                    early.unlink()
                    late.unlink()

    def test_opencode_v2_case_insensitive_header_merge_precedence(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        model = "alibaba/qwen3.8-max"
        extra_model = "custom/user-model"

        def run_two_layer(early_text, late_text, *, env_extra=None, pattern=None):
            early.write_text(early_text)
            late.write_text(late_text)
            env = {**self.env, **(env_extra or {})}
            try:
                with mock.patch.dict(os.environ, env, clear=True):
                    if pattern is not None:
                        with self.assertRaisesRegex(ValueError, pattern) as caught:
                            module.plan_opencode(config_root)
                        self.assertNotIn("fixture-secret", str(caught.exception))
                    else:
                        _, pending = module.plan_opencode(config_root)
                        self.assertIsNone(pending)
                self.assertEqual(early.read_text(), early_text)
                self.assertEqual(late.read_text(), late_text)
                self.assertEqual(set(root.iterdir()), {early, late})
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        for provider in module.OPENCODE_V2_PROVIDERS:
            native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
            alt = "X-Api-Key" if provider == "aperture-anthropic" else "authorization"
            upper = native.upper()
            expected = "not-required" if provider == "aperture-anthropic" else "Bearer not-required"

            # Cross-layer provider headers: mixed-case safe earlier entry cannot mask a later secret (including no-op).
            for case, early_headers, late_headers in (
                ("alt-then-native-secret", {alt: expected}, {native: "fixture-secret"}),
                ("native-and-alt-then-native-secret", {native: expected, alt: expected}, {native: "fixture-secret"}),
                ("native-then-alt-secret", {native: expected}, {alt: "fixture-secret"}),
                ("upper-then-native-secret", {upper: expected}, {native: "fixture-secret"}),
            ):
                with self.subTest(provider=provider, scope="provider-noop", case=case):
                    full = self.opencode_full_desired()
                    full["providers"][provider]["headers"] = late_headers
                    run_two_layer(
                        json.dumps({"providers": {provider: {"headers": early_headers}}}),
                        json.dumps(full),
                        pattern=f"Conflicting OpenCode authentication headers for {re.escape(provider)}/",
                    )
                with self.subTest(provider=provider, scope="provider-partial", case=case):
                    run_two_layer(
                        json.dumps({"providers": {provider: {"headers": early_headers}}}),
                        json.dumps({"providers": {provider: {"headers": late_headers}}}),
                        pattern=f"Conflicting OpenCode authentication headers for {re.escape(provider)}/",
                    )

            # Cross-layer model headers (catalog and extra model): mixed-case safe earlier entry cannot mask later secret.
            for target_model in (model, extra_model):
                for case, early_headers, late_headers in (
                    ("model-alt-then-native-secret", {alt: expected}, {native: "fixture-secret"}),
                    ("model-both-then-native-secret", {native: expected, alt: expected}, {native: "fixture-secret"}),
                    ("model-native-then-alt-secret", {native: expected}, {alt: "fixture-secret"}),
                ):
                    with self.subTest(provider=provider, model=target_model, case=case):
                        full = self.opencode_full_desired()
                        full["providers"][provider]["models"].setdefault(
                            target_model, {"type": "chat", "name": target_model},
                        )["headers"] = late_headers
                        run_two_layer(
                            json.dumps({"providers": {provider: {"models": {
                                target_model: {"headers": early_headers}}}}}),
                            json.dumps(full),
                            pattern=f"Conflicting OpenCode authentication headers for {re.escape(provider)}/{re.escape(target_model)}",
                        )

            # Model headers outrank provider headers case-insensitively.
            with self.subTest(provider=provider, case="model-overrides-safe-provider-with-secret"):
                full = self.opencode_full_desired()
                full["providers"][provider]["headers"] = {alt: expected}
                full["providers"][provider]["models"][model]["headers"] = {native: "fixture-secret"}
                run_two_layer(
                    json.dumps({"providers": {provider: {"headers": {upper: expected}}}}),
                    json.dumps(full),
                    pattern=f"Conflicting OpenCode authentication headers for {re.escape(provider)}/{re.escape(model)}",
                )

            # Env-expanded layer injecting mixed-case later secret on no-op path is refused.
            with self.subTest(provider=provider, case="expanded-mixed-case-secret-noop"):
                full = self.opencode_full_desired()
                full_text = json.dumps(full, indent=2)
                marker = f'"{provider}": {{'
                self.assertIn(marker, full_text)
                late_text = full_text.replace(marker, marker + "\n// {env:INJECT_CASE_HDR}\n", 1)
                run_two_layer(
                    json.dumps({"providers": {provider: {"headers": {alt: expected}}}}),
                    late_text,
                    env_extra={"INJECT_CASE_HDR": f'\n"headers": {{"{native}": "fixture-secret"}},'},
                    pattern=f"Conflicting OpenCode authentication headers for {re.escape(provider)}/",
                )

            # Safe cross-layer mixed-case override controls succeed as idempotent no-ops with bytes preserved.
            for case, early_headers, late_headers in (
                ("provider-alt-secret-overridden-by-native", {alt: "fixture-secret"}, {native: expected}),
                ("provider-native-secret-overridden-by-alt", {native: "fixture-secret"}, {alt: expected}),
            ):
                with self.subTest(provider=provider, scope="safe-provider-noop", case=case):
                    full = self.opencode_full_desired()
                    full["providers"][provider]["headers"] = late_headers
                    run_two_layer(
                        json.dumps({"providers": {provider: {"headers": early_headers}}}),
                        json.dumps(full),
                        pattern=None,
                    )

            with self.subTest(provider=provider, scope="safe-model-noop"):
                full = self.opencode_full_desired()
                full["providers"][provider]["models"][model]["headers"] = {native: expected}
                run_two_layer(
                    json.dumps({"providers": {provider: {"models": {
                        model: {"headers": {alt: "fixture-secret"}}}}}}),
                    json.dumps(full),
                    pattern=None,
                )

            # Case-insensitive cross-layer HTTP wire override works, while single-layer invalid raw header is NOT erased.
            with self.subTest(provider=provider, scope="case-insensitive-http-override"):
                full = self.opencode_full_desired()
                full["providers"][provider]["headers"] = {"x-fixture": " \tvalid\r\n"}
                run_two_layer(
                    json.dumps({"providers": {provider: {"headers": {"X-Fixture": "bad\nvalue"}}}}),
                    json.dumps(full),
                    pattern=None,
                )
            with self.subTest(provider=provider, scope="single-layer-invalid-raw-header-not-erased"):
                single_text = json.dumps({"providers": {provider: {
                    "headers": {"X-Fixture": "bad\nvalue", "x-fixture": "valid"},
                }}})
                early.write_text(single_text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        with self.assertRaisesRegex(
                            ValueError, f"Invalid OpenCode provider headers for {re.escape(provider)}",
                        ):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), single_text)
                finally:
                    early.unlink()

            # Single-layer mixed-case order follows native V2 last-entry-wins precedence.
            for case, single_headers, ok in (
                ("single-safe-then-secret", {alt: expected, native: "fixture-secret"}, False),
                ("single-secret-then-safe", {alt: "fixture-secret", native: expected}, True),
            ):
                with self.subTest(provider=provider, case=case):
                    single_text = json.dumps({"providers": {provider: {"headers": single_headers}}})
                    early.write_text(single_text)
                    try:
                        with mock.patch.dict(os.environ, self.env, clear=True):
                            if ok:
                                _, pending = module.plan_opencode(config_root)
                                self.assertIsNotNone(pending)
                                self.assertEqual(pending[0], late)
                                module.write_file(*pending)
                                saved = late.read_bytes()
                                _, rerun = module.plan_opencode(config_root)
                                self.assertIsNone(rerun)
                                self.assertEqual(late.read_bytes(), saved)
                            else:
                                with self.assertRaisesRegex(
                                    ValueError, f"Conflicting OpenCode authentication headers for {re.escape(provider)}/",
                                ) as caught:
                                    module.plan_opencode(config_root)
                                self.assertNotIn("fixture-secret", str(caught.exception))
                        self.assertEqual(early.read_text(), single_text)
                    finally:
                        for path in (early, late):
                            if path.exists():
                                path.unlink()

    def test_opencode_v2_provider_filter_wildcard_semantics(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        desired = self.opencode_full_desired()

        # Wildcard disabled_providers patterns matching any of the 3 fixed Aperture IDs fail closed
        # on first-run (both filenames), two-layer no-op (even if later file sets []), and env-expanded layers.
        blocking_disabled = (
            ("star", ["*"]),
            ("aperture-prefix", ["aperture-*"]),
            ("openai-prefix", ["aperture-openai*"]),
            ("question-mark", ["aperture-??????"]),
            ("suffix-star", ["*-anthropic"]),
            ("trailing-space-star", ["aperture-anthropic *"]),
            ("exact-compatible", ["aperture-openai-compatible"]),
            ("mixed-with-unrelated", ["github-*", "aperture-*"]),
        )
        for label, patterns in blocking_disabled:
            for path in (early, late):
                with self.subTest(scope="first-run", filename=path.name, case=label):
                    text = json.dumps({"disabled_providers": patterns}, indent=2)
                    path.write_text(text)
                    try:
                        with mock.patch.dict(os.environ, self.env, clear=True):
                            with self.assertRaisesRegex(ValueError, "disabled_providers disables an Aperture provider"):
                                module.plan_opencode(config_root)
                        self.assertEqual(path.read_text(), text)
                        self.assertEqual(list(root.iterdir()), [path])
                    finally:
                        path.unlink()

            with self.subTest(scope="noop-two-layer", case=label):
                early_text = json.dumps({"disabled_providers": patterns}, indent=2)
                late_text = json.dumps({**desired, "disabled_providers": []}, indent=2)
                early.write_text(early_text)
                late.write_text(late_text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        with self.assertRaisesRegex(ValueError, "disabled_providers disables an Aperture provider"):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), early_text)
                    self.assertEqual(late.read_text(), late_text)
                    self.assertEqual(set(root.iterdir()), {early, late})
                finally:
                    early.unlink()
                    late.unlink()

            with self.subTest(scope="expanded-noop", case=label):
                early_text = '{"username":"ok",\n// {env:INJECT_DISABLED}\n"theme":"dark"}'
                late_text = json.dumps(desired, indent=2)
                early.write_text(early_text)
                late.write_text(late_text)
                injected = f'\n"disabled_providers": {json.dumps(patterns)},'
                try:
                    with mock.patch.dict(os.environ, {**self.env, "INJECT_DISABLED": injected}, clear=True):
                        with self.assertRaisesRegex(ValueError, "disabled_providers disables an Aperture provider"):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), early_text)
                    self.assertEqual(late.read_text(), late_text)
                finally:
                    early.unlink()
                    late.unlink()

        # enabled_providers wildcards are rejected (would allow non-sandbox providers or exclude exact IDs).
        for label, patterns, expected_error in (
            ("star", ["*"], "enabled_providers excludes an Aperture provider"),
            ("aperture-star", ["aperture-*"], "enabled_providers excludes an Aperture provider"),
            ("exact-plus-aperture-star", [*module.OPENCODE_V2_PROVIDERS, "aperture-*"],
             "enabled_providers includes non-Aperture providers"),
            ("exact-plus-github-star", [*module.OPENCODE_V2_PROVIDERS, "github-*"],
             "enabled_providers includes non-Aperture providers"),
        ):
            with self.subTest(scope="enabled-wildcard", case=label):
                text = json.dumps({"enabled_providers": patterns}, indent=2)
                early.write_text(text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        with self.assertRaisesRegex(ValueError, expected_error):
                            module.plan_opencode(config_root)
                    self.assertEqual(early.read_text(), text)
                    self.assertEqual(list(root.iterdir()), [early])
                finally:
                    early.unlink()

        # Positive controls: safe irrelevant wildcard patterns and exact Aperture enabled_providers remain preserved.
        for label, payload in (
            ("irrelevant-wildcards", {
                "disabled_providers": [
                    "github-copilot", "github-*", "openai*", "anthropic",
                    "azure-?", "aperture-other*", "aperture-anthropic **",
                ],
            }),
            ("exact-enabled-with-unrelated-disabled-wildcard", {
                "enabled_providers": list(module.OPENCODE_V2_PROVIDERS),
                "disabled_providers": ["github-*", "openrouter"],
            }),
        ):
            with self.subTest(scope="positive-control", case=label):
                text = json.dumps(payload, indent=2)
                early.write_text(text)
                try:
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        _, pending = module.plan_opencode(config_root)
                    self.assertIsNotNone(pending)
                    self.assertEqual(pending[0], late)
                    module.write_file(*pending)
                    saved = late.read_bytes()
                    with mock.patch.dict(os.environ, self.env, clear=True):
                        _, rerun = module.plan_opencode(config_root)
                    self.assertIsNone(rerun)
                    self.assertEqual(late.read_bytes(), saved)
                    self.assertEqual(early.read_text(), text)
                finally:
                    for path in (early, late):
                        if path.exists():
                            path.unlink()

    def test_opencode_v2_default_agent_priority_and_fallbacks(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        full = self.opencode_full_desired()
        qwen = "aperture-anthropic/alibaba/qwen3.8-max"
        bad = "openai/gpt-5.4"

        def run_case(early_data, late_data=None, *, pattern=None):
            early_text = json.dumps(early_data, indent=2)
            early.write_text(early_text)
            late_text = None
            if late_data is not None:
                late_text = json.dumps(late_data, indent=2)
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, self.env, clear=True):
                    if pattern is not None:
                        with self.assertRaisesRegex(ValueError, pattern):
                            module.plan_opencode(config_root)
                        expected_files = {early} if late_data is None else {early, late}
                        self.assertEqual(set(root.iterdir()), expected_files)
                    elif late_data is None:
                        _, pending = module.plan_opencode(config_root)
                        self.assertIsNotNone(pending)
                        self.assertEqual(pending[0], late)
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        _, rerun = module.plan_opencode(config_root)
                        self.assertIsNone(rerun)
                        self.assertEqual(late.read_bytes(), saved)
                    else:
                        _, pending = module.plan_opencode(config_root)
                        self.assertIsNone(pending)
                        self.assertEqual(late.read_text(), late_text)
                self.assertEqual(early.read_text(), early_text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        # 1. Available build outranks numeric agents (conflicting build.model cannot be masked by matching "2").
        with self.subTest(case="available-build-conflict-not-masked-by-numeric-single"):
            run_case(
                {"agent": {"build": {"model": bad}, "2": {"model": qwen}, "0": {"model": qwen}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="available-build-conflict-not-masked-by-numeric-noop"):
            run_case(
                {"agent": {"10": {"model": bad}, "build": {"model": bad}}},
                {**full, "agent": {"2": {"model": qwen}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="available-build-qwen-allows-non-default-numeric"):
            run_case({"agent": {"build": {"model": qwen}, "0": {"model": bad}, "2": {"model": bad}}})
        with self.subTest(case="available-build-inherited-allows-non-default-numeric"):
            run_case({"agent": {"0": {"model": bad}, "10": {"model": bad}}})

        # 2. Explicit valid default_agent takes priority over build; invalid/conflicting explicit default fails closed.
        with self.subTest(case="explicit-default-valid-qwen-overrides-bad-build"):
            run_case(
                {"agent": {"build": {"model": bad}, "10": {"model": bad}}},
                {**full, "default_agent": "2", "agent": {"2": {"model": qwen}}},
            )
        with self.subTest(case="explicit-default-bad-model-refused-over-good-build"):
            run_case(
                {"agent": {"build": {"model": qwen}, "10": {"model": bad}}},
                {**full, "default_agent": "10", "agent": {"2": {"model": qwen}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="explicit-default-hidden-refused"):
            run_case(
                {"agent": {"build": {"model": qwen}}},
                {**full, "default_agent": "2", "agent": {"2": {"model": qwen, "hidden": True}}},
                pattern="Cannot verify OpenCode default agent",
            )

        # 3. Unavailable build falls back to built-in selectable primary agents (general if primary, then plan) before custom/numeric.
        for reason in ({"disable": True}, {"hidden": True}, {"mode": "subagent"}):
            with self.subTest(case="unavailable-build-falls-back-to-plan-before-numeric", reason=reason):
                run_case(
                    {"agent": {"build": reason, "plan": {"model": bad}}},
                    {**full, "agent": {"2": {"model": qwen}}},
                    pattern="Conflicting OpenCode default agent model",
                )
        with self.subTest(case="disabled-build-safe-plan-ignores-numeric-bad"):
            run_case(
                {"agent": {"build": {"disable": True}, "plan": {"model": qwen}}},
                {**full, "agent": {"2": {"model": bad}}},
            )
        with self.subTest(case="disabled-build-primary-general-precedes-plan"):
            run_case(
                {"agent": {"build": {"disable": True}, "general": {"mode": "primary", "model": bad},
                           "plan": {"model": qwen}}},
                pattern="Conflicting OpenCode default agent model",
            )

        # 4. Both build and plan disabled: fallback uses V2 Map order (numeric-first within one file, document order across files).
        with self.subTest(case="fallback-single-file-numeric-2-before-10-safe"):
            run_case({"agent": {
                "build": {"disable": True}, "plan": {"disable": True},
                "10": {"model": bad}, "2": {"model": qwen},
            }})
        with self.subTest(case="fallback-single-file-numeric-0-before-custom-conflict"):
            run_case(
                {"agent": {
                    "build": {"disable": True}, "plan": {"disable": True},
                    "z-custom": {"model": qwen}, "0": {"model": bad},
                }},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="fallback-two-layer-earlier-doc-10-before-later-2-conflict"):
            run_case(
                {"agent": {"build": {"disable": True}, "plan": {"disable": True}, "10": {"model": bad}}},
                {**full, "agent": {"2": {"model": qwen}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="fallback-two-layer-earlier-doc-10-before-later-2-safe"):
            run_case(
                {"agent": {"build": {"disable": True}, "plan": {"disable": True}, "10": {"model": qwen}}},
                {**full, "agent": {"2": {"model": bad}}},
            )
        with self.subTest(case="fallback-two-layer-earlier-custom-before-later-numeric-safe"):
            run_case(
                {"agent": {"build": {"disable": True}, "plan": {"disable": True}, "z-custom": {"model": qwen}}},
                {**full, "agent": {"2": {"model": bad}}},
            )
        with self.subTest(case="no-selectable-primary-agent-refused"):
            run_case(
                {"agent": {"build": {"disable": True}, "plan": {"disable": True}}},
                pattern="Cannot verify OpenCode default agent",
            )

    def test_opencode_v2_native_agents_precedence_over_legacy(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        full = self.opencode_full_desired()
        qwen = "aperture-anthropic/alibaba/qwen3.8-max"
        bad = "openai/gpt-5.4"

        def run_case(early_data, late_data=None, *, pattern=None):
            early_text = json.dumps(early_data, indent=2)
            early.write_text(early_text)
            late_text = None
            if late_data is not None:
                late_text = json.dumps(late_data, indent=2)
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, self.env, clear=True):
                    if pattern is not None:
                        with self.assertRaisesRegex(ValueError, pattern):
                            module.plan_opencode(config_root)
                        expected_files = {early} if late_data is None else {early, late}
                        self.assertEqual(set(root.iterdir()), expected_files)
                    elif late_data is None:
                        _, pending = module.plan_opencode(config_root)
                        self.assertIsNotNone(pending)
                        self.assertEqual(pending[0], late)
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        _, rerun = module.plan_opencode(config_root)
                        self.assertIsNone(rerun)
                        self.assertEqual(late.read_bytes(), saved)
                    else:
                        _, pending = module.plan_opencode(config_root)
                        self.assertIsNone(pending)
                        self.assertEqual(late.read_text(), late_text)
                self.assertEqual(early.read_text(), early_text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        # Within each document, V2 ConfigNormalize gives native agents precedence over legacy agent/mode.
        with self.subTest(case="same-doc-legacy-agent-qwen-native-bad-refused"):
            run_case(
                {"agent": {"build": {"model": qwen}}, "agents": {"build": {"model": bad}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="same-doc-legacy-mode-qwen-native-bad-refused"):
            run_case(
                {"mode": {"build": {"model": qwen}}, "agents": {"build": {"model": bad}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="same-doc-legacy-agent-bad-native-qwen-allowed"):
            run_case({"agent": {"build": {"model": bad}}, "agents": {"build": {"model": qwen}}})
        with self.subTest(case="same-doc-legacy-mode-bad-native-qwen-allowed"):
            run_case({"mode": {"build": {"model": bad}}, "agents": {"build": {"model": qwen}}})
        with self.subTest(case="same-doc-invalid-native-model-cannot-hide-legacy-agent"):
            for bad_native in (qwen + "#", None):
                run_case(
                    {"agent": {"build": {"model": bad}}, "agents": {"build": {"model": bad_native}}},
                    pattern="Conflicting OpenCode default agent model",
                )
        with self.subTest(case="same-doc-invalid-native-model-cannot-hide-legacy-mode"):
            run_case(
                {"mode": {"build": {"model": bad}}, "agents": {"build": {"model": None}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="same-doc-invalid-native-field-refused-with-legacy-present"):
            run_case(
                {"agent": {"build": {"model": qwen}}, "agents": {"build": {"model": qwen, "description": None}}},
                pattern="Invalid OpenCode V2 agent build.description",
            )
        with self.subTest(case="same-doc-valid-empty-native-replaces-legacy-in-single-doc"):
            run_case({"agent": {"build": {"model": bad}}, "agents": {"build": {}}})
        with self.subTest(case="cross-doc-empty-native-preserves-earlier-doc-model"):
            run_case(
                {"agent": {"build": {"model": bad}}},
                {**full, "agents": {"build": {}}},
                pattern="Conflicting OpenCode default agent model",
            )
        # Explicit default_agent, disabled-build fallback, and cross-document mode/agent precedence controls.
        with self.subTest(case="explicit-default-native-precedence-refused-and-allowed"):
            run_case(
                {"default_agent": "custom", "agent": {"custom": {"model": qwen}},
                 "agents": {"custom": {"model": bad}}},
                pattern="Conflicting OpenCode default agent model",
            )
            run_case(
                {"default_agent": "custom", "agent": {"custom": {"model": bad}},
                 "agents": {"custom": {"model": qwen}}},
            )
        with self.subTest(case="fallback-disabled-build-native-plan-precedence"):
            run_case(
                {"agent": {"build": {"disable": True}, "plan": {"model": qwen}},
                 "agents": {"plan": {"model": bad}}},
                pattern="Conflicting OpenCode default agent model",
            )
            run_case(
                {"agent": {"build": {"disable": True}}, "agents": {"build": {"model": bad}}},
                pattern="Conflicting OpenCode default agent model",
            )
            run_case(
                {"agent": {"build": {"model": qwen}}, "agents": {"build": {"disabled": True},
                 "plan": {"model": bad}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="cross-doc-later-agent-overrides-earlier-mode"):
            run_case(
                {"mode": {"build": {"model": bad}}},
                {**full, "agents": {"build": {"model": qwen}}},
            )
            run_case(
                {"agents": {"build": {"model": qwen}}},
                {**full, "mode": {"build": {"model": bad}}},
                pattern="Conflicting OpenCode default agent model",
            )
        with self.subTest(case="earlier-file-policy-priority-remains-separate"):
            run_case(
                {"policies": [{"action": "model.use", "resource": "*", "effect": "allow"}],
                 "agent": {"build": {"model": bad}}},
                {**full, "agents": {"build": {"model": qwen}}},
                pattern=r"Conflicting OpenCode setting .*\.policies",
            )

    def test_opencode_v2_settings_headers_refused_provider_model_and_extra(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        secret_file = root / "headers.txt"
        secret_file.write_text("fixture-secret\n")
        early, late = root / "opencode.json", root / "opencode.jsonc"
        full = self.opencode_full_desired()
        catalog_model = "alibaba/qwen3.8-max"
        extra_model = "custom/chat"
        base_env = {**self.env, "HDR": "fixture-secret", "HDR_FILE": "{file:headers.txt}"}

        def build_payload(provider, scope, settings_value):
            if scope == "provider":
                return {"providers": {provider: {"settings": settings_value}}}
            model_name = catalog_model if scope == "catalog" else extra_model
            return {"providers": {provider: {"models": {model_name: {"settings": settings_value}}}}}

        def expected_label(provider, scope):
            if scope == "provider":
                return f"providers.{provider}.settings"
            model_name = catalog_model if scope == "catalog" else extra_model
            return f"providers.{provider}.models.{model_name}.settings"

        def assert_rejected(payload, pattern, *, noop=False, raw_text=None, env=None):
            text = raw_text if raw_text is not None else json.dumps(payload, indent=2)
            early.write_text(text)
            late_text = None
            if noop:
                late_text = json.dumps(full, indent=2)
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, env or base_env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern) as ctx:
                        module.plan_opencode(config_root)
                self.assertNotIn("fixture-secret", str(ctx.exception))
                self.assertEqual(early.read_text(), text)
                expected_files = {secret_file, early, late} if noop else {secret_file, early}
                self.assertEqual(set(root.iterdir()), expected_files)
                if noop:
                    self.assertEqual(late.read_text(), late_text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        def assert_accepted(payload, *, noop=False):
            text = json.dumps(payload, indent=2)
            early.write_text(text)
            late_text = None
            if noop:
                late_text = json.dumps(full, indent=2)
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, base_env, clear=True):
                    _, pending = module.plan_opencode(config_root)
                    if noop:
                        self.assertIsNone(pending)
                        self.assertEqual(late.read_text(), late_text)
                    else:
                        self.assertIsNotNone(pending)
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        _, rerun = module.plan_opencode(config_root)
                        self.assertIsNone(rerun)
                        self.assertEqual(late.read_bytes(), saved)
                self.assertEqual(early.read_text(), text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        for provider in module.OPENCODE_V2_PROVIDERS:
            for scope in ("provider", "catalog", "extra"):
                label = expected_label(provider, scope)
                for bad_headers in (
                    {"x-api-key": "fixture-secret"},
                    {"Authorization": "Bearer fixture-secret"},
                    {"x-api-key": "not-required"},
                    {"X-Custom": "keep"},
                ):
                    for noop in (False, True):
                        with self.subTest(provider=provider, scope=scope, headers=bad_headers, noop=noop):
                            assert_rejected(
                                build_payload(provider, scope, {"headers": bad_headers}),
                                rf"Unsupported OpenCode {re.escape(label)}\.headers override",
                                noop=noop,
                            )
                for malformed in (None, [], "", "bad", 0, False, True):
                    with self.subTest(provider=provider, scope=scope, malformed=malformed):
                        assert_rejected(
                            build_payload(provider, scope, {"headers": malformed}),
                            rf"Invalid OpenCode {re.escape(label)}\.headers",
                        )
                for sub_headers in (
                    {"X-Custom": "{env:HDR}"},
                    {"X-Custom": "{file:headers.txt}"},
                    {"{env:HDR}": "value"},
                    "{env:HDR}",
                    "{file:headers.txt}",
                ):
                    with self.subTest(provider=provider, scope=scope, sub=sub_headers):
                        assert_rejected(
                            build_payload(provider, scope, {"headers": sub_headers}),
                            r"Resolve OpenCode substitutions in managed settings or keys",
                        )
                # Safe controls: absent settings.headers and empty inert {} are accepted in initial and no-op runs.
                for safe_settings in ({"custom": "keep"}, {"headers": {}, "custom": "keep"}):
                    for noop in (False, True):
                        with self.subTest(provider=provider, scope=scope, safe=safe_settings, noop=noop):
                            assert_accepted(build_payload(provider, scope, safe_settings), noop=noop)

        # Comment-injected expanded settings.headers (non-empty and null) are refused at provider and model scopes.
        for scope, raw_template in (
            ("provider", '{"providers":{"aperture-anthropic":{"settings":{\n// {env:INJECT}\n"apiKey":"not-required"}}}}'),
            ("extra", '{"providers":{"aperture-openai":{"models":{"custom/chat":{"settings":{\n// {env:INJECT}\n"apiKey":"not-required"}}}}}}'),
        ):
            for injected, pattern in (
                ('\n"headers":{"Authorization":"Bearer fixture-secret"},', r"Unsupported OpenCode .*\.settings\.headers override"),
                ('\n"headers":null,', r"Invalid OpenCode .*\.settings\.headers"),
            ):
                with self.subTest(scope=scope, injected=injected):
                    assert_rejected(
                        None,
                        pattern,
                        raw_text=raw_template,
                        env={**base_env, "INJECT": injected},
                    )

    def test_opencode_v2_cache_warming_gates_provider_model_and_extra(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        warm_file = root / "warm.txt"
        warm_file.write_text("false\n")
        early, late = root / "opencode.json", root / "opencode.jsonc"
        catalog_model = "alibaba/qwen3.8-max"
        extra_model = "custom/chat"
        base_env = {**self.env, "WARM": "false", "CACHE": "{}"}

        def build_payload(provider, scope, settings_value):
            if scope == "provider":
                return {"providers": {provider: {"settings": settings_value}}}
            model_name = catalog_model if scope == "catalog" else extra_model
            return {"providers": {provider: {"models": {model_name: {"settings": settings_value}}}}}

        def expected_label(provider, scope):
            if scope == "provider":
                return f"providers.{provider}.settings"
            model_name = catalog_model if scope == "catalog" else extra_model
            return f"providers.{provider}.models.{model_name}.settings"

        def assert_rejected(text, pattern, *, filename="opencode.json", env=None, late_text=None):
            source = root / filename
            source.write_text(text)
            if late_text is not None:
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, base_env if env is None else env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_text(), text)
                if late_text is not None:
                    self.assertEqual(late.read_text(), late_text)
                    self.assertEqual(set(root.iterdir()), {source, late, warm_file})
                else:
                    self.assertEqual(set(root.iterdir()), {source, warm_file})
            finally:
                source.unlink()
                if late_text is not None and late.exists():
                    late.unlink()

        for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
            for scope in ("provider", "catalog", "extra"):
                label = expected_label(provider, scope)
                escaped_label = re.escape(label)

                for bad_cache in (None, True, False, [], "5m", 0):
                    with self.subTest(provider=provider, scope=scope, bad_cache=bad_cache):
                        assert_rejected(
                            json.dumps(build_payload(provider, scope, {"cache": bad_cache})),
                            rf"Invalid OpenCode {escaped_label}\.cache",
                        )

                for bad_warming in (
                    True, {}, {"interval": "4 minutes"}, {"interval": "auto", "duration": "30 minutes"},
                    None, 0, "false", [],
                ):
                    with self.subTest(provider=provider, scope=scope, bad_warming=bad_warming):
                        assert_rejected(
                            json.dumps(build_payload(provider, scope, {"cache": {"warming": bad_warming}})),
                            rf"Conflicting or unsupported OpenCode {escaped_label}\.cache\.warming",
                        )

                for sub_name, settings_value in (
                    ("cache-env", {"cache": "{env:CACHE}"}),
                    ("cache-file", {"cache": "{file:warm.txt}"}),
                    ("cache-key-env", {"cache": {"{env:WARM}": False}}),
                    ("warming-env", {"cache": {"warming": "{env:WARM}"}}),
                    ("warming-file", {"cache": {"warming": "{file:warm.txt}"}}),
                    ("warming-obj-env", {"cache": {"warming": {"interval": "{env:WARM}"}}}),
                ):
                    with self.subTest(provider=provider, scope=scope, sub=sub_name):
                        assert_rejected(
                            json.dumps(build_payload(provider, scope, settings_value)),
                            "Resolve OpenCode substitutions in managed settings or keys",
                        )

                # Expanded-layer comment injection and ttl breakout cannot sneak in cache.warming.
                injected_json = json.dumps(build_payload(provider, scope, {"cache": {"warming": True}}))[1:-1]
                with self.subTest(provider=provider, scope=scope, case="expanded-comment-inject"):
                    assert_rejected(
                        '{"username":"ok",\n// {env:INJECT_WARM}\n"theme":"dark"}',
                        rf"Conflicting or unsupported OpenCode {escaped_label}\.cache\.warming",
                        env={**base_env, "INJECT_WARM": f"\n{injected_json},"},
                    )
                with self.subTest(provider=provider, scope=scope, case="expanded-ttl-breakout"):
                    assert_rejected(
                        json.dumps(build_payload(provider, scope, {"cache": {"ttl": "{env:TTL_INJECT}"}})),
                        rf"Conflicting or unsupported OpenCode {escaped_label}\.cache\.warming",
                        env={**base_env, "TTL_INJECT": '5m","warming":{"interval":"2 minutes"},"x":"y'},
                    )

                # Earlier-layer warming: true cannot be masked by later warming: false / full desired config.
                with self.subTest(provider=provider, scope=scope, case="earlier-layer-not-masked"):
                    full = self.opencode_full_desired()
                    if scope == "provider":
                        full["providers"][provider]["settings"]["cache"] = {"warming": False}
                    elif scope == "catalog":
                        full["providers"][provider]["models"][catalog_model]["settings"] = {
                            "cache": {"warming": False},
                        }
                    else:
                        full["providers"][provider]["models"][extra_model] = {
                            "type": "chat",
                            "settings": {"cache": {"warming": False}},
                        }
                    assert_rejected(
                        json.dumps(build_payload(provider, scope, {"cache": {"warming": True}})),
                        rf"Conflicting or unsupported OpenCode {escaped_label}\.cache\.warming",
                        late_text=json.dumps(full),
                    )

                # Positive controls: absent warming, empty cache, ttl-only cache, and exact false are preserved.
                for pos_name, settings_value in (
                    ("cache-empty", {"cache": {}}),
                    ("cache-ttl-only", {"cache": {"ttl": "5m"}}),
                    ("cache-warming-false", {"cache": {"warming": False}}),
                    ("cache-ttl-and-false", {"cache": {"ttl": "5m", "warming": False}}),
                ):
                    with self.subTest(provider=provider, scope=scope, positive=pos_name):
                        text = json.dumps(build_payload(provider, scope, settings_value))
                        early.write_text(text)
                        try:
                            with mock.patch.dict(os.environ, base_env, clear=True):
                                _, pending = module.plan_opencode(config_root)
                            self.assertIsNotNone(pending)
                            target_path, rendered, expected_before = pending
                            self.assertEqual(target_path, late)
                            self.assertIsNone(expected_before)
                            generated = json.loads(rendered)
                            self.assertIs(generated["warming"], False)
                            self.assertNotIn("cache", generated["providers"][provider]["settings"])
                            self.assertEqual(early.read_text(), text)
                            self.assertEqual(set(root.iterdir()), {early, warm_file})
                        finally:
                            early.unlink()

    def test_opencode_v2_disabled_agent_redefinition_across_layers_refused(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        full = self.opencode_full_desired()
        qwen = "aperture-anthropic/alibaba/qwen3.8-max"
        bad = "aperture-openai/openai/gpt-5.4"

        def assert_rejected(early_text, late_text, pattern, *, env=None):
            early.write_text(early_text)
            late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, self.env if env is None else env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(early.read_text(), early_text)
                self.assertEqual(late.read_text(), late_text)
                self.assertEqual(set(root.iterdir()), {early, late})
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        def assert_accepted(early_data, late_data=None):
            early_text = json.dumps(early_data, indent=2)
            early.write_text(early_text)
            late_text = None
            if late_data is not None:
                late_text = json.dumps(late_data, indent=2)
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, self.env, clear=True):
                    _, pending = module.plan_opencode(config_root)
                    if late_data is None:
                        self.assertIsNotNone(pending)
                        self.assertEqual(pending[0], late)
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        _, rerun = module.plan_opencode(config_root)
                        self.assertIsNone(rerun)
                        self.assertEqual(late.read_bytes(), saved)
                    else:
                        self.assertIsNone(pending)
                        self.assertEqual(late.read_text(), late_text)
                self.assertEqual(early.read_text(), early_text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        # Exact two-file complete/no-op regression: earlier opencode.json disables agents.build,
        # later complete opencode.jsonc sets agents.build.model without disabled: false.
        for label, early_data, late_data, agent_name in (
            ("native-build-disabled-then-conflicting-model-noop",
             {"agents": {"build": {"disabled": True}}},
             {**full, "agents": {"build": {"model": bad}}}, "build"),
            ("native-build-disabled-then-empty-recreate-noop",
             {"agents": {"build": {"disabled": True}}},
             {**full, "agents": {"build": {}}}, "build"),
            ("native-build-disabled-then-matching-model-noop",
             {"agents": {"build": {"disabled": True}}},
             {**full, "agents": {"build": {"model": qwen}}}, "build"),
            ("native-build-disabled-then-disabled-false-noop",
             {"agents": {"build": {"disabled": True}}},
             {**full, "agents": {"build": {"disabled": False, "model": qwen}}}, "build"),
            ("legacy-agent-build-disabled-then-native-update",
             {"agent": {"build": {"disable": True}}},
             {**full, "agents": {"build": {"model": bad}}}, "build"),
            ("native-build-disabled-then-legacy-agent-update",
             {"agents": {"build": {"disabled": True}}},
             {**full, "agent": {"build": {"model": bad}}}, "build"),
            ("legacy-mode-build-disabled-then-native-update",
             {"mode": {"build": {"disable": True}}},
             {**full, "agents": {"build": {"model": bad}}}, "build"),
            ("native-build-disabled-then-legacy-mode-update",
             {"agents": {"build": {"disabled": True}}},
             {**full, "mode": {"build": {"model": bad}}}, "build"),
            ("background-title-disabled-then-redefined",
             {"agents": {"title": {"disabled": True}}},
             {**full, "agents": {"title": {"model": "openai/gpt-5.4"}}}, "title"),
            ("background-compaction-disabled-then-redefined",
             {"agent": {"compaction": {"disable": True}}},
             {**full, "agents": {"compaction": {"model": "openai/gpt-5.4"}}}, "compaction"),
            ("plan-disabled-then-redefined",
             {"agents": {"plan": {"disabled": True}}},
             {**full, "agents": {"plan": {"model": bad}}}, "plan"),
            ("custom-agent-disabled-then-redefined",
             {"agents": {"custom": {"disabled": True}}},
             {**full, "agents": {"custom": {"model": bad}}}, "custom"),
        ):
            with self.subTest(case=label):
                assert_rejected(
                    json.dumps(early_data, indent=2),
                    json.dumps(late_data, indent=2),
                    rf"Conflicting OpenCode agent '{re.escape(agent_name)}': disabled in an earlier "
                    r"config file and redefined in a later file; migrate manually",
                )

        # Environment expansion injecting disable in layer 0 or redefinition in layer 1 fails closed.
        with self.subTest(case="expanded-layer-0-disable-then-layer-1-redefine"):
            assert_rejected(
                '{"username":"ok",\n// {env:INJECT}\n"theme":"dark"}',
                json.dumps({**full, "agents": {"build": {"model": bad}}}, indent=2),
                r"Conflicting OpenCode agent 'build': disabled in an earlier config file and redefined",
                env={**self.env, "INJECT": '\n"agents":{"build":{"disabled":true}},'},
            )
        with self.subTest(case="layer-0-disable-then-expanded-layer-1-redefine"):
            assert_rejected(
                json.dumps({"agents": {"build": {"disabled": True}}}, indent=2),
                '{\n// {env:INJECT}\n' + json.dumps(full, indent=2)[1:],
                r"Conflicting OpenCode agent 'build': disabled in an earlier config file and redefined",
                env={**self.env, "INJECT": '\n"agents":{"build":{"model":"aperture-openai/openai/gpt-5.4"}},'},
            )

        # Positive controls: disabled agents not later redefined remain preserved; normal enabled
        # multi-layer updates and later-layer disables continue to match prior behavior.
        for label, early_data, late_data in (
            ("disabled-build-preserved-single-file",
             {"agents": {"build": {"disabled": True}}}, None),
            ("disabled-build-preserved-two-file-noop",
             {"agents": {"build": {"disabled": True}}},
             {**full, "agents": {"plan": {"model": qwen}}}),
            ("disabled-title-preserved-two-file-noop",
             {"agents": {"title": {"disabled": True, "model": "openai/gpt-5.4"}}},
             full),
            ("enabled-multi-layer-build-update-allowed",
             {"agents": {"build": {"model": bad}}},
             {**full, "agents": {"build": {"model": qwen}}}),
            ("explicit-disabled-false-multi-layer-update-allowed",
             {"agents": {"build": {"disabled": False, "model": bad}}},
             {**full, "agents": {"build": {"model": qwen}}}),
            ("later-layer-disables-earlier-enabled-build",
             {"agents": {"build": {"model": bad}}},
             {**full, "agents": {"build": {"disabled": True}, "plan": {"model": qwen}}}),
            ("same-doc-native-overrides-legacy-disable",
             {"agent": {"build": {"disable": True}}, "agents": {"build": {"model": qwen}}},
             None),
        ):
            with self.subTest(positive=label):
                assert_accepted(early_data, late_data)

    def test_opencode_v2_extra_model_id_string_only_gates(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        model_file = root / "model-id.txt"
        model_file.write_text("custom/chat\n")
        early, late = root / "opencode.json", root / "opencode.jsonc"
        extra = "custom/chat"
        base_env = {**self.env, "MODEL_ID": "custom/chat"}

        def with_extra(provider, entry):
            data = self.opencode_full_desired()
            data["providers"][provider]["models"][extra] = entry
            return data

        def assert_rejected(text, pattern, *, filename="opencode.json", late_text=None, env=None):
            source = root / filename
            source.write_text(text)
            if late_text is not None:
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, base_env if env is None else env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_text(), text)
                expected_files = {model_file, source} if late_text is None else {model_file, source, late}
                self.assertEqual(set(root.iterdir()), expected_files)
                if late_text is not None:
                    self.assertEqual(late.read_text(), late_text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        def assert_accepted(payload, *, noop=False):
            target_file = late if noop else early
            text = json.dumps(payload, indent=2)
            target_file.write_text(text)
            try:
                with mock.patch.dict(os.environ, base_env, clear=True):
                    _, pending = module.plan_opencode(config_root)
                    if noop:
                        self.assertIsNone(pending)
                    else:
                        self.assertIsNotNone(pending)
                        self.assertEqual(pending[0], late)
                        generated = json.loads(pending[1])
                        for provider in module.OPENCODE_V2_PROVIDERS:
                            self.assertNotIn(extra, generated["providers"][provider]["models"])
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        _, rerun = module.plan_opencode(config_root)
                        self.assertIsNone(rerun)
                        self.assertEqual(late.read_bytes(), saved)
                self.assertEqual(target_file.read_text(), text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        for provider in module.OPENCODE_V2_PROVIDERS:
            escaped = rf"Invalid OpenCode modelID for {re.escape(provider)}/{re.escape(extra)}"
            for bad_id in (17, 0, 1.5, None, True, False, [], {}):
                with self.subTest(provider=provider, scope="partial", bad_id=bad_id):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {extra: {"modelID": bad_id, "type": "chat"}}}}}),
                        escaped,
                    )
                with self.subTest(provider=provider, scope="complete-noop", bad_id=bad_id):
                    assert_rejected(
                        json.dumps(with_extra(provider, {"modelID": bad_id, "type": "chat"})),
                        escaped,
                        filename="opencode.jsonc",
                    )

            with self.subTest(provider=provider, scope="pre-merge-masking"):
                assert_rejected(
                    json.dumps({"providers": {provider: {"models": {extra: {"modelID": 17, "type": "chat"}}}}}),
                    escaped,
                    late_text=json.dumps(with_extra(provider, {"modelID": extra, "type": "chat"})),
                )

            for sub_id in ("{env:MODEL_ID}", "{file:model-id.txt}"):
                with self.subTest(provider=provider, scope="substitution", sub_id=sub_id):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {extra: {"modelID": sub_id, "type": "chat"}}}}}),
                        r"Resolve OpenCode substitutions in managed settings",
                    )

            for injected in ('\n"modelID": 17,', '\n"modelID": null,'):
                with self.subTest(provider=provider, scope="expanded", injected=injected):
                    raw = (
                        '{"providers":{"' + provider + '":{"models":{"' + extra + '":{'
                        '\n// {env:INJECT}\n"type":"chat"}}}}}'
                    )
                    assert_rejected(raw, escaped, env={**base_env, "INJECT": injected})

            # Positive controls: omitted modelID (inherits local key) and arbitrary valid string modelID.
            for label, entry in (
                ("omitted-empty", {}),
                ("omitted-chat", {"type": "chat"}),
                ("string-local", {"modelID": extra, "type": "chat"}),
                ("string-upstream", {"modelID": "vendor/custom-wire-model", "type": "chat"}),
            ):
                for noop in (False, True):
                    with self.subTest(provider=provider, positive=label, noop=noop):
                        payload = with_extra(provider, entry) if noop else {
                            "providers": {provider: {"models": {extra: entry}}},
                        }
                        assert_accepted(payload, noop=noop)

    def test_opencode_v2_all_models_limit_gates_raw_expanded_and_noop(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        limit_file = root / "limit.txt"
        limit_file.write_text("128000\n")
        early, late = root / "opencode.json", root / "opencode.jsonc"
        qwen = "alibaba/qwen3.8-max"
        extra = "custom/chat"
        base_env = {**self.env, "LIM": "128000"}
        baseline = self.opencode_full_desired()

        def with_limit(provider, model, limit_value):
            data = self.opencode_full_desired()
            if model == extra:
                data["providers"][provider]["models"][model] = {"type": "chat", "limit": limit_value}
            else:
                data["providers"][provider]["models"][model]["limit"] = limit_value
            return data

        def assert_rejected(text, pattern, *, filename="opencode.json", late_text=None, env=None):
            source = root / filename
            source.write_text(text)
            if late_text is not None:
                late.write_text(late_text)
            try:
                with mock.patch.dict(os.environ, base_env if env is None else env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_text(), text)
                expected_files = {limit_file, source} if late_text is None else {limit_file, source, late}
                self.assertEqual(set(root.iterdir()), expected_files)
                if late_text is not None:
                    self.assertEqual(late.read_text(), late_text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        def assert_accepted(payload, *, noop=False, check_generated=None):
            target_file = late if noop else early
            text = json.dumps(payload, indent=2)
            target_file.write_text(text)
            try:
                with mock.patch.dict(os.environ, base_env, clear=True):
                    _, pending = module.plan_opencode(config_root)
                    if noop:
                        self.assertIsNone(pending)
                    else:
                        self.assertIsNotNone(pending)
                        self.assertEqual(pending[0], late)
                        generated = json.loads(pending[1])
                        if check_generated is not None:
                            check_generated(generated)
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        _, rerun = module.plan_opencode(config_root)
                        self.assertIsNone(rerun)
                        self.assertEqual(late.read_bytes(), saved)
                self.assertEqual(target_file.read_text(), text)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        invalid_limits = (
            ("null", "null"),
            ("list", "[]"),
            ("string", '"bad"'),
            ("int", "123"),
            ("bool-true", "true"),
            ("bool-false", "false"),
            ("unknown-key", '{"unknown": 1}'),
            ("mixed-unknown-key", '{"context": 128000, "extra": 1}'),
            ("context-string", '{"context": "bad"}'),
            ("input-string", '{"input": "128000"}'),
            ("output-string", '{"output": "bad"}'),
            ("context-bool", '{"context": true}'),
            ("input-bool", '{"input": false}'),
            ("output-null", '{"output": null}'),
            ("context-fraction", '{"context": 1.5}'),
            ("input-fraction", '{"input": 0.5}'),
            ("output-negative", '{"output": -1}'),
            ("context-infinite", '{"context": 1e999}'),
            ("input-neg-infinite", '{"input": -1e999}'),
            ("output-overflow", '{"output": ' + ("9" * 400) + '}'),
            ("context-array", '{"context": []}'),
            ("input-object", '{"input": {}}'),
        )

        for provider in module.OPENCODE_V2_PROVIDERS:
            for model in (qwen, extra):
                escaped = rf"Invalid OpenCode model limit for {re.escape(provider)}/{re.escape(model)}"
                for label, raw_limit in invalid_limits:
                    with self.subTest(provider=provider, model=model, scope="complete-noop", bad=label):
                        complete = json.dumps(with_limit(provider, model, "REPLACE")).replace('"REPLACE"', raw_limit)
                        assert_rejected(complete, escaped, filename="opencode.jsonc")

                with self.subTest(provider=provider, model=model, scope="partial"):
                    partial = json.dumps({"providers": {provider: {"models": {model: {"limit": {"context": "bad"}}}}}})
                    assert_rejected(partial, escaped)

                with self.subTest(provider=provider, model=model, scope="pre-merge-masking"):
                    partial = json.dumps({"providers": {provider: {"models": {model: {"limit": {"context": "bad"}}}}}})
                    complete = json.dumps(with_limit(provider, model, {"context": 128000}))
                    assert_rejected(partial, escaped, late_text=complete)

                for sub_limit in ("{env:LIM}", {"context": "{env:LIM}"}, {"output": "{file:limit.txt}"}):
                    with self.subTest(provider=provider, model=model, scope="substitution", sub=sub_limit):
                        assert_rejected(
                            json.dumps({"providers": {provider: {"models": {model: {"limit": sub_limit}}}}}),
                            r"Resolve OpenCode substitutions in managed settings",
                        )

                for injected in ('\n"limit": {"context": "bad"},', '\n"limit": null,', '\n"limit": {"extra": 1},'):
                    with self.subTest(provider=provider, model=model, scope="expanded", injected=injected):
                        raw = (
                            '{"providers":{"' + provider + '":{"models":{"' + model + '":{'
                            '\n// {env:INJECT}\n"type":"chat"}}}}}'
                        )
                        assert_rejected(raw, escaped, env={**base_env, "INJECT": injected})

                # Positive controls: inert {} and finite non-negative context/input/output integers
                # pass in both partial install and complete no-op without changing generated caps or
                # inventing context: 0.
                for label, valid_limit in (
                    ("empty-inert", {}),
                    ("context-zero", {"context": 0}),
                    ("context-only", {"context": 128000}),
                    ("input-output", {"input": 64000, "output": 16000}),
                    ("all-three", {"context": 200000, "input": 100000, "output": 32000}),
                    ("whole-float", {"context": 200000.0}),
                ):
                    for noop in (False, True):
                        with self.subTest(provider=provider, model=model, positive=label, noop=noop):
                            payload = with_limit(provider, model, valid_limit) if noop else {
                                "providers": {provider: {"models": {model: {"limit": valid_limit}}}},
                            }
                            assert_accepted(
                                payload,
                                noop=noop,
                                check_generated=lambda gen: self.assertEqual(gen, baseline),
                            )

        # Positive control: inert limit: {} on an output-limit Anthropic catalog model succeeds in
        # partial config and generates the supplied output cap without inventing context: 0.
        with self.subTest(positive="anthropic-output-limit-model-inert-empty"):
            opus = "anthropic/claude-opus-4.5"
            assert_accepted(
                {"providers": {"aperture-anthropic": {"models": {opus: {"limit": {}}}}}},
                noop=False,
                check_generated=lambda gen: self.assertEqual(
                    gen["providers"]["aperture-anthropic"]["models"][opus]["limit"],
                    {"output": module.OPENCODE_OUTPUT_LIMIT_MODELS[opus]},
                ),
            )
        # Positive controls: adaptive-limit Anthropic catalog model with inert {} and user limits.
        adaptive = "anthropic/claude-opus-4.6"
        with self.subTest(positive="anthropic-adaptive-limit-model-inert-empty"):
            assert_accepted(
                {"providers": {"aperture-anthropic": {"models": {adaptive: {"limit": {}}}}}},
                noop=False,
                check_generated=lambda gen: self.assertEqual(
                    gen["providers"]["aperture-anthropic"]["models"][adaptive]["limit"],
                    {"output": module.OPENCODE_ADAPTIVE_OUTPUT_LIMIT_MODELS[adaptive]},
                ),
            )
        with self.subTest(positive="anthropic-adaptive-limit-model-preserves-owner-limit"):
            owner_limit = {"context": 200000, "output": 16000}
            assert_accepted(
                {"providers": {"aperture-anthropic": {"models": {adaptive: {"limit": owner_limit}}}}},
                noop=False,
                check_generated=lambda gen: self.assertEqual(
                    gen["providers"]["aperture-anthropic"]["models"][adaptive]["limit"],
                    owner_limit,
                ),
            )

    def test_opencode_v2_limit_safe_integer_bounds_raw_expanded_and_noop(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        qwen, extra, max_safe = "alibaba/qwen3.8-max", "custom/chat", 9007199254740991
        baseline = self.opencode_full_desired()

        def with_limit(provider, model, limit_value):
            data = self.opencode_full_desired()
            models = data["providers"][provider]["models"]
            models[model] = {"type": "chat", "limit": limit_value} if model == extra else {**models[model], "limit": limit_value}
            return data

        def assert_rejected(text, pattern, *, filename="opencode.json", env=None):
            source, raw_bytes = root / filename, text.encode("utf-8")
            source.write_bytes(raw_bytes)
            try:
                with mock.patch.dict(os.environ, self.env if env is None else env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_bytes(), raw_bytes)
                self.assertEqual(set(root.iterdir()), {source})
            finally:
                for path in (early, late):
                    path.unlink(missing_ok=True)

        def assert_accepted(payload, *, noop):
            target, raw_bytes = (late if noop else early), json.dumps(payload, indent=2).encode("utf-8")
            target.write_bytes(raw_bytes)
            try:
                with mock.patch.dict(os.environ, self.env, clear=True):
                    _, pending = module.plan_opencode(config_root)
                    if noop:
                        self.assertIsNone(pending)
                    else:
                        self.assertIsNotNone(pending)
                        self.assertEqual((pending[0], json.loads(pending[1])), (late, baseline))
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        self.assertIsNone(module.plan_opencode(config_root)[1])
                        self.assertEqual(late.read_bytes(), saved)
                self.assertEqual(target.read_bytes(), raw_bytes)
            finally:
                for path in (early, late):
                    path.unlink(missing_ok=True)

        hide_env = {**self.env, "HIDE_START": "\n/*", "HIDE_END": "\n*/"}
        for provider in module.OPENCODE_V2_PROVIDERS:
            for model in (qwen, extra):
                escaped = rf"Invalid OpenCode model limit for {re.escape(provider)}/{re.escape(model)}"
                prefix = '{"providers":{"' + provider + '":{"models":{"' + model + '":{'
                for field in ("context", "input", "output"):
                    for value in (max_safe, float(max_safe)):
                        for noop in (False, True):
                            with self.subTest(provider=provider, model=model, field=field, value=value, noop=noop):
                                limit = {field: value}
                                payload = with_limit(provider, model, limit) if noop else {
                                    "providers": {provider: {"models": {model: {"limit": limit}}}},
                                }
                                assert_accepted(payload, noop=noop)
                    for bad in ("9007199254740992", "9007199254740992.0", "1e20"):
                        with self.subTest(provider=provider, model=model, field=field, bad=bad, scope="first-write"):
                            raw = json.dumps({"providers": {provider: {"models": {model: {"limit": {field: "R"}}}}}}).replace('"R"', bad)
                            assert_rejected(raw, escaped)
                        with self.subTest(provider=provider, model=model, field=field, bad=bad, scope="complete-noop"):
                            raw = json.dumps(with_limit(provider, model, {field: "R"})).replace('"R"', bad)
                            assert_rejected(raw, escaped, filename="opencode.jsonc")
                    for bad in ("9007199254740992", "9007199254740992.0"):
                        with self.subTest(provider=provider, model=model, field=field, bad=bad, scope="raw-before-expansion"):
                            assert_rejected(f'{prefix}\n// {{env:HIDE_START}}\n"limit":{{"{field}":{bad}}},\n// {{env:HIDE_END}}\n"type":"chat"}}}}}}}}}}', escaped, env=hide_env)
                        with self.subTest(provider=provider, model=model, field=field, bad=bad, scope="expanded"):
                            assert_rejected(f'{prefix}\n// {{env:INJECT}}\n"type":"chat"}}}}}}}}}}', escaped, env={**self.env, "INJECT": f'\n"limit":{{"{field}":{bad}}},'})

    def test_opencode_v2_model_field_type_and_capability_gates(self):
        module = self.claude_module()
        config_root = self.home / ".config"
        root = config_root / "opencode"
        root.mkdir(parents=True)
        val_file = root / "val.txt"
        val_file.write_text("high\n")
        early, late = root / "opencode.json", root / "opencode.jsonc"
        qwen = "alibaba/qwen3.8-max"
        opus = "anthropic/claude-opus-4.6"
        extra = "custom/chat"
        base_env = {**self.env, "FLAG": "false", "NAME": "Custom Chat", "CAPS": "{}"}
        baseline = self.opencode_full_desired()

        def with_model_patch(provider, model, patch):
            data = self.opencode_full_desired()
            if model == extra:
                data["providers"][provider]["models"][model] = {"type": "chat", **patch}
            else:
                data["providers"][provider]["models"][model].update(patch)
            return data

        def assert_rejected(text, pattern, *, filename="opencode.json", late_text=None, env=None):
            source = root / filename
            source.write_text(text)
            source_bytes = source.read_bytes()
            late_bytes = None
            if late_text is not None:
                late.write_text(late_text)
                late_bytes = late.read_bytes()
            try:
                with mock.patch.dict(os.environ, base_env if env is None else env, clear=True):
                    with self.assertRaisesRegex(ValueError, pattern):
                        module.plan_opencode(config_root)
                self.assertEqual(source.read_bytes(), source_bytes)
                expected_files = {val_file, source} if late_text is None else {val_file, source, late}
                self.assertEqual(set(root.iterdir()), expected_files)
                if late_bytes is not None:
                    self.assertEqual(late.read_bytes(), late_bytes)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        def assert_accepted(payload, *, noop=False):
            target_file = late if noop else early
            text = json.dumps(payload, indent=2)
            target_file.write_text(text)
            source_bytes = target_file.read_bytes()
            try:
                with mock.patch.dict(os.environ, base_env, clear=True):
                    _, pending = module.plan_opencode(config_root)
                    if noop:
                        self.assertIsNone(pending)
                    else:
                        self.assertIsNotNone(pending)
                        self.assertEqual(pending[0], late)
                        generated = json.loads(pending[1])
                        self.assertEqual(generated, baseline)
                        for provider in module.OPENCODE_V2_PROVIDERS:
                            self.assertNotIn(extra, generated["providers"][provider]["models"])
                            self.assertEqual(len(generated["providers"][provider]["models"]), 68)
                        module.write_file(*pending)
                        saved = late.read_bytes()
                        _, rerun = module.plan_opencode(config_root)
                        self.assertIsNone(rerun)
                        self.assertEqual(late.read_bytes(), saved)
                self.assertEqual(target_file.read_bytes(), source_bytes)
            finally:
                for path in (early, late):
                    if path.exists():
                        path.unlink()

        bad_capabilities = (
            ("null", None),
            ("list", []),
            ("string", "yes"),
            ("int", 17),
            ("bool-true", True),
            ("bool-false", False),
            ("unknown-key", {"unknown": True}),
            ("v1-tool-call-key", {"tool_call": True}),
            ("mixed-unknown-key", {"tools": True, "extra": 1}),
            ("tools-string", {"tools": "true"}),
            ("tools-int", {"tools": 1}),
            ("tools-null", {"tools": None}),
            ("temperature-string", {"temperature": "true"}),
            ("temperature-int", {"temperature": 0}),
            ("temperature-null", {"temperature": None}),
            ("freeform-string", {"freeform": "text"}),
            ("freeform-null", {"freeform": None}),
            ("freeform-dict", {"freeform": {}}),
            ("freeform-int-item", {"freeform": [17]}),
            ("freeform-unsupported-value", {"freeform": ["invalid"]}),
            ("freeform-mixed-null", {"freeform": ["text", None]}),
            ("input-string", {"input": "text"}),
            ("input-null", {"input": None}),
            ("input-dict", {"input": {}}),
            ("input-int-item", {"input": [17]}),
            ("input-bool-item", {"input": [True]}),
            ("input-mixed-null", {"input": ["text", None]}),
            ("output-string", {"output": "text"}),
            ("output-null", {"output": None}),
            ("output-dict", {"output": {}}),
            ("output-int-item", {"output": [17]}),
            ("output-bool-item", {"output": [False]}),
            ("output-mixed-null", {"output": ["text", None]}),
            ("reasoning-null", {"reasoning": None}),
            ("reasoning-bool-true", {"reasoning": True}),
            ("reasoning-bool-false", {"reasoning": False}),
            ("reasoning-list", {"reasoning": []}),
            ("reasoning-string", {"reasoning": "high"}),
            ("reasoning-missing-supported", {"reasoning": {}}),
            ("reasoning-supported-string", {"reasoning": {"supported": "true"}}),
            ("reasoning-supported-int", {"reasoning": {"supported": 1}}),
            ("reasoning-supported-null", {"reasoning": {"supported": None}}),
            ("reasoning-false-with-toggle", {"reasoning": {"supported": False, "toggle": True}}),
            ("reasoning-false-with-effort", {"reasoning": {"supported": False, "effort": ["high"]}}),
            ("reasoning-false-with-budget", {"reasoning": {"supported": False, "budget": {"max": 1024}}}),
            ("reasoning-false-unknown-key", {"reasoning": {"supported": False, "extra": 1}}),
            ("reasoning-true-unknown-key", {"reasoning": {"supported": True, "extra": 1}}),
            ("reasoning-toggle-string", {"reasoning": {"supported": True, "toggle": "yes"}}),
            ("reasoning-toggle-int", {"reasoning": {"supported": True, "toggle": 1}}),
            ("reasoning-toggle-null", {"reasoning": {"supported": True, "toggle": None}}),
            ("reasoning-effort-string", {"reasoning": {"supported": True, "effort": "high"}}),
            ("reasoning-effort-null", {"reasoning": {"supported": True, "effort": None}}),
            ("reasoning-effort-int-item", {"reasoning": {"supported": True, "effort": [1]}}),
            ("reasoning-effort-mixed-null", {"reasoning": {"supported": True, "effort": ["high", None]}}),
            ("reasoning-budget-null", {"reasoning": {"supported": True, "budget": None}}),
            ("reasoning-budget-int", {"reasoning": {"supported": True, "budget": 1024}}),
            ("reasoning-budget-list", {"reasoning": {"supported": True, "budget": []}}),
            ("reasoning-budget-unknown-key", {"reasoning": {"supported": True, "budget": {"extra": 1}}}),
            ("reasoning-budget-min-string", {"reasoning": {"supported": True, "budget": {"min": "1024"}}}),
            ("reasoning-budget-max-bool", {"reasoning": {"supported": True, "budget": {"max": True}}}),
            ("reasoning-budget-min-negative", {"reasoning": {"supported": True, "budget": {"min": -1}}}),
            ("reasoning-budget-max-fraction", {"reasoning": {"supported": True, "budget": {"max": 1.5}}}),
            ("reasoning-budget-min-null", {"reasoning": {"supported": True, "budget": {"min": None}}}),
            ("reasoning-budget-max-unsafe-int", {"reasoning": {"supported": True, "budget": {"max": 9007199254740992}}}),
        )

        for provider in module.OPENCODE_V2_PROVIDERS:
            esc_provider = re.escape(provider)
            esc_extra = re.escape(extra)
            esc_qwen = re.escape(qwen)
            esc_opus = re.escape(opus)
            pat_disabled = rf"Invalid OpenCode model disabled setting for {esc_provider}/{esc_extra}"
            pat_name = rf"Invalid OpenCode model name for {esc_provider}/{esc_extra}"
            pat_caps = rf"Invalid OpenCode model capabilities for {esc_provider}/{esc_extra}"

            # Extra model: disabled must be boolean in both partial and complete no-op configs.
            for bad_disabled in ("yes", "false", 0, 1, None, [], {}):
                with self.subTest(provider=provider, scope="partial", bad_disabled=bad_disabled):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {extra: {"disabled": bad_disabled}}}}}),
                        pat_disabled,
                    )
                with self.subTest(provider=provider, scope="complete-noop", bad_disabled=bad_disabled):
                    assert_rejected(
                        json.dumps(with_model_patch(provider, extra, {"disabled": bad_disabled})),
                        pat_disabled,
                        filename="opencode.jsonc",
                    )

            # Extra model: name must be string in both partial and complete no-op configs.
            for bad_name in (17, 0, 1.5, None, True, False, [], {}):
                with self.subTest(provider=provider, scope="partial", bad_name=bad_name):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {extra: {"name": bad_name}}}}}),
                        pat_name,
                    )
                with self.subTest(provider=provider, scope="complete-noop", bad_name=bad_name):
                    assert_rejected(
                        json.dumps(with_model_patch(provider, extra, {"name": bad_name})),
                        pat_name,
                        filename="opencode.jsonc",
                    )

            # Extra model: capabilities must be a valid non-null Config.Model.Capabilities object.
            for label, bad_cap in bad_capabilities:
                with self.subTest(provider=provider, scope="partial", bad_cap=label):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {extra: {"capabilities": bad_cap}}}}}),
                        pat_caps,
                    )
                with self.subTest(provider=provider, scope="complete-noop", bad_cap=label):
                    assert_rejected(
                        json.dumps(with_model_patch(provider, extra, {"capabilities": bad_cap})),
                        pat_caps,
                        filename="opencode.jsonc",
                    )

            with self.subTest(provider=provider, scope="complete-noop", bad_cap="reasoning-budget-infinite"):
                complete = json.dumps(with_model_patch(provider, extra, {"capabilities": "REPLACE"})).replace(
                    '"REPLACE"', '{"reasoning": {"supported": true, "budget": {"max": 1e999}}}',
                )
                assert_rejected(complete, pat_caps, filename="opencode.jsonc")

            # Pre-merge masking: earlier bad extra-model field cannot be hidden by later complete safe layer.
            for label, early_patch, late_patch, pattern in (
                ("disabled-yes", {"disabled": "yes"}, {"disabled": False}, pat_disabled),
                ("name-17", {"name": 17}, {"name": "Custom Chat"}, pat_name),
                ("capabilities-null", {"capabilities": None}, {"capabilities": {"tools": True}}, pat_caps),
                ("capabilities-bad-reasoning",
                 {"capabilities": {"reasoning": {"supported": False, "toggle": True}}},
                 {"capabilities": {"reasoning": {"supported": False}}},
                 pat_caps),
            ):
                with self.subTest(provider=provider, scope="pre-merge-masking", case=label):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {extra: early_patch}}}}),
                        pattern,
                        late_text=json.dumps(with_model_patch(provider, extra, late_patch)),
                    )

            # Raw vs env-expanded layer checks on both partial and complete no-op configs.
            for label, injected, pattern in (
                ("inject-disabled-yes", '\n"disabled": "yes",', pat_disabled),
                ("inject-name-17", '\n"name": 17,', pat_name),
                ("inject-capabilities-null", '\n"capabilities": null,', pat_caps),
                ("inject-capabilities-bad-budget",
                 '\n"capabilities": {"reasoning": {"supported": true, "budget": {"max": "bad"}}},',
                 pat_caps),
            ):
                with self.subTest(provider=provider, scope="expanded-partial", case=label):
                    raw = (
                        '{"providers":{"' + provider + '":{"models":{"' + extra + '":{'
                        '\n// {env:INJECT}\n"type":"chat"}}}}}'
                    )
                    assert_rejected(raw, pattern, env={**base_env, "INJECT": injected})
                with self.subTest(provider=provider, scope="expanded-complete-noop", case=label):
                    complete = json.dumps(with_model_patch(provider, extra, {"modelID": extra}), indent=2)
                    marker = f'"{extra}": {{\n'
                    self.assertIn(marker, complete)
                    raw_complete = complete.replace(marker, marker + '          // {env:INJECT}\n', 1)
                    assert_rejected(raw_complete, pattern, filename="opencode.jsonc", env={**base_env, "INJECT": injected})

            # Env comments cannot hide raw bad fields in the raw layer.
            hide_env = {**base_env, "HIDE_START": "\n/*", "HIDE_END": "\n*/"}
            for label, bad_line, pattern in (
                ("raw-hidden-disabled", '"disabled": "yes",', pat_disabled),
                ("raw-hidden-name", '"name": 17,', pat_name),
                ("raw-hidden-capabilities", '"capabilities": null,', pat_caps),
            ):
                with self.subTest(provider=provider, scope="raw-before-expansion", case=label):
                    raw = (
                        '{"providers":{"' + provider + '":{"models":{"' + extra + '":{'
                        '\n// {env:HIDE_START}\n' + bad_line + '\n// {env:HIDE_END}\n"type":"chat"}}}}}'
                    )
                    assert_rejected(raw, pattern, env=hide_env)

            # Substitutions inside disabled, name, or nested capabilities remain refused.
            for label, patch in (
                ("sub-disabled", {"disabled": "{env:FLAG}"}),
                ("sub-name", {"name": "{env:NAME}"}),
                ("sub-capabilities", {"capabilities": "{env:CAPS}"}),
                ("sub-capabilities-effort-file", {"capabilities": {"reasoning": {"supported": True, "effort": ["{file:val.txt}"]}}}),
            ):
                with self.subTest(provider=provider, scope="substitution", case=label):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {extra: patch}}}}),
                        r"Resolve OpenCode substitutions in managed settings",
                    )

            # Catalog models: disabled remains false-only (non-bool fails invalid, True fails disabled),
            # and bad nested/unknown capabilities or missing reasoning.supported fail in all layers.
            with self.subTest(provider=provider, scope="catalog-disabled-true-noop"):
                assert_rejected(
                    json.dumps(with_model_patch(provider, qwen, {"disabled": True})),
                    rf"OpenCode model {esc_provider}/{esc_qwen} is disabled",
                    filename="opencode.jsonc",
                )
            for bad_disabled in ("yes", 0, None):
                with self.subTest(provider=provider, scope="catalog-disabled-invalid-noop", bad_disabled=bad_disabled):
                    assert_rejected(
                        json.dumps(with_model_patch(provider, qwen, {"disabled": bad_disabled})),
                        rf"Invalid OpenCode model disabled setting for {esc_provider}/{esc_qwen}",
                        filename="opencode.jsonc",
                    )
            for label, bad_cat_caps in (
                ("missing-supported", {"tools": True, "reasoning": {}}),
                ("false-with-toggle", {"tools": True, "reasoning": {"supported": False, "toggle": True}}),
                ("bad-input", {"tools": True, "reasoning": {"supported": False}, "input": "text"}),
                ("unknown-key", {"tools": True, "reasoning": {"supported": False}, "unknown": True}),
            ):
                with self.subTest(provider=provider, scope="catalog-bad-caps-noop", case=label):
                    assert_rejected(
                        json.dumps(with_model_patch(provider, qwen, {"capabilities": bad_cat_caps})),
                        rf"Invalid OpenCode model capabilities for {esc_provider}/{esc_qwen}",
                        filename="opencode.jsonc",
                    )
                with self.subTest(provider=provider, scope="catalog-bad-caps-pre-merge", case=label):
                    assert_rejected(
                        json.dumps({"providers": {provider: {"models": {qwen: {"capabilities": bad_cat_caps}}}}}),
                        rf"Invalid OpenCode model capabilities for {esc_provider}/{esc_qwen}",
                        late_text=json.dumps(baseline),
                    )
            with self.subTest(provider=provider, scope="catalog-name-17-noop"):
                assert_rejected(
                    json.dumps(with_model_patch(provider, qwen, {"name": 17})),
                    rf"Conflicting OpenCode setting .*providers\.{esc_provider}\.models\.{esc_qwen}\.name",
                    filename="opencode.jsonc",
                )
            with self.subTest(provider=provider, scope="catalog-capabilities-null-noop"):
                assert_rejected(
                    json.dumps(with_model_patch(provider, qwen, {"capabilities": None})),
                    rf"Conflicting OpenCode setting .*providers\.{esc_provider}\.models\.{esc_qwen}\.capabilities",
                    filename="opencode.jsonc",
                )
            for label, injected, pattern in (
                ("catalog-expand-disabled", '\n"disabled": "yes",',
                 rf"Invalid OpenCode model disabled setting for {esc_provider}/{esc_opus}"),
                ("catalog-expand-caps", '\n"capabilities": {"tools": true, "reasoning": {}},',
                 rf"Invalid OpenCode model capabilities for {esc_provider}/{esc_opus}"),
            ):
                with self.subTest(provider=provider, scope="catalog-expanded", case=label):
                    raw = (
                        '{"providers":{"' + provider + '":{"models":{"' + opus + '":{'
                        '\n// {env:INJECT}\n"type":"chat"}}}}}'
                    )
                    assert_rejected(raw, pattern, env={**base_env, "INJECT": injected})

            # Positive controls: valid extra models (omitted caps, disabled True/False, string name,
            # minimal and full native v2.6.7 documented capabilities) and valid catalog capabilities pass
            # in both partial install (leaving generated 68-model catalog unchanged) and complete no-op.
            valid_extra_entries = (
                ("omitted-caps", {"modelID": extra, "type": "chat"}),
                ("disabled-true-with-name", {"modelID": extra, "type": "chat", "name": "Disabled Extra", "disabled": True}),
                ("disabled-false-empty-name", {"name": "", "disabled": False}),
                ("empty-caps", {"capabilities": {}}),
                ("minimal-caps", {"name": "Minimal Extra", "capabilities": {"tools": True, "reasoning": {"supported": False}}}),
                ("full-native-caps", {
                    "modelID": extra,
                    "type": "chat",
                    "name": "Full Native Extra",
                    "disabled": True,
                    "capabilities": {
                        "tools": True,
                        "temperature": False,
                        "freeform": ["text", "regex", "lark"],
                        "input": ["text", "image", "pdf"],
                        "output": ["text"],
                        "reasoning": {
                            "supported": True,
                            "toggle": True,
                            "effort": ["low", "medium", "high"],
                            "budget": {"min": 1024, "max": 32000},
                        },
                    },
                }),
                ("budget-empty-and-float", {
                    "capabilities": {"reasoning": {"supported": True, "budget": {}}},
                }),
                ("budget-whole-float", {
                    "capabilities": {"reasoning": {"supported": True, "budget": {"max": 32000.0}}},
                }),
            )
            for label, entry in valid_extra_entries:
                for noop in (False, True):
                    with self.subTest(provider=provider, positive=label, noop=noop):
                        payload = with_model_patch(provider, extra, entry) if noop else {
                            "providers": {provider: {"models": {extra: entry}}},
                        }
                        assert_accepted(payload, noop=noop)

            # Catalog positive control: explicit disabled: false and valid extra capability fields pass.
            catalog_positive = {
                "disabled": False,
                "capabilities": {
                    "tools": True,
                    "input": ["text", "image"],
                    "output": ["text"],
                    "reasoning": {"supported": True},
                },
            }
            for noop in (False, True):
                with self.subTest(provider=provider, positive="catalog-disabled-false-and-modalities", noop=noop):
                    payload = with_model_patch(provider, opus, catalog_positive) if noop else {
                        "providers": {provider: {"models": {opus: catalog_positive}}},
                    }
                    assert_accepted(payload, noop=noop)

    def test_opencode_aperture_catalog_and_opt_out(self):
        self.configure("--apply")
        root = self.home / ".config/opencode"
        self.assertFalse(root.exists())
        self.configure("--check", "--aperture")
        self.assertFalse(root.exists())
        self.configure("--apply", "--aperture")
        config = json.loads((root / "opencode.jsonc").read_text())
        expected_models = set("""
alibaba/qwen3.8-max amazon/ergo-1.0 anthropic/claude-haiku-4.5 anthropic/claude-haiku-5.5
anthropic/claude-opus-4.5 anthropic/claude-opus-4.6 anthropic/claude-opus-4.7 anthropic/claude-opus-4.8
anthropic/claude-opus-5 anthropic/claude-opus-5-5 anthropic/claude-opus-5-5-fast anthropic/claude-opus-5-fast
anthropic/claude-sonnet-4.5 anthropic/claude-sonnet-4.6 anthropic/claude-sonnet-5 anthropic/claude-sonnet-5.5
deepseek/deepseek-v4-flash deepseek/deepseek-v4-flash-0731 deepseek/deepseek-v4-pro deepseek/deepseek-v4-pro-0813
deepseek/deepseek-v4.1-flash deepseek/deepseek-v4.1-flash-1017 deepseek/deepseek-v4.1-flash-1017-ultrafast
google/gemini-3.1-flash-lite google/gemini-3.7-flash google/gemini-3.8-flash google/gemini-4-argon
google/gemini-4-carbon google/gemini-4-hydrogen google/gemini-4-neon meta/muse-wonder-1.0
minimax/minimax-m2.5 mistral/mistral-large-4 moonshotai/kimi-k3 moonshotai/kimi-k3.1-pro
openai/gpt-5.4 openai/gpt-5.4-mini openai/gpt-5.4-nano openai/gpt-5.4-pro openai/gpt-5.5
openai/gpt-5.5-pro openai/gpt-5.6-luna openai/gpt-5.6-sol openai/gpt-5.6-terra openai/gpt-6-astra
openai/gpt-6-luna openai/gpt-6-luna-fast openai/gpt-6-sol openai/gpt-6-sol-fast openai/gpt-6.1-sol
openai/gpt-6.1-sol-fast openai/gpt-6.1-terra openai/gpt-6.2-astra openai/gpt-6.2-sol
openai/gpt-6.2-sol-fast tencent/hy4-flash thinkingmachines/inkling-2-mini thinkingmachines/inkling-2-small
xai/grok-4.5 xai/grok-4.6 xai/grok-4.7 xiaomi/mimo-v2.5-pro xiaomi/mimo-v2.6-flash
xiaomi/mimo-v2.6-pro zai/glm-5.2 zai/glm-5.3 zai/glm-5.3-flash zai/glm-5.4
""".split())
        no_reasoning = set("""
alibaba/qwen3.8-max anthropic/claude-opus-5-5 anthropic/claude-opus-5-5-fast minimax/minimax-m2.5
mistral/mistral-large-4 xai/grok-4.5 xai/grok-4.6 xai/grok-4.7 xiaomi/mimo-v2.5-pro
zai/glm-5.2 zai/glm-5.3 zai/glm-5.3-flash zai/glm-5.4
""".split())
        self.assertEqual(set(OPENCODE_TEST_LIMITS), expected_models - no_reasoning)
        self.assertEqual(config["$schema"], "https://opencode.ai/config.json")
        self.assertEqual(config["model"], "aperture-anthropic/alibaba/qwen3.8-max")
        self.assertIs(config["automations"], False)
        self.assertEqual(config["share"], "disabled")
        self.assertIs(config["warming"], False)
        self.assertEqual(config["permissions"], [
            {"action": "external_directory", "resource": "*", "effect": "ask"},
        ])
        self.assertEqual(config["policies"], [
            {"action": "experimental.server.pair", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": "aperture-anthropic", "effect": "allow"},
            {"action": "provider.use", "resource": "aperture-openai", "effect": "allow"},
            {"action": "provider.use", "resource": "aperture-openai-compatible", "effect": "allow"},
        ])
        self.assertNotIn("enabled_providers", config)
        self.assertNotIn("provider", config)
        self.assertEqual(config["mcp"], {
            "servers": {"aperture": {"type": "remote", "url": SERVER["url"], "pool": False}},
        })
        providers = {
            "aperture-anthropic": ("@opencode/ai/providers/anthropic-compatible", "Aperture (Claude API)"),
            "aperture-openai": ("@opencode/ai/providers/openai/responses", "Aperture (Responses API)"),
            "aperture-openai-compatible": ("@opencode/ai/providers/openai-compatible", "Aperture (Completions API)"),
        }
        self.assertEqual(set(config["providers"]), set(providers))
        for key, (package, name) in providers.items():
            provider = config["providers"][key]
            self.assertEqual((provider["package"], provider["name"]), (package, name))
            self.assertEqual(provider["settings"], {"baseURL": "https://ai.corp.ts.net/v1", "apiKey": "not-required"})
            self.assertEqual(set(provider["models"]), expected_models)
            for model, value in provider["models"].items():
                expected = {
                    "modelID": model,
                    "type": "chat",
                    "name": model,
                    "capabilities": {
                        "tools": True,
                        "reasoning": {"supported": model not in no_reasoning},
                    },
                }
                if key == "aperture-anthropic" and model in OPENCODE_TEST_LIMITS:
                    output = OPENCODE_TEST_LIMITS[model]
                    expected["limit"] = {"output": output}
                    self.assertGreater(min(16000, output // 2 - 1), 0)
                    self.assertGreater(min(31999, output - 1), 0)
                self.assertEqual(value, expected, model)
        before = (root / "opencode.jsonc").read_bytes()
        self.configure("--apply", "--aperture")
        self.assertEqual((root / "opencode.jsonc").read_bytes(), before)
        self.assertEqual((root / "opencode.jsonc").stat().st_mode & 0o777, 0o600)

    def test_opencode_jsonc_existing_config_is_preserved(self):
        self.env["XDG_CONFIG_HOME"] = str(self.home / "other config")
        root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
        root.mkdir(parents=True)
        original = '''{
  // Keep this comment and URL with //.
  "username": "untouched",
  "mcp": {"servers": {"other": {"type": "remote", "url": "https://example.test/mcp",},},},
  "enabled_providers": ["aperture-anthropic", "aperture-openai",
                         "aperture-openai-compatible",],
}'''
        source = root / "opencode.jsonc"
        source.write_text(original)
        self.configure("--check", "--aperture")
        self.assertEqual(list(root.iterdir()), [source])
        self.configure("--apply", "--aperture")
        self.assertEqual(source.read_text(), original)
        generated = root / "opencode.json"
        self.assertTrue(generated.is_file())
        self.assertNotIn("enabled_providers", json.loads(generated.read_text()))
        before = generated.read_bytes()
        self.configure("--apply", "--aperture")
        self.assertEqual(generated.read_bytes(), before)
        self.assertFalse((self.home / ".config/opencode").exists())

    def opencode_full_desired(self):
        module = self.claude_module()
        data = module.opencode_desired()
        for model, output in module.OPENCODE_ADAPTIVE_OUTPUT_LIMIT_MODELS.items():
            data["providers"]["aperture-anthropic"]["models"][model]["limit"] = {"output": output}
        return data

    def test_opencode_equivalent_normalized_default_models_are_preserved(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        default = "aperture-anthropic/alibaba/qwen3.8-max"
        selection = {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max"}
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
            with self.subTest(filename=filename, selection=selection):
                content = json.dumps({"model": selection, "username": "preserved"})
                source.write_text(content)
                self.configure("--check", "--aperture")
                self.assertEqual(list(root.iterdir()), [source])
                self.configure("--apply", "--aperture")
                self.assertEqual(source.read_text(), content)
                before = generated.read_bytes()
                self.configure("--apply", "--aperture")
                self.assertEqual(generated.read_bytes(), before)
                generated.unlink()
                source.unlink()
        source = root / "opencode.jsonc"
        for bad_selection, expected in (
            (default + "#high", "Unsupported OpenCode model variant selection"),
            (default + "#", "Unsupported OpenCode model variant selection"),
            (default + "#high#extra", "Unsupported OpenCode model variant selection"),
            ({"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max", "variant": "high"},
             "Unsupported OpenCode model variant selection"),
            ({"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max", "variant": None},
             "Unsupported OpenCode model variant selection"),
            ({"providerID": "other", "model": "alibaba/qwen3.8-max"}, "Conflicting OpenCode setting"),
            ({"providerID": "aperture-anthropic", "model": "other"}, "Conflicting OpenCode setting"),
        ):
            with self.subTest(conflicting=bad_selection):
                source.write_text(json.dumps({"model": bad_selection}))
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn(expected, result)
                self.assertEqual(list(root.iterdir()), [source])
                source.unlink()

        self.configure("--apply", "--aperture")
        managed = root / "opencode.jsonc"
        content = json.loads(managed.read_text())
        content["model"] = selection
        managed.write_text(json.dumps(content))
        (root / "config.json").write_text("{}")
        (root / "opencode.json").write_text("{}")
        before = managed.read_bytes()
        self.configure("--apply", "--aperture")
        self.assertEqual(managed.read_bytes(), before)

    def test_opencode_jsonc_bom_and_carriage_return_comments(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["CR_COMMENT"] = 'ignored\r"disabled_providers":["aperture-openai"],\r'
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            with self.subTest(filename=filename, case="bom"):
                content = b'\xef\xbb\xbf{"username":"untouched",\r// comment\r"theme":"dark"\r}'
                source.write_bytes(content)
                self.configure("--check", "--aperture")
                self.assertEqual(list(root.iterdir()), [source])
                self.configure("--apply", "--aperture")
                self.assertEqual(source.read_bytes(), content)
                generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
                before = generated.read_bytes()
                self.configure("--apply", "--aperture")
                self.assertEqual(source.read_bytes(), content)
                self.assertEqual(generated.read_bytes(), before)
                generated.unlink()
                source.unlink()
            with self.subTest(filename=filename, case="double-bom"):
                content = b'\xef\xbb\xbf\xef\xbb\xbf{"username":"untouched"}'
                source.write_bytes(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Invalid OpenCode JSONC", result)
                self.assertEqual(source.read_bytes(), content)
                self.assertEqual(list(root.iterdir()), [source])
                source.unlink()
            for content in (
                '{"username":"untouched",\r// ignored\r"disabled_providers":["aperture-openai"]\r}',
                '{"username":"untouched",\n// {env:CR_COMMENT}\n"theme":"dark"}',
            ):
                with self.subTest(filename=filename, case="disabled", content=content):
                    source.write_bytes(content.encode())
                    self.configure("--check", "--aperture", success=False)
                    self.assertEqual(source.read_bytes(), content.encode())
                    self.assertEqual(list(root.iterdir()), [source])
                    source.unlink()

    def test_opencode_cr_line_comment_file_reference_fails_before_install(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                source = root / filename
                content = b'{"username":"untouched",\r// {file:missing.txt}\r"theme":"dark"\r}'
                source.write_bytes(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("OpenCode file reference", result)
                result = self.install("--ai-sandbox", "--aperture", success=False)
                self.assertIn("OpenCode file reference", result)
                self.assertEqual(source.read_bytes(), content)
                self.assertEqual(list(root.iterdir()), [source])
                self.assertFalse(self.log.exists())
                source.unlink()

    def test_opencode_conflicts_before_side_effects(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.jsonc"
        cases = [
            '{"model":"other/model"}',
            '{"provider":{"aperture-anthropic":{"options":{"apiKey":"other"}}}}',
            '{"mcp":{"aperture":{"type":"local","command":["x"]}}}',
            '{"mcp":{"aperture":{"type":"remote","url":"https://ai.corp.ts.net/v1/mcp","enabled":false}}}',
            '{"enabled_providers":["other"]}',
            '{"disabled_providers":["aperture-openai"]}',
            '{"provider":{"aperture-openai":{"models":{"alibaba/qwen3.8-max":{"reasoning":true}}}}}',
            '{"provider":{}, "provider":{}}',
            '{"provider": /* unterminated',
        ]
        for content in cases:
            with self.subTest(content=content):
                source.write_text(content)
                self.install("--ai-sandbox", "--aperture", success=False)
                self.assertEqual(source.read_text(), content)
                self.assertFalse(self.log.exists())
                self.assertFalse((self.home / ".copilot").exists())
        source.unlink()
        for name in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT"):
            self.env[name] = "existing"
            self.install("--ai-sandbox", "--aperture", success=False)
            self.assertEqual(self.env.pop(name), "existing")
            self.assertFalse(self.log.exists())

    def test_opencode_malformed_managed_structures_fail_contextually(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        model = "amazon/ergo-1.0"
        cases = [
            {"provider": []}, {"provider": [{}]}, {"provider": None}, {"provider": False},
            {"provider": {"aperture-anthropic": []}},
            {"provider": {"aperture-anthropic": None}},
            {"provider": {"aperture-anthropic": {"options": []}}},
            {"provider": {"aperture-anthropic": {"models": []}}},
            {"provider": {"aperture-anthropic": {"models": None}}},
            {"provider": {"aperture-anthropic": {"models": "invalid"}}},
            {"provider": {"aperture-anthropic": {"models": 0}}},
            {"provider": {"aperture-anthropic": {"models": {model: []}}}},
            {"provider": {"aperture-anthropic": {"models": {model: None}}}},
            {"provider": {"aperture-anthropic": {"models": {model: {"provider": []}}}}},
            {"provider": {"aperture-anthropic": {"models": {model: {"options": []}}}}},
            {"provider": {"aperture-anthropic": {"models": {model: {"limit": []}}}}},
            {"mcp": []}, {"mcp": None}, {"mcp": False}, {"mcp": {"aperture": []}},
            {"mcp": {"aperture": None}}, {"mcp": {"servers": []}},
            {"agent": []}, {"agent": {"build": []}}, {"mode": []}, {"mode": {"build": None}},
            {"agents": []}, {"agents": {"build": []}},
        ]
        for provider in ("aperture-openai", "aperture-openai-compatible"):
            cases.extend((
                {"provider": {provider: []}},
                {"provider": {provider: {"options": []}}},
                {"provider": {provider: {"models": []}}},
                {"provider": {provider: {"models": {model: None}}}},
                {"provider": {provider: {"models": {model: {"provider": []}}}}},
                {"provider": {provider: {"models": {model: {"options": []}}}}},
            ))
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for case in cases:
                with self.subTest(filename=filename, case=case):
                    content = json.dumps(case)
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Sandbox configuration error:", result)
                    self.assertIn(str(source), result)
                    self.assertNotIn("Traceback", result)
                    if case in ({"provider": []}, {"provider": {"aperture-anthropic": {"models": []}}},
                                {"agents": {"build": []}}):
                        result = self.install("--ai-sandbox", "--aperture", success=False)
                        self.assertIn("Sandbox configuration error:", result)
                        self.assertNotIn("Traceback", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".local").exists())
                    self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                    source.unlink()

    def test_opencode_malformed_expanded_managed_structures_fail_contextually(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        content = '{"username":"ok",\n// {env:BAD_STRUCTURE}\n"theme":"dark"}'
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for injected in ('"provider":[],', '"mcp":[],', '"agents":{"build":[]},'):
                with self.subTest(filename=filename, injected=injected):
                    self.env["BAD_STRUCTURE"] = "\n" + injected
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Sandbox configuration error:", result)
                    self.assertIn(str(source), result)
                    self.assertNotIn("Traceback", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    source.unlink()

    def test_opencode_unrelated_structures_remain_unchanged(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
            content = '''{
  // Preserve unrelated configuration.
  "username": "keep",
  "mcp": {"servers": {"other": {"type": "remote", "url": "https://example.test/mcp"}}},
  "agent": {"build": {}, "explore": {"description": "keep"}},
  "agents": {"plan": {"description": "also keep"}}
}'''
            with self.subTest(filename=filename):
                source.write_text(content)
                self.configure("--check", "--aperture")
                self.configure("--apply", "--aperture")
                self.assertEqual(source.read_text(), content)
                before = generated.read_bytes()
                self.configure("--apply", "--aperture")
                self.assertEqual(generated.read_bytes(), before)
                self.assertEqual(source.read_text(), content)
                generated.unlink()
                source.unlink()

    def test_opencode_shadowed_v2_agent_remains_ignored(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.jsonc"
        content = '{"agent":{"build":{}},"agents":{"build":[]}}'
        source.write_text(content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Invalid OpenCode agents.build configuration", result)
        self.assertEqual(source.read_text(), content)
        self.assertEqual(list(root.iterdir()), [source])
        self.assertFalse(self.log.exists())

    def test_opencode_mcp_legacy_forms_fail_before_changes(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        mcp_cases = [
            ({"servers": {"aperture": {"type": "remote", "url": SERVER["url"], "disabled": True}}},
             "OpenCode aperture MCP is disabled"),
            ({"servers": {"aperture": {"type": "remote", "url": "https://example.test/other"}}},
             "Conflicting OpenCode setting"),
            ({"servers": {"aperture": {"type": "remote", "url": SERVER["url"], "enabled": True}}},
             "Unsupported OpenCode V2 mcp.servers.aperture.enabled"),
            ({"aperture": {"type": "remote", "url": SERVER["url"], "disabled": True}},
             "Conflicting or unsupported OpenCode V1 mcp.aperture"),
            ({"aperture": {"type": "remote", "url": SERVER["url"], "disabled": False}},
             "Conflicting or unsupported OpenCode V1 mcp.aperture"),
        ]
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for entry, expected in mcp_cases:
                with self.subTest(filename=filename, entry=entry):
                    content = json.dumps({"mcp": entry})
                    source.write_text(content)
                    result = self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertIn(expected, result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".copilot").exists())
            source.unlink()

    def test_opencode_flat_servers_name_and_unrelated_disabled_are_preserved(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        cases = [
            {"servers": {"other": {"type": "remote", "url": "https://example.test/mcp"}}},
            {"servers": {"other": {"type": "local", "command": ["echo", "ok"], "disabled": True}}},
            {"other": {"type": "remote", "url": "https://example.test/mcp", "disabled": True}},
        ]
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
            for entry in cases:
                with self.subTest(filename=filename, entry=entry):
                    content = json.dumps({"mcp": entry}, indent=2)
                    source.write_text(content)
                    self.configure("--check", "--aperture")
                    self.assertEqual(list(root.iterdir()), [source])
                    self.configure("--apply", "--aperture")
                    self.assertEqual(source.read_text(), content)
                    before = generated.read_bytes()
                    self.configure("--apply", "--aperture")
                    self.assertEqual(generated.read_bytes(), before)
                    self.assertEqual(source.read_text(), content)
                    generated.unlink()
                    source.unlink()

    def test_opencode_flat_servers_cannot_expand_into_nested_envelope(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["CLOSE_COMMENT"] = "*/"
        self.env["OPEN_COMMENT"] = "/*"
        content = '''{"mcp":{"servers":{
/* {env:CLOSE_COMMENT}
"aperture":{"type":"remote","url":"https://example.test/other","disabled":true},
// {env:OPEN_COMMENT} */
"other":{"type":"remote","url":"https://example.test/mcp"}
}}}'''
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                source = root / filename
                source.write_text(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn(f"Conflicting OpenCode setting {source}.mcp.servers.aperture.url", result)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
                self.assertFalse(self.log.exists())
                source.unlink()

    def test_opencode_config_directory_files_fail_before_installation(self):
        (self.bin / "opencode").unlink()
        self.mock("copilot", 'echo "copilot 1.0"')
        self.mock_opencode_download()
        cases = (
            ("default-opencode", None, ".config/opencode"),
            ("default-config", None, ".config"),
            ("custom-opencode", "custom/nested", "custom/nested/opencode"),
            ("custom-config", "custom/nested", "custom/nested"),
            ("custom-parent", "custom/nested", "custom"),
        )
        for name, config, blocked in cases:
            with self.subTest(case=name):
                home = self.case / name
                home.mkdir()
                self.env["HOME"] = str(home)
                self.env.pop("XDG_CONFIG_HOME", None)
                if config:
                    self.env["XDG_CONFIG_HOME"] = str(home / config)
                obstruction = home / blocked
                obstruction.parent.mkdir(parents=True, exist_ok=True)
                obstruction.write_text("keep this file\n")
                def home_state():
                    return {path.relative_to(home): path.read_bytes() if path.is_file() else None
                            for path in home.rglob("*")}
                snapshot = home_state()
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Expected a directory", result)
                self.assertEqual(home_state(), snapshot)
                for flags in ((), ("--dry-run",)):
                    result = self.install("--ai-sandbox", "--aperture", *flags, success=False)
                    self.assertIn("Expected a directory", result)
                    self.assertEqual(home_state(), snapshot)
                self.assertFalse(self.log.exists())
                self.assertFalse((home / ".local").exists())
                self.assertFalse((home / ".copilot").exists())
                self.assertFalse((home / ".codex").exists())
                self.assertFalse((home / ".dotfiles-ai-sandbox.lock").exists())

    def test_opencode_false_reasoning_and_oauth_are_preserved(self):
        spec = importlib.util.spec_from_file_location("sandbox_false_values", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for filename in ("opencode.json", "opencode.jsonc"):
            self.env["XDG_CONFIG_HOME"] = str(self.home / f"false-{filename}")
            root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
            root.mkdir(parents=True)
            source = root / filename
            data = {
                "providers": {
                    key: {"models": {
                        model: {"capabilities": {"reasoning": {"supported": False}}}
                        for model in module.OPENCODE_NO_REASONING
                    }}
                    for key in module.OPENCODE_V2_PROVIDERS
                },
                "mcp": {"servers": {"aperture": {
                    "type": "remote", "url": SERVER["url"], "pool": False, "oauth": False,
                }}},
            }
            content = "// preserve false values\n" + json.dumps(data)
            source.write_text(content)
            self.configure("--check", "--aperture")
            self.configure("--apply", "--aperture")
            self.configure("--apply", "--aperture")
            self.assertEqual(source.read_text(), content)
        self.env.pop("XDG_CONFIG_HOME")

    def test_opencode_reasoning_and_oauth_conflicts_all_layers(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for value in (True, None, 0, "false"):
                with self.subTest(filename=filename, reasoning=value):
                    content = json.dumps({"provider": {"aperture-openai": {"models": {
                        "alibaba/qwen3.8-max": {"reasoning": value}}}}})
                    source.write_text(content)
                    self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertEqual(source.read_text(), content)
                    self.assertFalse(self.log.exists())
            for value in (True, None, 0, {}, {"clientId": "user"}):
                with self.subTest(filename=filename, oauth=value):
                    content = json.dumps({"mcp": {"aperture": {
                        "type": "remote", "url": SERVER["url"], "oauth": value}}})
                    source.write_text(content)
                    self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertEqual(source.read_text(), content)
                    self.assertFalse(self.log.exists())
            source.unlink()

    def test_opencode_output_limits_keep_existing_context(self):
        self.env["XDG_CONFIG_HOME"] = str(self.home / "custom")
        root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
        root.mkdir(parents=True)
        source = root / "opencode.jsonc"
        model = "anthropic/claude-haiku-4.5"
        original = json.dumps({"providers": {"aperture-anthropic": {"models": {
            model: {"limit": {"context": 200000, "output": 64000}}}}}})
        source.write_text(original)
        self.configure("--apply", "--aperture")
        generated = json.loads((root / "opencode.json").read_text())
        self.assertEqual(generated["providers"]["aperture-anthropic"]["models"][model]["limit"],
                         {"context": 200000, "output": 64000})
        self.assertEqual(source.read_text(), original)
        self.configure("--apply", "--aperture")
        source.write_text(original.replace("64000", "32000"))
        output = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode setting", output)

    def test_opencode_equivalent_numeric_values_are_idempotent(self):
        self.configure("--apply", "--aperture")
        root = self.home / ".config/opencode"
        source = root / "opencode.jsonc"
        original = source.read_text()
        decimal = original.replace('"output": 64000', '"output": 64000.0')
        self.assertNotEqual(original, decimal)
        source.write_text(decimal)
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        self.assertEqual(source.read_text(), decimal)
        self.assertEqual(list(root.iterdir()), [source])

    def test_opencode_numeric_mismatches_and_booleans_fail(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.jsonc"
        for value in (63999, 63999.0, True, False):
            with self.subTest(value=value):
                content = json.dumps({"provider": {"aperture-anthropic": {"models": {
                    "anthropic/claude-haiku-4.5": {"limit": {"context": 200000, "output": value}}
                }}}})
                source.write_text(content)
                self.configure("--check", "--aperture", success=False)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
        content = '{"provider":{"aperture-anthropic":{"models":{"alibaba/qwen3.8-max":{"tool_call":1}}}}}'
        source.write_text(content)
        self.configure("--check", "--aperture", success=False)
        self.assertEqual(source.read_text(), content)

    def test_opencode_substitutions_in_managed_fields_fail_before_writes(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["FILTER"] = "aperture-anthropic"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for token in ("{env:FILTER}", "{file:filter.txt}"):
                cases = [
                    {"disabled_providers": [token]},
                    {"enabled_providers": ["aperture-anthropic", "aperture-openai",
                                           "aperture-openai-compatible", token]},
                    {"provider": {"aperture-anthropic": {"blacklist": [token]}}},
                    {"provider": {"aperture-openai": {"whitelist": [token]}}},
                    {"provider": {token: {"name": "other"}}},
                    {"provider": {"aperture-anthropic": {"models": {token: {}}}}},
                    {"provider": {"aperture-anthropic": {"models": {
                        "alibaba/qwen3.8-max": {"provider": {"api": token}}}}}},
                    {"provider": {"aperture-anthropic": {"options": {"baseURL": token}}}},
                    {"mcp": {token: {"type": "remote", "url": "https://example.test"}}},
                    {"mcp": {"aperture": {"url": token}}},
                    {token: "value"},
                ]
                for case in cases:
                    with self.subTest(filename=filename, token=token, case=case):
                        content = json.dumps(case)
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn("Resolve OpenCode substitutions", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
            source.unlink()

    def test_opencode_agent_model_substitutions_fail_before_installation(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        reference = root / "model.txt"
        reference.write_text("openai/gpt-5.4\n")
        self.env["AGENT_MODEL"] = "openai/gpt-5.4"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for token in ("{file:model.txt}", "{env:AGENT_MODEL}"):
                cases = [
                    {section: {"build": {"model": token}}} for section in ("agent", "agents", "mode")
                ]
                cases.extend({"agents": {"build": {"model": selection}}} for selection in (
                    {"providerID": token, "model": "alibaba/qwen3.8-max"},
                    {"providerID": "aperture-anthropic", "model": token},
                    {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max", "variant": token},
                ))
                for case in cases:
                    with self.subTest(filename=filename, token=token, case=case):
                        content = json.dumps(case)
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn("Resolve OpenCode substitutions", result)
                        result = self.install("--ai-sandbox", "--aperture", success=False)
                        self.assertIn("Resolve OpenCode substitutions", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(reference.read_text(), "openai/gpt-5.4\n")
                        self.assertEqual(set(root.iterdir()), {source, reference})
                        self.assertFalse(self.log.exists())
                        self.assertFalse((self.home / ".local").exists())
                        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                source.unlink()

    def test_opencode_environment_injection_and_block_comment_file_fail_closed(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["INJECT"] = 'manual", "disabled_providers":["aperture-anthropic"], "username":"x'
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for content in ('{"share":"{env:INJECT}"}', '/* {file:filter.txt} */ {}'):
                with self.subTest(filename=filename, content=content):
                    source.write_text(content)
                    self.configure("--check", "--aperture", success=False)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
            source.unlink()

    def test_opencode_unrelated_substitutions_are_preserved(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["OTHER_API_KEY"] = "unrelated-key"
        self.env["OTHER_USER"] = "other-user"
        url_file = root / "other-url.txt"
        url_file.write_text("https://example.test/mcp\n")
        source = root / "opencode.jsonc"
        content = '''{
  // unrelated substitutions stay as written
  "username": "{env:OTHER_USER}",
  "mcp": {"servers": {"other": {"type": "remote", "url": "{file:other-url.txt}",
                                "headers": {"X-Key": "{env:OTHER_API_KEY}"}}}}
}'''
        source.write_text(content)
        self.configure("--check", "--aperture")
        self.assertEqual(set(root.iterdir()), {source, url_file})
        self.configure("--apply", "--aperture")
        generated = root / "opencode.json"
        before = generated.read_bytes()
        self.assertEqual(source.read_text(), content)
        self.configure("--apply", "--aperture")
        self.assertEqual(generated.read_bytes(), before)

    def test_opencode_missing_file_substitutions_fail_before_side_effects(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["REFERENCE"] = "{file:missing.txt}"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for value in ("{file:missing.txt}", "{env:REFERENCE}"):
                with self.subTest(filename=filename, value=value):
                    content = json.dumps({"username": value})
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("OpenCode file reference", result)
                    result = self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertIn("OpenCode file reference", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".local").exists())
                    self.assertFalse((self.home / ".copilot").exists())
            source.unlink()
        source.write_text('// {file:missing.txt} is only a comment\n{}')
        self.configure("--check", "--aperture")
        self.assertEqual(list(root.iterdir()), [source])

    def test_opencode_null_default_and_legacy_agent_models_fail_before_changes(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        cases = (
            {"default_agent": None},
            {"default_agent": False},
            {"model": None},
            {"agent": {"build": {"model": None}}},
            {"agent": {"explore": {"model": None}}},
            {"agent": {"plan": {"model": False}}},
            {"mode": {"build": {"model": None}}},
            {"mode": {"custom": {"model": None}}},
        )
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for case in cases:
                with self.subTest(filename=filename, case=case):
                    content = json.dumps(case)
                    source.write_text(content)
                    self.configure("--check", "--aperture", success=False)
                    self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".local").exists())
                    self.assertFalse((self.home / ".copilot").exists())
                    self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                    source.unlink()

        early = root / "opencode.json"
        later = root / "opencode.jsonc"
        later_content = json.dumps({
            "default_agent": "build",
            "agent": {"build": {"model": "aperture-anthropic/alibaba/qwen3.8-max"}},
            "mode": {"build": {"model": "aperture-anthropic/alibaba/qwen3.8-max"}},
        })
        later.write_text(later_content)
        for case in ({"default_agent": None}, {"agent": {"build": {"model": None}}},
                     {"mode": {"build": {"model": None}}}):
            with self.subTest(masked=case):
                early_content = json.dumps(case)
                early.write_text(early_content)
                self.configure("--check", "--aperture", success=False)
                self.assertEqual(early.read_text(), early_content)
                self.assertEqual(later.read_text(), later_content)
                self.assertEqual({p.name for p in root.iterdir()}, {"opencode.json", "opencode.jsonc"})
                self.assertFalse(self.log.exists())

    def test_opencode_environment_cannot_inject_null_agent_settings(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        content = '{"username":"ok",\n// {env:NULL_SETTING}\n"theme":"dark"}'
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for injected in ('"default_agent":null,', '"agent":{"build":{"model":null}},',
                             '"mode":{"build":{"model":null}},'):
                with self.subTest(filename=filename, injected=injected):
                    self.env["NULL_SETTING"] = "\n" + injected
                    source.write_text(content)
                    self.configure("--check", "--aperture", success=False)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    source.unlink()

    def test_opencode_null_v2_agent_model_is_ignored_like_upstream(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        content = json.dumps({
            "agents": {
                "0": {"model": None, "mode": "primary"},
                "build": {"model": None, "disabled": True},
                "plan": {"model": "openai/gpt-5.4"},
            },
            "agent": {"explore": {"model": "openai/gpt-5.4"}},
        })
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                source = root / filename
                generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
                source.write_text(content)
                self.configure("--check", "--aperture")
                self.assertEqual(list(root.iterdir()), [source])
                self.configure("--apply", "--aperture")
                self.assertEqual(source.read_text(), content)
                before = generated.read_bytes()
                self.configure("--apply", "--aperture")
                self.assertEqual(generated.read_bytes(), before)
                generated.unlink()
                source.unlink()

        source = root / "opencode.jsonc"
        content = '{"default_agent":"custom","agents":{"custom":{"model":null}}}'
        source.write_text(content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Cannot verify OpenCode default agent", result)
        self.assertEqual(source.read_text(), content)
        self.assertEqual(list(root.iterdir()), [source])
        early = root / "opencode.json"
        early_content = '{"default_agent":"0","agents":{"0":{"model":"openai/gpt-5.4"}}}'
        later_content = '{"agents":{"0":{"model":null}}}'
        early.write_text(early_content)
        source.write_text(later_content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode default agent model", result)
        self.assertEqual(early.read_text(), early_content)
        self.assertEqual(source.read_text(), later_content)
        self.assertEqual({p.name for p in root.iterdir()}, {"opencode.json", "opencode.jsonc"})

        # Non-explicit build controls: implicit build still refuses null-masked conflicts,
        # while available build takes precedence over non-default numeric agent "0".
        early_build = '{"agents":{"build":{"model":"openai/gpt-5.4"}}}'
        later_build = '{"agents":{"build":{"model":null}}}'
        early.write_text(early_build)
        source.write_text(later_build)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode default agent model", result)
        self.assertEqual(early.read_text(), early_build)
        self.assertEqual(source.read_text(), later_build)
        early_non_default = '{"agents":{"0":{"model":"openai/gpt-5.4"}}}'
        later_non_default = json.dumps({**self.opencode_full_desired(), "agents": {"0": {"model": None}}})
        early.write_text(early_non_default)
        source.write_text(later_non_default)
        self.configure("--check", "--aperture")
        self.assertEqual(early.read_text(), early_non_default)
        self.assertEqual(source.read_text(), later_non_default)

    def test_opencode_invalid_v2_selections_cannot_mask_prior_agent_models(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        default = "aperture-anthropic/alibaba/qwen3.8-max"
        provider = "aperture-anthropic"
        model = "alibaba/qwen3.8-max"
        selections = (
            default + "#", default + "##high", default + "#high#extra", "", "model-only",
            {"providerID": provider, "model": model, "variant": ""},
            {"providerID": provider, "model": model, "variant": None},
            {"providerID": provider, "model": model, "variant": "high#extra"},
            {"providerID": provider, "model": model + "#"},
            {"providerID": provider, "model": ""},
            {"providerID": provider + "/", "model": model},
            {"providerID": provider + "#", "model": model},
            {"model": model},
        )
        early = root / "opencode.json"
        late = root / "opencode.jsonc"
        for name in ("build", "0"):
            early_content = json.dumps({"default_agent": name, "agent": {name: {"model": "openai/gpt-5.4"}}})
            early.write_text(early_content)
            for selection in selections:
                with self.subTest(earlier=early.name, later=late.name, name=name, selection=selection):
                    later_content = json.dumps({"agents": {name: {"model": selection}}})
                    late.write_text(later_content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Conflicting OpenCode default agent model", result)
                    if selection == selections[0] and name == "build":
                        result = self.install("--ai-sandbox", "--aperture", success=False)
                        self.assertIn("Conflicting OpenCode default agent model", result)
                    self.assertEqual(early.read_text(), early_content)
                    self.assertEqual(late.read_text(), later_content)
                    self.assertEqual({path.name for path in root.iterdir()}, {early.name, late.name})
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                    self.assertFalse((self.home / ".local").exists())
                    late.unlink()
            early.unlink()

        # Non-explicit build controls: omitting default_agent selects available build over "0".
        with self.subTest(control="implicit-build-conflict"):
            early_content = json.dumps({"agent": {"build": {"model": "openai/gpt-5.4"}}})
            later_content = json.dumps({"agents": {"build": {"model": selections[0]}}})
            early.write_text(early_content)
            late.write_text(later_content)
            result = self.configure("--check", "--aperture", success=False)
            self.assertIn("Conflicting OpenCode default agent model", result)
            self.assertEqual(early.read_text(), early_content)
            self.assertEqual(late.read_text(), later_content)
            late.unlink()
            early.unlink()
        with self.subTest(control="available-build-ignores-non-default-0"):
            early_content = json.dumps({"agent": {"0": {"model": "openai/gpt-5.4"}}})
            later_content = json.dumps({**self.opencode_full_desired(), "agents": {"0": {"model": selections[0]}}})
            early.write_text(early_content)
            late.write_text(later_content)
            self.configure("--check", "--aperture")
            self.assertEqual(early.read_text(), early_content)
            self.assertEqual(late.read_text(), later_content)
            late.unlink()
            early.unlink()

    def test_opencode_v2_selection_normalization_preserves_valid_entries(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        default = "aperture-anthropic/alibaba/qwen3.8-max"
        selections = (
            default,
            {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max"},
        )
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
            for selection in selections:
                with self.subTest(filename=filename, selection=selection):
                    entry = {"model": selection, "mode": "primary", "hidden": False, "disabled": False,
                             "system": "prompt", "description": "preserve", "color": "#aabbCC", "steps": 2,
                             "request": {"headers": {"X-Test": "ok"}, "body": {"nested": [None, 1, True]}},
                             "unrelated": "preserve"}
                    content = json.dumps({"agents": {"build": entry}})
                    source.write_text(content)
                    self.configure("--check", "--aperture")
                    self.assertEqual(list(root.iterdir()), [source])
                    self.configure("--apply", "--aperture")
                    self.assertEqual(source.read_text(), content)
                    before = generated.read_bytes()
                    self.configure("--apply", "--aperture")
                    self.assertEqual(generated.read_bytes(), before)
                    generated.unlink()
                    source.unlink()
            for bad_variant in (
                default + "#high",
                {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max", "variant": "high"},
            ):
                with self.subTest(filename=filename, bad_variant=bad_variant):
                    content = json.dumps({"agents": {"build": {"model": bad_variant}}})
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Unsupported OpenCode default agent model variant", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    source.unlink()

        source = root / "opencode.jsonc"
        content = json.dumps({"agents": {"build": {"model": default + "#", "disabled": True}}})
        source.write_text(content)
        self.configure("--apply", "--aperture")
        generated = root / "opencode.json"
        before = generated.read_bytes()
        self.configure("--apply", "--aperture")
        self.assertEqual(source.read_text(), content)
        self.assertEqual(generated.read_bytes(), before)

    def test_opencode_valid_v2_selection_overrides_prior_agent_model(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        early = root / "opencode.json"
        late = root / "opencode.jsonc"
        early_content = '{"agent":{"build":{"model":"openai/gpt-5.4"}}}'
        early.write_text(early_content)
        valid_selection = {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max"}
        later_content = json.dumps({**self.opencode_full_desired(),
                                    "agents": {"build": {"model": valid_selection}}})
        late.write_text(later_content)
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        self.assertEqual(early.read_text(), early_content)
        self.assertEqual(late.read_text(), later_content)
        self.assertFalse((root / "config.json").exists())
        for bad_selection in (
            "aperture-anthropic/alibaba/qwen3.8-max#high",
            {"providerID": "aperture-anthropic", "model": "alibaba/qwen3.8-max", "variant": "high"},
        ):
            with self.subTest(bad_selection=bad_selection):
                late.write_text(json.dumps({**self.opencode_full_desired(),
                                            "agents": {"build": {"model": bad_selection}}}))
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Unsupported OpenCode default agent model variant", result)

    def test_opencode_invalid_v2_agent_fields_fail_before_changes(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        default = "aperture-anthropic/alibaba/qwen3.8-max"
        invalid = (
            ("description", None), ("system", 3), ("mode", None), ("hidden", 0), ("disabled", None),
            ("color", "#123"), ("steps", False), ("steps", 0), ("steps", 1.5),
            ("request", None), ("request", {"headers": {"x": None}}), ("request", {"body": []}),
        )
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for field, value in invalid:
                with self.subTest(filename=filename, field=field, value=value):
                    content = json.dumps({"agents": {"build": {"model": default, field: value}}})
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Invalid OpenCode V2 agent", result)
                    self.configure("--apply", "--aperture", success=False)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse((self.home / ".copilot").exists())
                    self.assertFalse(self.log.exists())
                    source.unlink()

    def test_opencode_expansion_cannot_invalidate_v2_agent(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["INVALID_AGENT"] = '\n"description":null,'
        content = '''{"agents":{"build":{
// {env:INVALID_AGENT}
"model":"aperture-anthropic/alibaba/qwen3.8-max"
}}}'''
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                source = root / filename
                source.write_text(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Invalid OpenCode V2 agent", result)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
                self.assertFalse(self.log.exists())
                source.unlink()

    def test_opencode_global_agent_files_fail_before_installation(self):
        config_home = self.home / "custom-config"
        self.env["XDG_CONFIG_HOME"] = str(config_home)
        roots = (config_home / "opencode", self.home / ".opencode")
        paths = (
            "agent/build.md", "agents/build.md", "agent/nested/other.md",
            "agents/.hidden/0.md", "mode/build.md", "modes/build.md",
        )
        content = "---\nname: build\nmodel: openai/gpt-5.4\n---\nUser's agent\n"
        for root in roots:
            for relative in paths:
                with self.subTest(root=root.name, relative=relative):
                    source = root / relative
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Cannot verify OpenCode global agent files", result)
                    for flags in ((), ("--dry-run",)):
                        result = self.install("--ai-sandbox", "--aperture", *flags, success=False)
                        self.assertIn("Cannot verify OpenCode global agent files", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertFalse((config_home / "opencode/opencode.jsonc").exists())
                    self.assertFalse((config_home / "fish").exists())
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".local").exists())
                    self.assertFalse((self.home / ".copilot").exists())
                    source.unlink()

    def test_opencode_agent_scans_follow_symlinks_and_ignore_unloaded_files(self):
        root = self.home / ".config/opencode"
        agents = root / "agents"
        agents.mkdir(parents=True)
        target = self.case / "external"
        target.mkdir()
        (agents / "linked").symlink_to(target, target_is_directory=True)
        (target / "cycle").symlink_to(target, target_is_directory=True)
        (target / "notes.txt").write_text("unrelated")
        mode_nested = root / "mode/nested/build.md"
        mode_nested.parent.mkdir(parents=True)
        mode_nested.write_text("not loaded by mode glob")
        self.configure("--check", "--aperture")
        source = target / ".hidden.md"
        source.write_text("---\nname: build\nmodel: p/bad\n---\nkeep")
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Cannot verify OpenCode global agent files", result)
        self.assertEqual(source.read_text(), "---\nname: build\nmodel: p/bad\n---\nkeep")
        self.assertEqual(mode_nested.read_text(), "not loaded by mode glob")
        self.assertFalse(self.log.exists())

    def test_opencode_home_config_precedence_fails_before_installation(self):
        home_root = self.home / ".opencode"
        home_root.mkdir()
        for name in ("opencode.json", "opencode.jsonc"):
            source = home_root / name
            with self.subTest(name=name):
                content = '{"agent":{"build":{"model":"openai/gpt-5.4"}}}'
                source.write_text(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Cannot verify OpenCode home config", result)
                result = self.install("--ai-sandbox", "--aperture", success=False)
                self.assertIn("Cannot verify OpenCode home config", result)
                self.assertEqual(source.read_text(), content)
                self.assertFalse((self.home / ".config/opencode").exists())
                self.assertFalse(self.log.exists())
                source.unlink()

    def test_opencode_home_alias_of_global_config_fails_before_creation(self):
        config = self.home / ".config"
        config.mkdir()
        alias = self.home / ".opencode"
        alias.symlink_to(config / "opencode", target_is_directory=True)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("OpenCode home and global config directories overlap", result)
        result = self.install("--ai-sandbox", "--aperture", success=False)
        self.assertIn("OpenCode home and global config directories overlap", result)
        self.assertTrue(alias.is_symlink())
        self.assertFalse((config / "opencode").exists())
        self.assertFalse(self.log.exists())

    def test_opencode_test_home_override_fails_before_installation(self):
        for value in ("", str(self.home / "other-home")):
            with self.subTest(value=value):
                self.env["OPENCODE_TEST_HOME"] = value
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("OPENCODE_TEST_HOME is set", result)
                result = self.install("--ai-sandbox", "--aperture", success=False)
                self.assertIn("OPENCODE_TEST_HOME is set", result)
                self.assertFalse((self.home / ".config/opencode").exists())
                self.assertFalse(self.log.exists())

    def test_opencode_agent_files_are_rechecked_before_writes(self):
        spec = importlib.util.spec_from_file_location("sandbox_agent_recheck", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        source = self.home / ".config/opencode/agents/build.md"
        check = module.check_opencode_agent_files
        calls = 0

        def inject(config, home):
            nonlocal calls
            calls += 1
            if calls == 2:
                source.parent.mkdir(parents=True)
                source.write_text("---\nmodel: p/bad\n---\nkeep")
            return check(config, home)

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "check_opencode_agent_files", side_effect=inject):
            with self.assertRaisesRegex(ValueError, "Cannot verify OpenCode global agent files"):
                module.main()
        self.assertEqual(calls, 2)
        self.assertEqual(source.read_text(), "---\nmodel: p/bad\n---\nkeep")
        self.assertFalse((self.home / ".config/opencode/opencode.jsonc").exists())
        self.assertFalse((self.home / ".config/fish/conf.d/dotfiles-aperture.fish").exists())
        self.assertFalse((self.home / ".copilot").exists())
        self.assertFalse((self.home / ".codex").exists())

    def test_opencode_preserves_configured_and_discovered_plugins_without_running_them(self):
        marker = self.case / "plugin-executed"
        self.env["PLUGIN_MARKER"] = str(marker)
        code = ('await Bun.write(process.env.PLUGIN_MARKER, "executed");\n'
                'export default async () => ({config: async (config) => {config.theme = "fixture"}});\n')
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                config_home = self.home / f"plugins-{filename}"
                self.env["XDG_CONFIG_HOME"] = str(config_home)
                root = config_home / "opencode"
                first = root / "plugin/example.js"
                second = root / "plugins/another.ts"
                first.parent.mkdir(parents=True)
                second.parent.mkdir(parents=True)
                first.write_text(code)
                second.write_text(code)
                source = root / filename
                content = ('{\n  // User-owned plugin configuration\n'
                           '  "plugin": [["./plugin/example.js", {"custom": "keep"}], '
                           '"./plugins/another.ts"]\n}\n')
                source.write_text(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("require manual review/migration", result)
                self.assertFalse(marker.exists())
                self.assertEqual(source.read_text(), content)
                self.assertEqual(first.read_text(), code)
                self.assertEqual(second.read_text(), code)
                generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
                self.assertFalse(generated.exists())

    def test_opencode_background_models_conflict_before_installation(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        cases = [{"small_model": model} for model in (
            "openai/gpt-5.4", "aperture-openai/custom/model",
        )]
        for section in ("agent", "agents", "mode"):
            for name in ("title", "compaction"):
                cases.append({section: {name: {"model": "openai/gpt-5.4"}}})
        cases.append({"agents": {"title": {"model": {"providerID": "openai", "model": "gpt-5.4"}}}})
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for case in cases:
                with self.subTest(filename=filename, case=case):
                    content = json.dumps(case)
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Conflicting OpenCode", result)
                    for flags in ((), ("--dry-run",)):
                        result = self.install("--ai-sandbox", "--aperture", *flags, success=False)
                        self.assertIn("Conflicting OpenCode", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".local").exists())
                    self.assertFalse((self.home / ".copilot").exists())
                    self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                    source.unlink()

    def test_opencode_safe_background_models_and_unrelated_agents_are_preserved(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        cases = (
            {},
            {"small_model": ""},
            {"small_model": "aperture-openai/openai/gpt-5.4",
             "agent": {"title": {"model": "aperture-anthropic/amazon/ergo-1.0"},
                       "compaction": {"model": "aperture-openai-compatible/openai/gpt-5.4"},
                       "summary": {"model": "openai/gpt-5.4"},
                       "plan": {"model": "openai/gpt-5.4"}}},
            {"agent": {"title": {"disable": True, "model": "openai/gpt-5.4"},
                       "compaction": {"disable": True, "model": "openai/gpt-5.4"}}},
            {"agents": {"title": {"disabled": True, "model": "openai/gpt-5.4"},
                        "compaction": {"model": {"providerID": "aperture-openai", "model": "openai/gpt-5.4"}},
                        "summary": {"model": "openai/gpt-5.4"}}},
        )
        for case in cases:
            with self.subTest(case=case):
                content = json.dumps(case)
                source.write_text(content)
                self.configure("--check", "--aperture")
                self.assertEqual(list(root.iterdir()), [source])
                self.configure("--apply", "--aperture")
                generated = root / "opencode.jsonc"
                saved = generated.read_bytes()
                self.configure("--apply", "--aperture")
                self.assertEqual(generated.read_bytes(), saved)
                self.assertEqual(source.read_text(), content)
                generated.unlink()
                source.unlink()

    def test_opencode_background_model_precedence_across_layers(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        full = self.opencode_full_desired()
        safe = "aperture-openai/openai/gpt-5.4"
        bad = "openai/gpt-5.4"
        for section, name in (("small_model", None), ("agent", "title"), ("agents", "compaction"),
                              ("mode", "title")):
            for first, second, accepted in ((bad, safe, True), (safe, bad, False)):
                with self.subTest(section=section, accepted=accepted):
                    def layer(value):
                        return {section: value} if name is None else {section: {name: {"model": value}}}
                    before = json.dumps(layer(first))
                    after = json.dumps({**full, **layer(second)} if accepted else layer(second))
                    early.write_text(before)
                    late.write_text(after)
                    result = self.configure("--check", "--aperture", success=accepted)
                    if accepted:
                        self.configure("--apply", "--aperture")
                        self.assertFalse((root / "config.json").exists())
                    else:
                        self.assertIn("Conflicting OpenCode", result)
                    self.assertEqual(early.read_text(), before)
                    self.assertEqual(late.read_text(), after)
                    early.unlink()
                    late.unlink()

    def test_opencode_background_models_follow_v2_and_mode_normalization(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        full = self.opencode_full_desired()
        good = "aperture-anthropic/alibaba/qwen3.8-max"
        bad = "openai/gpt-5.4"
        cases = (
            ({"agent": {"title": {"model": bad}}}, {"agents": {"title": {"model": "openai/gpt-5.4#"}}}, False),
            ({"agent": {"title": {"model": good}}}, {"agents": {"title": {"model": "openai/gpt-5.4#"}}}, True),
            ({"agent": {"title": {"model": bad}, "compaction": {"model": bad}}},
             {"mode": {"title": {"model": good}, "compaction": {"model": good}}}, True),
            ({"mode": {"title": {"model": bad}}}, {"agent": {"title": {"model": good}}}, True),
            ({"agent": {"title": {"disable": True, "model": bad}}},
             {"agent": {"title": {"disable": False}}}, False),
            ({}, {"agent": {"title": {"model": good}}, "agents": {"title": {"model": bad}}}, False),
            ({}, {"agent": {"title": {"model": bad}}, "agents": {"title": {"model": good}}}, True),
            ({}, {"mode": {"title": {"model": good}}, "agents": {"title": {"model": bad}}}, False),
            ({}, {"mode": {"title": {"model": bad}}, "agents": {"title": {"model": good}}}, True),
        )
        for before_data, after_data, accepted in cases:
            with self.subTest(before=before_data, after=after_data):
                before = json.dumps(before_data)
                after = json.dumps({**full, **after_data} if accepted else after_data)
                early.write_text(before)
                late.write_text(after)
                result = self.configure("--check", "--aperture", success=accepted)
                if accepted:
                    self.configure("--apply", "--aperture")
                    self.assertFalse((root / "config.json").exists())
                else:
                    self.assertIn("Conflicting OpenCode", result)
                self.assertEqual(early.read_text(), before)
                self.assertEqual(late.read_text(), after)
                early.unlink()
                late.unlink()

    def test_opencode_small_model_types_and_substitutions_fail_closed(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        reference = root / "model.txt"
        reference.write_text("openai/gpt-5.4\n")
        self.env["SMALL_MODEL"] = "openai/gpt-5.4"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for value, expected in (
                (None, "Invalid OpenCode small_model"),
                (False, "Invalid OpenCode small_model"),
                ([], "Invalid OpenCode small_model"),
                ({}, "Invalid OpenCode small_model"),
                (1, "Invalid OpenCode small_model"),
                ("{env:SMALL_MODEL}", "Resolve OpenCode substitutions"),
                ("{file:model.txt}", "Resolve OpenCode substitutions"),
            ):
                with self.subTest(filename=filename, value=value):
                    content = json.dumps({"small_model": value})
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn(expected, result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(reference.read_text(), "openai/gpt-5.4\n")
                    self.assertEqual(set(root.iterdir()), {source, reference})
                    self.assertFalse(self.log.exists())
                    source.unlink()
        self.env["INJECT_BACKGROUND"] = '\n"agent":{"title":{"model":"openai/gpt-5.4"}},'
        source = root / "opencode.json"
        content = '{"username":"ok",\n// {env:INJECT_BACKGROUND}\n"theme":"dark"}'
        source.write_text(content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode title agent model", result)
        self.assertEqual(source.read_text(), content)
        self.assertEqual(set(root.iterdir()), {source, reference})
        self.assertFalse(self.log.exists())
        self.env["INJECT_BACKGROUND"] = (
            '\n"agent":{"title":{"model":"aperture-openai/openai/gpt-5.4"}},'
        )
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("OpenCode environment substitution changes background models", result)
        self.assertEqual(source.read_text(), content)
        self.assertEqual(set(root.iterdir()), {source, reference})

    def test_opencode_background_conflict_on_idempotent_complete_config(self):
        self.configure("--apply", "--aperture")
        root = self.home / ".config/opencode"
        managed = root / "opencode.jsonc"
        saved = managed.read_bytes()
        first = root / "config.json"
        first.write_text("{}")
        second = root / "opencode.json"
        content = json.dumps({"small_model": "openai/gpt-5.4"})
        second.write_text(content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode small_model", result)
        self.assertEqual(managed.read_bytes(), saved)
        self.assertEqual(first.read_text(), "{}")
        self.assertEqual(second.read_text(), content)

    def test_opencode_active_default_agent_model_conflicts(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        cases = (
            {"agent": {"build": {"model": "openai/gpt-5.4"}}},
            {"default_agent": "custom", "agent": {"custom": {"model": "openai/gpt-5.4"}}},
            {"agent": {"build": {"disable": True}, "plan": {"model": "openai/gpt-5.4"}}},
            {"agent": {"build": {"hidden": True}, "plan": {"model": "openai/gpt-5.4"}}},
            {"agent": {"build": {"mode": "subagent"}, "plan": {"model": "openai/gpt-5.4"}}},
            {"agent": {"build": {"disable": True}, "plan": {"disable": True},
                       "general": {"mode": "primary", "model": "openai/gpt-5.4"}}},
            {"mode": {"build": {"model": "openai/gpt-5.4"}}},
            {"agents": {"build": {"model": {"providerID": "openai", "model": "gpt-5.4"}}}},
        )
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for case in cases:
                with self.subTest(filename=filename, case=case):
                    content = json.dumps(case)
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Conflicting OpenCode default agent model", result)
                    result = self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertIn("Conflicting OpenCode default agent model", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".local").exists())
                    self.assertFalse((self.home / ".copilot").exists())
            source.unlink()

    def test_opencode_selected_agent_renames_fail_before_installation(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["AGENT_NAME"] = "build"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for section in ("agent", "mode"):
                for name, rename in (("build", "missing"), ("build", "plan"), ("build", ""),
                                     ("build", 1), ("build", "{env:AGENT_NAME}"),
                                     ("0", "build"), ("plan", "missing")):
                    with self.subTest(filename=filename, section=section, name=name, rename=rename):
                        case = {section: {name: {"name": rename}}}
                        if name in ("0", "plan"):
                            case["default_agent"] = name
                        content = json.dumps(case)
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn("Conflicting OpenCode default agent name", result)
                        result = self.install("--ai-sandbox", "--aperture", success=False)
                        self.assertIn("Conflicting OpenCode default agent name", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        self.assertFalse((self.home / ".local").exists())
                        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                source.unlink()

    def test_opencode_safe_and_unrelated_agent_names_are_preserved(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
            for selected_name in ("build", None):
                with self.subTest(filename=filename, selected_name=selected_name):
                    content = json.dumps({"agent": {"build": {"name": selected_name},
                                                   "explore": {"name": "other"}},
                                          "agents": {"plan": {"name": "ignored-by-v2"}}})
                    source.write_text(content)
                    self.configure("--check", "--aperture")
                    self.assertEqual(list(root.iterdir()), [source])
                    self.configure("--apply", "--aperture")
                    self.assertEqual(source.read_text(), content)
                    before = generated.read_bytes()
                    self.configure("--apply", "--aperture")
                    self.assertEqual(generated.read_bytes(), before)
                    generated.unlink()
                    source.unlink()

        early = root / "opencode.json"
        late = root / "opencode.jsonc"
        early_content = '{"agent":{"build":{"name":"missing"}}}'
        later_content = json.dumps({**self.opencode_full_desired(), "agent": {"build": {"name": "build"}}})
        early.write_text(early_content)
        late.write_text(later_content)
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        self.assertEqual(early.read_text(), early_content)
        self.assertEqual(late.read_text(), later_content)
        self.assertFalse((root / "config.json").exists())

    def test_opencode_v2_default_agent_name_is_ignored(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        default = "aperture-anthropic/alibaba/qwen3.8-max"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
            for rename in ("plan", "missing", {"unsupported": True}):
                with self.subTest(filename=filename, rename=rename):
                    content = json.dumps({"default_agent": "build", "agents": {
                        "build": {"model": default, "name": rename}}})
                    source.write_text(content)
                    self.configure("--check", "--aperture")
                    self.assertEqual(list(root.iterdir()), [source])
                    self.configure("--apply", "--aperture")
                    self.assertEqual(source.read_text(), content)
                    before = generated.read_bytes()
                    self.configure("--apply", "--aperture")
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(generated.read_bytes(), before)
                    generated.unlink()
                    source.unlink()

    def test_opencode_v2_name_cannot_override_earlier_legacy_name(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        default = "aperture-anthropic/alibaba/qwen3.8-max"
        layers = ("opencode.json", "opencode.jsonc")
        for filename in layers:
            with self.subTest(filename=filename, case="same-layer-invalid-native-keeps-legacy"):
                source = root / filename
                content = json.dumps({"default_agent": "build", "agent": {"build": {"name": "missing"}},
                                      "agents": {"build": {"model": default + "#", "name": "build"}}})
                source.write_text(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Conflicting OpenCode default agent name", result)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
                source.unlink()
            with self.subTest(filename=filename, case="same-layer-valid-native-replaces-legacy"):
                source = root / filename
                content = json.dumps({"default_agent": "build", "agent": {"build": {"name": "missing"}},
                                      "agents": {"build": {"model": default, "name": "build"}}})
                source.write_text(content)
                self.configure("--check", "--aperture")
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
                source.unlink()
        early = root / "opencode.json"
        late = root / "opencode.jsonc"
        with self.subTest(early=early.name, late=late.name, case="conflict"):
            early_content = '{"agent":{"build":{"name":"missing"}}}'
            later_content = json.dumps({"default_agent": "build", "agents": {
                "build": {"model": default, "name": "build"}}})
            early.write_text(early_content)
            late.write_text(later_content)
            result = self.configure("--check", "--aperture", success=False)
            self.assertIn("Conflicting OpenCode default agent name", result)
            self.assertEqual(early.read_text(), early_content)
            self.assertEqual(late.read_text(), later_content)
        with self.subTest(early=early.name, late=late.name, case="safe"):
            early_content = '{"agent":{"build":{"name":"build"}}}'
            later_content = json.dumps({**self.opencode_full_desired(), "default_agent": "build", "agents": {
                "build": {"model": default, "name": "missing"}}})
            early.write_text(early_content)
            late.write_text(later_content)
            self.configure("--check", "--aperture")
            self.configure("--apply", "--aperture")
            self.assertEqual(early.read_text(), early_content)
            self.assertEqual(late.read_text(), later_content)
            self.assertFalse((root / "config.json").exists())
        early.unlink()
        late.unlink()

    def test_opencode_default_agent_name_substitutions_fail_before_changes(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        reference = root / "name.txt"
        reference.write_text("build\n")
        self.env["RENAME"] = '\n"name":"missing"'
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for content in (
                '{"agent":{"build":{"name":"{file:name.txt}"}}}',
                '{"mode":{"build":{"name":"{file:name.txt}"}}}',
                '{"agent":{"build":{\n// {env:RENAME}\n}}}',
            ):
                with self.subTest(filename=filename, content=content):
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn("Conflicting OpenCode default agent name", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(reference.read_text(), "build\n")
                    self.assertEqual(set(root.iterdir()), {source, reference})
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                    source.unlink()

    def test_opencode_default_agent_preserves_unrelated_agents(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        first = root / "opencode.json"
        later = root / "opencode.jsonc"
        matching = "aperture-anthropic/alibaba/qwen3.8-max"
        first_content = json.dumps({"agent": {
            "build": {"disable": True, "model": "openai/gpt-5.4"},
            "plan": {"description": "keep", "model": matching},
            "explore": {"model": "openai/gpt-5.4"},
            "custom": {"model": "openai/gpt-5.4"},
        }})
        later_content = json.dumps({**self.opencode_full_desired(), "default_agent": "plan"})
        first.write_text(first_content)
        later.write_text(later_content)
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        self.assertEqual(first.read_text(), first_content)
        self.assertEqual(later.read_text(), later_content)
        self.assertFalse((root / "config.json").exists())
        bad_later = json.dumps({**self.opencode_full_desired(), "default_agent": "custom"})
        later.write_text(bad_later)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode default agent model", result)
        self.assertEqual(first.read_text(), first_content)
        self.assertEqual(later.read_text(), bad_later)

    def test_opencode_legacy_mode_precedence_preserves_config(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        content = json.dumps({
            "agent": {"build": {"model": "openai/gpt-5.4", "description": "keep"}},
            "mode": {"build": {"model": "aperture-anthropic/alibaba/qwen3.8-max"}},
            "agents": {"plan": {"model": {"providerID": "openai", "model": "gpt-5.4"}}},
        })
        source.write_text(content)
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        self.assertEqual(source.read_text(), content)
        self.configure("--check", "--aperture")

    def test_opencode_numeric_default_agents_fail_before_side_effects(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for section in ("agent", "agents", "mode"):
                for name in ("0", "1", "4294967294"):
                    with self.subTest(filename=filename, section=section, name=name):
                        if section == "agent":
                            payload = {"agent": {
                                "build": {"disable": True}, "plan": {"disable": True},
                                name: {"model": "openai/gpt-5.4"},
                            }}
                        elif section == "agents":
                            payload = {"agents": {
                                "build": {"disabled": True}, "plan": {"disabled": True},
                                name: {"model": "openai/gpt-5.4"},
                            }}
                        else:
                            payload = {
                                "agent": {"build": {"disable": True}, "plan": {"disable": True}},
                                "mode": {name: {"model": "openai/gpt-5.4"}},
                            }
                        content = json.dumps(payload)
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn("Conflicting OpenCode default agent model", result)
                        result = self.install("--ai-sandbox", "--aperture", success=False)
                        self.assertIn("Conflicting OpenCode default agent model", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        self.assertFalse((self.home / ".local").exists())
                        self.assertFalse((self.home / ".copilot").exists())
            source.unlink()

    def test_opencode_non_index_agent_names_do_not_change_default(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        for name in ("00", "01", "-0", "-1", "1.0", "1e0", "4294967295", "4294967296", "١"):
            with self.subTest(name=name):
                content = json.dumps({"agent": {name: {"model": "openai/gpt-5.4"}}})
                source.write_text(content)
                self.configure("--check", "--aperture")
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])

    def test_opencode_numeric_agent_order_across_layers_and_explicit_default(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        first = root / "opencode.json"
        later = root / "opencode.jsonc"
        full = self.opencode_full_desired()
        matching = "aperture-anthropic/alibaba/qwen3.8-max"
        # Available build takes priority over numeric agent "2"; conflicting build.model must fail.
        first_content = json.dumps({"agent": {
            "10": {"model": "openai/gpt-5.4"},
            "build": {"model": "openai/gpt-5.4"},
        }})
        first.write_text(first_content)
        later_content = json.dumps({**full, "agent": {"2": {"model": matching}}})
        later.write_text(later_content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode default agent model", result)
        self.assertEqual(first.read_text(), first_content)
        self.assertEqual(later.read_text(), later_content)
        # Explicit default_agent "2" with matching Qwen overrides conflicting build; hiding "2" fails closed.
        later.write_text(json.dumps({**full, "default_agent": "2", "agent": {"2": {"model": matching}}}))
        self.configure("--check", "--aperture")
        later.write_text(json.dumps({**full, "default_agent": "2", "agent": {"2": {"model": matching, "hidden": True}}}))
        self.configure("--check", "--aperture", success=False)
        # With build using inherited default model, non-default numeric agents do not conflict unless explicitly selected.
        first_content = json.dumps({"agent": {"10": {"model": "openai/gpt-5.4"}}})
        first.write_text(first_content)
        later.write_text(json.dumps({**full, "agent": {"2": {"model": "openai/gpt-5.4"}}}))
        self.configure("--check", "--aperture")
        later.write_text(json.dumps({**full, "agent": {"2": {"model": matching}}, "default_agent": "10"}))
        self.configure("--check", "--aperture", success=False)
        # With build disabled, built-in plan precedes custom numeric agent "2".
        first.write_text(json.dumps({"agent": {"build": {"disable": True}, "plan": {"model": "openai/gpt-5.4"}}}))
        later.write_text(json.dumps({**full, "agent": {"2": {"model": matching}}}))
        self.configure("--check", "--aperture", success=False)
        # With build and plan disabled, V2 Map order selects earlier-file "10" before later-file "2",
        # and within one file selects numeric "2" before "10".
        first.write_text(json.dumps({"agent": {
            "build": {"disable": True}, "plan": {"disable": True}, "10": {"model": "openai/gpt-5.4"},
        }}))
        later.write_text(json.dumps({**full, "agent": {"2": {"model": matching}}}))
        self.configure("--check", "--aperture", success=False)
        first_content = json.dumps({"agent": {
            "build": {"disable": True}, "plan": {"disable": True},
            "10": {"model": "openai/gpt-5.4"}, "2": {"model": matching},
        }})
        first.write_text(first_content)
        later.write_text(json.dumps(full))
        self.configure("--check", "--aperture")
        self.assertEqual(first.read_text(), first_content)
        self.assertEqual(set(root.iterdir()), {first, later})

    def test_opencode_custom_agents_keep_insertion_order_across_layers(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        first = root / "opencode.json"
        later = root / "opencode.jsonc"
        full = self.opencode_full_desired()
        matching = "aperture-anthropic/alibaba/qwen3.8-max"
        first_content = json.dumps({"agent": {
            "build": {"disable": True}, "plan": {"disable": True},
            "z-custom": {"model": matching},
        }})
        later_content = json.dumps({**full, "agent": {"a-custom": {"model": "openai/gpt-5.4"}}})
        first.write_text(first_content)
        later.write_text(later_content)
        self.configure("--check", "--aperture")
        later.write_text(json.dumps({**full, "default_agent": "a-custom",
                                     "agent": {"a-custom": {"model": "openai/gpt-5.4"}}}))
        self.configure("--check", "--aperture", success=False)
        self.assertEqual(first.read_text(), first_content)
        self.assertEqual(set(root.iterdir()), {first, later})

    def test_opencode_comment_expansion_cannot_hide_complete_catalog(self):
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                self.env["XDG_CONFIG_HOME"] = str(self.home / f"hidden-{filename}")
                self.env["MASK"] = "ordinary comment"
                root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
                self.configure("--apply", "--aperture")
                source = root / "opencode.jsonc"
                content = source.read_text()
                before_model = '        "anthropic/claude-haiku-4.5": {'
                after_model = '        "anthropic/claude-haiku-5.5": {'
                self.assertIn(before_model, content)
                self.assertIn(after_model, content)
                content = content.replace(before_model, '        // {env:MASK}\n' + before_model, 1)
                content = content.replace(after_model, '        // end */\n' + after_model, 1)
                source.unlink()
                for name in ("opencode.json", "opencode.jsonc"):
                    (root / name).write_text(content if name == filename else "{}")
                snapshot = {path: path.read_bytes() for path in root.iterdir()}
                self.configure("--check", "--aperture")
                self.configure("--apply", "--aperture")
                self.assertEqual({path: path.read_bytes() for path in root.iterdir()}, snapshot)
                self.env["MASK"] = "\n/*"
                for action in ("--check", "--apply"):
                    result = self.configure(action, "--aperture", success=False)
                    self.assertIn("OpenCode environment substitution changes managed settings", result)
                    self.assertEqual({path: path.read_bytes() for path in root.iterdir()}, snapshot)

    def test_opencode_comment_expansion_cannot_hide_partial_config(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        content = '''{
  // {env:MASK}
  "model": "aperture-anthropic/alibaba/qwen3.8-max",
  // end */
  "theme": "dark"
}'''
        source.write_text(content)
        self.env["MASK"] = "\n/*"
        for action in ("--check", "--apply"):
            result = self.configure(action, "--aperture", success=False)
            self.assertIn("OpenCode environment substitution changes managed settings", result)
            self.assertEqual(source.read_text(), content)
            self.assertEqual(list(root.iterdir()), [source])
            self.assertFalse((self.home / ".copilot").exists())

    def test_opencode_expansion_cannot_add_managed_limits_to_partial_config(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        content = '{"theme":"{env:INJECT}"}'
        source.write_text(content)
        self.env["INJECT"] = (
            'dark", "providers":{"aperture-anthropic":{"models":{'
            '"moonshotai/kimi-k3":{"limit":{"context":123456,"output":16000}}'
            '}}}, "username":"extra'
        )
        for action in ("--check", "--apply"):
            result = self.configure(action, "--aperture", success=False)
            self.assertIn("OpenCode environment substitution changes managed settings", result)
            self.assertEqual(source.read_text(), content)
            self.assertEqual(list(root.iterdir()), [source])
            self.assertFalse((self.home / ".copilot").exists())

    def test_opencode_invalid_contexts_fail_before_side_effects(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        models = ("anthropic/claude-haiku-4.5", "anthropic/claude-sonnet-4.5",
                  "anthropic/claude-opus-4.5", "deepseek/deepseek-v4-pro")
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for model in models:
                for context in ("-1", "-0.5", "1.5", "1e999", "-1e999", "true", "null"):
                    with self.subTest(filename=filename, model=model, context=context):
                        data = {"providers": {"aperture-anthropic": {"models": {
                            model: {"limit": {
                                "context": "REPLACE", "output": OPENCODE_TEST_LIMITS[model]}}}}}}
                        content = json.dumps(data).replace('"REPLACE"', context)
                        source.write_text(content)
                        result = self.install("--ai-sandbox", "--aperture", success=False)
                        self.assertIn("Invalid OpenCode model limit", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        self.assertFalse((self.home / ".copilot").exists())
            source.unlink()

    def test_opencode_valid_contexts_are_preserved(self):
        models = ("anthropic/claude-haiku-4.5", "anthropic/claude-sonnet-4.5",
                  "anthropic/claude-opus-4.5", "deepseek/deepseek-v4-pro",
                  "google/gemini-3.1-flash-lite", "openai/gpt-5.4")
        for filename in ("opencode.json", "opencode.jsonc"):
            for index, context in enumerate((0, 200000, 200000.0)):
                with self.subTest(filename=filename, context=context):
                    self.env["XDG_CONFIG_HOME"] = str(self.home / f"valid-{filename}-{index}")
                    root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
                    root.mkdir(parents=True)
                    source = root / filename
                    content = json.dumps({"providers": {"aperture-anthropic": {"models": {
                        model: {"limit": {"context": context, "output": OPENCODE_TEST_LIMITS[model]}}
                        for model in models}}}})
                    source.write_text(content)
                    self.configure("--check", "--aperture")
                    self.assertEqual(list(root.iterdir()), [source])
                    self.configure("--apply", "--aperture")
                    generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
                    data = json.loads(generated.read_text())
                    for model in models:
                        self.assertEqual(data["providers"]["aperture-anthropic"]["models"][model]["limit"],
                                         {"context": context, "output": OPENCODE_TEST_LIMITS[model]})
                    self.assertEqual(source.read_text(), content)
                    self.configure("--apply", "--aperture")

    def test_opencode_existing_managed_catalog_gains_output_limits(self):
        spec = importlib.util.spec_from_file_location("sandbox_prior_catalog", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        first_limits = {"anthropic/claude-haiku-4.5", "anthropic/claude-sonnet-4.5",
                        "anthropic/claude-opus-4.5"}
        for revision in ("three-limits", "44-limits"):
            with self.subTest(revision=revision):
                self.env["XDG_CONFIG_HOME"] = str(self.home / revision)
                root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
                root.mkdir(parents=True)
                old = module.opencode_desired()
                for model in module.OPENCODE_OUTPUT_LIMIT_MODELS:
                    value = old["providers"]["aperture-anthropic"]["models"][model]
                    if revision == "three-limits" and model not in first_limits:
                        del value["limit"]
                    else:
                        value["limit"]["context"] = 0
                source = root / "opencode.jsonc"
                original = "// previously installed\n" + json.dumps(old)
                source.write_text(original)
                self.configure("--apply", "--aperture")
                generated = root / "opencode.json"
                before = generated.read_bytes()
                data = json.loads(before)
                for model, output in OPENCODE_TEST_LIMITS.items():
                    expected = {"output": output}
                    if model in module.OPENCODE_OUTPUT_LIMIT_MODELS and (revision != "three-limits" or model in first_limits):
                        expected["context"] = 0
                    self.assertEqual(data["providers"]["aperture-anthropic"]["models"][model]["limit"], expected)
                self.configure("--apply", "--aperture")
                self.assertEqual(source.read_text(), original)
                self.assertEqual(generated.read_bytes(), before)

    def test_opencode_new_output_limit_conflicts_fail_before_side_effects(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for model in ("deepseek/deepseek-v4-pro", "openai/gpt-5.4"):
                with self.subTest(filename=filename, model=model):
                    content = json.dumps({"providers": {"aperture-anthropic": {"models": {
                        model: {"limit": {"context": 200000, "output": 1}}
                    }}}})
                    source.write_text(content)
                    result = self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertIn("Conflicting OpenCode setting", result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(list(root.iterdir()), [source])
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".copilot").exists())
            source.unlink()

    def test_opencode_adaptive_limits_preserve_user_values(self):
        models = """
anthropic/claude-haiku-5.5 anthropic/claude-opus-4.6 anthropic/claude-opus-4.7
anthropic/claude-opus-4.8 anthropic/claude-opus-5 anthropic/claude-opus-5-fast
anthropic/claude-sonnet-4.6 anthropic/claude-sonnet-5 anthropic/claude-sonnet-5.5
moonshotai/kimi-k3 moonshotai/kimi-k3.1-pro
""".split()
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                self.env["XDG_CONFIG_HOME"] = str(self.home / f"adaptive-{filename}")
                root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
                root.mkdir(parents=True)
                source = root / filename
                limits = {model: {"context": 200000 + index, "output": (0, 16000, 64000)[index % 3]}
                          for index, model in enumerate(models)}
                content = "// preserve user limits\n" + json.dumps({"providers": {"aperture-anthropic": {
                    "models": {model: {"limit": limit} for model, limit in limits.items()}
                }}})
                source.write_text(content)
                self.configure("--check", "--aperture")
                self.assertEqual(list(root.iterdir()), [source])
                self.configure("--apply", "--aperture")
                generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
                data = json.loads(generated.read_text())
                for model, limit in limits.items():
                    self.assertEqual(data["providers"]["aperture-anthropic"]["models"][model]["limit"], limit)
                self.assertEqual(source.read_text(), content)
                before = generated.read_bytes()
                self.configure("--apply", "--aperture")
                self.assertEqual(generated.read_bytes(), before)

    def test_opencode_invalid_adaptive_limits_fail_before_side_effects(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for model in ("anthropic/claude-haiku-5.5", "moonshotai/kimi-k3"):
                for field in ("context", "output"):
                    for invalid in ("-1", "1.5", "1e999", "true", "null"):
                        with self.subTest(filename=filename, model=model, field=field, invalid=invalid):
                            limit = {"context": 200000, "output": 16000}
                            limit[field] = "REPLACE"
                            content = json.dumps({"providers": {"aperture-anthropic": {
                                "models": {model: {"limit": limit}}
                            }}}).replace('"REPLACE"', invalid)
                            source.write_text(content)
                            result = self.install("--ai-sandbox", "--aperture", success=False)
                            self.assertIn("Invalid OpenCode model limit", result)
                            self.assertEqual(source.read_text(), content)
                            self.assertEqual(list(root.iterdir()), [source])
                            self.assertFalse(self.log.exists())
                            self.assertFalse((self.home / ".copilot").exists())
            source.unlink()

    def test_opencode_adaptive_limit_precedence_preserves_later_layer(self):
        self.configure("--apply", "--aperture")
        root = self.home / ".config/opencode"
        managed = root / "opencode.json"
        (root / "opencode.jsonc").rename(managed)
        override = root / "opencode.jsonc"
        content = '''{
  // User's higher-priority limit.
  "providers": {"aperture-anthropic": {"models": {
    "moonshotai/kimi-k3": {"limit": {"context": 123456, "output": 16000}}
  }}}
}'''
        override.write_text(content)
        before = managed.read_bytes()
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        self.assertEqual(managed.read_bytes(), before)
        self.assertEqual(override.read_text(), content)

    def test_opencode_model_filters_and_overrides_in_all_layers(self):
        spec = importlib.util.spec_from_file_location("sandbox_model_filters", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        model = "alibaba/qwen3.8-max"
        for filename in ("opencode.json", "opencode.jsonc"):
            self.env["XDG_CONFIG_HOME"] = str(self.home / f"safe-{filename}")
            root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
            root.mkdir(parents=True)
            source = root / filename
            for provider in module.OPENCODE_V2_PROVIDERS:
                cases = [
                    ({"discovery": {"format": "openai"}},
                     f"Unsupported or conflicting OpenCode providers.{provider}.discovery"),
                    ({"identity": "corp"},
                     f"Unsupported or conflicting OpenCode providers.{provider}.identity"),
                    ({"models": {model: {"modelID": "other/model"}}},
                     f"Conflicting OpenCode setting {source}.providers.{provider}.models.{model}.modelID"),
                    ({"models": {model: {"disabled": True}}},
                     f"OpenCode model {provider}/{model} is disabled"),
                    ({"models": {model: {"type": "decision"}}},
                     f"Conflicting OpenCode setting {source}.providers.{provider}.models.{model}.type"),
                    ({"models": {model: {"package": "@other/sdk"}}},
                     f"Conflicting OpenCode model package for {provider}/{model}"),
                    ({"models": {model: {"settings": {"baseURL": "https://example.test"}}}},
                     f"Conflicting OpenCode model setting baseURL for {provider}/{model}"),
                ]
                for setting, expected in cases:
                    with self.subTest(filename=filename, provider=provider, setting=setting):
                        content = json.dumps({"providers": {provider: setting}})
                        source.write_text(content)
                        output = self.install("--ai-sandbox", "--aperture", success=False)
                        self.assertIn(expected, output)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        self.assertFalse((self.home / ".copilot").exists())
            source.unlink()

    def test_opencode_anthropic_auth_token_conflicts_before_installation(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        reference = root / "token.txt"
        reference.write_text("fixture-token\n")
        self.env["AUTH_TOKEN"] = "fixture-token"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for token, expected in (
                ("fixture-token", "Conflicting OpenCode aperture-anthropic authToken"),
                ("0", "Conflicting OpenCode aperture-anthropic authToken"),
                (True, "Conflicting OpenCode aperture-anthropic authToken"),
                (1, "Conflicting OpenCode aperture-anthropic authToken"),
                ([], "Conflicting OpenCode aperture-anthropic authToken"),
                ({}, "Conflicting OpenCode aperture-anthropic authToken"),
                (["fixture"], "Conflicting OpenCode aperture-anthropic authToken"),
                (None, "Conflicting OpenCode aperture-anthropic authToken"),
                ("", "Conflicting OpenCode aperture-anthropic authToken"),
                (False, "Conflicting OpenCode aperture-anthropic authToken"),
                (0, "Conflicting OpenCode aperture-anthropic authToken"),
                (0.0, "Conflicting OpenCode aperture-anthropic authToken"),
                (-0.0, "Conflicting OpenCode aperture-anthropic authToken"),
                ("{env:AUTH_TOKEN}", "Resolve OpenCode substitutions"),
                ("{file:token.txt}", "Resolve OpenCode substitutions"),
            ):
                with self.subTest(filename=filename, token=token):
                    content = json.dumps({"providers": {"aperture-anthropic": {
                        "settings": {"authToken": token}}}})
                    source.write_text(content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn(expected, result)
                    result = self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertIn(expected, result)
                    self.assertEqual(source.read_text(), content)
                    self.assertEqual(reference.read_text(), "fixture-token\n")
                    self.assertEqual(set(root.iterdir()), {source, reference})
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".local").exists())
                    self.assertFalse((self.home / ".copilot").exists())
                    self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                    source.unlink()

    def test_opencode_safe_auth_tokens_and_unrelated_options_are_preserved(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        reference = root / "token.txt"
        reference.write_text("fixture-token\n")
        self.env["AUTH_TOKEN"] = "fixture-token"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            generated = root / ("opencode.json" if filename == "opencode.jsonc" else "opencode.jsonc")
            # Positive control: unrelated provider settings are preserved untouched.
            content = json.dumps({"providers": {
                "aperture-anthropic": {"settings": {"custom": "keep"}},
                "aperture-openai": {"settings": {"custom": "keep"}},
                "aperture-openai-compatible": {"settings": {"custom": "keep"}},
            }})
            source.write_text(content)
            self.configure("--check", "--aperture")
            self.assertEqual(set(root.iterdir()), {source, reference})
            self.configure("--apply", "--aperture")
            self.assertEqual(source.read_text(), content)
            self.assertEqual(reference.read_text(), "fixture-token\n")
            before = generated.read_bytes()
            self.configure("--apply", "--aperture")
            self.assertEqual(generated.read_bytes(), before)
            self.assertEqual(source.read_text(), content)
            generated.unlink()
            source.unlink()
            # Negative control (B3/B4): authToken at model or non-Anthropic managed provider levels is refused in V2.
            for payload, expected in (
                ({"providers": {"aperture-anthropic": {"models": {"alibaba/qwen3.8-max": {
                    "settings": {"authToken": "{file:token.txt}"}}}}}}, "Resolve OpenCode substitutions"),
                ({"providers": {"aperture-anthropic": {"models": {"amazon/ergo-1.0": {
                    "settings": {"authToken": "{env:AUTH_TOKEN}"}}}}}}, "Resolve OpenCode substitutions"),
                ({"providers": {"aperture-openai": {"settings": {"authToken": "{env:AUTH_TOKEN}"}}}},
                 "Resolve OpenCode substitutions"),
                ({"providers": {"aperture-openai-compatible": {"settings": {"authToken": "other"}}}},
                 "Conflicting OpenCode aperture-openai-compatible authToken"),
            ):
                with self.subTest(filename=filename, payload=payload):
                    bad_content = json.dumps(payload)
                    source.write_text(bad_content)
                    result = self.configure("--check", "--aperture", success=False)
                    self.assertIn(expected, result)
                    self.assertEqual(source.read_text(), bad_content)
                    self.assertFalse(generated.exists())
                    source.unlink()

    def test_opencode_anthropic_auth_token_uses_effective_layer_value(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        early = root / "opencode.json"
        late = root / "opencode.jsonc"
        # In V2, JSON null or "" in a later layer cannot clear authToken and still breaks native model construction.
        for early_token, late_token in (
            ("fixture-token", None), ("fixture-token", ""), (None, "fixture-token"),
        ):
            with self.subTest(tokens=(early_token, late_token)):
                early_content = json.dumps({"providers": {"aperture-anthropic": {
                    "settings": {"authToken": early_token}}}})
                late_content = json.dumps({"providers": {"aperture-anthropic": {
                    "settings": {"authToken": late_token}}}})
                early.write_text(early_content)
                late.write_text(late_content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Conflicting OpenCode aperture-anthropic authToken", result)
                self.assertFalse((root / "config.json").exists())
                self.assertEqual(early.read_text(), early_content)
                self.assertEqual(late.read_text(), late_content)
                early.unlink()
                late.unlink()

    def test_opencode_auth_header_conflicts_before_installation(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        model = "alibaba/qwen3.8-max"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
                native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
                other = "Authorization" if provider == "aperture-anthropic" else "x-api-key"
                for location, key, value in (
                    ("provider", native, "fixture-secret"),
                    ("provider", native.swapcase(), "fixture-secret"),
                    ("provider", other, "fixture-secret"),
                    ("model", native, "fixture-secret"),
                    ("model", other.swapcase(), "fixture-secret"),
                ):
                    with self.subTest(filename=filename, provider=provider, location=location, key=key):
                        entry = ({"headers": {key: value}} if location == "provider" else
                                 {"models": {model: {"headers": {key: value}}}})
                        content = json.dumps({"providers": {provider: entry}})
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn("Conflicting OpenCode authentication headers", result)
                        self.assertNotIn("fixture-secret", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        source.unlink()
                for headers in (None, {native: None}):
                    with self.subTest(filename=filename, provider=provider, null_provider_headers=headers):
                        content = json.dumps({"providers": {provider: {"headers": headers}}})
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn(f"Invalid OpenCode provider headers for {provider}", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        source.unlink()
                for headers in (None, [], {"X-Other": None}):
                    with self.subTest(filename=filename, provider=provider, invalid_headers=headers):
                        content = json.dumps({"providers": {provider: {"models": {
                            model: {"headers": headers}}}}})
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn("Invalid OpenCode model headers", result)
                        self.assertEqual(source.read_text(), content)
                        source.unlink()
        source.write_text(json.dumps({"providers": {"aperture-openai": {
            "headers": {"authorization": "fixture-secret"}}}}))
        before = source.read_bytes()
        result = self.install("--ai-sandbox", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode authentication headers", result)
        self.assertNotIn("fixture-secret", result)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(list(root.iterdir()), [source])
        self.assertFalse(self.log.exists())
        self.assertFalse((self.home / ".local").exists())
        self.assertFalse((self.home / ".copilot").exists())
        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())

    def test_opencode_auth_header_substitutions_and_injection(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        reference = root / "header.txt"
        reference.write_text("fixture-secret")
        self.env["HEADER"] = "fixture-secret"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
                for location in ("provider", "model"):
                    for value in ("{env:HEADER}", "{file:header.txt}"):
                        with self.subTest(filename=filename, provider=provider, location=location, value=value):
                            headers = {"aUtHoRiZaTiOn": value}
                            entry = ({"headers": headers} if location == "provider" else
                                     {"models": {"alibaba/qwen3.8-max": {"headers": headers}}})
                            content = json.dumps({"providers": {provider: entry}})
                            source.write_text(content)
                            result = self.configure("--check", "--aperture", success=False)
                            self.assertIn("Resolve OpenCode substitutions", result)
                            self.assertNotIn("fixture-secret", result)
                            self.assertEqual(source.read_text(), content)
                            self.assertEqual(set(root.iterdir()), {source, reference})
                            source.unlink()
            content = '{"providers":{"aperture-anthropic":{"headers":{"{env:HEADER}":"x"}}}}'
            source.write_text(content)
            self.configure("--check", "--aperture", success=False)
            source.unlink()
            self.env["INJECT_HEADER"] = (
                '\n"providers":{"aperture-anthropic":{"headers":{"x-api-key":"bad"}}},'
            )
            content = '{"username":"ok",\n// {env:INJECT_HEADER}\n"theme":"dark"}'
            source.write_text(content)
            result = self.configure("--check", "--aperture", success=False)
            self.assertIn("OpenCode environment substitution changes managed settings", result)
            self.assertEqual(source.read_text(), content)
            source.unlink()
        self.assertFalse(self.log.exists())

    def test_opencode_auth_headers_layer_and_model_precedence(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        model = "alibaba/qwen3.8-max"
        for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
            native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
            expected = "not-required" if provider == "aperture-anthropic" else "Bearer not-required"
            for first, second, safe in (
                ("fixture-secret", expected, True),
                (expected, "fixture-secret", False),
            ):
                with self.subTest(provider=provider, safe=safe):
                    before = json.dumps({"providers": {provider: {"headers": {native: first}}}})
                    if safe:
                        late_data = self.opencode_full_desired()
                        late_data["providers"][provider]["headers"] = {native: second}
                    else:
                        late_data = {"providers": {provider: {"headers": {native: second}}}}
                    after = json.dumps(late_data)
                    early.write_text(before)
                    late.write_text(after)
                    result = self.configure("--check", "--aperture", success=safe)
                    if safe:
                        self.configure("--apply", "--aperture")
                        self.assertFalse((root / "config.json").exists())
                    else:
                        self.assertIn("Conflicting OpenCode authentication headers", result)
                    self.assertEqual(early.read_text(), before)
                    self.assertEqual(late.read_text(), after)
                    early.unlink()
                    late.unlink()

        source = early
        content = json.dumps({"providers": {"aperture-anthropic": {
            "headers": {"X-Api-Key": "fixture-secret"},
            "models": {model: {"headers": {"x-api-key": "not-required"}}}}}})
        source.write_text(content)
        self.configure("--check", "--aperture", success=False)
        source.unlink()

    def test_opencode_safe_auth_headers_and_unrelated_settings_are_preserved(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        content = json.dumps({"providers": {
            "aperture-anthropic": {
                "headers": {"x-api-key": "not-required", "X-Custom": "{env:CUSTOM}"},
                "models": {"alibaba/qwen3.8-max": {
                    "headers": {"X-Api-Key": "not-required", "X-Model": "keep"},
                    "settings": {"headers": {}, "custom": "keep"}}}},
            "aperture-openai": {"headers": {"authorization": "Bearer not-required"}},
            "aperture-openai-compatible": {"headers": {"Authorization": "Bearer not-required"}},
        }})
        self.env["CUSTOM"] = "keep"
        source.write_text(content)
        self.configure("--check", "--aperture")
        self.assertEqual(list(root.iterdir()), [source])
        self.configure("--apply", "--aperture")
        generated = root / "opencode.jsonc"
        saved = generated.read_bytes()
        self.configure("--apply", "--aperture")
        self.assertEqual(generated.read_bytes(), saved)
        self.assertEqual(source.read_text(), content)
        generated.unlink()
        unsafe = json.dumps({"providers": {
            "aperture-anthropic": {
                "headers": {"x-api-key": "not-required"},
                "models": {"alibaba/qwen3.8-max": {
                    "headers": {"X-Api-Key": "not-required"},
                    "settings": {"headers": {"x-api-key": "fixture-secret"}}}}},
        }})
        source.write_text(unsafe)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn(
            "Unsupported OpenCode providers.aperture-anthropic.models.alibaba/qwen3.8-max.settings.headers override",
            result,
        )
        self.assertEqual(source.read_text(), unsafe)
        self.assertEqual(list(root.iterdir()), [source])

    def test_opencode_model_headers_override_provider_at_request_time(self):
        spec = importlib.util.spec_from_file_location("sandbox_header_precedence", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for provider in module.OPENCODE_V2_PROVIDERS:
            config = module.opencode_desired()
            entry = config["providers"][provider]
            native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
            expected = "not-required" if provider == "aperture-anthropic" else "Bearer not-required"
            entry["headers"] = {native.swapcase(): "fixture-secret"}
            for model in entry["models"].values():
                model["headers"] = {native: expected}
            with self.subTest(provider=provider):
                module.check_opencode_auth_headers(config)
                entry["models"]["alibaba/qwen3.8-max"]["headers"][native] = "fixture-secret"
                with self.assertRaisesRegex(ValueError, "Conflicting OpenCode authentication headers"):
                    module.check_opencode_auth_headers(config)

    def test_opencode_header_case_order_and_existing_complete_config(self):
        spec = importlib.util.spec_from_file_location("sandbox_header_case_order", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config = module.opencode_desired()
        entry = config["providers"]["aperture-anthropic"]
        entry["headers"] = {"X-Api-Key": "fixture-secret", "x-api-key": "not-required"}
        module.check_opencode_auth_headers(config)
        entry["headers"] = {"X-Api-Key": "not-required", "x-api-key": "fixture-secret"}
        with self.assertRaisesRegex(ValueError, "Conflicting OpenCode authentication headers"):
            module.check_opencode_auth_headers(config)
        entry["headers"] = {"Authorization": None}
        with self.assertRaisesRegex(ValueError, "Invalid OpenCode provider headers for aperture-anthropic"):
            module.check_opencode_auth_headers(config)

        self.configure("--apply", "--aperture")
        root = self.home / ".config/opencode"
        managed = root / "opencode.jsonc"
        before = managed.read_bytes()
        first = root / "config.json"
        first.write_text("{}")
        second = root / "opencode.json"
        second.write_text(json.dumps({"providers": {"aperture-openai": {
            "headers": {"authorization": "fixture-secret"}}}}))
        saved = second.read_bytes()
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Conflicting OpenCode authentication headers", result)
        self.assertNotIn("fixture-secret", result)
        self.assertEqual(managed.read_bytes(), before)
        self.assertEqual(first.read_text(), "{}")
        self.assertEqual(second.read_bytes(), saved)

    def test_opencode_model_header_http_fields_fail_before_installation(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        model = "alibaba/qwen3.8-max"
        invalid = (
            {"bad name": "fixture-secret"}, {"": "fixture-secret"},
            {"X-Fixture": "fixture-secret\nvalue"}, {"X-Fixture": "fixture-secret\rvalue"},
            {"X-Fixture": "fixture-secret\0value"}, {"X-Fixture": "fixture-secret😀"},
        )
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
                for headers in invalid:
                    with self.subTest(filename=filename, provider=provider, headers=headers):
                        content = json.dumps({"providers": {provider: {"models": {model: {"headers": headers}}}}})
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn(f"Invalid OpenCode model headers for {provider}/{model}", result)
                        self.assertNotIn("fixture-secret", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        source.unlink()
                content = json.dumps({"providers": {provider: {"models": {
                    model: {"headers": {"bad name": "fixture-secret"}}}}}})
                source.write_text(content)
                result = self.install("--ai-sandbox", "--aperture", success=False)
                self.assertIn("Invalid OpenCode model headers", result)
                self.assertNotIn("fixture-secret", result)
                self.assertEqual(source.read_text(), content)
                self.assertFalse(self.log.exists())
                self.assertFalse((self.home / ".copilot").exists())
                source.unlink()

    def test_opencode_model_header_http_validation_uses_effective_layer(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        model = "alibaba/qwen3.8-max"
        first, later = root / "opencode.json", root / "opencode.jsonc"
        for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
            for initial, final, safe in (
                ("bad\nvalue", " \tvalid\r\n", True), ("valid", "bad\nvalue", False),
            ):
                with self.subTest(provider=provider, safe=safe):
                    before = json.dumps({"providers": {provider: {"models": {
                        model: {"headers": {"X-Fixture": initial, "X-Latin": "é"}}}}}})
                    if safe:
                        late_data = self.opencode_full_desired()
                        late_data["providers"][provider]["models"][model]["headers"] = {"X-Fixture": final}
                    else:
                        late_data = {"providers": {provider: {"models": {
                            model: {"headers": {"X-Fixture": final}}}}}}
                    after = json.dumps(late_data)
                    first.write_text(before)
                    later.write_text(after)
                    result = self.configure("--check", "--aperture", success=safe)
                    if safe:
                        self.configure("--apply", "--aperture")
                        self.assertFalse((root / "config.json").exists())
                    else:
                        self.assertIn("Invalid OpenCode model headers", result)
                    self.assertEqual(first.read_text(), before)
                    self.assertEqual(later.read_text(), after)
                    first.unlink()
                    later.unlink()

    def test_opencode_safe_model_auth_whitespace_and_invalid_environment_header(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        model = "alibaba/qwen3.8-max"
        providers = {}
        for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
            native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
            value = "not-required" if provider == "aperture-anthropic" else "Bearer not-required"
            providers[provider] = {"models": {model: {"headers": {
                native: f" \t{value}\r\n", "X-Custom": "{env:CUSTOM_HEADER}"}}}}
        content = json.dumps({"providers": providers})
        source.write_text(content)
        self.env["CUSTOM_HEADER"] = "safe"
        self.configure("--check", "--aperture")
        self.assertEqual(source.read_text(), content)
        self.env["CUSTOM_HEADER"] = "fixture-secret\\ninvalid"
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Invalid OpenCode model headers", result)
        self.assertNotIn("fixture-secret", result)
        self.assertEqual(source.read_text(), content)
        self.assertEqual(list(root.iterdir()), [source])
        self.assertFalse(self.log.exists())

    def test_opencode_file_substitution_in_managed_headers_fails_closed(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        reference = root / "headers.txt"
        reference.write_text("fixture-secret\ninvalid")
        self.env["HEADER_FILE"] = "{file:headers.txt}"
        model = "alibaba/qwen3.8-max"
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
                for location in ("provider", "model"):
                    for value in ("{file:headers.txt}", "{env:HEADER_FILE}"):
                        with self.subTest(filename=filename, provider=provider, location=location, value=value):
                            headers = {"X-Custom": value}
                            entry = ({"headers": headers} if location == "provider" else
                                     {"models": {model: {"headers": headers}}})
                            content = json.dumps({"providers": {provider: entry}})
                            source.write_text(content)
                            result = self.configure("--check", "--aperture", success=False)
                            self.assertIn("Resolve OpenCode substitutions in managed headers", result)
                            self.assertNotIn("fixture-secret", result)
                            self.assertEqual(source.read_text(), content)
                            self.assertEqual(reference.read_text(), "fixture-secret\ninvalid")
                            self.assertEqual(set(root.iterdir()), {source, reference})
                            self.assertFalse(self.log.exists())
                            source.unlink()
        unsafe = json.dumps({"providers": {
            "aperture-openai": {"models": {model: {
                "settings": {"headers": {"X-Custom": "{file:headers.txt}"}}}}},
        }})
        source = root / "opencode.json"
        source.write_text(unsafe)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Resolve OpenCode substitutions in managed settings or keys", result)
        self.assertNotIn("fixture-secret", result)
        self.assertEqual(source.read_text(), unsafe)
        self.assertEqual(reference.read_text(), "fixture-secret\ninvalid")
        self.assertEqual(set(root.iterdir()), {source, reference})
        self.assertFalse(self.log.exists())
        safe = json.dumps({"providers": {
            "aperture-openai": {"models": {model: {
                "settings": {"headers": {}, "custom": "{file:headers.txt}"}}}},
        }})
        source.write_text(safe)
        self.configure("--check", "--aperture")
        self.configure("--apply", "--aperture")
        generated = root / "opencode.jsonc"
        saved = generated.read_bytes()
        self.configure("--apply", "--aperture")
        self.assertEqual(generated.read_bytes(), saved)
        self.assertEqual(source.read_text(), safe)
        self.assertEqual(reference.read_text(), "fixture-secret\ninvalid")

    def test_opencode_invalid_provider_header_types_and_http_fields(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        invalid = (
            None, "fixture-secret", [], ["fixture-secret"], False, True, 0, 1.5,
            {"X-Fixture": None}, {"Authorization": None},
            {"X-Fixture": False}, {"X-Fixture": 1}, {"X-Fixture": ["fixture-secret"]},
            {"X-Fixture": {"nested": "fixture-secret"}}, {"bad name": "fixture-secret"},
            {"": "fixture-secret"}, {"X-Fixture": "fixture-secret\nvalue"},
            {"X-Fixture": "fixture-secret\rvalue"}, {"X-Fixture": "fixture-secret\0value"},
            {"X-Fixture": "fixture-secret😀"},
        )
        for filename in ("opencode.json", "opencode.jsonc"):
            source = root / filename
            for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
                for headers in invalid:
                    with self.subTest(filename=filename, provider=provider, headers=headers):
                        content = json.dumps({"providers": {provider: {"headers": headers}}})
                        source.write_text(content)
                        result = self.configure("--check", "--aperture", success=False)
                        self.assertIn(f"Invalid OpenCode provider headers for {provider}", result)
                        self.assertNotIn("fixture-secret", result)
                        self.assertEqual(source.read_text(), content)
                        self.assertEqual(list(root.iterdir()), [source])
                        self.assertFalse(self.log.exists())
                        source.unlink()
                content = json.dumps({"providers": {provider: {"headers": "fixture-secret"}}})
                source.write_text(content)
                result = self.install("--ai-sandbox", "--aperture", success=False)
                self.assertIn(f"Invalid OpenCode provider headers for {provider}", result)
                self.assertNotIn("fixture-secret", result)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
                self.assertFalse(self.log.exists())
                self.assertFalse((self.home / ".local").exists())
                self.assertFalse((self.home / ".copilot").exists())
                self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
                source.unlink()

    def test_opencode_valid_provider_header_wire_values_are_preserved_and_nulls_refused(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        self.env["UNRELATED_HEADER"] = "untouched"
        for provider, bad_headers in (
            ("aperture-anthropic", None),
            ("aperture-openai", {"X-Null": None}),
            ("aperture-openai", {"bad name": None}),
        ):
            with self.subTest(provider=provider, bad_headers=bad_headers):
                bad_content = json.dumps({"providers": {provider: {"headers": bad_headers}}})
                source.write_text(bad_content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn(f"Invalid OpenCode provider headers for {provider}", result)
                self.assertEqual(source.read_text(), bad_content)
                self.assertEqual(list(root.iterdir()), [source])
                source.unlink()
        content = json.dumps({"providers": {
            "aperture-anthropic": {"headers": {"x-api-key": " \tnot-required\r\n"}},
            "aperture-openai": {"headers": {
                "authorization": " \tBearer not-required\r\n",
                "X-Latin": "é", "X-Tab": "a\tb", "X-Custom": "{env:UNRELATED_HEADER}"}},
            "aperture-openai-compatible": {"headers": {}},
        }})
        source.write_text(content)
        self.configure("--check", "--aperture")
        self.assertEqual(list(root.iterdir()), [source])
        self.configure("--apply", "--aperture")
        generated = root / "opencode.jsonc"
        saved = generated.read_bytes()
        self.configure("--apply", "--aperture")
        self.assertEqual(generated.read_bytes(), saved)
        self.assertEqual(source.read_text(), content)

    def test_opencode_provider_header_validation_uses_effective_layer(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        early, late = root / "opencode.json", root / "opencode.jsonc"
        for provider in ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible"):
            for first, second, safe, complete_late in (
                # Per-layer V2 string-only schema failures cannot be hidden by a later layer (including no-op).
                ("fixture-secret", {}, False, True),
                ("fixture-secret", None, False, True),
                (None, {}, False, True),
                (None, "fixture-secret", False, False),
                ({"X-Null": None}, {"X-Null": "valid"}, False, True),
                ({"X-Custom": False}, {"X-Custom": "valid"}, False, True),
                ({"X-Custom": "valid"}, {"X-Custom": False}, False, False),
                ({"X-Custom": False}, {"X-Other": "valid"}, False, False),
                # String-only layers still validate HTTP wire syntax on the effective merged layer.
                ({"X-Fixture": "bad\nvalue", "X-Latin": "é"}, {"X-Fixture": " \tvalid\r\n"}, True, True),
                ({"X-Fixture": "valid"}, {"X-Fixture": "bad\nvalue"}, False, False),
                ({"X-Fixture": "bad\nvalue"}, {"X-Other": "valid"}, False, False),
            ):
                with self.subTest(provider=provider, first=first, second=second, safe=safe):
                    before = json.dumps({"providers": {provider: {"headers": first}}})
                    if complete_late:
                        late_data = self.opencode_full_desired()
                        late_data["providers"][provider]["headers"] = second
                    else:
                        late_data = {"providers": {provider: {"headers": second}}}
                    after = json.dumps(late_data)
                    early.write_text(before)
                    late.write_text(after)
                    result = self.configure("--check", "--aperture", success=safe)
                    if safe:
                        self.configure("--apply", "--aperture")
                        self.assertFalse((root / "config.json").exists())
                    else:
                        self.assertIn(f"Invalid OpenCode provider headers for {provider}", result)
                        self.assertNotIn("fixture-secret", result)
                    self.assertEqual(early.read_text(), before)
                    self.assertEqual(late.read_text(), after)
                    early.unlink()
                    late.unlink()

    def test_opencode_invalid_provider_headers_in_complete_and_expanded_config(self):
        self.configure("--apply", "--aperture")
        root = self.home / ".config/opencode"
        managed = root / "opencode.jsonc"
        saved = managed.read_bytes()
        first = root / "config.json"
        first.write_text("{}")
        second = root / "opencode.json"
        content = json.dumps({"providers": {"aperture-openai": {"headers": "fixture-secret"}}})
        second.write_text(content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Invalid OpenCode provider headers for aperture-openai", result)
        self.assertNotIn("fixture-secret", result)
        self.assertEqual(managed.read_bytes(), saved)
        self.assertEqual(first.read_text(), "{}")
        self.assertEqual(second.read_text(), content)

        self.env["INJECT_HEADERS"] = '\n"providers":{"aperture-openai":{"headers":"bad"}},'
        content = '{"username":"ok",\n// {env:INJECT_HEADERS}\n"theme":"dark"}'
        second.write_text(content)
        result = self.configure("--check", "--aperture", success=False)
        self.assertIn("Invalid OpenCode provider headers for aperture-openai", result)
        self.assertEqual(managed.read_bytes(), saved)
        self.assertEqual(second.read_text(), content)

    def test_opencode_environment_cannot_inject_anthropic_auth_token(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        self.env["INJECT_TOKEN"] = '\n"providers":{"aperture-anthropic":{"settings":{"authToken":"fixture"}}},'
        content = '{"username":"ok",\n// {env:INJECT_TOKEN}\n"theme":"dark"}'
        for filename in ("opencode.json", "opencode.jsonc"):
            with self.subTest(filename=filename):
                source = root / filename
                source.write_text(content)
                result = self.configure("--check", "--aperture", success=False)
                self.assertIn("Conflicting OpenCode aperture-anthropic authToken", result)
                self.assertEqual(source.read_text(), content)
                self.assertEqual(list(root.iterdir()), [source])
                self.assertFalse(self.log.exists())
                source.unlink()

    def test_opencode_safe_model_filters_and_overrides_are_preserved(self):
        spec = importlib.util.spec_from_file_location("sandbox_safe_filters", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        model = "alibaba/qwen3.8-max"
        for filename in ("opencode.json", "opencode.jsonc"):
            self.env["XDG_CONFIG_HOME"] = str(self.home / f"safe-{filename}")
            root = Path(self.env["XDG_CONFIG_HOME"]) / "opencode"
            root.mkdir(parents=True)
            source = root / filename
            settings = {
                name: {
                    "models": {
                        model: {"modelID": model, "type": "chat", "disabled": False,
                                "package": package,
                                "settings": {"baseURL": "https://ai.corp.ts.net/v1",
                                             "apiKey": "not-required", "custom": True}},
                        "other/model": {"modelID": "other/new-id"},
                    },
                }
                for name, (package, _) in module.OPENCODE_V2_PROVIDERS.items()
            }
            content = json.dumps({"providers": settings})
            source.write_text(content)
            self.configure("--check", "--aperture")
            self.configure("--apply", "--aperture")
            self.configure("--apply", "--aperture")
            self.assertEqual(source.read_text(), content)

    def test_opencode_symlink_and_all_files_conflicts(self):
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        target = root / "opencode.jsonc"
        target.symlink_to(self.case / "elsewhere")
        self.configure("--check", "--aperture", success=False)
        target.unlink()
        legacy = root / "config"
        legacy.write_text("legacy")
        self.configure("--check", "--aperture", success=False)
        self.assertEqual(legacy.read_text(), "legacy")
        legacy.unlink()
        for name in ("opencode.json", "opencode.jsonc"):
            (root / name).write_text("{}")
        result = self.configure("--apply", "--aperture", success=False)
        self.assertIn("Both OpenCode V2 global config files", result)
        self.assertFalse((root / "config.json").exists())
        self.assertEqual([(root / name).read_text() for name in ("opencode.json", "opencode.jsonc")], ["{}", "{}"])
        self.env["XDG_CONFIG_HOME"] = str(self.home / "unsafe/../config")
        self.configure("--check", "--aperture", success=False)

    def test_opencode_write_failure_and_snapshot_change(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config_opencode_write", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        root = self.home / ".config/opencode"
        root.mkdir(parents=True)
        source = root / "opencode.json"
        source.write_text('{"username":"keep"}')
        self.env["XDG_CONFIG_HOME"] = str(self.home / ".config")
        real_read = module.read_file
        calls = 0

        def changed(path, **kwargs):
            nonlocal calls
            result = real_read(path, **kwargs)
            if path == source:
                calls += 1
                if calls == 2:
                    return '{"changed":true}'
            return result

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "read_file", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "OpenCode configuration changed"):
                module.main()
        self.assertEqual(source.read_text(), '{"username":"keep"}')
        self.assertFalse((root / "opencode.jsonc").exists())
        self.assertFalse((self.home / ".config/fish/conf.d/dotfiles-aperture.fish").exists())

        real_write = module.write_file
        def write_failure(path, content, expected=None):
            if path == root / "opencode.jsonc":
                raise OSError("OpenCode write failed")
            return real_write(path, content, expected)

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(sys, "argv", ["sandbox-config.py", "--apply", "--aperture"]), \
             mock.patch.object(module, "write_file", side_effect=write_failure):
            with self.assertRaisesRegex(OSError, "OpenCode write failed"):
                module.main()
        self.assertFalse((root / "opencode.jsonc").exists())
        self.assertFalse((self.home / ".config/fish/conf.d/dotfiles-aperture.fish").exists())

    def test_opencode_install_pinned_release_both_architectures(self):
        module = self.claude_module()
        self.assertEqual(module.OPENCODE_VERSION, "2.6.7")
        self.assertEqual(module.OPENCODE_VERSION_OUTPUT, "opencode v2.6.7")
        self.assertEqual(module.OPENCODE_ASSETS, {
            "x86_64": (
                "opencode-linux-x64-baseline.tar.gz",
                "528ca8f31e1260ac12e3a1898227637fec5254fd0286f0b56dbe740b8ba87217",
            ),
            "aarch64": (
                "opencode-linux-arm64.tar.gz",
                "0dfa90d9c80b232d017b6d14432306e47ed491eb9e99efdf2a8c2b4e261ee184",
            ),
        })
        install_script = (ROOT / "linux/install.sh").read_text(encoding="utf-8")
        self.assertIn('OPENCODE_VERSION="2.6.7"', install_script)

        # Plant user config/auth/shell sentinels and verify the isolated probe touches none of them.
        user_config = self.home / ".config/opencode/opencode.json"
        user_auth = self.home / ".local/share/opencode/auth.json"
        user_config.parent.mkdir(parents=True)
        user_auth.parent.mkdir(parents=True)
        user_config.write_text('{"sentinel":true}\n')
        user_auth.write_text('{"token":"never-read"}\n')
        shell_rc = self.home / ".bashrc"
        shell_rc.write_text("unchanged\n")
        probe_record = self.case / "probe-env.txt"
        probe_script = (
            "#!/bin/sh\n"
            "set -eu\n"
            f'printf "HOME=%s\\nXDG_CONFIG_HOME=%s\\nXDG_DATA_HOME=%s\\nXDG_CACHE_HOME=%s\\n'
            f'XDG_STATE_HOME=%s\\nNO_COLOR=%s\\nFORCE_COLOR=%s\\nOPENCODE_CONFIG=%s\\n'
            f'PATH=%s\\nPWD=%s\\n" '
            '"${HOME:-}" "${XDG_CONFIG_HOME:-}" "${XDG_DATA_HOME:-}" "${XDG_CACHE_HOME:-}" '
            '"${XDG_STATE_HOME:-}" "${NO_COLOR:-}" "${FORCE_COLOR:-}" "${OPENCODE_CONFIG:-}" '
            f'"${{PATH:-}}" "$(pwd)" >"{probe_record}"\n'
            'printf "opencode v2.6.7\\n"\n'
        ).encode()
        archive, script = self.opencode_archive(script=probe_script)
        target = self.home / ".local/bin/opencode"

        for machine, asset in (
            ("x86_64", "opencode-linux-x64-baseline.tar.gz"),
            ("aarch64", "opencode-linux-arm64.tar.gz"),
        ):
            with self.subTest(machine=machine):
                real_run = module.subprocess.run
                downloads = []
                def download(command, **kwargs):
                    if command[0] == "curl":
                        downloads.append(command[-1])
                        shutil.copyfile(archive, command[command.index("--output") + 1])
                        return subprocess.CompletedProcess(command, 0)
                    return real_run(command, **kwargs)
                dirty_env = {
                    "FORCE_COLOR": "1",
                    "OPENCODE_CONFIG": str(user_config),
                    "OPENCODE_CONFIG_DIR": str(user_config.parent),
                    "OPENCODE_CONFIG_CONTENT": '{"bad":true}',
                    "XDG_CONFIG_HOME": str(self.home / ".config"),
                    "XDG_DATA_HOME": str(self.home / ".local/share"),
                }
                with mock.patch.dict(os.environ, dirty_env), \
                     mock.patch.object(module.os, "uname",
                                       return_value=mock.Mock(sysname="Linux", machine=machine)), \
                     mock.patch.dict(module.OPENCODE_ASSETS, {
                         machine: (asset, hashlib.sha256(archive.read_bytes()).hexdigest())}), \
                     mock.patch.object(module.subprocess, "run", side_effect=download):
                    previous = os.umask(0o777)
                    try:
                        module.install_opencode(self.home)
                        self.assertEqual(os.umask(0o777), 0o777)
                    finally:
                        os.umask(previous)
                self.assertEqual(downloads, [
                    f"https://github.com/anomalyco/opencode/releases/download/v2.6.7/{asset}",
                ])
                self.assertEqual(target.read_bytes(), script)
                self.assertEqual(target.stat().st_mode & 0o777, 0o755)
                self.assertEqual(list(target.parent.glob(".opencode-install-*")), [])
                self.assertEqual(shell_rc.read_text(), "unchanged\n")
                self.assertEqual(user_config.read_text(), '{"sentinel":true}\n')
                self.assertEqual(user_auth.read_text(), '{"token":"never-read"}\n')
                recorded = dict(line.split("=", 1) for line in probe_record.read_text().splitlines())
                self.assertNotEqual(recorded["HOME"], str(self.home))
                self.assertIn(".opencode-probe-", recorded["HOME"])
                self.assertTrue(recorded["XDG_CONFIG_HOME"].startswith(recorded["HOME"] + "/"))
                self.assertTrue(recorded["XDG_DATA_HOME"].startswith(recorded["HOME"] + "/"))
                self.assertTrue(recorded["XDG_CACHE_HOME"].startswith(recorded["HOME"] + "/"))
                self.assertTrue(recorded["XDG_STATE_HOME"].startswith(recorded["HOME"] + "/"))
                self.assertEqual(recorded["PWD"], recorded["HOME"])
                self.assertEqual(recorded["NO_COLOR"], "1")
                self.assertEqual(recorded["FORCE_COLOR"], "")
                self.assertEqual(recorded["OPENCODE_CONFIG"], "")
                self.assertEqual(recorded["PATH"], os.defpath)
                self.assertFalse((self.home / ".config/systemd").exists())
                # Re-running install_opencode refuses to overwrite and preserves existing binary.
                with mock.patch.object(module.os, "uname",
                                       return_value=mock.Mock(sysname="Linux", machine=machine)):
                    with self.assertRaisesRegex(ValueError, "Existing OpenCode executable.*preserving it.*manually"):
                        module.install_opencode(self.home)
                self.assertEqual(target.read_bytes(), script)
                target.unlink()

    def test_opencode_installer_and_probe_fail_closed(self):
        module = self.claude_module()
        target = self.home / ".local/bin/opencode"
        cases = (
            ("bad-hash", dict(name="opencode", version="opencode v2.6.7"), True, ValueError, "checksum mismatch"),
            ("traversal", dict(name="../opencode", version="opencode v2.6.7"), False, ValueError, "archive contents"),
            ("symlink-member", dict(name="opencode", symlink=True), False, ValueError, "archive contents"),
            ("dir-member", dict(name="opencode", directory=True), False, ValueError, "archive contents"),
            ("extra-member", dict(name="opencode", version="opencode v2.6.7", extra_member="extra"),
             False, ValueError, "archive contents"),
            ("legacy-1.19.6", dict(name="opencode", version="1.19.6"), False, ValueError, "unexpected version"),
            ("prefixed-1.19.6", dict(name="opencode", version="opencode v1.19.6"), False, ValueError, "unexpected version"),
            ("bare-2.6.7", dict(name="opencode", version="2.6.7"), False, ValueError, "unexpected version"),
            ("wrong-v2", dict(name="opencode", version="opencode v2.6.6"), False, ValueError, "unexpected version"),
            ("dev-suffix", dict(name="opencode", version="opencode v2.6.7-dev"), False, ValueError, "unexpected version"),
            ("extra-line", dict(name="opencode", script=b'#!/bin/sh\nprintf "opencode v2.6.7\\nother\\n"\n'),
             False, ValueError, "unexpected version"),
            ("empty-output", dict(name="opencode", script=b'#!/bin/sh\nexit 0\n'),
             False, ValueError, "unexpected version"),
            ("exit-1", dict(name="opencode", script=b'#!/bin/sh\nexit 1\n'),
             False, subprocess.CalledProcessError, ""),
        )
        for label, archive_kwargs, bad_hash, exc_type, message in cases:
            with self.subTest(case=label):
                archive, _ = self.opencode_archive(**archive_kwargs)
                real_run = module.subprocess.run
                def download(command, **kwargs):
                    if command[0] == "curl":
                        shutil.copyfile(archive, command[command.index("--output") + 1])
                        return subprocess.CompletedProcess(command, 0)
                    return real_run(command, **kwargs)
                digest = "0" * 64 if bad_hash else hashlib.sha256(archive.read_bytes()).hexdigest()
                with mock.patch.object(module.os, "uname",
                                       return_value=mock.Mock(sysname="Linux", machine="x86_64")), \
                     mock.patch.dict(module.OPENCODE_ASSETS, {"x86_64": ("fixture.tar.gz", digest)}), \
                     mock.patch.object(module.subprocess, "run", side_effect=download):
                    if message:
                        with self.assertRaisesRegex(exc_type, message):
                            module.install_opencode(self.home)
                    else:
                        with self.assertRaises(exc_type):
                            module.install_opencode(self.home)
                self.assertFalse(target.exists())
                self.assertFalse((self.home / ".local/opencode").exists())
                self.assertEqual(list(target.parent.glob(".opencode-install-*")), [])

        # Download failure leaves no binary or staging directory.
        with mock.patch.object(module.os, "uname",
                               return_value=mock.Mock(sysname="Linux", machine="x86_64")), \
             mock.patch.object(module.subprocess, "run",
                               side_effect=subprocess.CalledProcessError(22, "curl")):
            with self.assertRaises(subprocess.CalledProcessError):
                module.install_opencode(self.home)
        self.assertFalse(target.exists())
        self.assertEqual(list(target.parent.glob(".opencode-install-*")), [])

        # Symlink target and unsupported architectures/OSes are refused.
        target.symlink_to(self.case / "absent")
        with mock.patch.object(module.os, "uname",
                               return_value=mock.Mock(sysname="Linux", machine="x86_64")):
            with self.assertRaisesRegex(ValueError, "symlink"):
                module.check_opencode_install(self.home)
        target.unlink()
        for sysname, machine in (("Linux", "riscv64"), ("Darwin", "arm64")):
            with self.subTest(sysname=sysname, machine=machine):
                with mock.patch.object(module.os, "uname",
                                       return_value=mock.Mock(sysname=sysname, machine=machine)):
                    with self.assertRaisesRegex(ValueError, "Linux x86_64 or aarch64"):
                        module.check_opencode_install(self.home)

        # probe_opencode rejects legacy/unknown binaries, preserves bytes, and gives manual migration guidance.
        for bad_version in ("1.19.6", "opencode v1.19.6", "0.0.55", "2.0.0", "2.6.6",
                            "2.6.7", "opencode 2.6.7", "opencode v2.6.7-dev", "", "opencode v2.6.7\nother"):
            with self.subTest(probe_version=bad_version):
                target.write_text("#!/bin/sh\nprintf '%s\\n' " + shlex.quote(bad_version) + "\n")
                target.chmod(0o755)
                before = target.read_bytes()
                with self.assertRaisesRegex(
                    ValueError,
                    r"unusable or incompatible; expected 2\.6\.7\. Preserving it; back up or remove/migrate",
                ):
                    module.probe_opencode(target)
                self.assertEqual(target.read_bytes(), before)
        # Non-executable existing file is also rejected and preserved.
        target.write_text("preserve\n")
        target.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "OpenCode executable is unavailable"):
            module.probe_opencode(target)
        self.assertEqual(target.read_text(), "preserve\n")
        # Exact v2.6.7 output succeeds even when caller sets FORCE_COLOR and OPENCODE_CONFIG*.
        target.write_text(
            "#!/bin/sh\n"
            '[ "${NO_COLOR:-}" = "1" ] || exit 2\n'
            '[ -z "${FORCE_COLOR:-}" ] || exit 3\n'
            '[ -z "${OPENCODE_CONFIG:-}" ] || exit 4\n'
            'printf "opencode v2.6.7\\n"\n'
        )
        target.chmod(0o755)
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1", "OPENCODE_CONFIG": "/tmp/never"}):
            self.assertEqual(module.probe_opencode(target), "opencode v2.6.7")
        target.unlink()

    def test_opencode_install_offline_and_rerun(self):
        spec = importlib.util.spec_from_file_location("sandbox_config_opencode", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fixture = self.case / "release.tar.gz"
        script = b'#!/bin/sh\nprintf "opencode v2.6.7\\n"\n'
        with tarfile.open(fixture, "w:gz") as archive:
            member = tarfile.TarInfo("opencode")
            member.size = len(script)
            archive.addfile(member, io.BytesIO(script))
        digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
        machine = os.uname().machine
        real_run = module.subprocess.run

        def download(command, **kwargs):
            if command[0] == "curl":
                shutil.copyfile(fixture, command[command.index("--output") + 1])
                return subprocess.CompletedProcess(command, 0)
            return real_run(command, **kwargs)

        shell_rc = self.home / ".bashrc"
        shell_rc.write_text("unchanged\n")
        previous = os.umask(0o777)
        try:
            with mock.patch.dict(module.OPENCODE_ASSETS, {machine: ("fixture.tar.gz", digest)}), \
                 mock.patch.object(module.subprocess, "run", side_effect=download):
                module.install_opencode(self.home)
            self.assertEqual(os.umask(0o777), 0o777)
        finally:
            os.umask(previous)
        target = self.home / ".local/bin/opencode"
        self.assertEqual(subprocess.check_output([target, "--version"], text=True).strip(), "opencode v2.6.7")
        self.assertEqual(shell_rc.read_text(), "unchanged\n")
        self.assertEqual(list(target.parent.glob(".opencode-install-*")), [])
        (self.bin / "opencode").unlink()
        self.install("--ai-sandbox", "--skip-packages")
        self.assertEqual(target.read_bytes(), script)

    def test_pi_install_and_agents_rerun(self):
        (self.bin / "pi").unlink()
        self.mock("copilot", "echo 1")
        fixture = self.case / "pi.tar.gz"
        script = b'#!/bin/sh\nprintf "1.7.0\\n"\n'
        with tarfile.open(fixture, "w:gz") as archive:
            for name, data, mode in (("pi/pi", script, 0o755),
                                     ("pi/package.json", b'{"name":"@earendil-works/pi-coding-agent","version":"1.7.0","bin":{"pi":"pi"}}', 0o644),
                                     ("pi/docs/models.md", b"docs", 0o644)):
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(data), mode
                archive.addfile(member, io.BytesIO(data))
        digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
        wrapper = self.bin / "python3"
        wrapper.write_text(f"""#!/usr/bin/python3
import os, runpy, sys
if len(sys.argv) > 2 and sys.argv[2] == "--install-pi":
    module = runpy.run_path(sys.argv[1])
    module["PI_ASSETS"][os.uname().machine] = ("fixture.tar.gz", "{digest}")
    sys.argv = sys.argv[1:]
    module["main"]()
else:
    os.execv("/usr/bin/python3", ["/usr/bin/python3", *sys.argv[1:]])
""")
        wrapper.chmod(0o755)
        self.mock("curl", f'echo download >>"$LOG"\ncp "{fixture}" "$3"')
        config = self.home / ".pi/agent/settings.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"keep":true}\n')
        args = [str(ROOT / "install-linux"), "--agents", "--skip-packages", "--skip-mise",
                "--skip-shell", "--skip-plugins", "--yes"]
        for _ in range(2):
            result = subprocess.run(args, env=self.env, text=True, capture_output=True,
                                    preexec_fn=lambda: os.umask(0o777))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = self.home / ".local/bin/pi"
        self.assertTrue(target.is_symlink())
        self.assertEqual(subprocess.check_output([target, "--version"], text=True).strip(), "1.7.0")
        self.assertEqual(self.log.read_text().count("download"), 1)
        self.assertEqual(config.read_text(), '{"keep":true}\n')
        self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")
        self.assertTrue((self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish").is_file())
        self.assertEqual((target.resolve().parent / "docs/models.md").read_text(), "docs")
        self.assertEqual(target.resolve().parent.stat().st_mode & 0o777, 0o700)

    def test_pi_preflight_preserves_conflicts_and_check_is_read_only(self):
        (self.bin / "pi").unlink()
        self.configure("--check-pi-install")
        self.assertEqual(list(self.home.iterdir()), [])
        target = self.home / ".local/bin/pi"
        target.parent.mkdir(parents=True)
        target.write_text("keep")
        output = self.install("--ai-sandbox", success=False)
        self.assertIn("Existing Pi", output)
        self.assertEqual(target.read_text(), "keep")
        self.assertFalse(self.log.exists())
        target.unlink()
        partial = self.home / ".local/share/dotfiles-sandbox/pi-1.7.0"
        partial.mkdir(parents=True)
        output = self.install("--ai-sandbox", success=False)
        self.assertIn("incomplete installation", output)
        self.assertFalse(self.log.exists())

    def test_pi_checksum_and_archive_rejection(self):
        spec = importlib.util.spec_from_file_location("sandbox_config_pi", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fixture = self.case / "pi.tar.gz"
        with tarfile.open(fixture, "w:gz") as archive:
            member = tarfile.TarInfo("pi/../../escape")
            member.size = 1
            archive.addfile(member, io.BytesIO(b"x"))
        digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
        machine = os.uname().machine
        def download(command, **kwargs):
            shutil.copyfile(fixture, command[command.index("--output") + 1])
            return subprocess.CompletedProcess(command, 0)
        for checksum, message in (("0" * 64, "checksum mismatch"), (digest, "archive contents")):
            with mock.patch.dict(module.PI_ASSETS, {machine: ("fixture.tar.gz", checksum)}), \
                 mock.patch.object(module.subprocess, "run", side_effect=download):
                with self.assertRaisesRegex(ValueError, message):
                    module.install_pi(self.home)
            self.assertFalse((self.home / ".local/bin/pi").exists())
            self.assertFalse((self.home / ".local/share/dotfiles-sandbox/pi-1.7.0").exists())
            self.assertFalse((self.home / "escape").exists())

    def test_pi_check_rejects_unsupported_arch_and_symlink_paths(self):
        spec = importlib.util.spec_from_file_location("sandbox_config_pi_check", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with mock.patch.object(module.os, "uname", return_value=mock.Mock(machine="unsupported")):
            with self.assertRaisesRegex(ValueError, "x86_64 or aarch64"):
                module.check_pi_install(self.home)
        self.assertEqual(list(self.home.iterdir()), [])
        (self.home / ".local").symlink_to(self.case / "elsewhere")
        with self.assertRaisesRegex(ValueError, "symlink"):
            module.check_pi_install(self.home)
        self.assertFalse((self.case / "elsewhere").exists())

    def test_pi_dry_run_does_not_download_or_create_files(self):
        (self.bin / "pi").unlink()
        self.mock("copilot", "echo 1")
        output = self.install("--ai-sandbox", "--skip-packages", "--dry-run")
        self.assertIn("[dry-run] Download and verify the pinned Pi release", output)
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertFalse(self.log.exists())

    def test_agents_installs_fixture_opencode(self):
        (self.bin / "opencode").unlink()
        self.mock("copilot", "echo 1")
        script = self.mock_opencode_download()
        (self.home / ".bashrc").write_text("keep\n")
        args = [str(ROOT / "install-linux"), "--agents", "--skip-packages", "--skip-mise",
                "--skip-shell", "--skip-plugins", "--yes"]
        for _ in range(2):
            result = subprocess.run(args, env=self.env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = self.home / ".local/bin/opencode"
        self.assertEqual(target.read_bytes(), script)
        self.assertEqual(self.log.read_text().count("download"), 1)
        self.assertEqual((self.home / ".bashrc").read_text(), "keep\n")
        self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")
        self.assertTrue((self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish").is_file())

    def test_opencode_install_as_nonroot_with_restrictive_umask(self):
        (self.bin / "opencode").unlink()
        self.mock("copilot", "echo 1")
        script = self.mock_opencode_download()
        self.log.write_text("")
        self.log.chmod(0o600)
        local_dir = self.home / ".local"
        local_dir.mkdir(mode=0o750)
        local_dir.chmod(0o750)
        if os.geteuid() == 0:
            nobody = pwd.getpwnam("nobody")
            self.fixture_path.chmod(0o755)
            for path in (self.case, self.home, local_dir, self.log):
                os.chown(path, nobody.pw_uid, nobody.pw_gid)
        else:
            nobody = None

        def nonroot_with_umask():
            os.umask(0o777)
            if nobody:
                os.setgroups([])
                os.setgid(nobody.pw_gid)
                os.setuid(nobody.pw_uid)
            if os.geteuid() == 0:
                raise RuntimeError("test must run as a non-root user")

        args = [str(ROOT / "install-linux"), "--agents", "--skip-packages", "--skip-mise",
                "--skip-shell", "--skip-plugins", "--yes"]
        for _ in range(2):
            result = subprocess.run(args, env=self.env, text=True, capture_output=True,
                                    preexec_fn=nonroot_with_umask)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = self.home / ".local/bin/opencode"
        self.assertEqual(target.read_bytes(), script)
        self.assertEqual(self.log.read_text().count("download"), 1)
        self.assertEqual(local_dir.stat().st_mode & 0o777, 0o750)
        self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")
        self.assertTrue((self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish").is_file())
        for relative in (".config", ".config/gh", ".config/gh-dash",
                         ".config/herdr", ".config/herdr-app"):
            self.assertEqual((self.home / relative).stat().st_mode & 0o777, 0o700, relative)
        self.assertEqual(target.stat().st_mode & 0o777, 0o755)
        self.assertEqual(list(target.parent.glob(".opencode-install-*")), [])

    def test_opencode_failures_preserve_files(self):
        (self.bin / "opencode").unlink()
        self.mock("copilot", "echo 1")
        self.mock("opencode", "exit 1")
        output = self.install("--ai-sandbox", success=False)
        self.assertIn("unusable or incompatible; expected 2.6.7", output)
        self.assertIn("back up or remove/migrate", output)
        self.assertFalse(self.log.exists())
        (self.bin / "opencode").unlink()
        local = self.home / ".local"
        local.symlink_to(self.case / "outside", target_is_directory=True)
        self.install("--ai-sandbox", success=False)
        self.assertFalse(self.log.exists())
        local.unlink()
        local_bin = local / "bin"
        local_bin.mkdir(parents=True)
        target = local_bin / "opencode"
        target.write_text("preserve")
        output = self.install("--ai-sandbox", success=False)
        self.assertIn("unusable or incompatible; expected 2.6.7", output)
        self.assertIn("back up or remove/migrate", output)
        self.assertEqual(target.read_text(), "preserve")
        self.assertFalse(self.log.exists())

    def test_existing_opencode_version_checked_before_changes(self):
        local_bin = self.home / ".local/bin"
        local_bin.mkdir(parents=True)
        target = local_bin / "opencode"
        for location in ("local", "path"):
            for version in ("1.19.6", "opencode v1.19.6", "0.0.55", "2.0.0", "2.6.6",
                            "2.6.7", "opencode 2.6.7", "opencode v2.6.7-dev",
                            "", "opencode v2.6.7\nother"):
                with self.subTest(location=location, version=version):
                    self.mock("opencode", "printf '%s\\n' " + repr(version))
                    if location == "local":
                        target.write_text((self.bin / "opencode").read_text())
                        target.chmod(0o755)
                        before = target.read_bytes()
                    else:
                        before = (self.bin / "opencode").read_bytes()
                    output = self.install("--ai-sandbox", "--aperture", success=False)
                    self.assertIn("unusable or incompatible; expected 2.6.7", output)
                    self.assertIn("back up or remove/migrate", output)
                    self.assertEqual((target if location == "local" else self.bin / "opencode").read_bytes(), before)
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".config").exists())
                    if target.exists():
                        target.unlink()
            self.mock("opencode", 'echo "opencode v2.6.7"')
            if location == "local":
                target.write_text((self.bin / "opencode").read_text())
                target.chmod(0o755)
            self.install("--ai-sandbox", "--aperture", "--skip-packages", "--dry-run")
            self.assertFalse(self.log.exists())
            self.assertFalse((self.home / ".config").exists())
            if target.exists():
                target.unlink()

    def test_opencode_version_rechecked_after_packages(self):
        self.mock("apt-get", 'printf "#!/bin/sh\\necho 1.19.6\\n" >"$HOME/../bin/opencode"; '
                             'chmod +x "$HOME/../bin/opencode"')
        output = self.install("--ai-sandbox", "--aperture", success=False)
        self.assertIn("unusable or incompatible; expected 2.6.7", output)
        self.assertIn("back up or remove/migrate", output)
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse((self.home / ".copilot").exists())

    def test_opencode_checksum_download_failure_and_dry_run(self):
        (self.bin / "opencode").unlink()
        self.mock("copilot", "echo 1")
        output = self.install("--ai-sandbox", "--skip-packages", "--dry-run")
        self.assertIn("[dry-run] Download and verify the pinned OpenCode release", output)
        self.assertEqual(list(self.home.iterdir()), [])
        spec = importlib.util.spec_from_file_location("sandbox_config_failure", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        def invalid_download(command, **kwargs):
            Path(command[command.index("--output") + 1]).write_bytes(b"bad")
            return subprocess.CompletedProcess(command, 0)

        previous = os.umask(0o777)
        try:
            with mock.patch.object(module.subprocess, "run", side_effect=invalid_download):
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    module.install_opencode(self.home)
            self.assertEqual(os.umask(0o777), 0o777)
        finally:
            os.umask(previous)
        with mock.patch.object(module.subprocess, "run", side_effect=subprocess.CalledProcessError(22, "curl")):
            with self.assertRaises(subprocess.CalledProcessError):
                module.install_opencode(self.home)
        self.assertFalse((self.home / ".local/bin/opencode").exists())
        self.assertEqual(list((self.home / ".local/bin").iterdir()), [])

    def test_opencode_rejects_bad_archive_and_unusable_binary(self):
        spec = importlib.util.spec_from_file_location("sandbox_config_bad_archive", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fixture = self.case / "release.tar.gz"
        for name, script in (("../opencode", b"bad"),
                             ("opencode", b"#!/bin/sh\nexit 1\n"),
                             ("opencode", b'#!/bin/sh\nprintf "1.19.6\\n"\n')):
            with self.subTest(name=name, script=script):
                with tarfile.open(fixture, "w:gz") as archive:
                    member = tarfile.TarInfo(name)
                    member.size = len(script)
                    archive.addfile(member, io.BytesIO(script))
                digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
                def download(command, **kwargs):
                    if command[0] == "curl":
                        shutil.copyfile(fixture, command[command.index("--output") + 1])
                        return subprocess.CompletedProcess(command, 0)
                    return real_run(command, **kwargs)
                real_run = module.subprocess.run
                with mock.patch.object(module.os, "uname",
                                       return_value=mock.Mock(sysname="Linux", machine="x86_64")), \
                     mock.patch.dict(module.OPENCODE_ASSETS, {
                         "x86_64": ("fixture.tar.gz", digest)}), \
                     mock.patch.object(module.subprocess, "run", side_effect=download):
                    with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                        module.install_opencode(self.home)
                self.assertEqual(list((self.home / ".local/bin").iterdir()), [])

    def test_sandbox_opt_out_and_sudo_home(self):
        self.install("--ai-sandbox")
        commands = self.log.read_text()
        self.assertIn("apt:install -y --no-install-recommends ca-certificates curl xz-utils python3", commands)
        self.assertNotIn(" fish ", commands)
        self.assertIn(f"curl:-fsSL https://gh.io/copilot-install HOME={self.home}", commands)
        self.assertIn(f"installer:VERSION=v1.0.119 PREFIX={self.home}/.local HOME={self.home}", commands)
        self.assertNotIn("mise:", commands)
        self.assertFalse((self.home / ".copilot").exists())
        self.assertFalse((self.home / ".config/fish/conf.d/dotfiles-aperture.fish").exists())
        self.assertTrue((self.home / ".local/bin/copilot").exists())
        if shutil.which("fish"):
            result = subprocess.run(["fish", "-c", 'set -q COPILOT_PROVIDER_TYPE; and exit 1; command -s copilot'],
                                    env=self.env, text=True, capture_output=True, check=True)
            self.assertEqual(result.stdout.strip(), str(self.home / ".local/bin/copilot"))
        self.install("--ai-sandbox", "--skip-packages")
        self.assertEqual(commands.count("curl:"), self.log.read_text().count("curl:"))

    def test_named_user_homes_through_sudo(self):
        for username in ("ubuntu", "alice"):
            with self.subTest(username=username):
                home = self.case / username
                home.mkdir()
                self.env["HOME"] = str(home)
                self.env["USER"] = username
                self.install("--ai-sandbox", "--aperture")
                self.assertTrue((home / ".local/bin/copilot").exists())
                self.assertTrue((home / ".copilot/mcp-config.json").is_file())
                self.assertIn(f"HOME={home}", self.log.read_text())

    def test_arch_sandbox_packages(self):
        self.release.write_text('ID=arch\nPRETTY_NAME="Arch"\n')
        self.install("--ai-sandbox")
        self.assertIn("pacman:-Syu --needed --noconfirm ca-certificates curl fish python",
                      self.log.read_text())

    def test_download_failure_does_not_enable_aperture(self):
        self.mock("curl", "exit 22")
        self.install("--ai-sandbox", "--aperture", "--skip-packages", success=False)
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse((self.home / ".copilot").exists())

    def test_aperture_merge_rerun_and_real_fish(self):
        self.env["XDG_CONFIG_HOME"] = str(self.home / "custom-config")
        fish_dir = self.home / "custom-config/fish"
        fish_dir.mkdir(parents=True)
        (fish_dir / "config.fish").write_text("set -gx EXISTING_FISH_CONFIG yes\n")
        copilot = self.home / ".copilot"
        copilot.mkdir()
        config = copilot / "mcp-config.json"
        config.write_text('{"extra": true, "mcpServers": {"other": {"command": "existing"}}}')
        self.install("--ai-sandbox", "--aperture", "--skip-packages")
        data = json.loads(config.read_text())
        self.assertEqual(data["mcpServers"]["aperture"], SERVER)
        self.assertEqual(data["mcpServers"]["other"], {"command": "existing"})
        self.assertTrue(data["extra"])
        before = config.read_bytes()
        self.install("--ai-sandbox", "--aperture", "--skip-packages")
        self.assertEqual(config.read_bytes(), before)
        if not shutil.which("fish"):
            self.skipTest("fish is unavailable")
        result = subprocess.run(["fish", "-c", 'printf "%s\\n" "$EXISTING_FISH_CONFIG" '
                                 '"$COPILOT_PROVIDER_TYPE" "$COPILOT_PROVIDER_BASE_URL" '
                                 '"$COPILOT_PROVIDER_API_KEY" "$COPILOT_OFFLINE" "$COPILOT_MODEL"; '
                                 'command -s copilot'], env=self.env, text=True,
                                capture_output=True, check=True)
        self.assertEqual(result.stdout.splitlines(), [
            "yes", "anthropic", "https://ai.corp.ts.net", "not-needed", "true",
            "anthropic/claude-opus-5-5", str(self.home / ".local/bin/copilot")])

    def test_existing_local_bin_is_moved_before_other_copilot(self):
        if not shutil.which("fish"):
            self.skipTest("fish is unavailable")
        local_bin = self.home / ".local/bin"
        local_bin.mkdir(parents=True)
        for directory in (self.bin, local_bin):
            executable = directory / "copilot"
            executable.write_text("#!/bin/sh\nexit 0\n")
            executable.chmod(0o755)
        self.env["PATH"] += f":{local_bin}"
        self.configure("--apply")
        result = subprocess.run(
            ["fish", "-c", 'command -s copilot; string join ":" $PATH'],
            env=self.env, text=True, capture_output=True, check=True,
        )
        selected, path = result.stdout.splitlines()
        self.assertEqual(selected, str(local_bin / "copilot"))
        expected = [str(local_bin), str(self.bin), "/usr/bin", "/bin"]
        self.assertEqual([entry for entry in path.split(":") if entry in expected], expected)

    def test_upgrade_old_path_profile(self):
        profile = self.home / ".config/fish/conf.d/dotfiles-ai-sandbox.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text('# Linux AI sandbox: make the user-local Copilot CLI available.\n'
                           'fish_add_path --path "$HOME/.local/bin"\n')
        self.configure("--apply")
        self.assertIn('fish_add_path --path --move "$HOME/.local/bin"', profile.read_text())

    def test_external_fish_profiles_with_linked_config_and_idempotency(self):
        fish = self.home / ".config/fish"
        fish.parent.mkdir()
        fish.symlink_to(ROOT / "fish", target_is_directory=True)
        directory = self.home / ".local/share/dotfiles-sandbox/fish"
        args = ("--aperture", "--fish-profile-dir", str(directory))
        self.configure("--check", *args)
        self.assertFalse(directory.exists())
        self.configure("--apply", *args)
        profiles = [directory / "dotfiles-ai-sandbox.fish", directory / "dotfiles-aperture.fish"]
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in profiles]
        self.configure("--check", *args)
        self.configure("--apply", *args)
        self.assertEqual(before, [(path.read_bytes(), path.stat().st_mtime_ns) for path in profiles])
        for path in profiles:
            self.assertFalse((ROOT / "fish/conf.d" / path.name).exists())
        profiles[1].write_text("custom\n")
        self.assertIn("Conflicting Fish profile", self.configure("--check", *args, success=False))
        self.assertIn("Conflicting Fish profile", self.configure("--apply", *args, success=False))
        self.assertEqual(profiles[1].read_text(), "custom\n")

    def test_external_fish_profile_symlinks_are_rejected(self):
        directory = self.home / "profiles"
        directory.symlink_to(self.case / "elsewhere", target_is_directory=True)
        args = ("--fish-profile-dir", str(directory))
        for action in ("--check", "--apply"):
            self.assertIn("Refusing symlink", self.configure(action, *args, success=False))
            self.assertIn("Path must be absolute",
                          self.configure(action, "--fish-profile-dir", "relative", success=False))
        directory.unlink()
        directory.mkdir()
        (directory / "dotfiles-ai-sandbox.fish").symlink_to(self.case / "elsewhere")
        for action in ("--check", "--apply"):
            self.assertIn("Refusing symlink", self.configure(action, *args, success=False))
        self.assertIn("--fish-profile-dir requires --check or --apply",
                      self.configure("--check-codex-install", *args, success=False))

    def test_shared_fish_loader_only_sources_external_generated_profiles(self):
        fish_executable = shutil.which("fish")
        if not fish_executable:
            self.skipTest("fish is unavailable")
        fish = self.home / ".config/fish"
        fish.parent.mkdir()
        fish.symlink_to(ROOT / "fish", target_is_directory=True)
        loader = fish / "conf.d/dotfiles-sandbox-loader.fish"
        command = f"source {shlex.quote(str(loader))}; printf '%s\\n' \"$COPILOT_PROVIDER_TYPE\" \"$UNEXPECTED_PROFILE\""
        run = lambda: subprocess.run([fish_executable, "--no-config", "-c", command], env=self.env,
                                     text=True, capture_output=True, check=True)
        self.assertEqual(run().stdout.splitlines(), ["", ""])
        directory = self.home / ".local/share/dotfiles-sandbox/fish"
        self.configure("--apply", "--aperture", "--fish-profile-dir", str(directory))
        (directory / "mise.fish").write_text("set -gx UNEXPECTED_PROFILE loaded\n")
        result = run()
        self.assertEqual(result.stdout.splitlines(), ["anthropic", ""])
        self.assertEqual(result.stderr, "")

    def test_fish_overrides_are_reported(self):
        if not shutil.which("fish"):
            self.skipTest("fish is unavailable")
        fish_dir = self.home / ".config/fish"
        (fish_dir / "conf.d").mkdir(parents=True)
        (fish_dir / "conf.d/zz-override.fish").write_text(
            "set -gx COPILOT_PROVIDER_TYPE conf-override\n")
        (fish_dir / "config.fish").write_text(
            "set -gx COPILOT_PROVIDER_TYPE config-override\n")
        output = self.configure("--apply", "--aperture")
        self.assertIn("Fish startup files can override the Aperture provider settings", output)
        self.assertIn("resolve any overrides", output)
        self.assertIn("Fish startup files can override the sandbox PATH", output)
        self.assertIn("resolves to your intended Copilot executable", output)
        result = subprocess.run(["fish", "-c", "echo $COPILOT_PROVIDER_TYPE"],
                                env=self.env, text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.strip(), "config-override")
        (fish_dir / "config.fish").unlink()
        result = subprocess.run(["fish", "-c", "echo $COPILOT_PROVIDER_TYPE"],
                                env=self.env, text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.strip(), "conf-override")

    def test_mcp_write_failure_does_not_enable_aperture(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        write_file = module.write_file

        def fail_mcp(path, content, expected=None):
            if path.name == "mcp-config.json":
                raise OSError("simulated MCP write failure")
            write_file(path, content, expected)

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(sys, "argv", [str(CONFIG), "--apply", "--aperture"]), \
             mock.patch.object(module, "write_file", side_effect=fail_mcp):
            with self.assertRaisesRegex(OSError, "simulated MCP write failure"):
                module.main()
        self.assertFalse((self.home / ".config/fish/conf.d/dotfiles-aperture.fish").exists())

    def test_rejects_bad_json_and_conflicts_before_install(self):
        copilot = self.home / ".copilot"
        copilot.mkdir()
        config = copilot / "mcp-config.json"
        for text in ('{', '[]', '{"mcpServers":[]}',
                     '{"mcpServers":{"aperture":{"url":"other"}}}',
                     '{"mcpServers":{},"mcpServers":{}}',
                     '{"value":NaN}'):
            with self.subTest(text=text):
                config.write_text(text)
                self.install("--ai-sandbox", "--aperture", success=False)
                self.assertEqual(config.read_text(), text)
                self.assertFalse(self.log.exists())
                self.assertFalse((self.home / ".config").exists())

    def test_symlink_and_profile_conflicts(self):
        fish = self.home / ".config/fish"
        fish.parent.mkdir()
        fish.symlink_to(ROOT / "fish", target_is_directory=True)
        self.install("--ai-sandbox", "--aperture", "--skip-packages", success=False)
        fish.unlink()
        conf = fish / "conf.d"
        conf.mkdir(parents=True)
        profile = conf / "dotfiles-aperture.fish"
        profile.write_text("custom\n")
        self.install("--ai-sandbox", "--aperture", "--skip-packages", success=False)
        self.assertEqual(profile.read_text(), "custom\n")
        profile.unlink()
        copilot = self.home / ".copilot"
        copilot.mkdir()
        (copilot / "mcp-config.json").symlink_to(self.case / "missing")
        self.install("--ai-sandbox", "--aperture", "--skip-packages", success=False)
        self.assertFalse(self.log.exists())

    def test_flags_dry_run_and_codespaces(self):
        self.install("--aperture", success=False)
        self.install("--ai-sandbox", "--ai-tools", success=False)
        self.env["CODESPACES"] = "true"
        self.install("--ai-sandbox", success=False)
        self.env.pop("CODESPACES")
        output = self.install("--ai-sandbox", "--aperture", "--dry-run")
        self.assertIn("[dry-run]", output)
        self.assertNotIn("apt:", self.log.read_text())
        self.assertNotIn("curl:", self.log.read_text())
        self.assertFalse((self.home / ".config").exists())

    def test_custom_copilot_home_and_other_user_home(self):
        self.env["COPILOT_HOME"] = str(self.home / "custom-copilot")
        self.configure("--apply", "--aperture")
        self.assertEqual(json.loads((self.home / "custom-copilot/mcp-config.json").read_text())
                         ["mcpServers"]["aperture"], SERVER)
        self.assertFalse((self.home / ".copilot").exists())
        self.env["XDG_CONFIG_HOME"] = "relative"
        self.configure("--check", success=False)

    def test_codex_config_merge_and_rerun(self):
        self.env["CODEX_HOME"] = str(self.home / "custom-codex")
        path = self.home / "custom-codex/config.toml"
        path.parent.mkdir()
        original = ('# user settings\nmodel = "custom"\n\n[model_providers.other]\n'
                    'name = "Other" # keep comment\n\n[model_providers.aperture]\n'
                    'name = "Aperture Proxy" # keep this too\nextra = true\n'
                    '\n[mcp_servers.other]\ncommand = "other"\n')
        path.write_text(original)
        self.configure("--check", "--aperture")
        self.assertEqual(path.read_text(), original)
        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
        self.configure("--apply", "--aperture")
        result = path.read_text()
        data = tomlkit.parse(result).unwrap()
        self.assertLess(result.index('model_provider = "aperture"'), result.index("[model_providers.other]"))
        self.assertIn('# keep comment', result)
        self.assertIn('# keep this too', result)
        self.assertEqual(data["model"], "custom")
        self.assertEqual(data["model_providers"]["other"]["name"], "Other")
        self.assertEqual(data["model_providers"]["aperture"], {
            "name": "Aperture Proxy", "base_url": "https://ai.corp.ts.net/v1",
            "wire_api": "responses", "extra": True})
        self.assertEqual(data["mcp_servers"]["aperture"]["url"], "https://ai.corp.ts.net/v1/mcp")
        self.assertEqual(data["mcp_servers"]["other"]["command"], "other")
        self.configure("--apply", "--aperture")
        self.assertEqual(path.read_text(), result)
        self.assertFalse((self.home / ".codex").exists())

    def test_codex_invalid_and_conflicting_config(self):
        path = self.home / ".codex/config.toml"
        path.parent.mkdir()
        for text in ('[bad', 'model_provider = "other"\n',
                     '[model_providers.aperture]\nwire_api = "chat"\n',
                     '[mcp_servers.aperture]\nurl = "elsewhere"\n',
                     'model_providers = "wrong"\n',
                     'model_provider = "aperture"\nmodel_provider = "aperture"\n'):
            with self.subTest(text=text):
                path.write_text(text)
                self.install("--ai-sandbox", "--aperture", success=False)
                self.assertEqual(path.read_text(), text)
                self.assertFalse(self.log.exists())
                self.assertFalse((self.home / ".config").exists())

    def test_codex_mcp_transport_conflicts_preserve_config(self):
        path = self.home / ".codex/config.toml"
        path.parent.mkdir()
        for field in ('command = "my-server"', 'args = []', 'env = {}',
                      'env_vars = []', 'cwd = "/work"', 'bearer_token = "token"',
                      'enabled = false', 'enabled = 1'):
            for url in ('', 'url = "https://ai.corp.ts.net/v1/mcp"\n'):
                with self.subTest(field=field, url=url):
                    text = f'# keep this\n[mcp_servers.aperture]\n{url}{field} # user value\n'
                    path.write_text(text)
                    for action in ("--check", "--apply"):
                        output = self.configure(action, "--aperture", success=False)
                        self.assertIn("Conflicting Codex MCP", output)
                        self.assertEqual(path.read_text(), text)
                    self.assertFalse((self.home / ".config").exists())
                    self.assertFalse((self.home / ".copilot").exists())

    def test_codex_enabled_http_server_is_preserved(self):
        path = self.home / ".codex/config.toml"
        path.parent.mkdir()
        path.write_text('[mcp_servers.aperture]\nenabled = true # keep\n'
                        'url = "https://ai.corp.ts.net/v1/mcp"\n'
                        'startup_timeout_sec = 10\n'
                        '[mcp_servers.aperture.http_headers]\nX-Custom = "value"\n')
        self.configure("--apply", "--aperture")
        result = path.read_text()
        self.assertIn('enabled = true # keep', result)
        self.assertEqual(tomlkit.parse(result)["mcp_servers"]["aperture"]
                         ["http_headers"]["X-Custom"], "value")
        self.configure("--apply", "--aperture")
        self.assertEqual(path.read_text(), result)

    def test_codex_dotted_and_inline_tables(self):
        path = self.home / ".codex/config.toml"
        path.parent.mkdir()
        for text in ('model_providers.other.name = "foo" # keep\n',
                     'model_providers = { other = { name = "foo" } } # keep\n'):
            with self.subTest(text=text):
                path.write_text(text)
                self.configure("--apply", "--aperture")
                result = path.read_text()
                parsed = tomlkit.parse(result).unwrap()
                self.assertEqual(parsed["model_provider"], "aperture")
                self.assertEqual(parsed["model_providers"]["other"]["name"], "foo")
                self.assertEqual(parsed["model_providers"]["aperture"]["wire_api"], "responses")
                self.assertIn("# keep", result)

    def test_codex_split_tables_merge_and_rerun(self):
        path = self.home / ".codex/config.toml"
        path.parent.mkdir()
        original = ('# preserve root\n[model_providers.aperture]\n'
                    'name = "Aperture Proxy" # keep provider\n'
                    '[model_providers.other]\nname = "Other"\n'
                    '[model_providers.aperture.http_headers]\nX-Provider = "value"\n'
                    '[mcp_servers.aperture]\nenabled = true # keep enabled\n'
                    '[mcp_servers.other]\ncommand = "other"\n'
                    '[mcp_servers.aperture.http_headers]\nX-Server = "value" # keep header\n')
        path.write_text(original)
        self.configure("--check", "--aperture")
        self.assertEqual(path.read_text(), original)
        self.configure("--apply", "--aperture")
        result = path.read_text()
        data = tomlkit.parse(result).unwrap()
        self.assertEqual(data["model_provider"], "aperture")
        self.assertEqual(data["model_providers"]["aperture"]["wire_api"], "responses")
        self.assertEqual(data["model_providers"]["aperture"]["http_headers"]["X-Provider"], "value")
        self.assertEqual(data["mcp_servers"]["aperture"]["url"], "https://ai.corp.ts.net/v1/mcp")
        self.assertEqual(data["mcp_servers"]["aperture"]["http_headers"]["X-Server"], "value")
        self.assertEqual(data["mcp_servers"]["other"]["command"], "other")
        for comment in ("# preserve root", "# keep provider", "# keep enabled", "# keep header"):
            self.assertIn(comment, result)
        self.configure("--apply", "--aperture")
        self.assertEqual(path.read_text(), result)

    def test_codex_split_table_still_rejects_transport_conflict(self):
        path = self.home / ".codex/config.toml"
        path.parent.mkdir()
        text = ('[mcp_servers.aperture]\ncommand = "my-server"\n'
                '[mcp_servers.other]\ncommand = "other"\n'
                '[mcp_servers.aperture.http_headers]\nX = "value"\n')
        path.write_text(text)
        self.configure("--apply", "--aperture", success=False)
        self.assertEqual(path.read_text(), text)

    def test_codex_write_failure_does_not_enable_profile(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        write_file = module.write_file

        def fail_codex(path, content, expected=None):
            if path.name == "config.toml":
                raise OSError("simulated Codex write failure")
            write_file(path, content, expected)

        with mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch.object(sys, "argv", [str(CONFIG), "--apply", "--aperture"]), \
             mock.patch.object(module, "write_file", side_effect=fail_codex):
            with self.assertRaisesRegex(OSError, "simulated Codex write failure"):
                module.main()
        self.assertFalse((self.home / ".config/fish/conf.d/dotfiles-aperture.fish").exists())

    def test_codex_install_rerun_and_failure(self):
        (self.bin / "codex").unlink()
        self.mock("copilot", 'echo "copilot 1.0"')
        self.mock_codex_installer()
        self.env["CODEX_HOME"] = str(self.home / "custom-codex")
        standalone = self.home / "custom-codex/packages/standalone"
        profile = self.home / ".bashrc"
        profile.write_text("# >>> Codex installer >>>\nuser settings\n# <<< Codex installer <<<\n")
        local_bin = self.home / ".local/bin"
        local_bin.mkdir(parents=True)
        (local_bin / ".codex.user").write_text("keep")
        (local_bin / "codex-code-mode-host").write_text("keep host")
        self.install("--ai-sandbox", "--skip-packages", "--aperture")
        self.assertIn(f"codex-installer:{standalone}/dotfiles-bin:1:{standalone}/dotfiles-home",
                      self.log.read_text())
        self.assertIn("user settings", profile.read_text())
        self.assertEqual((local_bin / ".codex.user").read_text(), "keep")
        self.assertEqual((local_bin / "codex-code-mode-host").read_text(), "keep host")
        self.assertTrue((local_bin / "codex").is_symlink())
        self.assertEqual((local_bin / "codex").resolve(),
                         standalone / "releases/test-release/bin/codex")
        self.install("--ai-sandbox", "--skip-packages", "--aperture")
        self.assertEqual(self.log.read_text().count("codex-installer:"), 1)
        target = self.home / ".local/bin/codex"
        target.unlink()
        target.write_text("bad")
        target.chmod(0o644)
        self.install("--ai-sandbox", "--skip-packages", success=False)
        self.assertEqual(target.read_text(), "bad")
        target.write_text("#!/bin/sh\nexit 1\n")
        target.chmod(0o755)
        self.install("--ai-sandbox", "--skip-packages", success=False)
        self.assertEqual(target.read_text(), "#!/bin/sh\nexit 1\n")
        target.unlink()
        self.install("--ai-sandbox", "--skip-packages", success=False)

    def test_codex_install_and_rerun_as_nonroot_with_restrictive_umask(self):
        (self.bin / "codex").unlink()
        self.mock("copilot", 'echo "copilot 1.0"')
        self.mock_codex_installer()
        local_dir = self.home / ".local"
        codex_home = self.home / "custom-codex"
        for path in (local_dir, codex_home):
            path.mkdir(mode=0o750)
            path.chmod(0o750)
        self.log.write_text("")
        self.log.chmod(0o600)
        self.env["CODEX_HOME"] = str(codex_home)

        root = os.geteuid() == 0
        if root:
            nobody = pwd.getpwnam("nobody")
            self.fixture_path.chmod(0o755)
            for path in (self.case, self.home, local_dir, codex_home, self.log):
                os.chown(path, nobody.pw_uid, nobody.pw_gid)

        def nonroot_with_umask():
            os.umask(0o777)
            if root:
                os.setgroups([])
                os.setgid(nobody.pw_gid)
                os.setuid(nobody.pw_uid)
            if os.geteuid() == 0:
                raise RuntimeError("test must run as a non-root user")

        args = [str(INSTALLER), "--ai-sandbox", "--skip-packages", "--aperture", "--yes"]
        for _ in range(2):
            result = subprocess.run(args, env=self.env, text=True, capture_output=True,
                                    preexec_fn=nonroot_with_umask)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        target = self.home / ".local/bin/codex"
        result = subprocess.run([str(target), "--version"], env=self.env, text=True,
                                capture_output=True, preexec_fn=nonroot_with_umask)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "codex 1.0")
        self.assertEqual(self.log.read_text().count("codex-installer:"), 1)
        for path in (local_dir, codex_home):
            self.assertEqual(path.stat().st_mode & 0o777, 0o750)
        standalone = codex_home / "packages/standalone"
        for path in (self.home / ".local/bin", codex_home / "packages", standalone,
                     standalone / "dotfiles-bin", standalone / "dotfiles-home",
                     standalone / "releases", standalone / "releases/test-release/bin"):
            with self.subTest(path=path):
                self.assertEqual(path.stat().st_mode & 0o777, 0o700)

    def test_codex_partial_installs_are_preserved_before_packages(self):
        (self.bin / "codex").unlink()
        self.mock("copilot", 'echo "copilot 1.0"')
        self.mock_codex_installer()
        self.env["CODEX_HOME"] = str(self.home / "custom-codex")
        standalone = self.home / "custom-codex/packages/standalone"
        for item in ("current", "releases/incomplete/data", "releases/.staging.user/data",
                     ".current.user", "install.lock", "selection-history"):
            with self.subTest(item=item):
                path = standalone / item
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("user data")
                output = self.install("--ai-sandbox", success=False)
                self.assertIn("partial state", output)
                self.assertEqual(path.read_text(), "user data")
                self.assertFalse(self.log.exists())
                shutil.rmtree(standalone)

    def test_codex_installer_checksum_and_partial_failure(self):
        (self.bin / "codex").unlink()
        self.mock("copilot", 'echo "copilot 1.0"')
        self.mock_codex_installer()
        self.mock("sha256sum", 'cat >/dev/null; echo "bad  -"')
        output = self.install("--ai-sandbox", "--skip-packages", success=False)
        self.assertIn("checksum mismatch", output)
        self.assertFalse((self.home / ".codex").exists())
        self.assertNotIn("codex-installer:", self.log.read_text())
        self.mock_codex_installer()
        self.mock("curl", """cat <<'EOF'
mkdir -p "$CODEX_HOME/packages/standalone/releases/incomplete"
echo keep >"$CODEX_HOME/packages/standalone/releases/incomplete/user"
exit 9
EOF""")
        self.install("--ai-sandbox", "--skip-packages", success=False)
        partial = self.home / ".codex/packages/standalone/releases/incomplete/user"
        self.assertEqual(partial.read_text(), "keep\n")
        self.install("--ai-sandbox", "--skip-packages", success=False)
        self.assertEqual(partial.read_text(), "keep\n")

    def test_codex_unusable_path_and_symlinked_paths_fail_closed(self):
        self.mock("codex", "exit 1")
        output = self.install("--ai-sandbox", "--skip-packages", success=False)
        self.assertIn("Codex on PATH is not usable", output)
        (self.bin / "codex").unlink()
        self.env["CODEX_HOME"] = str(self.home / "custom-codex")
        (self.home / "custom-codex").symlink_to(self.case / "elsewhere", target_is_directory=True)
        self.install("--ai-sandbox", "--skip-packages", success=False)
        self.assertFalse(self.log.exists())

    def test_codex_symlink_parent_traversal_is_rejected_before_install(self):
        (self.bin / "codex").unlink()
        self.mock("copilot", 'echo "copilot 1.0"')
        self.mock_codex_installer()
        outside = self.case / "outside"
        child = outside / "child"
        child.mkdir(parents=True)
        link = self.home / "link"
        link.symlink_to(child, target_is_directory=True)
        raw_home = f"{link}/../codex"
        outside_home = outside / "codex"
        protected = outside_home / "packages/standalone/releases/incomplete/data"
        protected.parent.mkdir(parents=True)
        protected.write_text("unrelated release")
        (outside_home / "packages/standalone/current").write_text("unrelated selection")
        for unsafe in (raw_home, f"{link}/./../codex", f"{link}/../../outside/codex"):
            self.env["CODEX_HOME"] = unsafe
            for args in (("--ai-sandbox", "--skip-packages"),
                         ("--ai-sandbox", "--skip-packages", "--dry-run"),
                         ("--ai-sandbox", "--skip-packages", "--aperture")):
                with self.subTest(path=unsafe, args=args):
                    output = self.install(*args, success=False)
                    self.assertIn("parent-directory component", output)
                    self.assertFalse(self.log.exists())
                    self.assertFalse((self.home / ".config").exists())
                    self.assertFalse((self.home / "codex").exists())
                    self.assertEqual(protected.read_text(), "unrelated release")
                    self.assertEqual((outside_home / "packages/standalone/current").read_text(),
                                     "unrelated selection")
        self.env["CODEX_HOME"] = raw_home
        for action in ("--check", "--apply", "--check-codex-install",
                       "--reserve-codex-install", "--publish-codex-install"):
            with self.subTest(action=action):
                args = (action, "--aperture") if action in ("--check", "--apply") else (action,)
                self.configure(*args, success=False)
                self.assertEqual(protected.read_text(), "unrelated release")

    def test_parent_components_rejected_for_all_config_roots(self):
        parent = self.case / "parent"
        parent.mkdir()
        link = self.home / "link"
        link.symlink_to(parent, target_is_directory=True)
        for key in ("HOME", "XDG_CONFIG_HOME", "COPILOT_HOME", "CODEX_HOME"):
            with self.subTest(key=key):
                original = self.env.get(key)
                self.env[key] = f"{link}/../other"
                output = self.configure("--check", "--aperture", success=False)
                self.assertIn("parent-directory component", output)
                self.assertFalse((self.case / "other").exists())
                if original is None:
                    self.env.pop(key)
                else:
                    self.env[key] = original

    def test_parent_components_rejected_on_codex_rerun(self):
        self.mock("copilot", 'echo "copilot 1.0"')
        self.env["CODEX_HOME"] = f"{self.home}/normal/../custom"
        self.install("--ai-sandbox", "--skip-packages", "--aperture", success=False)
        self.assertFalse((self.home / "custom").exists())
        self.assertFalse((self.home / ".config").exists())

    def test_codex_publish_never_replaces_target_or_links_outside(self):
        private_bin = self.home / ".codex/packages/standalone/dotfiles-bin"
        private_bin.mkdir(parents=True)
        outside = self.case / "other-codex"
        outside.write_text("#!/bin/sh\nexit 0\n")
        outside.chmod(0o755)
        executable = private_bin / "codex"
        executable.symlink_to(outside)
        self.configure("--publish-codex-install", success=False)
        self.assertFalse((self.home / ".local/bin/codex").exists())
        executable.unlink()
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        target = self.home / ".local/bin/codex"
        target.parent.mkdir(parents=True)
        target.write_text("user executable")
        self.configure("--publish-codex-install", success=False)
        self.assertEqual(target.read_text(), "user executable")

    def test_codex_opt_out_and_symlink(self):
        self.env["CODEX_HOME"] = "relative"
        self.configure("--apply")
        self.configure("--check", "--aperture", success=False)
        self.env["CODEX_HOME"] = str(self.home / ".codex")
        (self.home / ".codex").symlink_to(self.case / "other", target_is_directory=True)
        self.configure("--check", "--aperture", success=False)

    def test_codex_install_failure_does_not_configure(self):
        (self.bin / "codex").unlink()
        self.mock("copilot", 'echo "copilot 1.0"')
        self.mock("curl", "exit 22")
        self.install("--ai-sandbox", "--skip-packages", "--aperture", success=False)
        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.home / ".copilot").exists())
        self.assertFalse((self.home / ".config").exists())

    def test_missing_tomlkit_is_reported_without_home_changes(self):
        self.mock("python3", 'exec env -u PYTHONPATH /usr/bin/python3 -S "$@"')
        blocked = self.case / "blocked"
        blocked.mkdir()
        (blocked / "tomlkit.py").write_text('raise ImportError("blocked for test")\n')
        self.env["PYTHONPATH"] = str(blocked)
        output = self.install("--ai-sandbox", "--skip-packages", "--aperture", success=False)
        self.assertIn("tomlkit is required", output)
        self.assertIn("neither PATH python3 nor /usr/bin/python3 can import it", output)
        output = self.install("--ai-sandbox", "--aperture", "--dry-run")
        self.assertIn("Codex conflict checks cannot run in this dry run", output)
        self.assertEqual(list(self.home.iterdir()), [])
        output = self.install("--ai-sandbox", "--aperture", success=False)
        self.assertIn("resolve the interpreter or package installation before installing agents", output)
        self.assertNotIn("curl:", self.log.read_text())
        self.log.unlink()
        path = self.home / ".copilot/mcp-config.json"
        path.parent.mkdir()
        path.write_text("{")
        self.install("--ai-sandbox", "--aperture", success=False)
        self.assertNotIn("apt:", self.log.read_text() if self.log.exists() else "")

    def test_system_python_fallback_checks_and_applies(self):
        self.mock("python3", '''if [ "$1" = -c ]; then exit 1; fi
echo "unexpected PATH python execution" >>"$LOG"
exit 1''')
        self.env["CODEX_HOME"] = str(self.home / "custom-codex")
        path = self.home / "custom-codex/config.toml"
        path.parent.mkdir()
        path.write_text('[mcp_servers.aperture]\nenabled = false\n')
        path.chmod(0o640)
        self.install("--ai-sandbox", "--aperture", "--skip-packages", "--dry-run", success=False)
        self.assertEqual(path.read_text(), '[mcp_servers.aperture]\nenabled = false\n')
        self.assertFalse(self.log.exists())
        path.write_text('# preserve\n')
        self.install("--ai-sandbox", "--aperture", "--skip-packages", "--dry-run")
        self.assertEqual(path.read_text(), '# preserve\n')
        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())
        self.install("--ai-sandbox", "--aperture", "--skip-packages")
        self.assertIn('model_provider = "aperture"', path.read_text())
        self.assertIn('# preserve', path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertNotIn("unexpected PATH python execution", self.log.read_text())
        before = path.read_bytes()
        self.install("--ai-sandbox", "--aperture", "--skip-packages")
        self.assertEqual(path.read_bytes(), before)

    def test_system_python_fallback_after_package_install(self):
        blocked = self.case / "blocked"
        blocked.mkdir()
        (blocked / "tomlkit.py").write_text('raise ImportError("not installed yet")\n')
        pythonpath = self.env.get("PYTHONPATH")
        self.env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(blocked), pythonpath)))
        self.env["BLOCKED"] = str(blocked)
        self.mock("python3", 'if [ "$1" = -c ]; then exit 1; fi; exec /usr/bin/python3 "$@"')
        self.mock("apt-get", '''echo "apt:$*" >>"$LOG"
if [ "$1" = install ]; then rm "$BLOCKED/tomlkit.py"; fi''')
        output = self.install("--ai-sandbox", "--aperture")
        self.assertIn("Codex conflict checks require the package installation", output)
        self.assertIn("model_provider", (self.home / ".codex/config.toml").read_text())

    def test_opt_out_ignores_unrelated_copilot_home(self):
        self.env["COPILOT_HOME"] = "relative"
        self.configure("--apply")
        self.assertTrue((self.home / ".config/fish/conf.d/dotfiles-ai-sandbox.fish").is_file())

    def test_preserves_existing_copilot(self):
        target = self.home / ".local/bin/copilot"
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\necho 9.0.0\n")
        target.chmod(0o755)
        self.install("--ai-sandbox", "--skip-packages")
        self.assertEqual(target.read_text(), "#!/bin/sh\necho 9.0.0\n")
        self.assertNotIn("curl:", self.log.read_text() if self.log.exists() else "")

    def test_preserves_existing_copilot_on_path(self):
        target = self.bin / "copilot"
        target.write_text("#!/bin/sh\necho 9.0.0\n")
        target.chmod(0o755)
        self.install("--ai-sandbox", "--skip-packages")
        self.assertEqual(target.read_text(), "#!/bin/sh\necho 9.0.0\n")
        self.assertNotIn("curl:", self.log.read_text() if self.log.exists() else "")
        self.assertFalse((self.home / ".local/bin/copilot").exists())

    def test_dry_run_without_python(self):
        isolated = self.case / "isolated"
        isolated.mkdir()
        for name in ("bash", "dirname", "uname", "grep", "tail", "tr"):
            (isolated / name).symlink_to(shutil.which(name))
        for name in ("id", "sudo", "apt-get"):
            (isolated / name).symlink_to(self.bin / name)
        self.env["PATH"] = str(isolated)
        output = self.install("--ai-sandbox", "--dry-run")
        self.assertIn("python3 is not installed", output)
        self.assertFalse((self.home / ".config").exists())
        output = self.install("--ai-sandbox", "--aperture", success=False)
        self.assertIn("python3 is required to inspect Kilo Cloud account state", output)
        self.assertNotIn("apt:", self.log.read_text() if self.log.exists() else "")

    def test_exclusive_write_preserves_existing_candidate(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = self.case / "target"
        candidate = self.case / f".target.{os.getpid()}.new"
        candidate.write_text("someone else's file")
        with self.assertRaises(FileExistsError):
            module.write_file(target, "new")
        self.assertEqual(candidate.read_text(), "someone else's file")
        self.assertFalse(target.exists())

    def test_write_aborts_after_intervening_change(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = self.case / "target"
        target.write_text("changed")
        with self.assertRaisesRegex(ValueError, "changed during setup"):
            module.write_file(target, "new", "original")
        self.assertEqual(target.read_text(), "changed")

    def test_write_preserves_mode_and_keeps_fresh_files_private(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        existing = self.case / "existing"
        existing.write_text("original")
        existing.chmod(0o640)
        fresh = self.case / "fresh"
        previous = os.umask(0o077)
        try:
            module.write_file(existing, "updated", "original")
            module.write_file(fresh, "new")
        finally:
            os.umask(previous)
        self.assertEqual(existing.stat().st_mode & 0o7777, 0o640)
        self.assertEqual(existing.read_text(), "updated")
        self.assertEqual(fresh.stat().st_mode & 0o7777, 0o600)
        restricted = self.case / "restricted"
        previous = os.umask(0o777)
        try:
            module.write_file(restricted, "new")
        finally:
            os.umask(previous)
        self.assertEqual(restricted.stat().st_mode & 0o7777, 0o600)

    def test_restrictive_umask_creates_usable_config_and_lock(self):
        previous = os.umask(0o777)
        try:
            self.configure("--apply", "--aperture")
            self.configure("--apply", "--aperture")
        finally:
            os.umask(previous)
        for path in (self.home / ".dotfiles-ai-sandbox.lock",
                     self.home / ".codex/config.toml",
                     self.home / ".copilot/mcp-config.json",
                     self.home / ".config/fish/conf.d/dotfiles-ai-sandbox.fish",
                     self.home / ".config/fish/conf.d/dotfiles-aperture.fish"):
            with self.subTest(path=path):
                self.assertEqual(path.stat().st_mode & 0o7777, 0o600)
        for path in (self.home / ".codex", self.home / ".copilot",
                     self.home / ".config", self.home / ".config/fish",
                     self.home / ".config/fish/conf.d"):
            with self.subTest(path=path):
                self.assertEqual(path.stat().st_mode & 0o7777, 0o700)

    def test_existing_lock_mode_is_unchanged(self):
        lock = self.home / ".dotfiles-ai-sandbox.lock"
        lock.write_text("user-owned lock")
        lock.chmod(0o640)
        previous = os.umask(0o777)
        try:
            self.configure("--apply")
        finally:
            os.umask(previous)
        self.assertEqual(lock.stat().st_mode & 0o7777, 0o640)
        self.assertEqual(lock.read_text(), "user-owned lock")

    def test_new_lock_private_under_permissive_umask(self):
        previous = os.umask(0)
        try:
            self.configure("--apply")
        finally:
            os.umask(previous)
        self.assertEqual((self.home / ".dotfiles-ai-sandbox.lock").stat().st_mode & 0o7777, 0o600)

    def test_mode_update_failure_preserves_existing_file(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        target = self.case / "mode-failure"
        target.write_text("original")
        target.chmod(0o640)
        with mock.patch.object(module.os, "fchmod", side_effect=OSError("mode failure")):
            with self.assertRaisesRegex(OSError, "mode failure"):
                module.write_file(target, "new", "original")
        previous = os.umask(0o077)
        try:
            with mock.patch.object(module.os, "fchmod"):
                with self.assertRaisesRegex(ValueError, "Could not preserve configuration mode"):
                    module.write_file(target, "new", "original")
        finally:
            os.umask(previous)
        self.assertEqual(target.read_text(), "original")
        self.assertEqual(target.stat().st_mode & 0o7777, 0o640)
        self.assertFalse(target.with_name(f".{target.name}.{os.getpid()}.new").exists())

    def test_write_rechecks_after_candidate_creation(self):
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location("sandbox_config", CONFIG)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original_open = os.open
        for change in ("content", "replacement", "creation"):
            with self.subTest(change=change):
                target = self.case / f"target-{change}"
                expected = None if change == "creation" else "original"
                if expected is not None:
                    target.write_text(expected)
                replacement = self.case / "other-file"
                if change == "replacement":
                    replacement.write_text("original")

                def edit_after_check(*args, **kwargs):
                    fd = original_open(*args, **kwargs)
                    if change == "replacement":
                        os.replace(replacement, target)
                    else:
                        target.write_text("concurrent edit")
                    return fd

                with mock.patch.object(module.os, "open", side_effect=edit_after_check):
                    with self.assertRaisesRegex(ValueError, "changed during setup"):
                        module.write_file(target, "new", expected)
                self.assertEqual(target.read_text(),
                                 "original" if change == "replacement" else "concurrent edit")
                self.assertFalse(target.with_name(f".{target.name}.{os.getpid()}.new").exists())

    def test_check_does_not_create_lock(self):
        output = self.install("--ai-sandbox", "--dry-run")
        self.assertIn("dry-run", output)
        self.assertFalse((self.home / ".dotfiles-ai-sandbox.lock").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
