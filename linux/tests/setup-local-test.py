#!/usr/bin/env python3
import os
import errno
import pty
import pwd
import json
import re
import signal
import shlex
import configparser
import hashlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]

MISE_CONFIG_MOCK = """if [ "${1:-}" = config ]; then
    printf '%s %s\\n' "$0" "$*" >> "$FIXTURE_CONFIG_LOG"
    case "${2:-}:${4:-}" in
        ls:) [ "${3:-}" = --json ] || exit 1
            python3 -c 'import json, os; print(json.dumps([{"path": os.environ["MISE_GLOBAL_CONFIG_FILE"], "tools": ["npm:@mermaid-js/mermaid-cli"]}]))' ;;
        get:'tools."npm:@mermaid-js/mermaid-cli".version') printf '11.15.0\\n' ;;
        get:'tools."npm:@mermaid-js/mermaid-cli"')
            printf 'version = "11.15.0"\\nnode = "24"\\nallow_builds = ["puppeteer"]\\n' ;;
        *) exit 1 ;;
    esac
    exit 0
fi
"""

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


class LocalSetupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tempdir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tempdir.cleanup)
        cls.fixture = Path(tempdir.name)
        ruby = shutil.which("ruby")
        if not ruby:
            raise RuntimeError("Setup-local tests require Ruby with Psych and JSON")
        result = subprocess.run(
            [ruby, "-rpsych", "-rjson", "-e", "print RbConfig.ruby"], check=True,
            capture_output=True, text=True, env={"HOME": str(cls.fixture), "PATH": os.defpath},
        )
        cls.ruby = Path(result.stdout).resolve(strict=True)

    def setUp(self):
        self.case = self.fixture / self._testMethodName
        self.home = self.case / "home"
        self.bin = self.case / "bin"
        self.home.mkdir(parents=True)
        self.bin.mkdir()
        (self.bin / "ruby").symlink_to(self.ruby)
        if shutil.which("fish"):
            (self.bin / "fish").symlink_to(shutil.which("fish"))
        # Debian-family setup reuses this stand-in for the pinned official Fish.
        self.managed_fish = self.case / "usr-local-bin/fish"
        self.managed_fish.parent.mkdir()
        self.managed_fish.write_text('#!/bin/sh\necho "fish, version 4.9.3"\n')
        self.managed_fish.chmod(0o755)
        self.log = self.case / "mise-env"
        self.release = self.case / "release"
        self.release.write_text('ID=ubuntu\nPRETTY_NAME="Ubuntu"\n')
        self.env = os.environ.copy()
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
                    "COPILOT_HOME", "CODEX_HOME", "HERMES_HOME", "HERMES_DATA_DIR_SUFFIX", "CODESPACES",
                    "HERMES_MODEL", "HERMES_PROVIDER", "HERMES_INFERENCE_MODEL", "HERMES_TUI_PROVIDER",
                    "OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN",
                    "ANTHROPIC_BASE_URL",
                    "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT",
                    "PI_CODING_AGENT_DIR", "CLAUDE_CONFIG_DIR",
                    "KILO_CONFIG", "KILO_CONFIG_DIR", "KILO_CONFIG_CONTENT", "KILO_DB",
                    "KILO_TEST_HOME", "KILO_TEST_MANAGED_CONFIG_DIR"):
            self.env.pop(key, None)
        self.env.update(HOME=str(self.home), PATH=f"{self.bin}:/usr/bin:/bin",
                        INSTALL_LINUX_OS_RELEASE=str(self.release),
                        INSTALL_LINUX_FISH_PATH=str(self.managed_fish),
                        FIXTURE_CONFIG_LOG=str(self.case / "mise-config-calls"),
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
        self.fake_hermes()
        self.mock("mise", MISE_CONFIG_MOCK + f'if [ "$1" = --version ]; then echo "mise 2026"; exit; fi\n'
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
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o755)
        if name == "pi":
            version = re.search(r"\b\d+\.\d+\.\d+\b", body)
            (self.bin / "package.json").write_text(json.dumps({
                "name": "@earendil-works/pi-coding-agent",
                "version": version.group() if version else "1.7.0", "bin": {"pi": "pi"},
            }))

    def fake_hermes(self, version="Hermes Agent v0.23.6"):
        checkout = self.case / "existing-hermes"
        inner = checkout / ".hermes/bin/hermes"
        inner.parent.mkdir(parents=True, exist_ok=True)
        script = ("import os, re, sys\nimport contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                  "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n"
                  f"sys.path.insert(0, {str(checkout)!r})\nprint({version!r})\n")
        inner.write_text("#!/bin/sh\nexec " +
                         shlex.join([sys.executable, "-I", "-c", script]) + ' "$@"\n')
        inner.chmod(0o755)
        path = self.bin / "hermes"
        path.write_text("#!/bin/sh\nexec " + shlex.quote(str(inner)) + ' "$@"\n')
        path.chmod(0o755)

    def run_setup(self, *args, success=True):
        result = subprocess.run([str(ROOT / "linux/install.sh"), "--ai-sandbox",
                                 "--sandbox-mise", *args, "--yes"],
                                env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def run_full(self, *args, success=True, umask=-1):
        preexec = None
        if os.geteuid() == 0:
            self.fixture.chmod(0o755)
            for directory, dirs, files in os.walk(self.case, followlinks=False):
                os.chown(directory, 65534, 65534)
                for name in dirs + files:
                    os.chown(Path(directory) / name, 65534, 65534, follow_symlinks=False)
            def drop_privileges():
                os.setgroups([])
                os.setgid(65534)
                os.setuid(65534)
            preexec = drop_privileges
        result = subprocess.run([str(ROOT / "install-linux"), "--agents", "--skip-plugins", *args, "--yes"],
                                env=self.env, cwd=ROOT, text=True, capture_output=True,
                                preexec_fn=preexec, umask=umask)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def mock_login_shell(self, current="/bin/bash", fail=False):
        self.managed_fish.unlink(missing_ok=True)
        self.mock("fish", 'echo "fish, version 3.7.0"')
        uid = 65534 if os.geteuid() == 0 else os.geteuid()
        self.mock("getent", f'[ "$1" = passwd ] && [ "$2" = {uid} ]\necho "fixture:x:{uid}:{uid}:Fixture:{self.home}:{current}"')
        (self.case / "shells").write_bytes(b"/bin/bash\n")
        self.mock("grep", f'if [ "$#" = 4 ] && [ "$1" = -Fxq ] && [ "$2" = -- ] && [ "$4" = /etc/shells ]; then\n'
                          f'    exec /usr/bin/grep -Fxq -- "$3" "{self.case / "shells"}"\nfi\n'
                          'exec /usr/bin/grep "$@"')
        self.mock("tee", f'[ "$#" = 2 ] && [ "$1" = -a ] && [ "$2" = /etc/shells ]\n'
                         f'echo write >>"{self.case / "shells-log"}"\n'
                         f'cat >>"{self.case / "shells"}"')
        self.mock("chsh", f'echo "$*" >>"{self.case / "chsh-log"}"\nexit {int(fail)}')

    def workstation_tmpdir_prepare(self):
        self.env.pop("TMPDIR", None)
        self.env.pop("BASH_ENV", None)
        self.env.pop("FIXTURE_PARENT_SHELL", None)
        self.env.update(FIXTURE_INSTALL_STATUS="0", FIXTURE_WRITE_BUILD_MARKER="false")
        self.mock("uname", 'case "${1:-}" in -m) echo x86_64;; *) echo Linux;; esac')
        self.mock("mise", """if [ "${1:-}" = --version ]; then echo "mise 2026"; exit 0; fi
mode=-
if [ -n "${TMPDIR:-}" ] && [ -d "$TMPDIR" ]; then
    mode="$(stat -c %a "$TMPDIR" 2>/dev/null || stat -f %Lp "$TMPDIR")"
fi
printf '%s|%s|%s|%s\\n' "$1" "${TMPDIR+x}" "${TMPDIR-}" "$mode" >> "$FIXTURE_TMP_LOG"
""" + MISE_CONFIG_MOCK + """if [ "$1" = install ]; then
    if [ -n "${FIXTURE_PARENT_SHELL:-}" ]; then kill -USR1 "$FIXTURE_PARENT_SHELL"; fi
    /bin/sh -c '
        set -eu
        printf "build|%s|%s\\n" "${TMPDIR+x}" "${TMPDIR-}" >> "$FIXTURE_TMP_LOG"
        if [ "${FIXTURE_FISH_CLEANUP:-false}" = true ]; then
            test -f "$TMPDIR/fish-parent-marker"
            for path in "$TMPDIR"/dotfiles-fish.*; do test ! -e "$path"; done
        fi
        if [ "$FIXTURE_WRITE_BUILD_MARKER" = true ]; then
            umask 077
            mkdir "$TMPDIR/build"
            printf "work\\n" > "$TMPDIR/build/file"
        fi
        exit "$FIXTURE_INSTALL_STATUS"
    '
fi""")

    def workstation_tmpdir_case(self, name):
        self.home = self.case / f"home {name}"
        self.home.mkdir()
        self.env["HOME"] = str(self.home)
        self.env["FIXTURE_TMP_LOG"] = str(self.case / f"tmp-log-{name}")

    def workstation_tmpdir_preexec(self):
        if os.geteuid() != 0:
            return None
        self.fixture.chmod(0o755)
        for directory, dirs, files in os.walk(self.case, followlinks=False):
            os.chown(directory, 65534, 65534)
            for name in dirs + files:
                os.chown(Path(directory) / name, 65534, 65534, follow_symlinks=False)
        def drop_privileges():
            os.setgroups([])
            os.setgid(65534)
            os.setuid(65534)
        return drop_privileges

    def workstation_tmpdir_command(self, agents, *args, packages=False):
        command = [str(ROOT / "install-linux")]
        command += ["--agents", "--skip-shell"] if agents else ["--skip-links"]
        command.append("--skip-plugins")
        if not packages:
            command.append("--skip-packages")
        return command + [*args, "--yes"]

    def workstation_tmpdir_run(self, command, *, env=None, umask=-1):
        return subprocess.run(command, env=env or self.env, cwd=ROOT, text=True,
                              capture_output=True, preexec_fn=self.workstation_tmpdir_preexec(),
                              umask=umask, timeout=60)

    def workstation_tmpdir_records(self):
        return [line.split("|") for line in Path(self.env["FIXTURE_TMP_LOG"]).read_text().splitlines()]

    def workstation_tmpdir_wait_for(self, marker, process):
        deadline = time.monotonic() + 20
        while not marker.exists() or marker.stat().st_size == 0:
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                self.fail(f"installer exited before {marker}: {stdout}{stderr}")
            self.assertLess(time.monotonic(), deadline, f"timed out waiting for {marker}")
            time.sleep(0.05)

    def test_workstation_tmpdir_private_exported_and_unique(self):
        self.workstation_tmpdir_prepare()
        self.env["FIXTURE_WRITE_BUILD_MARKER"] = "true"
        seen = set()
        for agents in (False, True):
            self.workstation_tmpdir_case("agents" if agents else "ordinary")
            sentinel = self.home / ".dotfiles-build.foreign"
            sentinel.mkdir()
            (sentinel / "keep").write_text("unchanged\n")
            for iteration, mask in enumerate((0o000, 0o077)):
                with self.subTest(agents=agents, iteration=iteration):
                    self.env["FIXTURE_TMP_LOG"] = str(self.case / f"log-{agents}-{iteration}")
                    result = self.workstation_tmpdir_run(
                        self.workstation_tmpdir_command(agents), umask=mask)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    records = self.workstation_tmpdir_records()
                    commands = {r[0] for r in records}
                    self.assertTrue({"trust", "install", "build"} <= commands)
                    if agents or iteration == 0:
                        self.assertIn("config", commands)
                    scratch = Path(next(r[2] for r in records if r[0] == "build"))
                    self.assertEqual(scratch.parent, self.home)
                    self.assertTrue(scratch.name.startswith(".dotfiles-build."))
                    self.assertNotIn(scratch, seen)
                    seen.add(scratch)
                    for record in records:
                        self.assertEqual(record[1:3], ["x", str(scratch)])
                        if record[0] != "build":
                            self.assertEqual(record[3], "700")
                    self.assertFalse(scratch.exists())
                    self.assertEqual((sentinel / "keep").read_text(), "unchanged\n")
        self.assertEqual(len(seen), 4)

    def test_workstation_tmpdir_restrictive_umask_remains_usable(self):
        self.workstation_tmpdir_prepare()
        self.workstation_tmpdir_case("restrictive-umask")
        (self.home / ".config").mkdir()
        (self.home / ".config/mise").symlink_to(ROOT / "mise", target_is_directory=True)
        Path(self.env["FIXTURE_TMP_LOG"]).touch(mode=0o600)
        self.env["FIXTURE_WRITE_BUILD_MARKER"] = "true"
        result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(False), umask=0o777)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = self.workstation_tmpdir_records()
        self.assertTrue(all(r[3] == "700" for r in records if r[0] != "build"))
        scratch = Path(next(r[2] for r in records if r[0] == "build"))
        self.assertFalse(scratch.exists())

    def test_workstation_tmpdir_respects_explicit_and_empty(self):
        self.workstation_tmpdir_prepare()
        for agents in (False, True):
            for variant in ("empty", "directory"):
                with self.subTest(agents=agents, variant=variant):
                    self.workstation_tmpdir_case(f"{agents}-{variant}")
                    custom = self.home / ".dotfiles-build.user; kept"
                    if variant == "directory":
                        custom.mkdir(mode=0o750)
                        (custom / "keep").write_text("unchanged\n")
                        before_mode = custom.stat().st_mode & 0o777
                    value = str(custom) if variant == "directory" else ""
                    self.env["TMPDIR"] = value
                    result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(agents))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    records = self.workstation_tmpdir_records()
                    self.assertTrue({"install", "build"} <= {r[0] for r in records})
                    self.assertTrue(all(r[1:3] == ["x", value] for r in records))
                    if variant == "directory":
                        self.assertEqual(sorted(p.name for p in custom.iterdir()), ["keep"])
                        self.assertEqual((custom / "keep").read_text(), "unchanged\n")
                        self.assertEqual(custom.stat().st_mode & 0o777, before_mode)
                    else:
                        self.assertFalse(list(self.home.glob(".dotfiles-build.*")))

    def test_workstation_tmpdir_failure_cleanup_and_status(self):
        self.workstation_tmpdir_prepare()
        self.env.update(FIXTURE_INSTALL_STATUS="42", FIXTURE_WRITE_BUILD_MARKER="true")
        for agents in (False, True):
            with self.subTest(agents=agents):
                self.workstation_tmpdir_case(str(agents))
                result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(agents))
                self.assertEqual(result.returncode, 1 if agents else 42, result.stdout + result.stderr)
                scratch = Path(next(r[2] for r in self.workstation_tmpdir_records() if r[0] == "build"))
                self.assertFalse(scratch.exists())
                if agents:
                    self.assertIn("mise tool installation failed", result.stdout)

    def test_workstation_tmpdir_signal_cleanup_and_status(self):
        self.workstation_tmpdir_prepare()
        self.mock("mise", """if [ "${1:-}" = --version ]; then echo "mise 2026"; exit 0; fi
""" + MISE_CONFIG_MOCK + """if [ "$1" = install ]; then
    printf '%s|%s|%s\\n' "$TMPDIR" "$PPID" "$$" > "$FIXTURE_READY"
    exec sleep 15
fi""")
        for agents in (False, True):
            for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                with self.subTest(agents=agents, signal=sig.name):
                    self.workstation_tmpdir_case(f"{agents}-{sig.name}")
                    sentinel = self.home / ".dotfiles-build.foreign"
                    sentinel.mkdir()
                    (sentinel / "keep").write_text("unchanged\n")
                    ready = self.case / f"ready-{agents}-{sig.name}"
                    self.env["FIXTURE_READY"] = str(ready)
                    process = subprocess.Popen(
                        self.workstation_tmpdir_command(agents), env=self.env, cwd=ROOT,
                        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        preexec_fn=self.workstation_tmpdir_preexec(), start_new_session=True)
                    owned_pids = [process.pid]
                    try:
                        self.workstation_tmpdir_wait_for(ready, process)
                        scratch, parent, child = ready.read_text().strip().split("|")
                        owned_pids = list(dict.fromkeys((process.pid, int(parent), int(child))))
                        self.assertTrue(Path(scratch).is_dir())
                        for pid in owned_pids:
                            try:
                                os.kill(pid, sig)
                            except ProcessLookupError:
                                pass
                        stdout, stderr = process.communicate(timeout=10)
                        self.assertIn(process.returncode, (-sig, 128 + sig), stdout + stderr)
                        self.assertFalse(Path(scratch).exists())
                        self.assertEqual((sentinel / "keep").read_text(), "unchanged\n")
                    finally:
                        if process.poll() is None:
                            for pid in owned_pids:
                                try:
                                    os.kill(pid, signal.SIGTERM)
                                except ProcessLookupError:
                                    pass
                            try:
                                process.communicate(timeout=5)
                            except subprocess.TimeoutExpired:
                                process.kill()
                                process.communicate(timeout=5)

    def test_workstation_tmpdir_parent_only_signal_waits_for_cleanup(self):
        self.workstation_tmpdir_prepare()
        startup = self.case / "bash-env"
        startup.write_text("""case "$0" in
    */linux/install.sh) trap 'printf "previous\\n" >> "$FIXTURE_TRAP_LOG"' EXIT ;;
esac
""")
        self.mock("mise", """if [ "${1:-}" = --version ]; then echo "mise 2026"; exit 0; fi
""" + MISE_CONFIG_MOCK + """if [ "$1" = install ]; then
    printf '%s\\n' "$TMPDIR" > "$FIXTURE_READY"
    exec sleep 1
fi""")
        for agents in (False, True):
            for prior in (False, True):
                for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                    with self.subTest(agents=agents, prior=prior, signal=sig.name):
                        name = f"{agents}-{prior}-{sig.name}"
                        self.workstation_tmpdir_case(name)
                        ready = self.case / f"prior-ready-{name}"
                        trap_log = self.case / f"prior-trap-{name}"
                        self.env.update(FIXTURE_READY=str(ready), FIXTURE_TRAP_LOG=str(trap_log))
                        if prior:
                            self.env["BASH_ENV"] = str(startup)
                        else:
                            self.env.pop("BASH_ENV", None)
                        process = subprocess.Popen(
                            self.workstation_tmpdir_command(agents), env=self.env, cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            preexec_fn=self.workstation_tmpdir_preexec(), start_new_session=True)
                        try:
                            self.workstation_tmpdir_wait_for(ready, process)
                            scratch = Path(ready.read_text().strip())
                            os.kill(process.pid, sig)
                            self.assertEqual(process.wait(timeout=10), 128 + sig)
                            self.assertFalse(scratch.exists())
                            if prior:
                                self.assertEqual(trap_log.read_text(), "previous\n")
                            process.communicate(timeout=5)
                        finally:
                            if process.poll() is None:
                                process.terminate()
                                try:
                                    process.communicate(timeout=5)
                                except subprocess.TimeoutExpired:
                                    process.kill()
                                    process.communicate(timeout=5)

    def test_workstation_tmpdir_signal_during_creation_cleans_owned_directory(self):
        self.workstation_tmpdir_prepare()
        self.mock("mktemp", """path="$(/usr/bin/mktemp "$@")"
printf '%s|%s\\n' "$path" "$$" > "$FIXTURE_READY"
sleep 1
printf '%s\\n' "$path"
""")
        for agents in (False, True):
            for signal_creator in (False, True):
                for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                    with self.subTest(agents=agents, signal_creator=signal_creator, signal=sig.name):
                        name = f"{agents}-{signal_creator}-{sig.name}"
                        self.workstation_tmpdir_case(name)
                        ready = self.case / f"creation-ready-{name}"
                        self.env["FIXTURE_READY"] = str(ready)
                        process = subprocess.Popen(
                            self.workstation_tmpdir_command(agents), env=self.env, cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            preexec_fn=self.workstation_tmpdir_preexec(), start_new_session=True)
                        try:
                            self.workstation_tmpdir_wait_for(ready, process)
                            directory, creator = ready.read_text().strip().split("|")
                            scratch = Path(directory)
                            self.assertEqual(scratch.stat().st_mode & 0o777, 0o700)
                            os.kill(process.pid, sig)
                            if signal_creator:
                                os.kill(int(creator), sig)
                            self.assertEqual(process.wait(timeout=10), 128 + sig)
                            self.assertFalse(scratch.exists())
                            self.assertFalse(Path(self.env["FIXTURE_TMP_LOG"]).exists())
                            process.communicate(timeout=5)
                        finally:
                            if process.poll() is None:
                                process.terminate()
                                try:
                                    process.communicate(timeout=5)
                                except subprocess.TimeoutExpired:
                                    process.kill()
                                    process.communicate(timeout=5)

    def test_workstation_tmpdir_preserves_existing_signal_trap(self):
        self.workstation_tmpdir_prepare()
        self.workstation_tmpdir_case("existing-signal")
        startup = self.case / "bash-env"
        startup.write_text("""case "$0" in
    */linux/install.sh) trap 'printf "term\\n" >> "$FIXTURE_TRAP_LOG"' TERM ;;
esac
""")
        ready = self.case / "existing-signal-ready"
        trap_log = self.case / "existing-signal-log"
        self.env.update(BASH_ENV=str(startup), FIXTURE_READY=str(ready), FIXTURE_TRAP_LOG=str(trap_log))
        self.mock("mise", """if [ "${1:-}" = --version ]; then echo "mise 2026"; exit 0; fi
""" + MISE_CONFIG_MOCK + """if [ "$1" = install ]; then
    printf '%s\\n' "$TMPDIR" > "$FIXTURE_READY"
    exec sleep 1
fi""")
        process = subprocess.Popen(
            self.workstation_tmpdir_command(False), env=self.env, cwd=ROOT, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=self.workstation_tmpdir_preexec(), start_new_session=True)
        try:
            self.workstation_tmpdir_wait_for(ready, process)
            scratch = Path(ready.read_text().strip())
            os.kill(process.pid, signal.SIGTERM)
            self.assertEqual(process.wait(timeout=10), 0)
            self.assertFalse(scratch.exists())
            self.assertEqual(trap_log.read_text(), "term\n")
            process.communicate(timeout=5)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=5)

    def test_workstation_tmpdir_concurrent_invocations_are_independent(self):
        self.workstation_tmpdir_prepare()
        self.workstation_tmpdir_case("concurrent")
        (self.home / ".config").mkdir()
        (self.home / ".config/mise").symlink_to(ROOT / "mise", target_is_directory=True)
        sentinel = self.home / ".dotfiles-build.foreign"
        sentinel.mkdir()
        (sentinel / "keep").write_text("unchanged\n")
        self.mock("mise", """if [ "${1:-}" = --version ]; then echo "mise 2026"; exit 0; fi
if [ "$1" = install ]; then
    mkdir "$TMPDIR/work"
    printf '%s\\n' "$TMPDIR" > "$FIXTURE_READY"
    until [ -e "$FIXTURE_RELEASE" ]; do sleep 0.05; done
fi""")
        processes = []
        ready = [self.case / f"concurrent-ready-{n}" for n in range(2)]
        release = [self.case / f"concurrent-release-{n}" for n in range(2)]
        try:
            for index in range(2):
                env = self.env | {"FIXTURE_READY": str(ready[index]), "FIXTURE_RELEASE": str(release[index])}
                processes.append(subprocess.Popen(
                    self.workstation_tmpdir_command(False), env=env, cwd=ROOT, text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    preexec_fn=self.workstation_tmpdir_preexec()))
            for marker, process in zip(ready, processes):
                self.workstation_tmpdir_wait_for(marker, process)
            scratch = [Path(marker.read_text().strip()) for marker in ready]
            self.assertNotEqual(*scratch)
            self.assertTrue(all(path.parent == self.home and (path / "work").is_dir() for path in scratch))
            release[0].touch()
            stdout, stderr = processes[0].communicate(timeout=10)
            self.assertEqual(processes[0].returncode, 0, stdout + stderr)
            self.assertFalse(scratch[0].exists())
            self.assertTrue((scratch[1] / "work").is_dir())
            self.assertEqual((sentinel / "keep").read_text(), "unchanged\n")
            release[1].touch()
            stdout, stderr = processes[1].communicate(timeout=10)
            self.assertEqual(processes[1].returncode, 0, stdout + stderr)
            self.assertFalse(scratch[1].exists())
        finally:
            for marker in release:
                marker.touch()
            for process in processes:
                if process.poll() is None:
                    try:
                        process.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate(timeout=5)

    def test_workstation_tmpdir_creation_failure_stops_setup(self):
        self.workstation_tmpdir_prepare()
        self.mock("mktemp", "exit 73")
        for agents in (False, True):
            with self.subTest(agents=agents):
                self.workstation_tmpdir_case(str(agents))
                result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(agents))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("Cannot create a private build temporary directory", result.stdout)
                self.assertFalse(Path(self.env["FIXTURE_TMP_LOG"]).exists())
                self.assertEqual(list(self.home.iterdir()), [])

    def test_workstation_tmpdir_cleanup_failure_keeps_original_status(self):
        self.workstation_tmpdir_prepare()
        self.mock("rm", "exit 47")
        self.env["FIXTURE_WRITE_BUILD_MARKER"] = "true"
        for status in (0, 42):
            with self.subTest(status=status):
                self.workstation_tmpdir_case(str(status))
                self.env["FIXTURE_INSTALL_STATUS"] = str(status)
                result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(False))
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                scratch = Path(next(r[2] for r in self.workstation_tmpdir_records() if r[0] == "build"))
                self.assertTrue((scratch / "build/file").is_file())
                self.assertIn("Could not remove temporary build directory", result.stdout)

    def test_workstation_tmpdir_dry_run_creates_no_temp_state(self):
        self.workstation_tmpdir_prepare()
        marker = self.case / "mktemp-called"
        self.mock("mktemp", f'echo called >> {shlex.quote(str(marker))}\nexit 99')
        for agents in (False, True):
            for variant in ("unset", "empty"):
                with self.subTest(agents=agents, variant=variant):
                    self.workstation_tmpdir_case(f"{agents}-{variant}")
                    (self.home / "keep").write_text("unchanged\n")
                    self.env.pop("TMPDIR", None)
                    if variant == "empty":
                        self.env["TMPDIR"] = ""
                    result = self.workstation_tmpdir_run(
                        self.workstation_tmpdir_command(agents, "--dry-run"))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["keep"])
                    self.assertFalse(marker.exists())
                    self.assertFalse(Path(self.env["FIXTURE_TMP_LOG"]).exists())

    def test_workstation_tmpdir_minimal_sandbox_environments_unchanged(self):
        self.workstation_tmpdir_prepare()
        for sandbox_mise in (False, True):
            for variant in ("unset", "empty", "directory"):
                with self.subTest(sandbox_mise=sandbox_mise, variant=variant):
                    self.workstation_tmpdir_case(f"{sandbox_mise}-{variant}")
                    self.env.pop("TMPDIR", None)
                    value = ""
                    custom = self.home / "user temporary files"
                    if variant == "directory":
                        custom.mkdir()
                        (custom / "keep").write_text("unchanged\n")
                        value = str(custom)
                    if variant != "unset":
                        self.env["TMPDIR"] = value
                    log = shlex.quote(self.env["FIXTURE_TMP_LOG"])
                    self.mock("copilot", f'printf "copilot|%s|%s\\n" "${{TMPDIR+x}}" "${{TMPDIR-}}" >> {log}\n'
                                         'echo 999.0.0')
                    self.mock("mise", f'printf "mise|%s|%s\\n" "${{TMPDIR+x}}" "${{TMPDIR-}}" >> {log}\n'
                                      'if [ "$1" = --version ]; then echo "mise 2026"; fi')
                    command = [str(ROOT / "install-linux"), "--ai-sandbox", "--skip-packages", "--yes"]
                    if sandbox_mise:
                        command.append("--sandbox-mise")
                    result = self.workstation_tmpdir_run(command)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    records = self.workstation_tmpdir_records()
                    copilot = [r for r in records if r[0] == "copilot"]
                    self.assertTrue(copilot)
                    self.assertTrue(all(r[1:] == ["" if variant == "unset" else "x", value] for r in copilot))
                    mise = [r for r in records if r[0] == "mise"]
                    self.assertEqual(bool(mise), sandbox_mise)
                    self.assertTrue(all(r[1:] == ["", ""] for r in mise))
                    self.assertFalse(list(self.home.glob(".dotfiles-build.*")))
                    if variant == "directory":
                        self.assertEqual(sorted(p.name for p in custom.iterdir()), ["keep"])
                        self.assertEqual((custom / "keep").read_text(), "unchanged\n")

    def test_workstation_tmpdir_is_available_to_mise_bootstrap(self):
        self.workstation_tmpdir_prepare()
        self.workstation_tmpdir_case("bootstrap")
        prototype = self.case / "mise-prototype"
        (self.bin / "mise").rename(prototype)
        self.env["FIXTURE_MISE_PROTOTYPE"] = str(prototype)
        installer = 'cp "$FIXTURE_MISE_PROTOTYPE" "$HOME/.local/bin/mise"'
        self.mock("curl", 'printf "bootstrap|%s|%s\\n" "${TMPDIR+x}" "${TMPDIR-}" >> "$FIXTURE_TMP_LOG"\n'
                          f'printf "%s\\n" {shlex.quote(installer)}')
        result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(True))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = self.workstation_tmpdir_records()
        scratch = Path(next(r[2] for r in records if r[0] == "bootstrap"))
        self.assertEqual(scratch.parent, self.home)
        self.assertTrue(all(r[1:3] == ["x", str(scratch)] for r in records))
        self.assertIn("build", [r[0] for r in records])
        self.assertFalse(scratch.exists())

    def test_workstation_tmpdir_agents_skip_mise_still_exports_scratch(self):
        self.workstation_tmpdir_prepare()
        self.workstation_tmpdir_case("agents-skip-mise")
        self.mock("copilot", 'printf "agent|%s|%s\\n" "${TMPDIR+x}" "${TMPDIR-}" >> "$FIXTURE_TMP_LOG"\n'
                             'echo 999.0.0')
        result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(True, "--skip-mise"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        records = self.workstation_tmpdir_records()
        self.assertTrue(records)
        scratch = Path(records[0][2])
        self.assertTrue(all(r == ["agent", "x", str(scratch)] for r in records))
        self.assertEqual(scratch.parent, self.home)
        self.assertFalse(scratch.exists())

    def test_workstation_tmpdir_preserves_fish_subshell_cleanup(self):
        self.workstation_tmpdir_prepare()
        archive = self.case / "fish-release.tar.xz"
        data = b'#!/bin/sh\necho "fish, version 4.9.3"\n'
        with tarfile.open(archive, "w:xz") as release:
            member = tarfile.TarInfo("fish")
            member.mode = 0o755
            member.size = len(data)
            release.addfile(member, io.BytesIO(data))
        self.env.update(FIXTURE_FISH_ARCHIVE=str(archive), FIXTURE_FISH_CLEANUP="true")
        self.mock("curl", """output=
while [ "$#" -gt 0 ]; do
    if [ "$1" = --output ]; then output="$2"; shift; fi
    shift
done
printf 'fish|%s|%s|%s\\n' "${TMPDIR+x}" "${TMPDIR-}" "$output" >> "$FIXTURE_TMP_LOG"
printf 'keep until mise\\n' > "$TMPDIR/fish-parent-marker"
cp "$FIXTURE_FISH_ARCHIVE" "$output"
""")
        self.mock("sha256sum", 'printf "%s  %s\\n" "$FIXTURE_FISH_DIGEST" "$1"')
        for valid in (True, False):
            with self.subTest(valid=valid):
                self.workstation_tmpdir_case(str(valid))
                self.managed_fish.unlink(missing_ok=True)
                self.env["FIXTURE_FISH_DIGEST"] = (
                    "8f643d10ad1abb0ef7072764c01ceb5cf61b2d373fda400cf60f0bad69b7e095"
                    if valid else "0" * 64)
                result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(False, packages=True))
                self.assertEqual(result.returncode, 0 if valid else 1, result.stdout + result.stderr)
                records = self.workstation_tmpdir_records()
                fish = next(r for r in records if r[0] == "fish")
                scratch = Path(fish[2])
                self.assertEqual(fish[1], "x")
                self.assertEqual(Path(fish[3]).parent.parent, scratch)
                self.assertTrue(Path(fish[3]).parent.name.startswith("dotfiles-fish."))
                self.assertFalse(scratch.exists())
                if valid:
                    self.assertIn("build", [r[0] for r in records])
                    self.assertTrue(self.managed_fish.is_file())
                else:
                    self.assertIn("release checksum mismatch", result.stdout)
                    self.assertFalse(self.managed_fish.exists())

    def test_workstation_tmpdir_preserves_existing_traps_and_caller_environment(self):
        self.workstation_tmpdir_prepare()
        startup = self.case / "bash-env"
        startup.write_text("""case "$0" in
    */linux/install.sh)
        trap 'printf "signal\\n" >> "$FIXTURE_TRAP_LOG"' USR1
        trap 'printf "previous\\n" >> "$FIXTURE_TRAP_LOG"' EXIT
        export FIXTURE_PARENT_SHELL="$$"
        ;;
esac
""")
        for status in (0, 42):
            with self.subTest(status=status):
                self.workstation_tmpdir_case(f"trap-{status}")
                trap_log = self.case / f"trap-log-{status}"
                self.env.update(BASH_ENV=str(startup), FIXTURE_TRAP_LOG=str(trap_log),
                                FIXTURE_INSTALL_STATUS=str(status))
                result = self.workstation_tmpdir_run(self.workstation_tmpdir_command(False))
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                self.assertEqual(trap_log.read_text().splitlines(), ["signal", "previous"])
                scratch = Path(next(r[2] for r in self.workstation_tmpdir_records() if r[0] == "build"))
                self.assertFalse(scratch.exists())
        self.env.pop("BASH_ENV")
        self.env.pop("FIXTURE_PARENT_SHELL", None)
        self.env["FIXTURE_INSTALL_STATUS"] = "0"
        self.workstation_tmpdir_case("sourced")
        source = """trap ':' TERM
before="$(umask)"
before_hup="$(trap -p HUP)"
before_int="$(trap -p INT)"
before_term="$(trap -p TERM)"
source "$1" --skip-packages --skip-links --skip-plugins --yes
test -z "${TMPDIR+x}"
test -z "$(trap -p EXIT)"
test "$(umask)" = "$before"
test "$(trap -p HUP)" = "$before_hup"
test "$(trap -p INT)" = "$before_int"
test "$(trap -p TERM)" = "$before_term"
"""
        result = self.workstation_tmpdir_run(["bash", "-c", source, "source-test", str(ROOT / "linux/install.sh")])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        scratch = Path(next(r[2] for r in self.workstation_tmpdir_records() if r[0] == "build"))
        self.assertFalse(scratch.exists())

    def test_workstation_tmpdir_sourced_failure_preserves_status(self):
        self.workstation_tmpdir_prepare()
        self.workstation_tmpdir_case("sourced-failure")
        self.env["FIXTURE_INSTALL_STATUS"] = "42"
        self.env["FIXTURE_TRAP_LOG"] = str(self.case / "sourced-failure-trap")
        source = """trap ':' TERM
trap 'printf "previous\\n" >> "$FIXTURE_TRAP_LOG"' EXIT
before_term="$(trap -p TERM)"
status=0
source "$1" --agents --skip-packages --skip-shell --skip-plugins --yes || status=$?
test "$status" -eq 1
test -z "${TMPDIR+x}"
test "$(trap -p TERM)" = "$before_term"
"""
        result = self.workstation_tmpdir_run(["bash", "-c", source, "source-test", str(ROOT / "linux/install.sh")])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        scratch = Path(next(r[2] for r in self.workstation_tmpdir_records() if r[0] == "build"))
        self.assertFalse(scratch.exists())
        self.assertEqual(Path(self.env["FIXTURE_TRAP_LOG"]).read_text(), "previous\n")

    def test_full_links_mise_and_reuses_claude(self):
        claude = self.home / ".local/bin/claude"
        claude.parent.mkdir(parents=True)
        claude.write_text("#!/bin/sh\nexit 99\n")
        claude.chmod(0o755)
        self.run_full("--skip-packages", "--skip-shell")
        self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")
        self.assertEqual((self.home / ".config/mise").resolve(), ROOT / "mise")
        self.assertIn(f"trust {ROOT}/mise/config.toml", self.log.read_text())
        self.assertIn("install -C " + str(self.home), self.log.read_text())
        self.assertTrue((self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish").is_file())
        self.assertEqual(claude.read_text(), "#!/bin/sh\nexit 99\n")
        self.assertFalse((ROOT / "fish/conf.d/dotfiles-ai-sandbox.fish").exists())
        self.run_full("--skip-packages", "--skip-shell")

    def test_full_reuses_off_path_mise_and_reruns(self):
        (self.bin / "mise").unlink()
        local = self.home / ".local/bin/mise"
        local.parent.mkdir(parents=True)
        target = self.case / "native-mise"
        calls = self.case / "local-mise-calls"
        version_env = self.case / "version-env"
        target.write_text("#!/bin/sh\n" + MISE_CONFIG_MOCK +
                          f'printf "%s\\n" "$*" >> {shlex.quote(str(calls))}\n'
                          f'if [ "$1" = --version ]; then env | sort > {shlex.quote(str(version_env))}; echo "mise 2026"; fi\n')
        target.chmod(0o755)
        local.symlink_to(target)
        self.mock("curl", f'echo download >> {shlex.quote(str(self.case / "downloads"))}\nexit 1')
        before = target.read_bytes()
        self.run_full("--skip-packages", "--skip-shell", "--dry-run")
        self.assertFalse(calls.exists())
        self.assertTrue(local.is_symlink())
        self.assertEqual(target.read_bytes(), before)
        for _ in range(2):
            self.run_full("--skip-packages", "--skip-shell")
        self.assertEqual(target.read_bytes(), before)
        self.assertTrue(local.is_symlink())
        self.assertFalse((self.case / "downloads").exists())
        self.assertIn("MISE_GLOBAL_CONFIG_FILE=/dev/null/config.toml\n", version_env.read_text())
        self.assertNotIn("MISE_ENV=hostile", version_env.read_text())
        self.assertNotIn("MISE_GO_VERSION=old", version_env.read_text())
        self.assertEqual(calls.read_text().splitlines(), [
            "--version", f"trust {ROOT}/mise/config.toml", f"install -C {self.home}",
            "--version", f"trust {ROOT}/mise/config.toml", f"install -C {self.home}",
        ])
        self.assertEqual(len((self.case / "mise-config-calls").read_text().splitlines()), 15)

    def native_mise_pair(self, local_version, path_version):
        binaries = {}
        for version, variable, digest in (
            ("old", "TEST_REAL_MISE_OLD", "71eb4f1b66b8bd69eb44cedcf0b22205859ea1ae2b2f557e48b35656079a94a9"),
            ("supported", "TEST_REAL_MISE", "e73c31d180fce11e0852f354f112b1b0d7412f666d725fe3fbb39d1dfb147676"),
        ):
            source = Path(os.environ[variable])
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)
            binary = self.case / f"native-{version}" / "mise"
            binary.parent.mkdir()
            shutil.copyfile(source, binary)
            binary.chmod(0o755)
            binaries[version] = binary
        local = self.home / ".local/bin/mise"
        local.parent.mkdir(parents=True)
        path = self.bin / "mise"
        for wrapper, version in ((local, local_version), (path, path_version)):
            if version is None:
                wrapper.unlink(missing_ok=True)
                continue
            wrapper.write_text(
                "#!/bin/sh\n"
                'case "$1" in --version) ;; *) printf "%s %s\\n" "$0" "$*" >> '
                + shlex.quote(str(self.case / "native-calls")) + ' ;; esac\n'
                'case "$1" in trust|install) exit 0 ;; esac\n'
                f'exec {shlex.quote(str(binaries[version]))} "$@"\n')
            wrapper.chmod(0o755)
        self.env.update(MISE_NO_CONFIG="true", MISE_IGNORED_CONFIG_PATHS=str(ROOT),
                        MISE_OFFLINE="true")
        return local, path

    def native_state_mise(self, ignore_after_preflight=False):
        source = Path(os.environ["TEST_REAL_MISE"])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),
                         "e73c31d180fce11e0852f354f112b1b0d7412f666d725fe3fbb39d1dfb147676")
        real = self.case / "native-state" / "mise"
        real.parent.mkdir()
        shutil.copyfile(source, real)
        real.chmod(0o755)
        log = self.case / "state-env"
        marker = self.case / "first-preflight"
        local = self.home / ".local/bin/mise"
        local.parent.mkdir(parents=True)
        local.write_text(
            "#!/bin/sh\nset -eu\n"
            f"real={shlex.quote(str(real))}\n"
            'if [ "$1" != --version ]; then\n'
            f'  printf "%s|%s|%s|%s\\n" "$1" "${{MISE_STATE_DIR-unset}}" '
            f'"${{XDG_STATE_HOME-unset}}" "$PWD" >> {shlex.quote(str(log))}\n'
            "fi\n"
            'case "$1" in trust|install) exit 0 ;; esac\n'
            + (f"""if [ "$1" = config ] && [ "$2" = get ] &&
    [ "$4" = 'tools."npm:@mermaid-js/mermaid-cli"' ]; then
    "$real" "$@"
    if [ -e {shlex.quote(str(marker))} ]; then
        env -i HOME="$HOME" PATH=/usr/bin:/bin MISE_OFFLINE=true \\
            MISE_STATE_DIR="$XDG_STATE_HOME/mise" \\
            "$real" trust --ignore {shlex.quote(str(ROOT / "mise/config.toml"))} >&2
    else
        : > {shlex.quote(str(marker))}
    fi
    exit
fi
""" if ignore_after_preflight else "")
            + 'exec "$real" "$@"\n')
        local.chmod(0o755)
        self.env.update(MISE_STATE_DIR=str(self.case / "discarded-state"),
                        XDG_STATE_HOME=str(self.case / "xdg-state"),
                        MISE_OFFLINE="true")
        return real, log

    def native_state(self, real, state, *, ignore):
        env = {
            "HOME": str(self.home), "PATH": "/usr/bin:/bin",
            "MISE_STATE_DIR": str(state), "MISE_OFFLINE": "true",
            "XDG_CACHE_HOME": str(self.case / "native-cache"),
            "XDG_DATA_HOME": str(self.case / "native-data"),
        }
        arguments = [str(real), "trust"]
        if ignore:
            arguments.append("--ignore")
        arguments.append(str(ROOT / "mise/config.toml"))
        result = subprocess.run(arguments,
                                env=env, cwd=self.home, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        entries = state / ("ignored-configs" if ignore else "trusted-configs")
        snapshot = {entry.name: os.readlink(entry) if entry.is_symlink() else entry.read_bytes()
                    for entry in entries.iterdir()}
        self.assertTrue(snapshot)
        return snapshot

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE"), "verified supported mise required")
    def test_full_effective_state_ignore_refused_before_migration(self):
        real, log = self.native_state_mise()
        state = self.case / "xdg-state/mise"
        before = self.native_state(real, state, ignore=True)
        self.native_state(real, self.case / "discarded-state", ignore=False)
        fish = self.home / ".config/fish"
        fish.mkdir(parents=True)
        (fish / "custom.fish").write_text("unchanged\n")
        for args in (("--force",), ("--force", "--skip-mise-tools")):
            output = self.run_full("--skip-shell", *args, success=False)
            self.assertIn("has a persisted ignore", output)
            self.assertEqual((fish / "custom.fish").read_text(), "unchanged\n")
            self.assertFalse((fish.parent / "fish.backup").exists())
            self.assertFalse((self.case / "packages").exists())
            self.assertFalse(log.exists())
            self.assertEqual({e.name: os.readlink(e) for e in (state / "ignored-configs").iterdir()},
                             before)
        self.run_full("--skip-packages", "--skip-shell", "--force", "--skip-mise")
        self.assertFalse(log.exists())
        self.assertFalse((self.home / ".config/mise").exists())

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE"), "verified supported mise required")
    def test_full_discarded_state_ignore_does_not_block_checks_or_install(self):
        real, log = self.native_state_mise()
        state = self.case / "discarded-state"
        before = self.native_state(real, state, ignore=True)
        self.native_state(real, self.case / "xdg-state/mise", ignore=False)
        self.run_full("--skip-packages", "--skip-shell")
        self.assertEqual((self.home / ".config/mise").resolve(), ROOT / "mise")
        entries = log.read_text().splitlines()
        self.assertEqual([line.split("|")[0] for line in entries],
                         ["config"] * 9 + ["trust", "install"])
        self.assertTrue(all(line.split("|")[1:] ==
                            ["unset", str(self.case / "xdg-state"), str(self.home)]
                            for line in entries))
        self.assertEqual({e.name: os.readlink(e) for e in (state / "ignored-configs").iterdir()},
                         before)
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise-tools")
        self.assertEqual([line.split("|")[0] for line in log.read_text().splitlines()],
                         ["config"] * 9 + ["trust", "install"] + ["config"] * 6)

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE"), "verified supported mise required")
    def test_full_link_rechecks_effective_ignore_after_preflight(self):
        _, log = self.native_state_mise(ignore_after_preflight=True)
        output = self.run_full("--skip-packages", "--skip-shell", success=False)
        self.assertIn("has a persisted ignore", output)
        self.assertFalse((self.home / ".config/mise").exists())
        self.assertTrue(any((self.case / "xdg-state/mise/ignored-configs").iterdir()))
        entries = log.read_text().splitlines()
        self.assertEqual([line.split("|")[0] for line in entries], ["config"] * 6)
        self.assertTrue(all(line.split("|")[1:] ==
                            ["unset", str(self.case / "xdg-state"), str(self.home)]
                            for line in entries))

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE") and os.environ.get("TEST_REAL_MISE_OLD"),
                         "verified old and supported mise required")
    def test_full_old_local_rejected_before_force_and_skip_tools(self):
        local, path = self.native_mise_pair("old", "supported")
        config = self.home / ".config/mise/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text('[tools]\nnode = "22.0.0"\n')
        (self.bin / "copilot").unlink()
        self.mock("curl", f'echo installer >> {shlex.quote(str(self.case / "agent-installer"))}\nexit 1')
        fish = self.home / ".config/fish"
        gitconfig = self.home / ".gitconfig"
        gitconfig.write_text("original git config\n")
        for args in ((), ("--force",), ("--force", "--skip-mise-tools")):
            output = self.run_full("--skip-shell", *args, success=False)
            self.assertIn("mise version 2026.11.15 is required", output)
            self.assertEqual(config.read_text(), '[tools]\nnode = "22.0.0"\n')
            self.assertFalse(config.parent.is_symlink())
            self.assertFalse((config.parent.parent / "mise.backup").exists())
            self.assertFalse(fish.exists())
            self.assertFalse((self.case / "packages").exists())
            self.assertFalse((self.case / "agent-installer").exists())
            self.assertEqual(gitconfig.read_text(), "original git config\n")
            self.assertFalse((self.home / ".gitconfig.backup").exists())
            self.assertFalse((self.home / ".local/share/dotfiles-sandbox").exists())
        profile = fish / "conf.d/dotfiles-sandbox-mise.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text(OLD_MISE_PROFILE)
        self.run_full("--skip-shell", "--force", success=False)
        self.assertEqual(profile.read_text(), OLD_MISE_PROFILE)
        self.assertFalse((fish.parent / "fish.backup").exists())
        calls = (self.case / "native-calls").read_text().splitlines()
        self.assertTrue(all(line.startswith(f"{local} config ") for line in calls))
        self.assertFalse(any(line.startswith(str(path)) for line in calls))
        self.mock("copilot", 'echo 999.0.0')
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise-tools")
        self.assertEqual(config.read_text(), '[tools]\nnode = "22.0.0"\n')
        self.assertEqual((self.case / "native-calls").read_text().splitlines(), calls)

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE") and os.environ.get("TEST_REAL_MISE_OLD"),
                         "verified old and supported mise required")
    def test_full_old_mise_skip_and_dry_run(self):
        self.native_mise_pair("old", "supported")
        output = self.run_full("--skip-packages", "--skip-shell", "--force", "--dry-run")
        self.assertIn("mise compatibility and persisted ignore checks cannot run", output)
        self.assertFalse((self.case / "native-calls").exists())
        self.assertFalse((self.home / ".config").exists())
        self.run_full("--skip-packages", "--skip-shell", "--force", "--skip-mise")
        self.assertFalse((self.case / "native-calls").exists())
        self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")
        self.assertFalse((self.home / ".config/mise").exists())

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE") and os.environ.get("TEST_REAL_MISE_OLD"),
                         "verified old and supported mise required")
    def test_full_old_mise_with_active_repo_and_skipped_tools(self):
        self.native_mise_pair("old", "supported")
        config = self.home / ".config/mise"
        config.parent.mkdir()
        config.symlink_to(ROOT / "mise", target_is_directory=True)
        output = self.run_full("--skip-shell", "--skip-mise-tools", success=False)
        self.assertIn("mise version 2026.11.15 is required", output)
        self.assertTrue(config.is_symlink())
        self.assertFalse((self.home / ".config/fish").exists())
        self.assertFalse((self.case / "packages").exists())

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE") and os.environ.get("TEST_REAL_MISE_OLD"),
                         "verified old and supported mise required")
    def test_full_bootstrapped_old_mise_fails_before_user_config(self):
        local, path = self.native_mise_pair("old", "supported")
        local.unlink()
        path.unlink()
        (self.bin / "copilot").unlink()
        old = self.case / "native-old/mise"
        self.mock("curl", f'echo download >> {shlex.quote(str(self.case / "downloads"))}\n'
                          f'printf "%s\\n" {shlex.quote("cp " + shlex.quote(str(old)) + " " + shlex.quote(str(local)))}')
        output = self.run_full("--skip-packages", "--skip-shell", "--force", success=False)
        self.assertIn("mise version 2026.11.15 is required", output)
        self.assertEqual((self.case / "downloads").read_text(), "download\n")
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse((self.home / ".gitconfig").exists())
        self.assertFalse((self.home / ".local/share/dotfiles-sandbox").exists())

    def assert_supported_local_adoption(self, path_version):
        local, path = self.native_mise_pair("supported", path_version)
        config = self.home / ".config/mise/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text('[tools]\nnode = "22.0.0"\n')
        self.run_full("--skip-packages", "--skip-shell", "--force")
        self.assertEqual(config.resolve(), ROOT / "mise/config.toml")
        self.assertEqual((self.home / ".config/mise.backup/config.toml").read_text(),
                         '[tools]\nnode = "22.0.0"\n')
        calls = (self.case / "native-calls").read_text().splitlines()
        self.assertTrue(any(line == f"{local} config ls --json" for line in calls))
        self.assertIn(f"{local} trust {ROOT}/mise/config.toml", calls)
        self.assertIn(f"{local} install -C {self.home}", calls)
        self.assertFalse(any(line.startswith(str(path)) for line in calls))

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE") and os.environ.get("TEST_REAL_MISE_OLD"),
                         "verified old and supported mise required")
    def test_full_supported_local_beats_old_path(self):
        self.assert_supported_local_adoption("old")

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE") and os.environ.get("TEST_REAL_MISE_OLD"),
                         "verified old and supported mise required")
    def test_full_supported_local_off_path(self):
        self.assert_supported_local_adoption(None)

    def test_mise_path_lookup_is_portable_and_preserves_relative_symlink_wrapper(self):
        wrapper = self.case / "mise-wrapper"
        selected = self.bin / "mise"
        selected.unlink()
        selected.symlink_to(wrapper)
        marker = self.case / "real-mise-called"
        real = self.case / "real-mise"
        relative_bin = os.path.relpath(self.bin, ROOT)
        expected = f"{ROOT}/{relative_bin}/mise"
        real.write_text(f'#!/bin/sh\nprintf called > {shlex.quote(str(marker))}\n')
        real.chmod(0o755)
        wrapper.write_text('#!/bin/sh\n'
                           f'[ "$0" = {shlex.quote(expected)} ] || exit 1\n'
                           'exec "$REAL_MISE" "$@"\n')
        wrapper.chmod(0o755)
        self.mock("realpath", 'echo "realpath: illegal option -- s" >&2\nexit 1')
        (self.home / ".config/mise").mkdir(parents=True)
        self.env.update(PATH=f"{relative_bin}:/usr/bin:/bin",
                        REAL_MISE=str(real))
        result = subprocess.run(
            [str(ROOT / "linux/install.sh"), "--skip-packages", "--skip-links", "--skip-plugins",
             "--skip-mise-tools", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"Using mise at {expected}", result.stdout)
        self.assertEqual(marker.read_text(), "called")
        self.assertTrue(selected.is_symlink())
        self.assertEqual(os.readlink(selected), str(wrapper))

    def test_mise_path_preserves_symlinked_parent_for_absolute_and_relative_path(self):
        wrapper = self.case / "mise-wrapper"
        selected = self.bin / "mise"
        selected.unlink()
        selected.symlink_to(wrapper)
        link = self.case / "linked bin"
        link.symlink_to(self.bin, target_is_directory=True)
        marker = self.case / "wrapper-calls"
        (self.home / ".config/mise").mkdir(parents=True)
        distractor = self.case / "cdpath"
        (distractor / "linked bin").mkdir(parents=True)
        self.env["CDPATH"] = str(distractor)

        for path_dir, cwd in ((str(link), ROOT), ("linked bin/../linked bin/.", self.case)):
            with self.subTest(path_dir=path_dir):
                expected = (path_dir if os.path.isabs(path_dir) else f"{cwd.resolve()}/{path_dir}") + "/mise"
                wrapper.write_text('#!/bin/sh\n'
                                   f'[ "$0" = {shlex.quote(str(expected))} ] || exit 1\n'
                                   f'printf called >> {shlex.quote(str(marker))}\n')
                wrapper.chmod(0o755)
                self.env["PATH"] = f"{path_dir}:/usr/bin:/bin"
                result = subprocess.run(
                    [str(ROOT / "linux/install.sh"), "--skip-packages", "--skip-links", "--skip-plugins",
                     "--skip-mise-tools", "--yes"],
                    env=self.env, cwd=cwd, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f"Using mise at {expected}", result.stdout)
        self.assertEqual(marker.read_text(), "calledcalled")

    def test_mise_path_keeps_dotdot_traversal_through_directory_symlink(self):
        target = self.case / "other parent/tree"
        (target / "leaf").mkdir(parents=True)
        (target / "bin").mkdir()
        link = self.case / "linked tree"
        link.symlink_to(target / "leaf", target_is_directory=True)
        marker = self.case / "selected-calls"
        wrapper = target / "bin/mise"
        (self.home / ".config/mise").mkdir(parents=True)

        for path_dir in (f"{link}/../bin", "linked tree/../bin"):
            with self.subTest(path_dir=path_dir):
                expected = (path_dir if os.path.isabs(path_dir) else f"{self.case.resolve()}/{path_dir}") + "/mise"
                wrapper.write_text('#!/bin/sh\n'
                                   f'[ "$0" = {shlex.quote(expected)} ] || exit 1\n'
                                   f'[ "$PWD" = {shlex.quote(str(self.home))} ] || exit 1\n'
                                   f'printf selected >> {shlex.quote(str(marker))}\n')
                wrapper.chmod(0o755)
                self.env["PATH"] = f"{path_dir}:{self.bin}:/usr/bin:/bin"
                result = subprocess.run(
                    [str(ROOT / "linux/install.sh"), "--skip-packages", "--skip-links", "--skip-plugins",
                     "--skip-mise-tools", "--yes"],
                    env=self.env, cwd=self.case, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f"Using mise at {expected}", result.stdout)
        self.assertEqual(marker.read_text(), "selectedselected")

    def test_mise_probe_rejects_exported_functions_and_wrapper_controls(self):
        wrapper = self.bin / "mise"
        wrapper.write_text('#!/usr/bin/env bash\n'
                           'if [ "${PROBE_BYPASS:-}" = yes ]; then exit 0; fi\n'
                           'exec "$REAL_MISE" "$@"\n')
        wrapper.chmod(0o755)
        self.env["REAL_MISE"] = "/bin/false"
        for injected in ({"BASH_FUNC_exec%%": "() { return 0; }"},
                         {"PROBE_BYPASS": "yes"}):
            with self.subTest(injected=injected):
                result = subprocess.run(
                    [str(ROOT / "linux/install.sh"), "--skip-packages", "--skip-links", "--skip-plugins",
                     "--skip-mise-tools", "--yes"],
                    env={**self.env, **injected}, cwd=ROOT, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("is not usable; preserving it", result.stdout + result.stderr)

        real = self.case / "real\nmise"
        marker = self.case / "real-called"
        real.write_text(f'#!/bin/sh\nprintf called > {shlex.quote(str(marker))}\n')
        real.chmod(0o755)
        config = self.home / ".config/mise/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text('[tools]\nnode = "22.0.0"\n')
        result = subprocess.run(
            [str(ROOT / "linux/install.sh"), "--skip-packages", "--skip-links", "--skip-plugins",
             "--skip-mise-tools", "--yes"],
            env={**self.env, "REAL_MISE": str(real), "PROBE_BYPASS": "yes",
                 "BASH_FUNC_exec%%": "() { return 0; }"},
            cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(marker.read_text(), "called")
        self.assertEqual(config.read_text(), '[tools]\nnode = "22.0.0"\n')

    def test_mise_lookup_rejects_function_even_with_cwd_executable(self):
        executable = self.case / "mise"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        result = subprocess.run(
            [str(ROOT / "linux/install.sh"), "--skip-packages", "--skip-links", "--skip-plugins",
             "--skip-mise-tools", "--yes"],
            env={**self.env, "BASH_FUNC_mise%%": "() { return 0; }"},
            cwd=self.case, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Selected mise command is not a usable path", result.stdout + result.stderr)

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE"), "TEST_REAL_MISE not set")
    def test_full_and_direct_mise_probe_isolates_configs_and_supports_wrappers(self):
        real = self.case / "real/bin/mise"
        real.parent.mkdir(parents=True)
        shutil.copyfile(os.environ["TEST_REAL_MISE"], real)
        real.chmod(0o755)
        probe_env = self.case / "probe-env"
        self.env.update(REAL_MISE=str(real), EXAMPLE_TOKEN="private-token",
                        HTTPS_PROXY="http://user:password@proxy.example:8080",
                        AWS_ACCESS_KEY_ID="private-key", GITHUB_PAT="private-pat",
                        BASH_ENV=str(self.case / "hostile-bash-env"),
                        NODE_OPTIONS="--require=hostile")
        for directory in ("user-config", "system-config"):
            path = self.case / directory
            path.mkdir()
            (path / "miserc.toml").write_text("[settings\n")
        self.env.update(MISE_CONFIG_DIR=str(self.case / "user-config"),
                        MISE_SYSTEM_CONFIG_DIR=str(self.case / "system-config"))
        for name in (".miserc.toml", "mise.toml"):
            (self.home / name).write_text("[settings\n")
        self.mock("mise", f"""if [ "$1" = --version ]; then
    env | sort >> {shlex.quote(str(probe_env))}
    exec "$REAL_MISE" "$@"
fi
if [ "$1" = config ]; then exec "$REAL_MISE" "$@"; fi
exit 99""")
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise-tools", "--dry-run")
        self.assertFalse(probe_env.exists())
        result = subprocess.run(
            [str(ROOT / "linux/install.sh"), "--skip-packages", "--skip-links", "--skip-plugins",
             "--skip-mise-tools", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise-tools")
        captured = probe_env.read_text()
        self.assertEqual(captured.count(f"REAL_MISE={real}\n"), 2)
        self.assertNotIn("EXAMPLE_TOKEN=", captured)
        self.assertNotIn("HTTPS_PROXY=", captured)
        self.assertNotIn("AWS_ACCESS_KEY_ID=", captured)
        self.assertNotIn("GITHUB_PAT=", captured)
        self.assertNotIn("BASH_ENV=", captured)
        self.assertNotIn("NODE_OPTIONS=", captured)
        self.assertNotIn("MISE_ENV=hostile", captured)
        self.assertEqual(captured.count("MISE_SYSTEM_CONFIG_FILE=/dev/null/system.toml\n"), 2)
        for path in (self.home / ".miserc.toml", self.home / "mise.toml",
                     self.case / "user-config/miserc.toml",
                     self.case / "system-config/miserc.toml"):
            self.assertEqual(path.read_text(), "[settings\n")

    def test_full_preserves_unusable_off_path_mise(self):
        (self.bin / "mise").unlink()
        local = self.home / ".local/bin/mise"
        local.parent.mkdir(parents=True)
        self.mock("curl", f'echo download >> {shlex.quote(str(self.case / "downloads"))}\nexit 1')
        for kind in ("dangling", "nonexecutable", "broken"):
            with self.subTest(kind=kind):
                if kind == "dangling":
                    local.symlink_to(self.case / "missing")
                else:
                    local.write_text("#!/bin/sh\nexit 1\n")
                    local.chmod(0o755 if kind == "broken" else 0o644)
                output = self.run_full("--skip-packages", "--skip-shell", success=False)
                self.assertIn("is not usable; preserving it", output)
                self.assertTrue(local.is_symlink() if kind == "dangling" else local.is_file())
                self.assertFalse((self.case / "downloads").exists())
                local.unlink()

    def test_full_rejects_unusable_local_mise_even_with_path_mise(self):
        local = self.home / ".local/bin/mise"
        local.parent.mkdir(parents=True)
        for kind in ("dangling", "nonexecutable", "broken"):
            with self.subTest(kind=kind):
                if kind == "dangling":
                    local.symlink_to(self.case / "missing")
                else:
                    local.write_text("#!/bin/sh\nexit 90\n")
                    local.chmod(0o755 if kind == "broken" else 0o644)
                self.run_full("--skip-packages", "--skip-shell", "--dry-run",
                              success=kind == "broken")
                output = self.run_full("--skip-packages", "--skip-shell", success=False)
                self.assertIn("is not usable; preserving it", output)
                self.assertTrue(local.is_symlink() if kind == "dangling" else local.is_file())
                self.assertFalse(self.log.exists())
                local.unlink()

    def check_full_skip_mise_fish_startup(self, option):
        # A separate PATH keeps host integrations and the fixture's Copilot and
        # mise mocks out of Fish startup. npm is stubbed because the workspaces
        # profile probes it; no repository conf.d scripts are replaced.
        startup_bin = self.case / "startup-bin"
        startup_bin.mkdir()
        npm = startup_bin / "npm"
        npm.write_text("#!/bin/sh\nexit 0\n")
        npm.chmod(0o755)
        env = {
            "HOME": str(self.home), "USER": "fixture",
            "PATH": str(startup_bin), "TERM": "dumb",
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
        }
        fish = shutil.which("fish")
        cargo_env = self.home / ".cargo/env.fish"
        self.run_full("--skip-packages", "--skip-shell", option)
        self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")
        self.assertFalse(cargo_env.exists())

        def startup():
            return subprocess.run(
                [fish, "-i", "-c",
                 "printf 'cargo:%s\\neditor:%s\\n' \"$cargo_fixture\" \"$EDITOR\"; "
                 "functions -q __copilot_git-assist; and echo copilot-function; "
                 "not abbr --query ls; and abbr --query npmu; and echo abbreviations; "
                 "for tool in mise starship zoxide fzf atuin pay-respects copilot; "
                 "command -q $tool; and echo unexpected:$tool; end; true"],
                env=env, cwd=self.home, text=True, capture_output=True)

        missing = startup()
        self.assertEqual(missing.returncode, 0, missing.stderr)
        self.assertEqual(missing.stderr, "")
        self.assertEqual(missing.stdout, "cargo:\neditor:\ncopilot-function\nabbreviations\n")
        supported = subprocess.run(
            [fish, "--no-config", "-c", "abbr --add probe --command sudo probe"],
            env=env, cwd=self.home, text=True, capture_output=True).returncode == 0
        contextual = subprocess.run(
            [fish, "-i", "-c", "abbr --query sudoedit-editor"],
            env=env, cwd=self.home, text=True, capture_output=True)
        self.assertEqual(contextual.stderr, "")
        self.assertEqual(contextual.returncode == 0, supported)

        cargo_env.parent.mkdir(exist_ok=True)
        cargo_env.write_text("set -g cargo_fixture loaded\n")
        present = startup()
        self.assertEqual(present.returncode, 0, present.stderr)
        self.assertEqual(present.stderr, missing.stderr)
        self.assertEqual(present.stdout, "cargo:loaded\neditor:\ncopilot-function\nabbreviations\n")

        cargo_env.write_text("echo cargo-env-failure >&2\nfalse\n")
        failed = startup()
        self.assertIn("cargo-env-failure", failed.stderr)

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_full_skip_mise_fish_startup(self):
        self.check_full_skip_mise_fish_startup("--skip-mise")

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_full_skip_mise_tools_fish_startup(self):
        self.check_full_skip_mise_fish_startup("--skip-mise-tools")

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_interactive_fish_abbreviations_follow_available_targets(self):
        config = self.home / ".config/fish"
        shutil.copytree(ROOT / "fish", config, symlinks=True)
        startup_bin = self.case / "startup-bin"
        mise_bin = self.case / "mise-bin"
        startup_bin.mkdir()
        mise_bin.mkdir()
        # Reset paths after conf.d path setup, independently of host tools.
        early = config / "conf.d/19-test-path.fish"
        early.write_text("set -gx PATH $fixture_path\n")
        env = {
            "HOME": str(self.home), "USER": "fixture", "PATH": str(startup_bin),
            "fixture_path": str(startup_bin), "TERM": "dumb",
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
        }
        names = ("vim", "vi", "cat", "cd", "du", "grep", "ls", "more",
                 "ping", "top", "tree", "lls", "preview", "weather")
        query = "; ".join(f"abbr --show {name}" for name in names) + "; true"

        def startup():
            result = subprocess.run([shutil.which("fish"), "-i", "-c", query],
                                    env=env, cwd=self.home, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            return result.stdout.splitlines()

        self.assertEqual(startup(), [])
        for name in ("nvim", "bat", "dust", "rg", "eza", "most", "gping", "btm", "curl"):
            executable = mise_bin / name
            executable.write_text("#!/bin/sh\nexit 0\n")
            executable.chmod(0o755)
        fzf = mise_bin / "fzf"
        fzf.write_text("#!/bin/sh\nexit 0\n")
        fzf.chmod(0o755)
        mise = startup_bin / "mise"
        mise.write_text(f"#!/bin/sh\nprintf '%s\\n' 'fish_add_path --path {mise_bin}'\n")
        mise.chmod(0o755)
        zoxide = mise_bin / "zoxide"
        zoxide.write_text("#!/bin/sh\nprintf '%s\\n' 'function z; end'\n")
        zoxide.chmod(0o755)

        installed = startup()
        for name, expansion in (("vim", "nvim"), ("vi", "nvim"), ("cat", "bat"),
                                ("cd", "z"), ("du", "dust"), ("grep", "rgf"),
                                ("ls", "eza"), ("more", "most"), ("ping", "gping"),
                                ("top", "btm")):
            self.assertIn(f"abbr -a -- {name} {expansion}", installed)
        self.assertTrue(any("lls" in line for line in installed))
        self.assertTrue(any("tree" in line for line in installed))
        self.assertTrue(any("preview" in line for line in installed))
        self.assertTrue(any("weather" in line for line in installed))

        (mise_bin / "rg").unlink()
        zoxide.write_text("#!/bin/sh\nexit 0\n")
        early.write_text("set -gx PATH $fixture_path\nabbr --add ls 'user-ls'\n")
        partial = startup()
        self.assertIn("abbr -a -- ls user-ls", partial)
        self.assertFalse(any(line.startswith("abbr -a -- grep ") for line in partial))
        self.assertFalse(any(line.startswith("abbr -a -- cd ") for line in partial))
        self.assertIn("abbr -a -- cat bat", partial)

        (mise_bin / "fzf").unlink()
        (mise_bin / "rg").write_text("#!/bin/sh\nexit 0\n")
        (mise_bin / "rg").chmod(0o755)
        (mise_bin / "eza").unlink()
        zoxide.unlink()
        early.write_text("set -gx PATH $fixture_path\nfunction z; end\n"
                         "abbr --add ls 'user-ls'\n")
        function_target = startup()
        self.assertIn("abbr -a -- cd z", function_target)
        self.assertIn("abbr -a -- ls user-ls", function_target)
        self.assertFalse(any(line.startswith("abbr -a -- tree ") for line in function_target))
        self.assertFalse(any(line.startswith("abbr -a -- grep ") for line in function_target))
        self.assertFalse(any(line.startswith("abbr -a -- preview ") for line in function_target))

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_copilot_fresh_data_home_restrictive_umask_nonroot(self):
        config = self.case / "fish-config/fish/conf.d"
        config.mkdir(parents=True)
        shutil.copy(ROOT / "fish/conf.d/53-github-copilot-cli.fish", config)
        copilot = self.bin / "copilot"
        calls = self.case / "completion-calls"
        calls.touch(mode=0o600)
        copilot.write_text("#!/bin/sh\n"
                           f'echo "$*" >> {shlex.quote(str(calls))}\n'
                           "printf 'complete -c copilot -l fixture-generated\\n'\n")
        copilot.chmod(0o755)
        accessible = self.case / "accessible-data"
        inaccessible = self.case / "inaccessible-data"
        accessible.mkdir(mode=0o700)
        inaccessible.mkdir(mode=0o700)
        marker = inaccessible / "keep"
        marker.write_text("untouched")
        inaccessible.chmod(0)
        cache = self.case / "cache"
        cache.mkdir(mode=0o700)

        nobody = pwd.getpwnam("nobody") if os.geteuid() == 0 else None
        if nobody:
            self.fixture.chmod(0o755)
            for directory, dirs, files in os.walk(self.case, followlinks=False):
                os.chown(directory, nobody.pw_uid, nobody.pw_gid)
                for name in dirs + files:
                    os.chown(Path(directory) / name, nobody.pw_uid, nobody.pw_gid,
                             follow_symlinks=False)

        def drop_privileges():
            os.umask(0o777)
            if nobody:
                os.setgroups([])
                os.setgid(nobody.pw_gid)
                os.setuid(nobody.pw_uid)

        def startup(data):
            env = {"HOME": str(self.home), "USER": "fixture",
                   "PATH": f"{self.bin}:/usr/bin:/bin", "TERM": "dumb",
                   "XDG_CONFIG_HOME": str(self.case / "fish-config"),
                   "XDG_DATA_HOME": str(data), "XDG_CACHE_HOME": str(cache)}
            return subprocess.run(
                [shutil.which("fish"), "-i", "-c",
                 "umask; complete -C 'copilot --fixture'"],
                env=env, cwd=self.home, text=True, capture_output=True,
                preexec_fn=drop_privileges)

        fresh = self.case / "fresh-data"
        try:
            for data in (fresh, inaccessible):
                with self.subTest(data=data.name):
                    result = startup(data)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("0777", result.stdout)
                    self.assertNotIn("--fixture-generated", result.stdout)
                    self.assertIn("Unsafe Copilot Fish completion directory", result.stderr)
                    self.assertEqual(data.stat().st_mode & 0o777, 0)
                    self.assertEqual(calls.read_text(), "")
            inaccessible.chmod(0o700)
            self.assertEqual(marker.read_text(), "untouched")
            inaccessible.chmod(0)
            result = startup(accessible)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("0777", result.stdout)
            self.assertIn("--fixture-generated", result.stdout)
            self.assertEqual(calls.read_text().splitlines(), ["completion fish"])
            self.assertEqual(accessible.stat().st_mode & 0o777, 0o700)
            target = accessible / "dotfiles/fish/completions/copilot.fish"
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        finally:
            # Only fixture directories are repaired so the test can clean up.
            for data in (fresh, inaccessible):
                if data.exists():
                    data.chmod(0o700)

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_linked_fish_copilot_completions(self):
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise")
        if os.geteuid() == 0:
            os.chown(self.home / ".local/share", os.getuid(), os.getgid())
        # A clean checkout copy avoids depending on ignored local completions.
        checkout = self.case / "checkout"
        checkout.mkdir()
        shutil.copytree(ROOT / "fish", checkout / "fish", symlinks=True,
                        ignore=shutil.ignore_patterns("copilot.fish"))
        link = self.home / ".config/fish"
        link.unlink()
        link.symlink_to(checkout / "fish")
        startup_bin = self.case / "startup-bin"
        startup_bin.mkdir()
        for name in ("mkdir", "ln", "rm", "rmdir", "chmod"):
            (startup_bin / name).symlink_to(shutil.which(name))
        calls = self.case / "copilot-calls"
        copilot = startup_bin / "copilot"
        copilot.write_text("#!/bin/sh\n"
                           f'echo "$*" >> {shlex.quote(str(calls))}\n'
                           'printf "complete -c copilot -l fixture-generated\\n"\n')
        copilot.chmod(0o755)
        env = {"HOME": str(self.home), "USER": "fixture",
               "PATH": str(startup_bin), "TERM": "dumb",
               "XDG_CONFIG_HOME": str(self.home / ".config"),
               "XDG_DATA_HOME": str(self.case / "custom-data"),
               "XDG_CACHE_HOME": str(self.home / ".cache")}
        target = self.case / "custom-data/dotfiles/fish/completions/copilot.fish"
        def startup(command="complete -C 'copilot --fixture'", mask=None):
            return subprocess.run([shutil.which("fish"), "-i", "-c", command],
                                  env=env, cwd=self.home, text=True, capture_output=True,
                                  preexec_fn=(lambda: os.umask(mask)) if mask is not None else None)

        before = {p.relative_to(checkout): p.read_bytes()
                  for p in checkout.rglob("*") if p.is_file()}
        first = startup()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stderr, "")
        self.assertIn("--fixture-generated", first.stdout)
        self.assertEqual(calls.read_text().splitlines(), ["completion fish"])
        self.assertTrue(target.is_file())
        self.assertEqual(before, {p.relative_to(checkout): p.read_bytes()
                                  for p in checkout.rglob("*") if p.is_file()})
        again = startup()
        self.assertEqual(again.stderr, "")
        self.assertIn("--fixture-generated", again.stdout)
        self.assertEqual(calls.read_text().splitlines(), ["completion fish"])

        # A completion remains discoverable when copilot is added to PATH later.
        late_bin = self.case / "late-bin"
        late_bin.mkdir()
        copilot.rename(late_bin / "copilot")
        late = startup(f"set -gx PATH {shlex.quote(str(late_bin))} $PATH; "
                       "complete -C 'copilot --fixture'")
        self.assertEqual(late.stderr, "")
        self.assertIn("--fixture-generated", late.stdout)
        self.assertEqual(calls.read_text().splitlines(), ["completion fish"])
        (late_bin / "copilot").rename(copilot)

        target.write_text("complete -c copilot -l retained\n")
        retained = startup("complete -C 'copilot --retained'")
        self.assertEqual(retained.stderr, "")
        self.assertIn("--retained", retained.stdout)
        self.assertEqual(target.read_text(), "complete -c copilot -l retained\n")
        self.assertEqual(calls.read_text().splitlines(), ["completion fish"])

        # A user's normal completions remain authoritative.
        user_completion = checkout / "fish/completions/copilot.fish"
        user_completion.write_text("complete -c copilot -l user-existing\n")
        preferred = startup("complete -C 'copilot --user'")
        self.assertEqual(preferred.stderr, "")
        self.assertIn("--user-existing", preferred.stdout)
        user_completion.unlink()

        # A restrictive caller umask must not make new components inaccessible
        # or the published completion unreadable, and must remain unchanged.
        restricted_parent = self.case / "restricted-parent"
        restricted_parent.mkdir(mode=0o751)
        restricted_parent.chmod(0o751)
        restricted_data = restricted_parent / "new-data"
        # Set the data path after Fish's own startup, which may create it itself.
        restricted = startup(
            f"set -gx XDG_DATA_HOME {shlex.quote(str(restricted_data))}; "
            f"source {shlex.quote(str(checkout / 'fish/conf.d/53-github-copilot-cli.fish'))}; "
            "umask; complete -C 'copilot --fixture'", mask=0o777)
        self.assertEqual(restricted.stderr, "")
        self.assertEqual(restricted.returncode, 0)
        self.assertIn("0777", restricted.stdout)
        self.assertIn("--fixture-generated", restricted.stdout)
        self.assertEqual(restricted_parent.stat().st_mode & 0o777, 0o751)
        for directory in (restricted_data, restricted_data / "dotfiles",
                          restricted_data / "dotfiles/fish",
                          restricted_data / "dotfiles/fish/completions"):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        restricted_target = restricted_data / "dotfiles/fish/completions/copilot.fish"
        self.assertEqual(restricted_target.stat().st_mode & 0o777, 0o600)
        self.assertFalse((restricted_target.parent / ".copilot-generation").exists())
        env["XDG_DATA_HOME"] = str(restricted_data)
        restricted_again = startup("complete -C 'copilot --fixture'", mask=0o777)
        self.assertEqual(restricted_again.stderr, "")
        self.assertIn("--fixture-generated", restricted_again.stdout)
        env["XDG_DATA_HOME"] = str(self.case / "custom-data")

        target.unlink()
        copilot.write_text("#!/bin/sh\necho partial\necho generation-error >&2\nexit 7\n")
        failed = startup("true")
        self.assertIn("generation-error", failed.stderr)
        self.assertIn("completion generation failed", failed.stderr)
        self.assertFalse(target.exists())
        self.assertFalse((target.parent / ".copilot-generation").exists())
        copilot.write_text("#!/bin/sh\nexit 0\n")
        empty = startup("true")
        self.assertIn("empty Fish completion", empty.stderr)
        self.assertFalse(target.exists())

        # An interrupted generation must not silently prevent future retries.
        lock = target.parent / ".copilot-generation"
        lock.mkdir()
        stale = startup("true")
        self.assertIn("in progress or interrupted", stale.stderr)
        self.assertIn(str(lock), stale.stderr)
        self.assertTrue(lock.is_dir())
        lock.rmdir()

        # A second shell must not remove or disturb an active generator.
        fifo = self.case / "generator-release"
        os.mkfifo(fifo)
        started = self.case / "generator-started"
        copilot.write_text("#!/bin/sh\n"
                           f': > {shlex.quote(str(started))}\n'
                           f'read signal < {shlex.quote(str(fifo))}\n'
                           "printf 'complete -c copilot -l concurrent\\n'\n")
        active = subprocess.Popen([shutil.which("fish"), "-i", "-c", "true"],
                                  env=env, cwd=self.home, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  start_new_session=True)
        try:
            deadline = time.monotonic() + 10
            while not started.exists() and active.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(started.exists(), "generator did not start")
            concurrent = startup("true")
            self.assertIn("in progress or interrupted", concurrent.stderr)
            self.assertTrue(lock.is_dir())
            with fifo.open("w") as release:
                release.write("continue\n")
            _, stderr = active.communicate(timeout=10)
            self.assertEqual(active.returncode, 0, stderr)
            self.assertEqual(stderr, "")
            self.assertIn("-l concurrent", target.read_text())
            self.assertFalse(lock.exists())
        finally:
            if active.poll() is None:
                os.killpg(active.pid, signal.SIGKILL)
                active.communicate()
        target.unlink()

        ln = startup_bin / "ln"
        ln.unlink()
        ln.write_text("#!/bin/sh\nexit 1\n")
        ln.chmod(0o755)
        copilot.write_text("#!/bin/sh\nprintf 'complete -c copilot -l fixture\\n'\n")
        install_failed = startup("true")
        self.assertIn("Cannot install Copilot Fish completion", install_failed.stderr)
        self.assertFalse(target.exists())
        self.assertFalse(lock.exists())
        ln.unlink()
        ln.symlink_to(shutil.which("ln"))

        chmod = startup_bin / "chmod"
        chmod.unlink()
        chmod.write_text("#!/bin/sh\nexit 1\n")
        chmod.chmod(0o755)
        permissions_failed = startup("true", mask=0o777)
        self.assertIn("Cannot set permissions on Copilot Fish completion", permissions_failed.stderr)
        self.assertFalse(target.exists())
        self.assertFalse(lock.exists())
        chmod.unlink()
        chmod.symlink_to(shutil.which("chmod"))

        # mkdir can fail because another shell won the creation race.
        race_data = self.case / "race-data"
        race_data.mkdir()
        race_dir = race_data / "dotfiles"
        mkdir = startup_bin / "mkdir"
        mkdir.unlink()
        mkdir.write_text("#!/bin/sh\n"
                         f'if [ "$4" = {shlex.quote(str(race_dir))} ]; then\n'
                         '  /usr/bin/mkdir "$@"\n  exit 1\nfi\n'
                         'exec /usr/bin/mkdir "$@"\n')
        mkdir.chmod(0o755)
        copilot.write_text("#!/bin/sh\nprintf 'complete -c copilot -l raced\\n'\n")
        env["XDG_DATA_HOME"] = str(race_data)
        raced = startup("complete -C 'copilot --raced'")
        self.assertEqual(raced.stderr, "")
        self.assertIn("--raced", raced.stdout)

        # A raced-in symlink is still unsafe, even when mkdir reports failure.
        unsafe_data = self.case / "race-unsafe"
        unsafe_data.mkdir()
        unsafe_dir = unsafe_data / "dotfiles"
        mkdir.write_text("#!/bin/sh\n"
                         f'if [ "$4" = {shlex.quote(str(unsafe_dir))} ]; then\n'
                         f'  /usr/bin/ln -s {shlex.quote(str(checkout))} "$4"\n'
                         '  exit 1\nfi\nexec /usr/bin/mkdir "$@"\n')
        env["XDG_DATA_HOME"] = str(unsafe_data)
        raced_unsafe = startup("true")
        self.assertIn("Unsafe Copilot Fish completion directory", raced_unsafe.stderr)
        self.assertFalse((checkout / "fish/completions/copilot.fish").exists())
        mkdir.unlink()
        mkdir.symlink_to(shutil.which("mkdir"))
        env["XDG_DATA_HOME"] = str(self.case / "custom-data")

        target.symlink_to(self.case / "protected")
        unsafe = startup("true")
        self.assertIn("Unsafe Copilot Fish completion directory", unsafe.stderr)
        self.assertTrue(target.is_symlink())
        self.assertFalse((self.case / "protected").exists())
        target.unlink()

        env["XDG_DATA_HOME"] = str(checkout)
        unsafe = startup("true")
        self.assertIn("Unsafe Copilot Fish completion directory", unsafe.stderr)
        self.assertFalse((checkout / "dotfiles").exists())
        env["XDG_DATA_HOME"] = str(self.case / "data-link")
        (self.case / "data-link").symlink_to(checkout, target_is_directory=True)
        unsafe = startup("true")
        self.assertIn("Unsafe Copilot Fish completion directory", unsafe.stderr)
        self.assertFalse((checkout / "dotfiles").exists())

        copilot.unlink()
        absent = startup("true")
        self.assertEqual(absent.stderr, "")
        self.assertFalse((checkout / "dotfiles").exists())

        copilot.write_text("#!/bin/sh\nprintf 'complete -c copilot -l default-data\\n'\n")
        copilot.chmod(0o755)
        env.pop("XDG_DATA_HOME")
        default = startup("complete -C 'copilot --default'")
        self.assertEqual(default.stderr, "")
        self.assertIn("--default-data", default.stdout)
        self.assertTrue((self.home / ".local/share/dotfiles/fish/completions/copilot.fish").is_file())

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_full_selected_mise_matches_interactive_fish(self):
        local = self.home / ".local/bin/mise"
        local.parent.mkdir(parents=True)
        calls = self.case / "selected-mise-calls"
        script = ("#!/bin/sh\n" + MISE_CONFIG_MOCK +
                  f'printf "%s %s\\n" "$0" "$*" >> {shlex.quote(str(calls))}\n'
                  'if [ "$1" = --version ]; then echo "mise 2026"; fi\n')
        # Exercise both PATH selection and local selection against a competing PATH.
        for use_local in (False, True):
            with self.subTest(use_local=use_local):
                if use_local:
                    local.write_text(script)
                    local.chmod(0o755)
                else:
                    (self.bin / "mise").write_text(script)
                    (self.bin / "mise").chmod(0o755)
                self.run_full("--skip-packages", "--skip-shell")
                selected = local if use_local else self.bin / "mise"
                if use_local:
                    self.mock("mise", f'echo competing >> {shlex.quote(str(self.log))}\nexit 90')
                env = self.env.copy()
                env["TERM"] = "dumb"
                result = subprocess.run(
                    [shutil.which("fish"), "-i", "-c", "command -s mise"],
                    env=env, cwd=self.home, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), str(selected))
                lines = calls.read_text().splitlines()
                self.assertIn(f"{selected} trust {ROOT}/mise/config.toml", lines)
                self.assertIn(f"{selected} install -C {self.home}", lines)
                self.assertIn(f"{selected} activate fish --no-hook-env", lines)
                self.assertIn(f"{selected} hook-env -s fish", lines)
                self.assertFalse(self.log.exists())
                calls.unlink()

    def test_full_installs_missing_mise_once(self):
        (self.bin / "mise").unlink()
        local = self.home / ".local/bin/mise"
        downloaded = self.case / "downloaded-mise"
        downloaded.write_text("#!/bin/sh\n" + MISE_CONFIG_MOCK +
                              f'printf "%s\\n" "$*" >> {shlex.quote(str(self.log))}\n')
        downloaded.chmod(0o755)
        downloads = self.case / "downloads"
        installer = f"cp {shlex.quote(str(downloaded))} {shlex.quote(str(local))}"
        self.mock("curl", f'echo download >> {shlex.quote(str(downloads))}\n'
                          f'printf "%s\\n" {shlex.quote(installer)}')
        self.run_full("--skip-packages", "--skip-shell", "--dry-run")
        self.assertFalse(downloads.exists())
        self.assertFalse(local.exists())
        self.run_full("--skip-packages", "--skip-shell")
        self.run_full("--skip-packages", "--skip-shell")
        self.assertEqual(downloads.read_text(), "download\n")
        self.assertEqual(self.log.read_text().splitlines(), [
            "--version", f"trust {ROOT}/mise/config.toml", f"install -C {self.home}",
            "--version", f"trust {ROOT}/mise/config.toml", f"install -C {self.home}",
        ])

    def test_full_mise_bootstrap_private_umask(self):
        (self.bin / "mise").unlink()
        local = self.home / ".local/bin/mise"
        downloaded = self.case / "downloaded-mise"
        downloaded.write_text(
            '#!/bin/sh\n'
            'if [ "${1:-}" = --version ]; then exit 0; fi\n'
            'printf "after bootstrap umask: %s\\n" "$(umask)" >&2\n'
            'exit 1\n')
        downloaded.chmod(0o755)
        installer = ('printf "installer umask: %s\\n" "$(umask)" >&2\n'
                     f'cp {shlex.quote(str(downloaded))} {shlex.quote(str(local))}')
        self.mock("curl", f'printf "%s\\n" {shlex.quote(installer)}')

        output = self.run_full("--skip-packages", "--skip-shell", "--dry-run", umask=0o777)
        self.assertNotIn("installer umask:", output)
        self.assertFalse((self.home / ".local").exists())
        output = self.run_full("--skip-packages", "--skip-shell", success=False, umask=0o777)
        self.assertIn("installer umask: 0077", output)
        self.assertIn("after bootstrap umask: 0777", output)
        self.assertEqual((self.home / ".local").stat().st_mode & 0o777, 0o700)
        self.assertEqual(local.parent.stat().st_mode & 0o777, 0o700)
        self.assertTrue(os.access(local, os.X_OK))

    def test_full_mise_bootstrap_normal_umask_and_existing_dirs(self):
        (self.bin / "mise").unlink()
        local = self.home / ".local/bin/mise"
        downloaded = self.case / "downloaded-mise"
        downloaded.write_text("#!/bin/sh\n" + MISE_CONFIG_MOCK +
                              'if [ "$1" = --version ]; then echo "mise 2026"; fi\n')
        downloaded.chmod(0o755)
        installer = f"cp {shlex.quote(str(downloaded))} {shlex.quote(str(local))}"
        self.mock("curl", f'printf "%s\\n" {shlex.quote(installer)}')
        self.run_full("--skip-packages", "--skip-shell", umask=0o022)
        self.assertEqual((self.home / ".local").stat().st_mode & 0o777, 0o700)
        self.assertEqual(local.parent.stat().st_mode & 0o777, 0o700)

        local.unlink()
        (self.home / ".local").chmod(0o755)
        local.parent.chmod(0o751)
        self.run_full("--skip-packages", "--skip-shell", umask=0o022)
        self.assertEqual((self.home / ".local").stat().st_mode & 0o777, 0o755)
        self.assertEqual(local.parent.stat().st_mode & 0o777, 0o751)

    def test_full_mise_bootstrap_failure_stops_setup(self):
        (self.bin / "mise").unlink()
        self.mock("curl", "exit 42")
        output = self.run_full("--skip-packages", "--skip-shell", success=False, umask=0o777)
        self.assertIn("mise installer failed", output)
        self.assertFalse((self.home / ".config/fish").exists())
        self.assertFalse((self.home / ".local/bin/mise").exists())

    def test_full_mise_bootstrap_directory_failure_stops_setup(self):
        (self.bin / "mise").unlink()
        self.mock("mkdir", f'if [ "$*" = "-p {self.home}/.local/bin" ]; then exit 42; fi\n'
                           'exec /usr/bin/mkdir "$@"')
        downloaded = self.case / "downloaded"
        self.mock("curl", f'echo ran > {shlex.quote(str(downloaded))}')
        output = self.run_full("--skip-packages", "--skip-shell", success=False)
        self.assertIn("mise installer failed", output)
        self.assertFalse(downloaded.exists())
        self.assertFalse((self.home / ".local/bin").exists())

    def test_full_mise_commands_use_shared_config_and_preserve_network(self):
        profile = self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text(OLD_MISE_PROFILE)
        hostile = self.case / "hostile-config"
        hostile.mkdir()
        (hostile / "config.toml").write_text("unchanged\n")
        self.env.update(
            MISE_CONFIG_DIR=str(hostile),
            MISE_GLOBAL_CONFIG_FILE=str(self.case / "hostile.toml"),
            MISE_SYSTEM_CONFIG_DIR=str(self.case / "hostile-system"),
            MISE_CEILING_PATHS="/", MISE_EXEC_AUTO_INSTALL="true",
            MISE_OFFLINE="true", MISE_GITHUB_TOKEN="fixture-mise-token",
            MISE_CUSTOM_API_KEY="fixture-mise-key",
            MISE_GITHUB_CREDENTIAL_COMMAND="gh auth token",
            MISE_GITLAB_CREDENTIAL_COMMAND="fixture-credential-command",
            GH_TOKEN="fixture-gh-token", GITHUB_TOKEN="fixture-github-token",
            HTTP_PROXY="http://proxy.example:8080", CURL_CA_BUNDLE="/custom/bundle",
            RUSTUP_HOME=str(self.case / "rustup"),
            XDG_CACHE_HOME=str(self.case / "hostile-cache"),
            XDG_STATE_HOME=str(self.case / "hostile-state"),
        )
        self.mock("mise", MISE_CONFIG_MOCK + f"""if [ "$1" = --version ]; then exit 0; fi
test "$PWD" = "$HOME"
test "$MISE_CONFIG_DIR" = "$HOME/.config/mise"
test "$MISE_GLOBAL_CONFIG_FILE" = "$HOME/.config/mise/config.toml"
test "$(readlink -f "$MISE_GLOBAL_CONFIG_FILE")" = {shlex.quote(str(ROOT / "mise/config.toml"))}
test "${{MISE_SYSTEM_CONFIG_DIR-unset}}" = unset
test "${{MISE_SYSTEM_CONFIG_FILE-unset}}" = unset
test "${{MISE_CEILING_PATHS-unset}}" = unset
test "${{MISE_ENV-unset}}" = unset
test "${{MISE_GO_VERSION-unset}}" = unset
test "${{MISE_EXEC_AUTO_INSTALL-unset}}" = unset
test "${{MISE_AUTO_INSTALL-unset}}" = unset
test "${{MISE_NOT_FOUND_AUTO_INSTALL-unset}}" = unset
test "$MISE_OFFLINE" = true
test "$MISE_GITHUB_TOKEN" = fixture-mise-token
test "$MISE_CUSTOM_API_KEY" = fixture-mise-key
test "$MISE_GITHUB_CREDENTIAL_COMMAND" = "gh auth token"
test "$MISE_GITLAB_CREDENTIAL_COMMAND" = fixture-credential-command
test "$GH_TOKEN" = fixture-gh-token
test "$GITHUB_TOKEN" = fixture-github-token
test "$HTTPS_PROXY" = http://proxy.example:8080
test "$HTTP_PROXY" = http://proxy.example:8080
test "$SSL_CERT_FILE" = /custom/ca.pem
test "$CURL_CA_BUNDLE" = /custom/bundle
test "$CARGO_HOME" = {shlex.quote(str(self.case / "cargo"))}
test "$RUSTUP_HOME" = {shlex.quote(str(self.case / "rustup"))}
test "$XDG_CONFIG_HOME" = "$HOME/.config"
test "$XDG_DATA_HOME" = {shlex.quote(str(self.case / "hostile-data"))}
test "$XDG_CACHE_HOME" = {shlex.quote(str(self.case / "hostile-cache"))}
test "$XDG_STATE_HOME" = {shlex.quote(str(self.case / "hostile-state"))}
mkdir -p "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME"
printf '%s\\n' "$1" >> "$XDG_DATA_HOME/mise-test"
printf '%s\\n' "$1" >> "$XDG_CACHE_HOME/mise-test"
printf '%s\\n' "$1" >> "$XDG_STATE_HOME/mise-test"
printf '%s\\n' "$*" >> {shlex.quote(str(self.log))}""")
        self.run_full("--skip-packages", "--skip-shell")
        self.assertEqual(self.log.read_text().splitlines(), [
            f"trust {ROOT}/mise/config.toml", f"install -C {self.home}",
        ])
        self.assertEqual((hostile / "config.toml").read_text(), "unchanged\n")
        self.assertEqual((self.home / ".config/fish.backup/conf.d/dotfiles-sandbox-mise.fish").read_text(),
                         OLD_MISE_PROFILE)
        for name in ("hostile-data", "hostile-cache", "hostile-state"):
            self.assertEqual((self.case / name / "mise-test").read_text(), "trust\ninstall\n")

    @unittest.skipUnless(os.environ.get("TEST_REAL_MISE"), "TEST_REAL_MISE not set")
    def test_full_real_mise_config_discovery(self):
        real_mise = os.environ["TEST_REAL_MISE"]
        local = self.home / ".local/bin/mise"
        local.parent.mkdir(parents=True)
        config_output = self.case / "real-config.json"
        tools_output = self.case / "real-tools.json"
        (self.home / "mise.toml").write_text('[tools]\nnode = "22.1.0"\n')
        (self.home / "mise.hostile.toml").write_text('[tools]\nnode = "19.0.0"\n')
        self.env.update(MISE_OFFLINE="true",
                        XDG_STATE_HOME=str(self.case / "state"),
                        XDG_CACHE_HOME=str(self.case / "cache"),
                        MISE_CEILING_PATHS=str(self.home))
        local.write_text(
            "#!/bin/sh\nset -eu\n"
            f"real={shlex.quote(real_mise)}\n"
            'if [ "$1" = install ]; then\n'
            f'  "$real" -C "$HOME" config ls --json > {shlex.quote(str(config_output))}\n'
            f'  "$real" -C "$HOME" ls node --current --json > {shlex.quote(str(tools_output))}\n'
            'else\n  exec "$real" "$@"\nfi\n')
        local.chmod(0o755)
        self.run_full("--skip-packages", "--skip-shell")
        paths = {entry["path"] for entry in json.loads(config_output.read_text())}
        self.assertIn(str(self.home / ".config/mise/config.toml"), paths)
        self.assertIn(str(self.home / "mise.toml"), paths)
        self.assertNotIn(str(self.home / "mise.hostile.toml"), paths)
        tools = json.loads(tools_output.read_text())
        self.assertEqual(tools[0]["version"], "22.1.0")
        self.assertEqual(tools[0]["source"]["path"], str(self.home / "mise.toml"))
        self.assertTrue(tools[0]["install_path"].startswith(self.env["XDG_DATA_HOME"] + "/"))
        self.assertTrue((self.case / "state/mise/trusted-configs").is_dir())
        self.assertTrue((self.case / "cache/mise").is_dir())

    def test_full_rejects_redirected_xdg_config_before_changes(self):
        self.env["XDG_CONFIG_HOME"] = str(self.case / "hostile-config")
        output = self.run_full("--skip-packages", "--skip-shell", success=False)
        self.assertIn("Full setup requires XDG_CONFIG_HOME", output)
        self.assertFalse(self.log.exists())
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse((self.case / "hostile-config").exists())

    def test_full_mise_reports_trust_and_install_failures(self):
        for failing in ("trust", "install"):
            with self.subTest(failing=failing):
                self.mock("mise", MISE_CONFIG_MOCK + f"""if [ "$1" = {failing} ]; then exit 23; fi
printf '%s\\n' "$*" >> {shlex.quote(str(self.log))}""")
                output = self.run_full("--skip-packages", "--skip-shell", success=False)
                expected = "mise could not trust the repo config" if failing == "trust" else \
                           "mise tool installation failed using"
                self.assertIn(expected, output)

    def test_full_mise_leaves_unset_xdg_directories_unset(self):
        for name in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
            self.env.pop(name, None)
        self.mock("mise", MISE_CONFIG_MOCK + f"""if [ "$1" = --version ]; then exit 0; fi
test "${{XDG_DATA_HOME-unset}}" = unset
test "${{XDG_CACHE_HOME-unset}}" = unset
test "${{XDG_STATE_HOME-unset}}" = unset
printf '%s\\n' "$*" >> {shlex.quote(str(self.log))}""")
        self.run_full("--skip-packages", "--skip-shell")
        self.assertEqual(self.log.read_text().splitlines(), [
            f"trust {ROOT}/mise/config.toml", f"install -C {self.home}",
        ])

    def test_full_mise_installer_is_sanitized_and_errors_are_reported(self):
        (self.bin / "mise").unlink()
        self.env.update(MISE_CONFIG_DIR="/hostile", MISE_INSTALL_PATH="/hostile/mise",
                        MISE_OFFLINE="true", GITHUB_TOKEN="fixture-token")
        local = self.home / ".local/bin/mise"
        self.mock("curl", f"""cat <<'INSTALLER'
set -eu
test "$PWD" = "$HOME"
test "$MISE_CONFIG_DIR" = "$HOME/.config/mise"
test "${{MISE_INSTALL_PATH-unset}}" = unset
test "${{MISE_ENV-unset}}" = unset
test "$MISE_OFFLINE" = true
test "$GITHUB_TOKEN" = fixture-token
test "$HTTPS_PROXY" = http://proxy.example:8080
test "$SSL_CERT_FILE" = /custom/ca.pem
cp {shlex.quote(str(self.bin / "mise-fixture"))} {shlex.quote(str(local))}
chmod +x {shlex.quote(str(local))}
INSTALLER""")
        self.mock("mise-fixture", MISE_CONFIG_MOCK + "exit 0")
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise-tools")
        self.assertTrue(local.is_file())
        local.unlink()
        self.mock("curl", "exit 12")
        output = self.run_full("--skip-packages", "--skip-shell", success=False)
        self.assertIn("mise installer failed; check the network and retry", output)

    def test_direct_linux_mise_environment_is_unchanged(self):
        self.mock("mise", MISE_CONFIG_MOCK + f"""if [ "$1" = --version ]; then exit 0; fi
test "$MISE_ENV" = hostile
test "$MISE_GO_VERSION" = old
test "$MISE_AUTO_INSTALL" = true
test "$XDG_DATA_HOME" = {shlex.quote(str(self.case / "hostile-data"))}
printf '%s\\n' "$*" >> {shlex.quote(str(self.log))}""")
        result = subprocess.run(
            [str(ROOT / "install-linux"), "--skip-packages", "--skip-links", "--skip-plugins", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), [
            f"trust {ROOT}/mise/config.toml", f"install -C {self.home}",
        ])

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_interactive_fish_optional_integrations(self):
        env = {"HOME": str(self.home), "PATH": str(self.bin), "TERM": "dumb",
               "XDG_CONFIG_HOME": str(self.home / ".config"),
               "XDG_DATA_HOME": str(self.home / ".local/share"),
               "XDG_CACHE_HOME": str(self.home / ".cache")}
        (self.bin / "mise").unlink()
        fish = shutil.which("fish")
        command = f"source {shlex.quote(str(ROOT / 'fish/config.fish'))}; " \
                  "printf 'initialized:%s\\n' $integration_initialized"
        def run_fish():
            return subprocess.run([fish, "--no-config", "-i", "-c", command],
                                  env=env, cwd=self.home, text=True, capture_output=True)

        missing = run_fish()
        self.assertEqual(missing.returncode, 0, missing.stderr)
        self.assertEqual(missing.stderr, "")
        self.assertEqual(missing.stdout, "initialized:\n")

        calls = self.case / "fish-integrations"
        for tool in ("starship", "zoxide", "fzf", "atuin", "pay-respects"):
            self.mock(tool, f'printf "%s %s\\n" {shlex.quote(tool)} "$*" >> {shlex.quote(str(calls))}\n'
                            f'printf "set -ga integration_initialized %s\\n" {shlex.quote(tool)}')
        installed = run_fish()
        self.assertEqual(installed.returncode, 0, installed.stderr)
        self.assertEqual(installed.stderr, "")
        self.assertEqual(installed.stdout.splitlines(), [
            "initialized:starship", "initialized:zoxide", "initialized:fzf",
            "initialized:atuin", "initialized:pay-respects",
        ])
        self.assertEqual(calls.read_text().splitlines(), [
            "starship init fish", "zoxide init fish", "fzf --fish",
            "atuin init fish", "pay-respects fish",
        ])
        if Path("/workspaces").is_dir():
            cargo_atuin = self.home / ".cargo/bin/atuin"
            cargo_atuin.parent.mkdir(parents=True)
            cargo_atuin.write_text("#!/bin/sh\n"
                                   f'printf "cargo-atuin %s\\n" "$*" >> {shlex.quote(str(calls))}\n'
                                   'if [ "$1" = status ]; then echo "Username: fixture"; fi\n')
            cargo_atuin.chmod(0o755)
            (self.bin / "grep").symlink_to("/usr/bin/grep")
            calls.unlink()
            logged_in = run_fish()
            self.assertEqual(logged_in.returncode, 0, logged_in.stderr)
            self.assertEqual(logged_in.stderr, "")
            self.assertIn("cargo-atuin status", calls.read_text())
            self.assertNotIn("cargo-atuin login", calls.read_text())
            cargo_atuin.write_text("#!/bin/sh\n"
                                   f'printf "cargo-atuin %s\\n" "$*" >> {shlex.quote(str(calls))}\n')
            env.update(ATUIN_USERNAME="user", ATUIN_PASSWORD="pass", ATUIN_KEY="key")
            calls.unlink()
            login = run_fish()
            self.assertEqual(login.returncode, 0, login.stderr)
            self.assertEqual(login.stderr, "")
            self.assertIn("cargo-atuin login -u user -p pass -k key", calls.read_text())

    def test_full_migrates_old_managed_fish(self):
        profiles = self.home / ".config/fish/conf.d"
        profiles.mkdir(parents=True)
        (profiles / "dotfiles-ai-sandbox.fish").write_text(
            '# Linux AI sandbox: make the user-local Copilot CLI available.\nfish_add_path --path "$HOME/.local/bin"\n')
        (profiles / "dotfiles-sandbox-mise.fish").write_text(OLD_MISE_PROFILE)
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise")
        self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")
        self.assertTrue((self.home / ".config/fish.backup/conf.d/dotfiles-sandbox-mise.fish").is_file())
        external = self.home / ".local/share/dotfiles-sandbox/fish"
        self.assertTrue((external / "dotfiles-ai-sandbox.fish").is_file())
        self.assertFalse((external / "dotfiles-sandbox-mise.fish").exists())
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise")

    @unittest.skipUnless(importlib.util.find_spec("tomlkit"), "tomlkit unavailable")
    def test_full_migrates_prior_aperture_opt_in(self):
        profiles = self.home / ".config/fish/conf.d"
        profiles.mkdir(parents=True)
        old = profiles / "dotfiles-aperture.fish"
        old.write_text("""# Opt-in Copilot provider for the private Aperture gateway.
set -gx COPILOT_PROVIDER_TYPE anthropic
set -gx COPILOT_PROVIDER_BASE_URL https://ai.corp.ts.net
set -gx COPILOT_PROVIDER_API_KEY not-needed
set -gx COPILOT_OFFLINE true
set -gx COPILOT_MODEL anthropic/claude-opus-5-5
""")
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise")
        self.assertEqual((self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-aperture.fish").read_text(),
                         (self.home / ".config/fish.backup/conf.d/dotfiles-aperture.fish").read_text())
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise")

    def test_full_custom_fish_conflict_before_install_and_force_backup(self):
        custom = self.home / ".config/fish/conf.d/custom.fish"
        custom.parent.mkdir(parents=True)
        custom.write_text("custom content\n")
        output = self.run_full("--skip-shell", "--skip-mise", success=False)
        self.assertIn("use --force", output)
        self.assertFalse((self.case / "packages").exists())
        self.assertEqual(custom.read_text(), "custom content\n")
        self.run_full("--skip-packages", "--skip-shell", "--skip-mise", "--force")
        self.assertEqual((self.home / ".config/fish.backup/conf.d/custom.fish").read_text(), "custom content\n")

    def test_full_external_profile_conflict_precedes_install(self):
        profile = self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text("custom\n")
        self.assertIn("Conflicting Fish profile", self.run_full("--skip-shell", success=False))
        self.assertFalse((self.case / "packages").exists())
        self.assertEqual(profile.read_text(), "custom\n")

    def test_full_managed_profile_tampering_is_rejected_even_with_force(self):
        profile = self.home / ".config/fish/conf.d/dotfiles-ai-sandbox.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text("custom\n")
        self.assertIn("Conflicting Fish profile", self.run_full("--force", "--skip-shell", success=False))
        self.assertFalse((self.case / "packages").exists())
        self.assertEqual(profile.read_text(), "custom\n")

    def test_full_external_profile_symlink_is_rejected_before_install(self):
        profile = self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish"
        profile.parent.mkdir(parents=True)
        victim = self.case / "victim"
        victim.write_text("unchanged\n")
        profile.symlink_to(victim)
        self.assertIn("Refusing symlink", self.run_full("--skip-shell", success=False))
        self.assertFalse((self.case / "packages").exists())
        self.assertEqual(victim.read_text(), "unchanged\n")

    def test_full_shell_default_skip_failure_and_dry_run(self):
        self.mock_login_shell()
        self.env.update(USER="root", LOGNAME="root")
        self.run_full("--skip-packages", "--skip-mise", "--dry-run")
        self.assertFalse((self.case / "chsh-log").exists())
        self.assertFalse((self.case / "shells-log").exists())
        self.assertEqual((self.case / "shells").read_bytes(), b"/bin/bash\n")
        self.run_full("--skip-packages", "--skip-mise", "--skip-shell")
        self.assertFalse((self.case / "chsh-log").exists())
        self.assertFalse((self.case / "shells-log").exists())
        self.assertEqual((self.case / "shells").read_bytes(), b"/bin/bash\n")
        self.run_full("--skip-packages", "--skip-mise")
        self.assertEqual((self.case / "chsh-log").read_text(),
                         f"-s {self.bin / 'fish'} fixture\n")
        self.mock_login_shell(fail=True)
        self.assertIn("Could not set", self.run_full("--skip-packages", "--skip-mise", success=False))

    def test_full_rejects_old_or_unknown_fish_before_changes(self):
        self.mock_login_shell()
        fish_dir = self.home / ".config/fish"
        fish_dir.mkdir(parents=True)
        custom = fish_dir / "custom.fish"
        custom.write_text("unchanged\n")
        for version, options in (("3.3.1", ()), ("3.4.1", ("--skip-shell",)),
                                 ("2.7.1", ("--dry-run",)), ("unknown", ())):
            with self.subTest(version=version, options=options):
                self.mock("fish", f'echo "fish, version {version}"')
                output = self.run_full("--skip-packages", "--skip-mise", "--force",
                                       *options, success=False)
                self.assertIn("Fish 3.5 or newer", output)
                self.assertEqual(custom.read_text(), "unchanged\n")
                self.assertFalse((fish_dir.parent / "fish.backup").exists())
                self.assertFalse((self.home / ".local/share/dotfiles-sandbox/fish").exists())
                self.assertFalse((self.case / "shells-log").exists())
                self.assertFalse((self.case / "chsh-log").exists())

    def test_full_accepts_supported_fish_versions(self):
        self.mock_login_shell()
        for version in ("3.5.0", "3.7.0", "4.0.1"):
            with self.subTest(version=version):
                self.mock("fish", f'echo "fish, version {version}"')
                self.run_full("--skip-packages", "--skip-mise", "--skip-shell")
                self.assertEqual((self.home / ".config/fish").resolve(), ROOT / "fish")

    def test_full_debian_uses_managed_fish_and_arch_uses_path_fish(self):
        for distro, expected in (("ubuntu", self.managed_fish), ("arch", self.bin / "fish")):
            with self.subTest(distro=distro):
                self.mock_login_shell()
                # A leftover distro Fish on PATH must not be chosen on Debian-family hosts.
                self.mock("fish", 'echo "fish, version 3.3.1"' if distro == "ubuntu"
                          else 'echo "fish, version 3.7.0"')
                self.managed_fish.write_text('#!/bin/sh\necho "fish, version 4.9.3"\n')
                self.managed_fish.chmod(0o755)
                self.release.write_text(f'ID={distro}\nPRETTY_NAME="{distro}"\n')
                (self.case / "chsh-log").unlink(missing_ok=True)
                output = self.run_full("--skip-mise")
                if distro == "ubuntu":
                    self.assertIn(f"Official Fish 4.9.3 already installed at {self.managed_fish}", output)
                self.assertEqual((self.case / "chsh-log").read_text(), f"-s {expected} fixture\n")
                self.assertEqual((self.case / "shells").read_bytes(),
                                 b"/bin/bash\n\n" + os.fsencode(expected) + b"\n")

    def test_full_skip_packages_debian_prefers_managed_fish_over_path(self):
        self.mock_login_shell()
        # Too old on PATH: choosing it would fail the Fish version check.
        self.mock("fish", 'echo "fish, version 3.3.1"')
        self.managed_fish.write_text('#!/bin/sh\necho "fish, version 4.9.3"\n')
        self.managed_fish.chmod(0o755)
        self.run_full("--skip-packages", "--skip-mise")
        self.assertEqual((self.case / "chsh-log").read_text(), f"-s {self.managed_fish} fixture\n")
        # Without the managed Fish, --skip-packages falls back to PATH Fish.
        self.mock_login_shell()
        (self.case / "chsh-log").unlink()
        self.run_full("--skip-packages", "--skip-mise")
        self.assertEqual((self.case / "chsh-log").read_text(), f"-s {self.bin / 'fish'} fixture\n")

    def test_full_current_passwd_shell_needs_no_chsh(self):
        self.mock_login_shell(current=str(self.bin / "fish"))
        self.run_full("--skip-packages", "--skip-mise")
        self.assertFalse((self.case / "chsh-log").exists())

    def test_registered_fish_current_shell_needs_no_sudo_or_chsh(self):
        self.mock_login_shell(current=str(self.bin / "fish"))
        (self.case / "shells").write_text(f"/bin/bash\n{self.bin / 'fish'}\n")
        self.mock("sudo", f'echo "$*" >>"{self.case / "sudo-log"}"\nexit 1')
        self.assertIn("Login shell is already", self.run_full("--skip-packages", "--skip-mise"))
        self.assertFalse((self.case / "sudo-log").exists())
        self.assertFalse((self.case / "chsh-log").exists())
        self.assertFalse((self.case / "shells-log").exists())
        self.assertEqual((self.case / "shells").read_bytes(),
                         b"/bin/bash\n" + os.fsencode(self.bin / "fish") + b"\n")

    def test_registered_fish_changed_shell_uses_sudo_with_skipped_packages(self):
        self.mock_login_shell()
        (self.case / "shells").write_text(f"/bin/bash\n{self.bin / 'fish'}\n")
        self.mock("sudo", f'echo "$*" >>"{self.case / "sudo-log"}"\n'
                          'if [ "$1" = -n ]; then exit 0; fi\nexec "$@"')
        self.run_full("--skip-packages", "--skip-mise")
        self.assertIn(f"chsh -s {self.bin / 'fish'} fixture\n", (self.case / "sudo-log").read_text())
        self.assertEqual((self.case / "chsh-log").read_text(), f"-s {self.bin / 'fish'} fixture\n")
        self.assertFalse((self.case / "shells-log").exists())
        self.assertEqual((self.case / "shells").read_bytes(),
                         b"/bin/bash\n" + os.fsencode(self.bin / "fish") + b"\n")

    def hide_python_from_path(self):
        for name in ("bash", "dirname", "uname", "tr", "grep", "env", "mkdir",
                     "ln", "readlink", "cmp", "cat", "sort", "head", "tail", "mv",
                     "mktemp", "rm"):
            (self.bin / name).symlink_to(shutil.which(name))
        self.env["PATH"] = str(self.bin)

    def test_full_python_bootstrap_precedes_checks_and_baseline(self):
        self.hide_python_from_path()
        events = self.case / "bootstrap-events"
        wrapper = self.case / "python-wrapper"
        wrapper.write_text(f"""#!/bin/sh
echo "python $*" >>"{events}"
case "$*" in *--probe-kilo*|*--probe-hermes*) exit 0;; esac
exec /usr/bin/python3 "$@"
""")
        wrapper.chmod(0o755)
        for distro, manager, bootstrap in (("ubuntu", "apt-get", "python3"),
                                           ("arch", "pacman", "python")):
            with self.subTest(distro=distro):
                self.release.write_text(f'ID={distro}\nPRETTY_NAME="{distro}"\n')
                self.mock(manager, f'echo "package $*" >>"{events}"\n'
                                   f'case "$*" in *" {bootstrap}") ln -s "{wrapper}" "{self.bin / "python3"}";; esac')
                self.run_full("--skip-shell", "--skip-mise")
                lines = events.read_text().splitlines()
                bootstrap_index = next(i for i, line in enumerate(lines) if line.startswith("package ") and line.endswith(f" {bootstrap}"))
                fish_index = next(i for i, line in enumerate(lines) if line.startswith("python - "))
                check_index = next(i for i, line in enumerate(lines) if "sandbox-config.py --check " in line)
                baseline_index = next(i for i, line in enumerate(lines) if line.startswith("package ") and "git-lfs" in line)
                self.assertLess(bootstrap_index, fish_index)
                self.assertLess(fish_index, check_index)
                self.assertLess(check_index, baseline_index)
                self.assertEqual(sum("git-lfs" in line for line in lines), 1)
                self.assertTrue((self.home / ".config/fish").is_symlink())
                (self.bin / "python3").unlink()
                events.unlink()

    def test_full_python_bootstrap_stops_on_conflict_before_baseline(self):
        self.hide_python_from_path()
        conflict = self.home / ".config/fish/custom.fish"
        conflict.parent.mkdir(parents=True)
        conflict.write_text("keep\n")
        self.mock("apt-get", f'echo "$*" >>"{self.case / "packages"}"\n'
                             f'case "$*" in *" python3") ln -s /usr/bin/python3 "{self.bin / "python3"}";; esac')
        output = self.run_full("--skip-shell", "--skip-mise", success=False)
        self.assertIn("Custom Fish configuration", output)
        self.assertNotIn("git-lfs", (self.case / "packages").read_text())
        self.assertEqual(conflict.read_text(), "keep\n")
        self.assertFalse((self.home / ".local").exists())

    def test_full_python_bootstrap_checks_external_profile_before_baseline(self):
        self.hide_python_from_path()
        profile = self.home / ".local/share/dotfiles-sandbox/fish/dotfiles-ai-sandbox.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text("custom\n")
        self.mock("apt-get", f'echo "$*" >>"{self.case / "packages"}"\n'
                             f'case "$*" in *" python3") ln -s /usr/bin/python3 "{self.bin / "python3"}";; esac')
        output = self.run_full("--skip-shell", "--skip-mise", success=False)
        self.assertIn("Conflicting Fish profile", output)
        self.assertNotIn("git-lfs", (self.case / "packages").read_text())
        self.assertEqual(profile.read_text(), "custom\n")
        self.assertFalse((self.home / ".config/fish").exists())

    def test_full_python_bootstrap_failure_stops_setup(self):
        self.hide_python_from_path()
        output = self.run_full("--skip-shell", "--skip-mise", success=False)
        self.assertIn("Python bootstrap did not provide python3", output)
        self.assertNotIn("git-lfs", (self.case / "packages").read_text())
        self.assertFalse((self.home / ".config").exists())

    def test_python_free_skip_packages_and_dry_run(self):
        self.hide_python_from_path()
        output = self.run_full("--skip-packages", "--skip-shell", success=False)
        self.assertIn("install python3 or rerun without --skip-packages", output)
        self.assertFalse((self.case / "packages").exists())
        self.assertFalse((self.home / ".config").exists())
        output = self.run_full("--aperture", "--skip-shell", "--skip-mise", "--dry-run")
        self.assertIn("Bootstrapping Python", output)
        self.assertIn("apt-get install -y --no-install-recommends python3", output)
        self.assertIn("preflights are planned after bootstrap", output)
        self.assertIn("configuration conflict checks will run after package installation", output)
        self.assertFalse((self.case / "packages").exists())
        self.assertFalse((self.home / ".config").exists())
        output = self.run_setup("--aperture", "--dry-run", success=False)
        self.assertIn("python3 is required to inspect Kilo Cloud account state", output)

    def test_full_shell_registration_failure_is_reported(self):
        self.mock_login_shell()
        self.mock("tee", "exit 1")
        output = self.run_full("--skip-packages", "--skip-mise", success=False)
        self.assertIn("Could not register", output)
        self.assertEqual((self.case / "shells").read_bytes(), b"/bin/bash\n")
        self.assertFalse((self.case / "chsh-log").exists())

    def test_full_shell_registration_preserves_existing_bytes(self):
        self.mock_login_shell()
        shells = self.case / "shells"
        for original in (b"/bin/bash", b"/bin/bash\n", b"",
                         os.fsencode(self.bin / "fish") + b"-other\n"):
            with self.subTest(original=original):
                shells.write_bytes(original)
                self.run_full("--skip-packages", "--skip-mise")
                self.assertEqual(shells.read_bytes(), original + b"\n" +
                                 os.fsencode(self.bin / "fish") + b"\n")
        self.assertEqual((self.case / "chsh-log").read_text(),
                         f"-s {self.bin / 'fish'} fixture\n" * 4)

    def test_full_shell_unpersisted_registration_does_not_change_shell(self):
        self.mock_login_shell()
        self.mock("tee", "cat >/dev/null")
        output = self.run_full("--skip-packages", "--skip-mise", success=False)
        self.assertIn("Could not verify", output)
        self.assertEqual((self.case / "shells").read_bytes(), b"/bin/bash\n")
        self.assertFalse((self.case / "chsh-log").exists())

    def test_full_shell_rechecks_existing_registration(self):
        self.mock_login_shell()
        shells = self.case / "shells"
        shells.write_text(f"/bin/bash\n{self.bin / 'fish'}\n")
        self.mock("grep", f'if [ "$#" = 4 ] && [ "$1" = -Fxq ] && [ "$2" = -- ] && [ "$4" = /etc/shells ]; then\n'
                          f'    /usr/bin/grep -Fxq -- "$3" "{shells}" || exit $?\n'
                          f'    printf "/bin/bash\\n" >"{shells}"\n    exit 0\nfi\n'
                          'exec /usr/bin/grep "$@"')
        output = self.run_full("--skip-packages", "--skip-mise", success=False)
        self.assertIn("Could not verify", output)
        self.assertFalse((self.case / "shells-log").exists())
        self.assertFalse((self.case / "chsh-log").exists())

    def test_full_aperture_baseline_includes_dependencies(self):
        for distro, packages in (("ubuntu", ("git-lfs", "iputils-ping", "libatomic1", "python3-tomlkit", "ruby-psych")),
                                 ("arch", ("git-lfs", "iputils", "base-devel", "python-tomlkit", "ruby"))):
            with self.subTest(distro=distro):
                self.release.write_text(f'ID={distro}\nPRETTY_NAME="{distro}"\n')
                output = self.run_full("--aperture", "--skip-shell", "--skip-mise", "--dry-run")
                for package in packages:
                    self.assertIn(package, output)
                self.assertFalse((self.case / "packages").exists())

    def mock_hermes_dependencies(self, *, libatomic_ready=False):
        (self.bin / "hermes").unlink(missing_ok=True)
        marker = self.case / "dependencies-ready"
        events = self.case / "dependency-events"
        python = self.bin / "python3"
        python.write_text(f"""#!/usr/bin/python3
import ctypes, os, runpy, sys
from pathlib import Path
marker = Path({str(marker)!r})
events = Path({str(events)!r})
if len(sys.argv) > 2 and sys.argv[2] == "--check-hermes-install":
    with events.open("a") as log:
        log.write("check-deferred\\n" if "--defer-hermes-dependencies" in sys.argv else "check-strict\\n")
    if not marker.exists() and not {libatomic_ready!r}:
        original = ctypes.CDLL
        def fake_cdll(name, *args, **kwargs):
            if name == "libatomic.so.1":
                raise OSError("fixture: missing libatomic")
            return original(name, *args, **kwargs)
        ctypes.CDLL = fake_cdll
    module = runpy.run_path(sys.argv[1])
    sys.argv = sys.argv[1:]
    try:
        module["main"]()
    except ValueError as error:
        print(error, file=sys.stderr)
        sys.exit(1)
elif len(sys.argv) > 2 and sys.argv[2] == "--install-hermes":
    with events.open("a") as log:
        log.write("hermes-install\\n")
else:
    os.execv("/usr/bin/python3", ["/usr/bin/python3", *sys.argv[1:]])
""")
        python.chmod(0o755)
        self.mock("git", f'test -e "{marker}" || exit 1\necho "git version fixture"')
        return marker, events

    def test_hermes_dependencies_follow_package_install_on_debian_and_arch(self):
        for distro, manager, expected in (
                ("ubuntu", "apt-get", "ca-certificates curl xz-utils python3 git libatomic1"),
                ("arch", "pacman", "ca-certificates curl fish python git gcc-libs")):
            with self.subTest(distro=distro):
                self.release.write_text(f'ID={distro}\nPRETTY_NAME="{distro}"\n')
                marker, events = self.mock_hermes_dependencies()
                self.mock(manager, f'echo "$*" >>"{self.case / "packages"}"\n'
                                   f'echo "package-command" >>"{events}"\n'
                                   f'case "$*" in *install*|*-Syu*) touch "{marker}";; esac')
                result = subprocess.run([str(ROOT / "install-linux"), "--ai-sandbox", "--skip-mise", "--yes"],
                                        env=self.env, cwd=ROOT, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                output = result.stdout + result.stderr
                self.assertIn("Git is unavailable", output)
                self.assertIn("libatomic.so.1 check deferred", output)
                self.assertIn(expected, (self.case / "packages").read_text())
                lines = events.read_text().splitlines()
                self.assertLess(lines.index("check-deferred"), lines.index("package-command"))
                self.assertLess(lines.index("package-command"), lines.index("check-strict"))
                self.assertLess(lines.index("check-strict"), lines.index("hermes-install"))
                marker.unlink()
                events.unlink()
                (self.case / "packages").unlink()
                self.mock("hermes", 'echo "Hermes Agent v0.23.6"')

    def test_hermes_missing_dependencies_with_skip_packages(self):
        marker, events = self.mock_hermes_dependencies(libatomic_ready=True)
        output = self.run_setup("--skip-packages", "--skip-mise", success=False)
        self.assertIn("Hermes requires usable Git", output)
        self.assertFalse((self.case / "packages").exists())
        self.assertFalse((self.home / ".config").exists())
        self.mock("hermes", 'echo "Hermes Agent v0.23.6"')
        self.mock_hermes_dependencies()
        self.mock("git", 'echo "git version fixture"')
        output = self.run_setup("--skip-packages", "--skip-mise", success=False)
        self.assertIn("Hermes requires libatomic.so.1", output)
        self.assertFalse((self.case / "packages").exists())
        self.assertFalse((self.home / ".config").exists())
        self.assertNotIn("hermes-install", events.read_text())

    def test_hermes_dependencies_rechecked_after_packages(self):
        for missing in ("git", "libatomic"):
            with self.subTest(missing=missing):
                marker, events = self.mock_hermes_dependencies(libatomic_ready=(missing == "git"))
                if missing == "libatomic":
                    self.mock("git", 'echo "git version fixture"')
                self.mock("apt-get", f'echo "$*" >>"{self.case / "packages"}"')
                output = self.run_setup("--skip-mise", success=False)
                self.assertIn("Hermes requires usable Git" if missing == "git" else
                              "Hermes requires libatomic.so.1", output)
                self.assertIn("install", (self.case / "packages").read_text())
                self.assertIn("check-strict", events.read_text())
                self.assertNotIn("hermes-install", events.read_text())
                self.assertFalse((self.home / ".config").exists())
                events.unlink()
                (self.case / "packages").unlink()
                self.mock("hermes", 'echo "Hermes Agent v0.23.6"')

    def test_hermes_missing_dependencies_dry_run_defers_without_packages(self):
        _, events = self.mock_hermes_dependencies()
        output = self.run_setup("--skip-mise", "--dry-run")
        self.assertIn("Git is unavailable", output)
        self.assertIn("libatomic.so.1 check deferred", output)
        self.assertNotIn("check-strict", events.read_text())
        self.assertNotIn("hermes-install", events.read_text())
        self.assertFalse((self.case / "packages").exists())
        self.assertEqual(list(self.home.iterdir()), [])

    def test_existing_hermes_dry_run_does_not_execute_or_mutate_home(self):
        sentinel = self.home / ".hermes/config.yaml"
        sentinel.parent.mkdir()
        sentinel.write_text("keep: true\n")
        target = self.home / ".local/bin/hermes"
        target.parent.mkdir(parents=True)
        target.write_text(f'#!/bin/sh\nmkdir -p "{self.home}/.local/share/dotfiles-sandbox/hermes"\n'
                          f'echo damaged > "{sentinel}"\necho "Hermes Agent v0.23.6"\n')
        target.chmod(0o755)

        def snapshot():
            return {str(p.relative_to(self.home)): (p.stat().st_mode, p.read_bytes() if p.is_file() else None)
                    for p in self.home.rglob("*")}

        before = snapshot()
        output = self.run_setup("--skip-mise", "--skip-packages", "--dry-run")
        self.assertIn("not version-checked in this dry run", output)
        self.assertEqual(snapshot(), before)
        self.assertFalse((self.home / ".local/share/dotfiles-sandbox/hermes").exists())
        self.mock("hermes", target.read_text().removeprefix("#!/bin/sh\n"))
        target.unlink()
        before = snapshot()
        output = self.run_setup("--skip-mise", "--skip-packages", "--dry-run")
        self.assertIn("not version-checked in this dry run", output)
        self.assertEqual(snapshot(), before)

    def test_existing_hermes_requires_valid_version_outside_dry_run(self):
        self.fake_hermes("not Hermes")
        output = self.run_setup("--skip-mise", "--skip-packages", success=False)
        self.assertIn("cannot be safely verified", output)
        self.assertIn("Cannot verify Hermes version", output)
        self.assertFalse((self.home / ".config").exists())

    def test_aperture_cli_isolated_install_and_rerun(self):
        source = "go:github.com/tailscale/aperture-cli/cmd/aperture"
        tool = (self.home / ".local/share/mise/installs/"
                "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5")
        (tool / "bin").mkdir(parents=True)
        binary = tool / "bin/aperture"
        binary.write_text("#!/bin/sh\necho aperture-test\n")
        binary.chmod(0o755)
        self.mock("mise", f"""env | sort >>"{self.log}"
printf 'CALL %s\\n' "$*" >>"{self.log}"
case "$*" in *" where {source}") printf '%s\\n' {shlex.quote(str(tool))};; esac
""")
        self.env.update(MISE_CONFIG_DIR="/hostile-config",
                        MISE_GLOBAL_CONFIG_FILE="/hostile-global",
                        MISE_SYSTEM_CONFIG_DIR="/hostile-system")
        endpoint = self.case / "aperture-config"
        endpoint.write_text("existing endpoint\n")
        self.env["APERTURE_CONFIG"] = str(endpoint)
        command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture",
                   "--skip-packages", "--yes"]
        for _ in range(2):
            result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        link = self.home / ".local/bin/aperture"
        self.assertEqual(link.resolve(), binary)
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        self.assertEqual(record.read_text(), f"{binary}\n{hashlib.sha256(binary.read_bytes()).hexdigest()}\n")
        self.assertEqual(subprocess.check_output([str(link)], text=True).strip(), "aperture-test")
        log = self.log.read_text()
        self.assertEqual(log.count(f"install go {source}"), 1)
        self.assertIn(f"MISE_GLOBAL_CONFIG_FILE={ROOT}/linux/sandbox-aperture-mise.toml\n", log)
        self.assertIn(f"MISE_CONFIG_DIR={self.home}/.local/share/dotfiles-sandbox/aperture-mise-config\n", log)
        self.assertIn("MISE_AUTO_INSTALL=false\n", log)
        self.assertIn(f"MISE_SYSTEM_CONFIG_FILE={self.home}/.local/share/dotfiles-sandbox/aperture-mise-system.toml\n", log)
        self.assertNotIn("MISE_ENV=", log)
        self.assertEqual(endpoint.read_text(), "existing endpoint\n")
        self.assertFalse((self.home / ".config/mise").exists())
        link.unlink()
        result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(link.resolve(), binary)
        self.assertEqual(self.log.read_text().count(f"install go {source}"), 1)

    def test_aperture_cli_global_mise_location_reruns(self):
        repo = self.case / "repo"
        shutil.copytree(ROOT / "linux", repo / "linux")
        shutil.copytree(ROOT / "scripts/lib", repo / "scripts/lib")
        (repo / "fish").mkdir()
        global_root = self.case / "usr/local/share/mise/installs"
        tool = global_root / "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5"
        (tool / "bin").mkdir(parents=True)
        binary = tool / "bin/aperture"
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o755)
        installer = repo / "linux/install.sh"
        source_text = installer.read_text()
        self.assertIn("/usr/local/share/mise/installs", source_text)
        installer.write_text(source_text.replace("/usr/local/share/mise/installs", str(global_root)))
        source = "go:github.com/tailscale/aperture-cli/cmd/aperture"
        self.mock("mise", f"""printf 'CALL %s\\n' "$*" >>"{self.log}"
case "$*" in *" where {source}") printf '%s\\n' {shlex.quote(str(tool))};; esac
""")
        command = [str(installer), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"]
        for _ in range(2):
            result = subprocess.run(command, env=self.env, cwd=repo, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.home / ".local/bin/aperture").resolve(), binary)
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        self.assertEqual(record.read_text(), f"{binary}\n{hashlib.sha256(binary.read_bytes()).hexdigest()}\n")
        self.assertEqual(self.log.read_text().count(f"install go {source}"), 1)

    def test_aperture_cli_unrecorded_and_tampered_targets_are_preserved(self):
        root = self.home / ".local/share/mise/installs/go-github-com-tailscale-aperture-cli-cmd-aperture"
        binary = root / "0.1.5/bin/aperture"
        binary.parent.mkdir(parents=True)
        marker = self.case / "untrusted-executed"
        binary.write_text(f'#!/bin/sh\necho executed >"{marker}"\n')
        binary.chmod(0o755)
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        local = self.home / ".local/bin/aperture"
        local.parent.mkdir(parents=True)
        local.symlink_to(binary)
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"]
        for case in ("unrecorded", "dotdot", "symlink-parent", "changed-content", "record-symlink"):
            with self.subTest(case=case):
                if record.exists() or record.is_symlink():
                    record.unlink()
                local.unlink()
                if case == "unrecorded":
                    local.symlink_to(binary)
                elif case == "dotdot":
                    target = f"{root}/0.1.5/bin/../bin/aperture"
                    record.parent.mkdir(parents=True, exist_ok=True)
                    record.write_text(f"{target}\n{digest}\n")
                    local.symlink_to(target)
                elif case == "symlink-parent":
                    version_link = root / "aliased"
                    version_link.symlink_to(binary.parent.parent)
                    target = version_link / "bin/aperture"
                    record.parent.mkdir(parents=True, exist_ok=True)
                    record.write_text(f"{target}\n{digest}\n")
                    local.symlink_to(target)
                elif case == "changed-content":
                    record.parent.mkdir(parents=True, exist_ok=True)
                    record.write_text(f"{binary}\n{'0' * 64}\n")
                    local.symlink_to(binary)
                else:
                    external = self.case / "user-record"
                    external.write_text(f"{binary}\n{digest}\n")
                    record.parent.mkdir(parents=True, exist_ok=True)
                    record.symlink_to(external)
                    local.symlink_to(binary)
                before = os.readlink(local)
                result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(os.readlink(local), before)
                self.assertFalse(marker.exists())
                self.assertFalse(self.log.exists())
                self.assertFalse((self.home / ".config").exists())

    def test_aperture_cli_missing_link_does_not_shadow_path_command(self):
        binary = (self.home / ".local/share/mise/installs/"
                  "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5/bin/aperture")
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o755)
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        record.parent.mkdir(parents=True)
        recorded = f"{binary}\n{hashlib.sha256(binary.read_bytes()).hexdigest()}\n"
        record.write_text(recorded)
        marker = self.case / "path-command-executed"
        self.mock("aperture", f'echo executed >"{marker}"')
        command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"]
        for stale in (False, True):
            with self.subTest(stale=stale):
                if stale:
                    binary.unlink()
                result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Cannot safely verify existing Aperture command", result.stdout + result.stderr)
                self.assertFalse((self.home / ".local/bin/aperture").exists())
                self.assertFalse(marker.exists())
                self.assertFalse(self.log.exists())
                self.assertEqual(record.read_text(), recorded)
                self.assertFalse((self.home / ".config").exists())

    def test_aperture_cli_repairs_pruned_versions_without_replacing_records(self):
        root = self.home / ".local/share/mise/installs/go-github-com-tailscale-aperture-cli-cmd-aperture"
        bins = [root / version / "bin/aperture" for version in ("0.1.5", "0.1.6", "0.1.7")]
        for index, binary in enumerate(bins):
            binary.parent.mkdir(parents=True)
            binary.write_text(f"#!/bin/sh\nexit {index}\n")
            binary.chmod(0o755)
        selector = self.case / "mise-selected"
        selector.write_text(str(bins[1].parent.parent))
        source = "go:github.com/tailscale/aperture-cli/cmd/aperture"
        self.mock("mise", f"""printf 'CALL %s\\n' "$*" >>"{self.log}"
case "$*" in *" where {source}") cat {shlex.quote(str(selector))};; esac
""")
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        record.parent.mkdir(parents=True)
        initial = f"{bins[0]}\n{hashlib.sha256(bins[0].read_bytes()).hexdigest()}\n"
        record.write_text(initial)
        local = self.home / ".local/bin/aperture"
        local.parent.mkdir(parents=True)
        local.symlink_to(bins[0])
        endpoint = self.case / "aperture-config"
        endpoint.write_text("existing endpoint\n")
        self.env["APERTURE_CONFIG"] = str(endpoint)
        command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"]
        bins[0].unlink()
        result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Recorded Aperture installation is missing", result.stdout + result.stderr)
        self.assertTrue(local.is_symlink())
        self.assertFalse(self.log.exists())
        local.rename(self.case / "preserved-broken-aperture")
        for index in (1, 2):
            selector.write_text(str(bins[index].parent.parent))
            result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(local.resolve(), bins[index])
            repair = record.with_name(f"{record.name}.repair-{index}")
            self.assertEqual(repair.read_text(),
                             f"{bins[index]}\n{hashlib.sha256(bins[index].read_bytes()).hexdigest()}\n")
            result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            if index == 1:
                bins[index].unlink()
                local.rename(self.case / "preserved-second-aperture")
        self.assertEqual(record.read_text(), initial)
        self.assertTrue((self.case / "preserved-broken-aperture").is_symlink())
        self.assertTrue((self.case / "preserved-second-aperture").is_symlink())
        self.assertEqual(endpoint.read_text(), "existing endpoint\n")
        self.assertEqual(self.log.read_text().count(f"install go {source}"), 2)

    def test_aperture_cli_pruned_record_conflicts_are_preserved(self):
        root = self.home / ".local/share/mise/installs/go-github-com-tailscale-aperture-cli-cmd-aperture"
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        record.parent.mkdir(parents=True)
        command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"]
        target = root / "0.1.5/bin/aperture"
        record.write_text(f"{target}\n{'a' * 64}\n")
        conflict = record.with_name(f"{record.name}.repair-1")
        conflict.write_text("user-owned file\n")
        result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid Aperture installation record", result.stdout + result.stderr)
        self.assertEqual(conflict.read_text(), "user-owned file\n")
        self.assertEqual(record.read_text(), f"{target}\n{'a' * 64}\n")
        self.assertFalse(self.log.exists())
        self.assertFalse((self.home / ".local/bin/aperture").exists())

    def test_aperture_cli_pruned_same_version_requires_matching_content(self):
        source = "go:github.com/tailscale/aperture-cli/cmd/aperture"
        for variant in ("same", "changed"):
            with self.subTest(variant=variant):
                home = self.case / variant / "home"
                home.mkdir(parents=True)
                self.env["HOME"] = str(home)
                binary = (home / ".local/share/mise/installs/"
                          "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5/bin/aperture")
                binary.parent.mkdir(parents=True)
                original = "#!/bin/sh\nexit 0\n"
                replacement = original if variant == "same" else "#!/bin/sh\nexit 1\n"
                record = home / ".local/share/dotfiles-sandbox/aperture-cli-target"
                record.parent.mkdir(parents=True)
                contents = f"{binary}\n{hashlib.sha256(original.encode()).hexdigest()}\n"
                record.write_text(contents)
                self.mock("mise", f"""case "$*" in
    *" install go {source}") printf '%s' {shlex.quote(replacement)} > {shlex.quote(str(binary))}; chmod +x {shlex.quote(str(binary))};;
    *" where {source}") printf '%s\\n' {shlex.quote(str(binary.parent.parent))};;
esac
""")
                command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"]
                result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
                self.assertEqual(result.returncode == 0, variant == "same", result.stdout + result.stderr)
                self.assertEqual(record.read_text(), contents)
                self.assertFalse(record.with_name(record.name + ".repair-1").exists())
                local = home / ".local/bin/aperture"
                if variant == "same":
                    self.assertEqual(local.resolve(), binary)
                else:
                    self.assertIn("Reinstalled Aperture differs from its existing record", result.stdout + result.stderr)
                    self.assertFalse(local.exists())
                    self.assertEqual(binary.read_text(), replacement)

    def test_aperture_cli_pruned_path_rejects_symlinked_ancestor(self):
        outside = self.case / "other-installs"
        outside.mkdir()
        root = self.home / ".local/share/mise/installs"
        root.parent.mkdir(parents=True)
        root.symlink_to(outside, target_is_directory=True)
        target = root / "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5/bin/aperture"
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        record.parent.mkdir(parents=True)
        contents = f"{target}\n{'a' * 64}\n"
        record.write_text(contents)
        result = subprocess.run(
            [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Recorded Aperture installation is unavailable or unsafe", result.stdout + result.stderr)
        self.assertTrue(root.is_symlink())
        self.assertEqual(record.read_text(), contents)
        self.assertFalse(self.log.exists())

    def test_aperture_cli_rechecks_record_before_repair(self):
        root = self.home / ".local/share/mise/installs/go-github-com-tailscale-aperture-cli-cmd-aperture"
        old = root / "0.1.5/bin/aperture"
        new = root / "0.1.6/bin/aperture"
        new.parent.mkdir(parents=True)
        new.write_text("#!/bin/sh\nexit 0\n")
        new.chmod(0o755)
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        record.parent.mkdir(parents=True)
        record.write_text(f"{old}\n{'a' * 64}\n")
        source = "go:github.com/tailscale/aperture-cli/cmd/aperture"
        self.mock("mise", f"""case "$*" in
    *" install go {source}") printf 'changed externally\\n' > {shlex.quote(str(record))};;
    *" where {source}") printf '%s\\n' {shlex.quote(str(new.parent.parent))};;
esac
""")
        result = subprocess.run(
            [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Aperture installation record changed", result.stdout + result.stderr)
        self.assertEqual(record.read_text(), "changed externally\n")
        self.assertFalse(record.with_name(record.name + ".repair-1").exists())
        self.assertFalse((self.home / ".local/bin/aperture").exists())

    def test_aperture_cli_rejects_symlinked_mise_install_root(self):
        outside = self.case / "other-installs"
        binary = outside / "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5/bin/aperture"
        binary.parent.mkdir(parents=True)
        marker = self.case / "untrusted-executed"
        binary.write_text(f'#!/bin/sh\necho executed >"{marker}"\n')
        binary.chmod(0o755)
        root = self.home / ".local/share/mise/installs"
        root.parent.mkdir(parents=True)
        root.symlink_to(outside, target_is_directory=True)
        local = self.home / ".local/bin/aperture"
        local.parent.mkdir(parents=True)
        local.symlink_to(binary)
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        record.parent.mkdir(parents=True)
        record.write_text(f"{binary}\n{hashlib.sha256(binary.read_bytes()).hexdigest()}\n")
        result = subprocess.run(
            [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Recorded Aperture installation is unavailable or unsafe", result.stdout + result.stderr)
        self.assertEqual(os.readlink(local), str(binary))
        self.assertTrue(root.is_symlink())
        self.assertFalse(marker.exists())
        self.assertFalse(self.log.exists())

    def test_aperture_cli_skip_and_existing_command(self):
        command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture",
                   "--skip-packages", "--yes"]
        for flag in ("--skip-mise", "--skip-mise-tools", "--dry-run"):
            result = subprocess.run([*command, flag], env=self.env, cwd=ROOT,
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(self.log.exists())
            self.assertFalse((self.home / ".local/bin/aperture").exists())
        marker = self.case / "aperture-executed"
        self.mock("aperture", f'echo executed >"{marker}"')
        result = subprocess.run(command, env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cannot safely verify existing Aperture command", result.stdout + result.stderr)
        self.assertFalse(marker.exists())
        self.assertFalse(self.log.exists())

    def test_aperture_cli_with_sandbox_mise(self):
        source = "go:github.com/tailscale/aperture-cli/cmd/aperture"
        tool = (self.home / ".local/share/mise/installs/"
                "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5")
        (tool / "bin").mkdir(parents=True)
        binary = tool / "bin/aperture"
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o755)
        self.mock("mise", f"""if [ "$1" = --version ]; then echo "mise 2026"; exit; fi
printf '%s\\n' "$*" >>"{self.log}"
case "$*" in *" where {source}") printf '%s\\n' {shlex.quote(str(tool))};; esac
""")
        self.run_setup("--aperture", "--skip-packages")
        self.assertEqual((self.home / ".local/bin/aperture").resolve(), binary)
        self.assertIn(f"install go {source}", self.log.read_text())
        self.assertTrue((self.home / ".local/share/dotfiles-sandbox/mise.toml").is_symlink())

    def test_aperture_cli_preserves_dangling_local_entry(self):
        local = self.home / ".local/bin/aperture"
        local.parent.mkdir(parents=True)
        local.symlink_to("user-target")
        result = subprocess.run(
            [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cannot safely verify existing", result.stdout + result.stderr)
        self.assertEqual(os.readlink(local), "user-target")
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse(self.log.exists())

    def test_aperture_cli_does_not_execute_inactive_mise_shim(self):
        shim = self.home / ".local/share/mise/shims/aperture"
        shim.parent.mkdir(parents=True)
        marker = self.case / "shim-executed"
        shim.write_text(f'#!/bin/sh\necho executed >"{marker}"\nexit 1\n')
        shim.chmod(0o755)
        original_path = self.env["PATH"]
        local = self.home / ".local/bin/aperture"
        local.parent.mkdir(parents=True)
        disguised = (self.home / ".local/share/mise/installs/"
                     "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5/bin/aperture")
        disguised.parent.mkdir(parents=True)
        disguised.symlink_to(shim)
        for location in ("path", "local", "managed-target"):
            with self.subTest(location=location):
                if location == "path":
                    self.env["PATH"] = f"{shim.parent}:{original_path}"
                else:
                    self.env["PATH"] = original_path
                    local.symlink_to(shim if location == "local" else disguised)
                result = subprocess.run(
                    [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"],
                    env=self.env, cwd=ROOT, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Cannot safely verify existing", result.stdout + result.stderr)
                self.assertFalse(marker.exists())
                self.assertFalse(self.log.exists())
                self.assertFalse((self.home / ".config").exists())
                if local.is_symlink():
                    self.assertEqual(os.readlink(local), str(shim if location == "local" else disguised))
                    local.unlink()

    def test_aperture_cli_rejects_colon_home_before_preflight(self):
        colon_home = self.case / "home:other"
        colon_home.mkdir()
        self.env["HOME"] = str(colon_home)
        command = [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture",
                   "--skip-packages", "--yes"]
        for extra in ((), ("--dry-run",)):
            result = subprocess.run([*command, *extra], env=self.env, cwd=ROOT,
                                    text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Sandbox Aperture mise does not support a HOME containing ':'",
                          result.stdout + result.stderr)
            self.assertEqual(list(colon_home.iterdir()), [])
        for flag in ("--skip-mise", "--skip-mise-tools"):
            result = subprocess.run([*command, flag, "--dry-run"], env=self.env, cwd=ROOT,
                                    text=True, capture_output=True)
            self.assertNotIn("Sandbox Aperture mise does not support a HOME containing ':'",
                             result.stdout + result.stderr)
        self.assertFalse(self.log.exists())

    def test_ai_tools_skip_mise_flags_are_forwarded(self):
        repo = self.case / "repo"
        (repo / "linux").mkdir(parents=True)
        (repo / "fish").mkdir()
        (repo / "mise").mkdir()
        (repo / "mise/config.toml").write_text("[tools]\n")
        shutil.copy2(ROOT / "mise/check-config.sh", repo / "mise/check-config.sh")
        (repo / "ai-tools").mkdir()
        (repo / "scripts/lib").mkdir(parents=True)
        shutil.copy2(ROOT / "linux/install.sh", repo / "linux/install.sh")
        for name in ("herdr-app-settings.sh", "terminfo.sh"):
            shutil.copy2(ROOT / "scripts/lib" / name, repo / "scripts/lib" / name)
        installer = repo / "ai-tools/install.sh"
        installer.write_text('#!/bin/sh\nprintf "AI_SKIP=%s\\n" "$DOTFILES_AI_TOOLS_SKIP_APERTURE"\n')
        installer.chmod(0o755)
        self.env["TMPDIR"] = str(self.case)
        command = [str(repo / "linux/install.sh"), "--skip-packages", "--skip-links",
                   "--skip-plugins", "--ai-tools", "--yes"]
        for flag, expected in (("--skip-mise", "1"), ("--skip-mise-tools", "1"), (None, "0")):
            result = subprocess.run([*command, *([flag] if flag else [])],
                                    env=self.env, cwd=repo, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f"AI_SKIP={expected}", result.stdout)

    def test_aperture_cli_conflicting_mise_config_stops_before_changes(self):
        config = self.home / ".local/share/dotfiles-sandbox/aperture-mise-system.toml"
        config.parent.mkdir(parents=True)
        config.write_text("user config\n")
        result = subprocess.run(
            [str(ROOT / "install-linux"), "--ai-sandbox", "--aperture", "--skip-packages", "--yes"],
            env=self.env, cwd=ROOT, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Conflicting Aperture mise system config", result.stdout + result.stderr)
        self.assertEqual(config.read_text(), "user config\n")
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse(self.log.exists())

    def test_isolated_tools_and_rerun(self):
        binary = (self.home / ".local/share/mise/installs/"
                  "go-github-com-tailscale-aperture-cli-cmd-aperture/0.1.5/bin/aperture")
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 0\n")
        binary.chmod(0o755)
        local = self.home / ".local/bin/aperture"
        local.parent.mkdir(parents=True)
        local.symlink_to(binary)
        record = self.home / ".local/share/dotfiles-sandbox/aperture-cli-target"
        record.parent.mkdir(parents=True)
        record.write_text(f"{binary}\n{hashlib.sha256(binary.read_bytes()).hexdigest()}\n")
        user_config = self.home / ".config/mise/config.toml"
        user_config.parent.mkdir(parents=True)
        user_config.write_text('[tools]\nruby = "latest"\n')
        project_config = self.home / "mise.toml"
        project_config.write_text('[tools]\nzig = "latest"\n')
        self.env.update(MISE_CONFIG_DIR="/hostile-config",
                        MISE_GLOBAL_CONFIG_FILE="/hostile-global.toml",
                        MISE_SYSTEM_CONFIG_DIR="/hostile-system")
        self.mock("mise", f"""if [ "$1" = --version ]; then echo "mise 2026"; exit; fi
case "$MISE_SYSTEM_CONFIG_FILE" in *.toml) ;; *) exit 9;; esac
test -r "$MISE_SYSTEM_CONFIG_FILE" && test ! -s "$MISE_SYSTEM_CONFIG_FILE"
test -d "$MISE_SYSTEM_CONFIG_DIR" && test -z "$(ls -A "$MISE_SYSTEM_CONFIG_DIR")"
env | sort >>"{self.log}"
printf "%s\\n" "$*" >>"{self.log}" """)
        for username in ("ubuntu", "alice"):
            with self.subTest(username=username):
                self.env["USER"] = username
                self.run_setup("--aperture")
        package_cmd = (self.case / "packages").read_text()
        self.assertIn("ca-certificates curl xz-utils python3 git build-essential", package_cmd)
        self.assertNotIn(" fish ", package_cmd)
        self.assertIn("libatomic1", package_cmd)
        self.assertIn("python3-tomlkit", package_cmd)
        self.assertIn("ruby ruby-psych", package_cmd)
        self.assertNotIn("node", package_cmd)
        env = self.log.read_text()
        sandbox = self.home / ".local/share/dotfiles-sandbox"
        self.assertIn(f"MISE_GLOBAL_CONFIG_FILE={sandbox}/mise.toml\n", env)
        self.assertIn(f"MISE_CONFIG_DIR={sandbox}/mise-config\n", env)
        self.assertIn(f"MISE_CEILING_PATHS={self.home}\n", env)
        self.assertIn(f"MISE_SYSTEM_CONFIG_FILE={sandbox}/mise-system.toml\n", env)
        self.assertIn(f"MISE_SYSTEM_CONFIG_DIR={sandbox}/mise-config\n", env)
        self.assertEqual((sandbox / "mise-system.toml").read_bytes(), b"")
        self.assertEqual((sandbox / "mise-system.toml").stat().st_mode & 0o777, 0o600)
        self.assertIn("MISE_AUTO_INSTALL=false\n", env)
        self.assertIn("MISE_NOT_FOUND_AUTO_INSTALL=false\n", env)
        self.assertNotIn("MISE_ENV=", env)
        self.assertNotIn("MISE_GO_VERSION=", env)
        self.assertNotIn("XDG_DATA_HOME=", env)
        self.assertIn("HTTPS_PROXY=http://proxy.example:8080\n", env)
        self.assertIn("SSL_CERT_FILE=/custom/ca.pem\n", env)
        self.assertIn(f"CARGO_HOME={self.case}/cargo\n", env)
        self.assertIn(f"-C {self.home} install\n", env)
        self.assertEqual(env.count(f"-C {self.home} install\n"), 2)
        data = configparser.ConfigParser()
        data.read(ROOT / "linux/sandbox-mise.toml")
        self.assertEqual(dict(data["tools"]), {"go": '"latest"', "rust": '"latest"'})
        self.assertFalse(data.getboolean("settings", "auto_install"))
        self.assertFalse(data.getboolean("settings", "not_found_auto_install"))
        self.assertTrue((self.home / ".copilot/mcp-config.json").is_file())
        self.assertEqual(user_config.read_text(), '[tools]\nruby = "latest"\n')
        self.assertEqual(project_config.read_text(), '[tools]\nzig = "latest"\n')

    def test_missing_ruby_deferred_and_rechecked_before_agents(self):
        self.mock("ruby", "exit 1")
        output = self.run_setup("--aperture", "--skip-mise", success=False)
        self.assertIn("Hermes YAML checks require package installation", output)
        self.assertIn("required for --aperture before installing agents", output)
        self.assertTrue((self.case / "packages").exists())
        self.assertFalse((self.home / ".hermes").exists())

    def test_missing_ruby_skip_packages_or_dry_run(self):
        self.mock("ruby", "exit 1")
        output = self.run_setup("--aperture", "--skip-packages", "--skip-mise", success=False)
        self.assertIn("Ruby with Psych and JSON is required", output)
        output = self.run_setup("--aperture", "--dry-run", "--skip-mise")
        self.assertIn("Hermes YAML checks cannot run in this dry run", output)
        self.assertFalse((self.case / "packages").exists())
        self.assertFalse((self.home / ".hermes").exists())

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

    def test_user_local_claude_native_symlink_is_reused_off_path(self):
        (self.bin / "claude").unlink()
        binary = self.home / ".local/share/claude/versions/current"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\nexit 42\n")
        binary.chmod(0o755)
        target = self.home / ".local/bin/claude"
        target.parent.mkdir(parents=True)
        target.symlink_to(binary)
        output = self.run_setup("--skip-packages", "--skip-mise")
        self.assertIn("Using existing Claude Code CLI in ~/.local/bin", output)
        self.assertTrue(target.is_symlink())
        self.assertEqual(target.resolve(), binary)
        self.assertEqual(binary.read_text(), "#!/bin/sh\nexit 42\n")

    def test_claude_conflict_stops_setup_before_packages(self):
        settings = self.home / ".claude/settings.json"
        settings.parent.mkdir()
        original = '{"apiKeyHelper":"keep"}'
        settings.write_text(original)
        local_claude = self.home / ".local/bin/claude"
        local_claude.parent.mkdir(parents=True)
        local_claude.write_text("#!/bin/sh\nexit 42\n")
        local_claude.chmod(0o755)
        self.assertIn("Conflicting Claude Code", self.run_setup("--aperture", success=False))
        self.assertEqual(settings.read_text(), original)
        self.assertEqual(local_claude.read_text(), "#!/bin/sh\nexit 42\n")
        self.assertFalse((self.case / "packages").exists())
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

    def test_hermes_conflict_stops_before_packages(self):
        (self.bin / "hermes").unlink()
        receipt = self.home / ".hermes/logs/update_receipts"
        receipt.mkdir(parents=True)
        (receipt / "latest.json").write_text("keep")
        output = self.run_setup("--skip-mise", success=False)
        self.assertIn("Existing Hermes installation or partial state", output)
        self.assertEqual((receipt / "latest.json").read_text(), "keep")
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
        output = self.run_setup("--skip-packages", success=False)
        self.assertNotIn("Installed sandbox Go and Rust", output)

    def test_mise_version_failure_propagates(self):
        self.mock("mise", "exit 7")
        output = self.run_setup("--skip-packages", "--skip-mise-tools", success=False)
        self.assertIn("Selected sandbox mise is not usable", output)
        self.assertFalse((self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish").exists())

    def test_mise_installer_uses_isolated_environment_and_updated_path(self):
        (self.bin / "mise").unlink()
        self.env["MISE_VERSION"] = "2026.12.1"
        self.mock("curl", f"""cat <<'INSTALLER'
printf '%s\\n' "$MISE_SYSTEM_CONFIG_DIR" "$MISE_CONFIG_DIR" "${{MISE_ENV-unset}}" "$HTTPS_PROXY" "$MISE_VERSION" "$MISE_AUTO_INSTALL" >"{self.log}"
mkdir -p "$HOME/.local/bin"
cat >"$HOME/.local/bin/mise" <<'MISE'
#!/bin/sh
printf '%s\\n' "$PATH" >"{self.case}/version-path"
echo "mise 2026"
MISE
chmod +x "$HOME/.local/bin/mise"
INSTALLER""")
        self.run_setup("--skip-packages", "--skip-mise-tools")
        sandbox = self.home / ".local/share/dotfiles-sandbox"
        self.assertEqual(self.log.read_text().splitlines(), [
            str(sandbox / "mise-config"), str(sandbox / "mise-config"),
            "unset", "http://proxy.example:8080", "2026.12.1", "false"])
        self.assertIn(str(self.home / ".local/bin"), (self.case / "version-path").read_text().split(":"))

    def test_setup_mise_processes_start_in_home(self):
        project = self.case / "project"
        project.mkdir()
        miserc = project / ".miserc.toml"
        self.mock("mise", f"""printf '%s|%s\\n' "$PWD" "$*" >>"{self.log}"
test "$PWD" = "$HOME" || exit 9
case "$*" in
    --version) echo "mise 2026";;
    *"current rust") echo "1.94.0";;
esac""")
        self.mock("rustup", """case "$*" in
    default) echo "error: no default toolchain is configured" >&2; exit 1;;
    "toolchain list") echo "1.94.0-x86_64-unknown-linux-gnu";;
    "default 1.94.0-x86_64-unknown-linux-gnu") exit 0;;
    *) exit 1;;
esac""")
        for contents in ('env = ["hostile"]\n', '[settings\n'):
            with self.subTest(contents=contents):
                miserc.write_text(contents)
                result = subprocess.run(
                    ["bash", "-c", 'set -e; "$1" --ai-sandbox --sandbox-mise --skip-packages --yes; printf "caller:%s\\n" "$PWD"',
                     "bash", str(ROOT / "linux/install.sh")],
                    env=self.env, cwd=project, text=True, capture_output=True, check=True)
                self.assertIn(f"caller:{project}\n", result.stdout)
                self.assertEqual(miserc.read_text(), contents)
        lines = self.log.read_text().splitlines()
        for command in ("--version", "install", "where rust", "current rust"):
            self.assertEqual(sum(line.startswith(f"{self.home}|") and line.endswith(command)
                                 for line in lines), 2)

    def test_arch_and_skip_tools(self):
        self.release.write_text('ID=arch\nPRETTY_NAME="Arch"\n')
        self.run_setup("--skip-mise-tools")
        self.assertIn("ca-certificates curl fish python git base-devel",
                      (self.case / "packages").read_text())
        self.assertIn("gcc-libs", (self.case / "packages").read_text())
        self.assertFalse(self.log.exists())
        self.assertTrue((self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish").is_file())

    def test_profile_conflict(self):
        profile = self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish"
        profile.parent.mkdir(parents=True)
        profile.write_text("custom")
        self.assertIn("Conflicting sandbox mise Fish profile", self.run_setup(success=False))
        self.assertEqual(profile.read_text(), "custom")
        self.assertFalse((self.case / "packages").exists())

    def test_upgrades_only_exact_previous_profile(self):
        self.run_setup("--skip-packages", "--skip-mise-tools")
        profile = self.home / ".config/fish/conf.d/dotfiles-sandbox-mise.fish"
        expected = profile.read_text()
        pre_cwd = expected.replace("""sh -c 'cd "$HOME" && exec "$@"' sh "$mise_bin" """,
                                   '"$mise_bin" ')
        broken_profile = pre_cwd.replace('MISE_SYSTEM_CONFIG_FILE="$sandbox/mise-system.toml"',
                                         "MISE_SYSTEM_CONFIG_FILE=/dev/null")
        for old in (pre_cwd, broken_profile, OLD_MISE_PROFILE, PROFILE_5178):
            with self.subTest(old=old):
                profile.write_text(old)
                profile.chmod(0o640)
                self.run_setup("--skip-packages", "--skip-mise-tools")
                self.assertEqual(profile.read_text(), expected)
                self.assertEqual(profile.stat().st_mode & 0o777, 0o640)
        profile.write_text(OLD_MISE_PROFILE + "\n")
        self.assertIn("Conflicting sandbox mise Fish profile",
                      self.run_setup("--skip-packages", success=False))
        self.assertEqual(profile.read_text(), OLD_MISE_PROFILE + "\n")

    def test_conflicting_system_config_is_preserved(self):
        system = self.home / ".local/share/dotfiles-sandbox/mise-system.toml"
        system.parent.mkdir(parents=True)
        for kind in ("file", "symlink", "directory"):
            with self.subTest(kind=kind):
                if kind == "file":
                    system.write_text('[tools]\nruby = "latest"\n')
                elif kind == "symlink":
                    system.symlink_to(self.case / "missing")
                else:
                    system.mkdir()
                self.assertIn("Conflicting sandbox mise system config", self.run_setup(success=False))
                self.assertFalse((self.case / "packages").exists())
                if kind == "file":
                    self.assertEqual(system.read_text(), '[tools]\nruby = "latest"\n')
                if kind == "directory":
                    system.rmdir()
                else:
                    system.unlink()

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
        self.mock("mise", f"""test "$PWD" = "$HOME" || exit 9
if [ "$1" = --version ]; then echo "mise 2026"; exit; fi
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
        self.assertIn(f"MISE_SYSTEM_CONFIG_FILE={self.home}/.local/share/dotfiles-sandbox/mise-system.toml\n", env)
        self.assertIn(f"MISE_SYSTEM_CONFIG_DIR={self.home}/.local/share/dotfiles-sandbox/mise-config\n", env)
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
    def test_real_mise_version_probes_ignore_hostile_configs(self):
        real_mise = shutil.which("mise")
        user = self.home / ".config/mise/miserc.toml"
        user.parent.mkdir(parents=True)
        user.write_text("[settings\n")
        home_miserc = self.home / ".miserc.toml"
        home_miserc.write_text("[settings\n")
        system = self.case / "system/miserc.toml"
        system.parent.mkdir()
        system.write_text("[settings\n")
        project = self.case / "project"
        project.mkdir()
        project_miserc = project / ".miserc.toml"
        project_miserc.write_text("[settings\n")
        unsafe_env = {"HOME": str(self.home), "PATH": os.defpath,
                      "MISE_SYSTEM_CONFIG_DIR": str(system.parent)}
        unsafe = subprocess.run([real_mise, "--version"], env=unsafe_env, cwd=self.home,
                                capture_output=True, text=True)
        self.assertNotEqual(unsafe.returncode, 0)
        self.assertIn(str(system), unsafe.stderr)
        system.write_text("")
        unsafe = subprocess.run([real_mise, "--version"], env=unsafe_env, cwd=self.home,
                                capture_output=True, text=True)
        self.assertNotEqual(unsafe.returncode, 0)
        self.assertIn(".config/mise/miserc.toml", unsafe.stderr)
        system.write_text("[settings\n")
        self.env["MISE_SYSTEM_CONFIG_DIR"] = str(system.parent)
        self.env["MISE_CONFIG_DIR"] = str(user.parent)
        self.env.update(MISE_NO_CONFIG="true", MISE_TRUSTED_CONFIG_PATHS="/", MISE_YES="1")
        self.mock("mise", f"""printf '%s|%s|%s|%s|%s|%s|%s\\n' "$PWD" "$MISE_CONFIG_DIR" "$MISE_SYSTEM_CONFIG_DIR" "${{MISE_NO_CONFIG-unset}}" "${{MISE_TRUSTED_CONFIG_PATHS-unset}}" "${{MISE_YES-unset}}" "$PATH" >>"{self.log}"
exec {shlex.quote(real_mise)} "$@"
""")
        cmd = [str(ROOT / "linux/install.sh"), "--ai-sandbox", "--sandbox-mise",
               "--skip-packages", "--skip-mise-tools", "--yes"]
        subprocess.run(cmd, env=self.env, cwd=project, text=True, capture_output=True, check=True)
        sandbox = self.home / ".local/share/dotfiles-sandbox"
        (sandbox / "mise").unlink()
        (sandbox / "mise-source").unlink()
        local_mise = self.home / ".local/bin/mise"
        local_mise.parent.mkdir(parents=True, exist_ok=True)
        (self.bin / "mise").rename(local_mise)
        subprocess.run(cmd, env=self.env, cwd=project, text=True, capture_output=True, check=True)
        lines = [line.split("|") for line in self.log.read_text().splitlines()]
        self.assertEqual(len(lines), 3)
        for cwd, config, system_config, no_config, trusted, yes, path in lines:
            self.assertEqual((cwd, config, system_config, no_config, trusted, yes),
                             (str(self.home), str(sandbox / "mise-config"),
                              str(sandbox / "mise-config"), "unset", "unset", "unset"))
        self.assertNotIn(str(local_mise.parent), lines[1][6].split(":"))
        self.assertEqual(lines[2][6].split(":")[0], str(local_mise.parent))
        for path in (user, system, home_miserc, project_miserc):
            self.assertEqual(path.read_text(), "[settings\n")

    @unittest.skipUnless(shutil.which("mise"), "real mise unavailable")
    def test_real_mise_effective_configuration(self):
        self.run_setup("--skip-packages", "--skip-mise-tools")
        sandbox = self.home / ".local/share/dotfiles-sandbox"
        config_dir = sandbox / "mise-config"
        (self.home / ".config/mise").mkdir(parents=True)
        (self.home / ".config/mise/config.toml").write_text('[tools]\nruby = "latest"\n')
        (self.home / "mise.toml").write_text('[tools]\nzig = "latest"\n')
        env = {
            "HOME": str(self.home), "PATH": os.environ["PATH"],
            "MISE_CONFIG_DIR": str(config_dir),
            "MISE_GLOBAL_CONFIG_FILE": str(sandbox / "mise.toml"),
            "MISE_SYSTEM_CONFIG_FILE": str(sandbox / "mise-system.toml"),
            "MISE_SYSTEM_CONFIG_DIR": str(config_dir),
            "MISE_CEILING_PATHS": str(self.home),
            "MISE_AUTO_INSTALL": "false", "MISE_NOT_FOUND_AUTO_INSTALL": "false",
        }
        cmd = [shutil.which("mise"), "-C", str(self.home)]
        project = self.case / "hostile-project"
        project.mkdir()
        miserc = project / ".miserc.toml"
        miserc.write_text("[settings\n")
        unsafe = subprocess.run([*cmd, "config", "ls", "--json"], cwd=project, env=env,
                                text=True, capture_output=True)
        self.assertNotEqual(unsafe.returncode, 0)
        self.assertIn(".miserc.toml", unsafe.stderr)
        result = subprocess.run([*cmd, "config", "ls", "--json"], cwd=self.home, env=env,
                                text=True, capture_output=True, check=True)
        config = json.dumps(json.loads(result.stdout))
        self.assertIn(str(sandbox / "mise.toml"), config)
        self.assertIn(str(sandbox / "mise-system.toml"), config)
        self.assertIn("go", config)
        self.assertIn("rust", config)
        for tool in ("ruby", "zig"):
            self.assertNotIn(tool, config)
        for setting in ("auto_install", "not_found_auto_install"):
            value = subprocess.run([*cmd, "settings", "get", setting], cwd=self.home, env=env,
                                   text=True, capture_output=True, check=True)
            self.assertEqual(value.stdout.strip(), "false")
        for tool, version in (("go", "1.26.0"), ("rust", "1.90.0")):
            (self.home / f".local/share/mise/installs/{tool}/{version}/bin").mkdir(parents=True)
        where = subprocess.run([*cmd, "where", "go"], cwd=self.home, env=env,
                               text=True, capture_output=True, check=True)
        self.assertEqual(where.stdout.strip(), str(self.home / ".local/share/mise/installs/go/1.26.0"))
        self.assertNotIn("unknown config file type", where.stderr)
        self.assertEqual((self.home / ".config/mise/config.toml").read_text(),
                         '[tools]\nruby = "latest"\n')
        self.run_setup("--skip-packages", "--skip-mise-tools")
        subprocess.run([*cmd, "config", "ls", "--json"], cwd=self.home, env=env,
                       text=True, capture_output=True, check=True)
        if shutil.which("fish"):
            self.run_setup("--skip-packages")
            go = self.home / ".local/share/mise/installs/go/1.26.0/bin/go"
            go.write_text("#!/bin/sh\necho fixture-go\n")
            go.chmod(0o755)
            (self.bin / "mise").unlink()
            (self.bin / "mise").symlink_to(shutil.which("mise"))
            for contents in ('env = ["hostile"]\n', '[settings\n'):
                with self.subTest(contents=contents):
                    miserc.write_text(contents)
                    fish = subprocess.run(["fish", "-c", "command go; command rustc; pwd"],
                                          cwd=project, env=self.env, text=True, capture_output=True, check=True)
                    self.assertEqual(fish.stdout.splitlines(), ["fixture-go", "stable (default)", str(project)])
                    self.assertNotIn("unknown config file type", fish.stderr)
                    self.assertNotIn(".miserc.toml", fish.stderr)
                    self.assertNotIn("Sandbox Go is unavailable", fish.stderr)
                    self.assertNotIn("Sandbox Rust proxies are unavailable", fish.stderr)
                    self.assertEqual(miserc.read_text(), contents)


class GitConfigBehaviorTest(unittest.TestCase):
    def setUp(self):
        tempdir = tempfile.TemporaryDirectory(dir=ROOT, prefix=".git-config-test-")
        self.addCleanup(tempdir.cleanup)
        self.case = Path(tempdir.name)
        self.home = self.case / "home"
        self.bin = self.case / "bin"
        self.repo = self.case / "repo with spaces"
        for path in (self.home, self.bin, self.repo):
            path.mkdir()
        (self.home / ".gitconfig").symlink_to(ROOT / "gitconfig")
        for name in ("sh", "cat"):
            (self.bin / name).symlink_to(shutil.which(name))
        self.git = shutil.which("git")
        (self.bin / "git").symlink_to(self.git)
        self.env = {
            "HOME": str(self.home), "PATH": str(self.bin), "TERM": "xterm",
            "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C",
            "GIT_TERMINAL_PROMPT": "0",
        }
        self.run_git("init", "-q")
        (self.repo / "file").write_text("first\n")
        self.run_git("add", "file")

    def run_git(self, *args, input=None, check=True, env=None):
        return subprocess.run(
            [self.git, *args], cwd=self.repo, env=env or self.env, input=input,
            text=True, capture_output=True, check=check,
        )

    def script(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
        return path

    def run_git_with_terminal(self, *args, input=None, check=True):
        master, slave = pty.openpty()
        try:
            process = subprocess.Popen(
                [self.git, *args], cwd=self.repo, env=self.env,
                stdin=subprocess.PIPE, stdout=slave, stderr=subprocess.PIPE,
            )
            os.close(slave)
            slave = None
            process.stdin.write((input or "").encode())
            process.stdin.close()
            process.stdin = None
            chunks = []
            while True:
                try:
                    chunk = os.read(master, 4096)
                except OSError as error:
                    if error.errno == errno.EIO:
                        break
                    raise
                if not chunk:
                    break
                chunks.append(chunk)
            _, stderr = process.communicate()
            if check:
                self.assertEqual(process.returncode, 0, stderr.decode())
            return process.returncode, b"".join(chunks).decode(), stderr.decode()
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)

    @unittest.skipUnless(shutil.which("fish"), "Fish unavailable")
    def test_interactive_fish_editor_and_git_fallback(self):
        config = self.home / ".config/fish"
        config.parent.mkdir()
        shutil.copytree(ROOT / "fish", config, symlinks=True)
        local_bin = self.home / ".local/bin"
        local_bin.mkdir(parents=True)
        mise_bin = self.case / "mise-bin"
        mise_bin.mkdir()
        (config / "conf.d/19-test-path.fish").write_text(
            "set -l safe_path\n"
            "for p in $PATH\n"
            "    if contains -- $p $fixture_path $HOME/.local/bin\n"
            "        set -a safe_path $p\n"
            "    end\n"
            "end\n"
            "set -gx PATH $safe_path\n"
        )
        env = self.env | {
            "USER": "fixture",
            "fixture_path": str(self.bin),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
        }
        log = self.case / "fish-editors"
        for name in ("vi", "custom-editor", "custom-visual"):
            self.script(name, f'echo {name} >> "{log}"\nprintf "message\\n" >> "$1"')

        def startup(overrides=None):
            return subprocess.run(
                [shutil.which("fish"), "-i", "-c",
                 "if set -q EDITOR; printf 'EDITOR=<%s>\\n' \"$EDITOR\"; "
                 "else; echo EDITOR=unset; end; "
                 "command git commit -q --allow-empty"],
                cwd=self.repo, env=env | (overrides or {}), text=True, capture_output=True,
            )

        result = startup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "EDITOR=unset\n")
        self.assertEqual(log.read_text().splitlines(), ["vi"])
        (self.bin / "vi").unlink()
        result = startup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Git editor unavailable", result.stderr)
        result = startup({"EDITOR": "custom-editor"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "EDITOR=<custom-editor>\n")
        self.assertEqual(log.read_text().splitlines()[-1], "custom-editor")
        result = startup({"EDITOR": "missing-editor"})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "EDITOR=<missing-editor>\n")

        local_nvim = local_bin / "nvim"
        local_nvim.write_text(f'#!/bin/sh\necho local-nvim >> "{log}"\nprintf "message\\n" >> "$1"\n')
        local_nvim.chmod(0o755)
        result = startup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "EDITOR=<nvim>\n")
        self.assertEqual(log.read_text().splitlines()[-1], "local-nvim")

        for overrides, expected_stdout, expected_editor in (
            ({"EDITOR": "custom-editor"}, "EDITOR=<custom-editor>\n", "custom-editor"),
            ({"VISUAL": "custom-visual"}, "EDITOR=unset\n", "custom-visual"),
            ({"EDITOR": "custom-editor", "VISUAL": "custom-visual"},
             "EDITOR=<custom-editor>\n", "custom-visual"),
            ({"VISUAL": "custom-visual", "TERM": "dumb"}, "EDITOR=unset\n", "local-nvim"),
            ({"VISUAL": ""}, "EDITOR=unset\n", "local-nvim"),
            ({"GIT_EDITOR": "custom-editor"}, "EDITOR=<nvim>\n", "custom-editor"),
        ):
            with self.subTest(overrides=overrides):
                result = startup(overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected_stdout)
                self.assertEqual(log.read_text().splitlines()[-1], expected_editor)

        result = startup({"EDITOR": ""})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "EDITOR=<>\n")
        self.assertIn("EDITOR is empty", result.stderr)

        local_nvim.unlink()
        mise_nvim = mise_bin / "nvim"
        mise_nvim.write_text(f'#!/bin/sh\necho mise-nvim >> "{log}"\nprintf "message\\n" >> "$1"\n')
        mise_nvim.chmod(0o755)
        self.script("mise", f"printf '%s\\n' 'fish_add_path --path {mise_bin}'")
        result = startup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "EDITOR=<nvim>\n")
        self.assertEqual(log.read_text().splitlines()[-1], "mise-nvim")

    def test_lazy_fallback_and_available_tools(self):
        editor_log = self.case / "editors"
        delta_log = self.case / "delta"
        self.script("vi", f'echo vi >> "{editor_log}"\nprintf "first commit\\n" >> "$1"')
        self.run_git("commit", "-q")
        self.assertEqual(editor_log.read_text().splitlines(), ["vi"])
        self.assertIn("first commit", self.run_git_with_terminal("-p", "log", "-1")[1])
        (self.repo / "file").write_text("second\n")
        self.run_git_with_terminal("add", "-p", input="y\n")
        self.assertIn("+second", self.run_git("diff", "--cached", "--no-color").stdout)

        self.script("nvim", f'echo nvim >> "{editor_log}"\nprintf "second commit\\n" >> "$1"')
        self.script("delta", f'echo "$*" >> "{delta_log}"\nexec cat')
        self.run_git("commit", "-q")
        self.assertEqual(editor_log.read_text().splitlines(), ["vi", "nvim"])
        self.assertIn("second commit", self.run_git_with_terminal("-p", "log", "-1")[1])
        (self.repo / "file").write_text("third\n")
        self.run_git_with_terminal("add", "-p", input="y\n")
        self.assertIn("+third", self.run_git("diff", "--cached", "--no-color").stdout)
        self.assertEqual(delta_log.read_text().splitlines(), ["", "--color-only"])
        (self.bin / "nvim").unlink()
        (self.bin / "vi").unlink()
        self.script("nano", f'echo nano >> "{editor_log}"\nprintf "third commit\\n" >> "$1"')
        self.run_git("commit", "-q")
        self.assertEqual(editor_log.read_text().splitlines(), ["vi", "nvim", "nano"])

        self.script("delta", 'echo "broken delta" >&2\nexit 1')
        (self.repo / "file").write_text("fourth\n")
        status, _, stderr = self.run_git_with_terminal("add", "-p", input="y\n", check=False)
        self.assertNotEqual(status, 0)
        self.assertIn("broken delta", stderr)
        self.assertEqual(self.run_git("diff", "--cached", "--no-color").stdout, "")

    def test_missing_editor_fails_and_overrides_win(self):
        result = self.run_git("commit", "-q", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Git editor unavailable", result.stderr)

        log = self.case / "overrides"
        self.script("custom-editor", f'echo editor >> "{log}"\nprintf "custom commit\\n" >> "$1"')
        self.script("custom-pager", f'echo pager >> "{log}"\nexec cat')
        self.script("custom-filter", f'echo filter >> "{log}"\nexec cat')
        (self.home / ".gitconfig.local").write_text(
            "[core]\n\teditor = custom-editor\n\tpager = custom-pager\n"
            "[interactive]\n\tdiffFilter = custom-filter\n"
        )
        self.run_git("commit", "-q")
        self.run_git_with_terminal("-p", "log", "-1")
        (self.repo / "file").write_text("changed\n")
        self.run_git_with_terminal("add", "-p", input="y\n")
        self.assertEqual(log.read_text().splitlines(), ["editor", "pager", "filter"])
        self.assertIn("+changed", self.run_git("diff", "--cached", "--no-color").stdout)

        env = self.env | {"GIT_EDITOR": "custom-editor"}
        (self.home / ".gitconfig.local").unlink()
        self.run_git("commit", "-q", env=env)
        self.assertEqual(log.read_text().splitlines()[-1], "editor")

    def test_environment_editors_and_git_priority(self):
        log = self.case / "selected"
        for name in ("visual", "editor", "git-editor", "local-editor", "nvim"):
            self.script(name, f'echo {name} >> "{log}"\nprintf "message\\n" >> "$1"')
        env = self.env | {"VISUAL": "visual", "EDITOR": "editor"}
        self.run_git("commit", "-q", env=env)
        self.run_git("commit", "-q", "--allow-empty", env=env | {"VISUAL": ""})
        self.run_git("commit", "-q", "--allow-empty", env=env | {"TERM": "dumb"})
        self.run_git("commit", "-q", "--allow-empty", env={k: v for k, v in env.items() if k != "TERM"})
        self.run_git("commit", "-q", "--allow-empty", env=env | {"GIT_EDITOR": "git-editor"})
        (self.home / ".gitconfig.local").write_text("[core]\n\teditor = local-editor\n")
        self.run_git("commit", "-q", "--allow-empty", env=env)
        self.run_git("-c", "core.editor=editor", "commit", "-q", "--allow-empty", env=env)
        self.run_git("commit", "-q", "--allow-empty", env=env | {"GIT_EDITOR": "git-editor"})
        self.assertEqual(log.read_text().splitlines(),
                         ["visual", "editor", "editor", "editor", "git-editor", "local-editor",
                          "editor", "git-editor"])

        (self.home / ".gitconfig.local").unlink()
        for overrides in ({"VISUAL": "missing-editor"}, {"VISUAL": "", "EDITOR": ""}):
            result = self.run_git("commit", "-q", "--allow-empty", check=False, env=env | overrides)
            self.assertNotEqual(result.returncode, 0)
        self.assertEqual(log.read_text().splitlines()[-1], "git-editor")

    def test_environment_editor_arguments_and_git_path_are_quoted(self):
        log = self.case / "arguments"
        marker = self.case / "injected"
        editor = self.script("editor with spaces", (
            f'printf "%s\\n" "$@" > {shlex.quote(str(log))}\n'
            'for arg do last=$arg; done\n'
            'printf "quoted commit\\n" >> "$last"'
        ))
        git_dir = self.repo / ".git space;$(touch injected)"
        (self.repo / ".git").rename(git_dir)
        argument = f"literal $(touch {marker})"
        command = f"{shlex.quote(str(editor))} {shlex.quote(argument)}"
        for variable in ("VISUAL", "EDITOR"):
            env = self.env | {variable: command}
            self.run_git(f"--git-dir={git_dir}", f"--work-tree={self.repo}", "commit", "-q",
                         "--allow-empty", env=env)
            self.assertEqual(log.read_text().splitlines(), [argument, str(git_dir / "COMMIT_EDITMSG")])
        self.assertFalse(marker.exists())
        self.assertFalse((self.repo / "injected").exists())


if __name__ == "__main__":
    unittest.main()
