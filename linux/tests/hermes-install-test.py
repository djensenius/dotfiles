#!/usr/bin/env python3
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
REAL_RUN = subprocess.run
REAL_GETEUID = os.geteuid
spec = importlib.util.spec_from_file_location("sandbox_config", ROOT / "linux/sandbox-config.py")
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)


class HermesInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix=".hermes-test-", dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.hermes = self.base / "selected 'home"
        self.hermes.mkdir()
        (self.hermes / "config.yaml").write_text("keep: true\n")
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.home),
                                               "HERMES_HOME": str(self.hermes),
                                               "HTTPS_PROXY": "http://proxy.example",
                                               "SSL_CERT_FILE": "/example/ca"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.script = b"fixture installer"
        self.commands = []
        self.patchers = [
            mock.patch.object(config, "HERMES_INSTALLER_SHA256", hashlib.sha256(self.script).hexdigest()),
            mock.patch.object(config.os, "geteuid", return_value=1000),
            mock.patch.object(config.ctypes, "CDLL"),
            mock.patch.object(config.subprocess, "run", side_effect=self.run_command),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_command(self, command, **kwargs):
        self.commands.append((command, kwargs))
        if command[0] == "curl":
            return subprocess.CompletedProcess(command, 0, stdout=self.script)
        if command[0] == "git":
            return subprocess.CompletedProcess(command, 0, stdout=config.HERMES_COMMIT + "\n")
        if command[0] == "bash":
            if command[command.index("--stage") + 1] == "python-deps":
                checkout = Path(command[command.index("--dir") + 1])
                launcher = checkout / ".hermes/bin/hermes"
                launcher.parent.mkdir(parents=True)
                launcher.write_text("#!/bin/sh\n")
                launcher.chmod(0o755)
            return subprocess.CompletedProcess(command, 0)
        return subprocess.CompletedProcess(command, 0, stdout="Hermes Agent v0.23.6\n")

    def test_stages_isolation_and_repeat_preserves_state(self):
        config.install_hermes(self.home)
        stages = [(args, kw) for args, kw in self.commands if args[0] == "bash"]
        self.assertEqual([args[args.index("--stage") + 1] for args, _ in stages],
                         ["prerequisites", "repository", "venv", "python-deps"])
        for args, kw in stages:
            self.assertEqual(args[args.index("--commit") + 1], config.HERMES_COMMIT)
            self.assertTrue({"--non-interactive", "--skip-browser", "--skip-computer-use"} <= set(args))
            self.assertEqual(kw["env"]["HERMES_HOME"], str(self.hermes))
            self.assertEqual(kw["env"]["HTTPS_PROXY"], "http://proxy.example")
            self.assertEqual(kw["env"]["SSL_CERT_FILE"], "/example/ca")
            self.assertNotEqual(kw["env"]["HOME"], str(self.home))
            self.assertTrue(Path(kw["env"]["HERMES_RUNTIME_DIR"]).is_dir())
        self.assertEqual((self.hermes / "config.yaml").read_text(), "keep: true\n")
        self.assertTrue((self.home / ".local/bin/hermes").is_file())
        probe = next(kw for args, kw in self.commands if args[0].endswith("/.hermes/bin/hermes"))
        probe_home = Path(probe["env"]["HERMES_HOME"])
        key = config.hermes_install_paths(self.home)[4]
        self.assertEqual((probe_home / "installs" / key).resolve(),
                         (self.hermes / "installs" / key))
        self.assertTrue(Path(probe["env"]["TMPDIR"]).is_dir())
        before = len(self.commands)
        with self.assertRaisesRegex(ValueError, "Existing Hermes"):
            config.install_hermes(self.home)
        self.assertEqual(len(self.commands), before)

    def test_conflicts_refused_before_download(self):
        _, root, _, target, key = config.hermes_install_paths(self.home)
        conflicts = [root, target, self.hermes / "logs/install.log",
                     self.hermes / "logs/update_receipts", self.hermes / "cache/uv",
                     self.hermes / "cache/partials", self.hermes / "installs" / key,
                     self.hermes / "tools/facts.json"]
        for path in conflicts:
            with self.subTest(path=path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("unchanged")
                with self.assertRaisesRegex(ValueError, "Existing Hermes"):
                    config.install_hermes(self.home)
                self.assertEqual(path.read_text(), "unchanged")
                path.unlink()
        self.assertFalse(self.commands)

    def test_symlink_and_profile_are_refused(self):
        (self.hermes / "cache").symlink_to(self.base)
        with self.assertRaisesRegex(ValueError, "symlink"):
            config.check_hermes_install(self.home)
        (self.hermes / "cache").unlink()
        os.environ["HERMES_HOME"] = str(self.base / "profiles" / "existing")
        with self.assertRaisesRegex(ValueError, "profile homes"):
            config.check_hermes_install(self.home)
        os.environ["HERMES_HOME"] = str(self.home / ".hermes/team")
        with self.assertRaisesRegex(ValueError, "Nested Hermes homes"):
            config.check_hermes_install(self.home)
        self.assertFalse((self.home / ".hermes").exists())
        os.environ["HERMES_HOME"] = str(self.hermes)
        os.environ["HERMES_DATA_DIR_SUFFIX"] = "-other"
        with self.assertRaisesRegex(ValueError, "HERMES_DATA_DIR_SUFFIX"):
            config.check_hermes_install(self.home)
        self.assertFalse(self.commands)

    def test_checksum_failure_does_not_reserve_or_modify_home(self):
        config.HERMES_INSTALLER_SHA256 = "bad"
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            config.install_hermes(self.home)
        self.assertFalse(config.hermes_install_paths(self.home)[1].exists())
        self.assertEqual(sorted(p.name for p in self.hermes.iterdir()), ["config.yaml"])

    def test_missing_libatomic_fails_before_download(self):
        with mock.patch.object(config.ctypes, "CDLL", side_effect=OSError("missing")):
            with self.assertRaisesRegex(ValueError, "libatomic"):
                config.install_hermes(self.home)
        self.assertFalse(self.commands)
        self.assertFalse(config.hermes_install_paths(self.home)[1].exists())

    def test_deferred_libatomic_still_checks_paths(self):
        conflict = self.hermes / "cache/uv"
        conflict.parent.mkdir()
        conflict.mkdir()
        with mock.patch.object(config.ctypes, "CDLL", side_effect=OSError("missing")):
            with self.assertRaisesRegex(ValueError, "Existing Hermes"):
                config.check_hermes_install(self.home, defer_dependencies=True)
            conflict.rmdir()
            config.check_hermes_install(self.home, defer_dependencies=True)
            with self.assertRaisesRegex(ValueError, "libatomic"):
                config.check_hermes_install(self.home)

    def test_partial_failure_has_recovery_paths(self):
        original = self.run_command

        def fail_stage(command, **kwargs):
            if command[0] == "bash":
                raise subprocess.CalledProcessError(1, command)
            return original(command, **kwargs)

        with mock.patch.object(config.subprocess, "run", side_effect=fail_stage):
            with self.assertRaisesRegex(ValueError, "Partial state is preserved"):
                config.install_hermes(self.home)
        self.assertTrue(config.hermes_install_paths(self.home)[1].is_dir())
        self.assertEqual((self.hermes / "config.yaml").read_text(), "keep: true\n")

    def test_existing_probe_under_restrictive_umask(self):
        executable = self.home / ".local/bin/hermes"
        executable.parent.mkdir(parents=True)
        checkout = self.base / "checkout"
        checkout.mkdir()
        script = ("import os, re, sys\nimport contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                  "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n"
                  f"sys.path.insert(0, {str(checkout)!r})\nprint('Hermes Agent v0.23.6')\n")
        executable.write_text("#!/bin/sh\nexec " +
                              shlex.join([sys.executable, "-I", "-c", script]) + ' "$@"\n')
        executable.chmod(0o755)
        previous = os.umask(0o777)
        try:
            with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                 mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                config.main()
        finally:
            os.umask(previous)

    def test_fresh_install_probe_under_restrictive_umask_as_nonroot(self):
        nobody = pwd.getpwnam("nobody") if REAL_GETEUID() == 0 else None
        if nobody:
            for path in (self.base, self.home, self.hermes):
                os.chown(path, nobody.pw_uid, nobody.pw_gid)
        code = f"""
import hashlib, importlib.util, os, subprocess
from pathlib import Path
from unittest import mock
spec = importlib.util.spec_from_file_location('sandbox_config', {str(ROOT / 'linux/sandbox-config.py')!r})
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)
assert os.geteuid() != 0
installer = {self.script!r}
config.HERMES_INSTALLER_SHA256 = hashlib.sha256(installer).hexdigest()
def run(command, **kwargs):
    if command[0] == 'curl':
        return subprocess.CompletedProcess(command, 0, stdout=installer)
    if command[0] == 'git':
        return subprocess.CompletedProcess(command, 0, stdout=config.HERMES_COMMIT + '\\n')
    if command[0] == 'bash':
        mask = os.umask(0o777)
        os.umask(mask)
        assert mask == 0o077
        if command[command.index('--stage') + 1] == 'python-deps':
            checkout = Path(command[command.index('--dir') + 1])
            launcher = checkout / '.hermes/bin/hermes'
            launcher.parent.mkdir(parents=True)
            launcher.write_text('#!/bin/sh\\n')
            launcher.chmod(0o755)
        return subprocess.CompletedProcess(command, 0)
    probe_home = Path(kwargs['env']['HERMES_HOME'])
    assert probe_home.stat().st_mode & 0o777 == 0o700
    assert (probe_home / 'installs').stat().st_mode & 0o777 == 0o700
    return subprocess.CompletedProcess(command, 0, stdout='Hermes Agent v0.23.6\\n')
with mock.patch.object(config.subprocess, 'run', side_effect=run), mock.patch.object(config.ctypes, 'CDLL'):
    config.install_hermes(Path(os.environ['HOME']))
    mask = os.umask(0o777)
    os.umask(mask)
    assert mask == 0o777
    probe_root = Path(os.environ['TMPDIR']) / 'additional-probe'
    with config.private_creation_umask():
        probe_root.mkdir()
    probe_env = config.hermes_probe_environment(Path(os.environ['HOME']), probe_root,
                                                 probe_root / 'runtime', owned_state=True)
    probe_home = Path(probe_env['HERMES_HOME'])
    assert probe_home.stat().st_mode & 0o777 == 0o700
    assert (probe_home / 'installs').stat().st_mode & 0o777 == 0o700
print('non-root restrictive-umask install OK')
"""

        def nonroot_with_umask():
            os.umask(0o777)
            if nobody:
                os.setgroups([])
                os.setgid(nobody.pw_gid)
                os.setuid(nobody.pw_uid)

        env = {"HOME": str(self.home), "HERMES_HOME": str(self.hermes),
               "PATH": os.defpath, "TMPDIR": str(self.base), "PYTHONDONTWRITEBYTECODE": "1"}
        result = REAL_RUN([sys.executable, "-c", code], cwd=ROOT, env=env,
                          text=True, capture_output=True, preexec_fn=nonroot_with_umask)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("non-root restrictive-umask install OK", result.stdout)
        self.assertTrue((self.home / ".local/bin/hermes").is_file())
        self.assertEqual((self.hermes / "config.yaml").read_text(), "keep: true\n")

    def test_installed_home_is_reused_or_conflicting_change_rejected(self):
        config.install_hermes(self.home)
        target = self.home / ".local/bin/hermes"
        launcher = target.read_text()
        state = self.hermes / "installs" / config.hermes_install_paths(self.home)[4]
        original = (self.hermes / "config.yaml").read_text()

        unrelated = self.base / "unrelated"
        unrelated.mkdir()
        (unrelated / "sentinel").write_text("unchanged\n")
        (self.home / ".hermes").symlink_to(unrelated)
        del os.environ["HERMES_HOME"]
        self.assertEqual(config.hermes_install_paths(self.home)[0], self.hermes)
        snapshots, _ = config.plan_hermes(self.home, defer_yaml=True)
        self.assertIn((target, launcher), snapshots)
        self.assertIn((self.hermes / "config.yaml", original), snapshots)
        probe_root = self.base / "probe"
        probe_root.mkdir()
        env = config.hermes_probe_environment(self.home, probe_root, probe_root / "runtime")
        copied = Path(env["HERMES_HOME"]) / "installs" / state.name
        self.assertTrue(copied.is_dir())
        self.assertFalse(copied.is_symlink())

        other = self.base / "other-home"
        other.mkdir()
        (other / "config.yaml").write_text("other: unchanged\n")
        os.environ["HERMES_HOME"] = str(other)
        for action in (lambda: config.hermes_install_paths(self.home),
                       lambda: config.plan_hermes(self.home, defer_yaml=True),
                       lambda: config.hermes_probe_environment(self.home, self.base / "probe-conflict",
                                                               self.base / "runtime")):
            with self.assertRaisesRegex(ValueError, "HERMES_HOME conflicts"):
                action()
        self.assertFalse((self.base / "probe-conflict").exists())
        self.assertEqual((self.hermes / "config.yaml").read_text(), original)
        self.assertEqual((other / "config.yaml").read_text(), "other: unchanged\n")
        self.assertEqual((unrelated / "sentinel").read_text(), "unchanged\n")
        self.assertEqual(target.read_text(), launcher)

    def test_external_official_launcher_uses_its_own_copied_state(self):
        checkout = self.base / "other 'checkout"
        checkout.mkdir()
        (checkout / "fixture_module.py").write_text("value = 1\n")
        key = hashlib.sha256(str(checkout.resolve()).encode()).hexdigest()[:16]
        state = self.hermes / "installs" / key
        state.mkdir(parents=True)
        (state / "marker").write_text("unchanged\n")
        generation = state / "environments/gen/venv"
        generation.mkdir(parents=True)
        (generation / "pyvenv.cfg").write_text("version = 3.12.0\n")
        (generation / "lib").mkdir()
        (generation / "lib/python3.12/site-packages").mkdir(parents=True)
        (generation / "lib64").symlink_to(generation / "lib", target_is_directory=True)
        facts = {"packages": {"venv": {"environment": str(generation)}}}
        (state / "facts.json").write_text(json.dumps(facts))
        executable = self.home / ".local/bin/hermes"
        executable.parent.mkdir(parents=True)
        inner = checkout / ".hermes/bin/hermes"
        inner.parent.mkdir(parents=True)
        script = ("import os, re, sys\n"
                  "import contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                  "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n"
                  f"sys.path.insert(0, {str(checkout)!r})\n"
                  "assert sys.dont_write_bytecode\nimport fixture_module\n"
                  f"checkout = pathlib.Path({str(checkout)!r})\n"
                  "if (checkout / '.update-incomplete').exists():\n"
                  "    (checkout / 'recovery-ran').write_text('unsafe')\n"
                  f"path = pathlib.Path(os.environ['HERMES_HOME']) / 'installs' / '{key}' / 'marker'\n"
                  "assert path.read_text() == 'unchanged\\n'\n"
                  "path.write_text('probe mutation\\n')\n"
                  "print('Hermes Agent v0.23.6')\n")
        inner.write_text("#!/bin/sh\nexec " +
                         shlex.join([sys.executable, "-I", "-c", script]) + ' "$@"\n')
        inner.chmod(0o755)
        executable.write_text("#!/bin/sh\nexec " + shlex.quote(str(inner)) + ' "$@"\n')
        executable.chmod(0o755)
        for path in (executable, inner):
            with self.subTest(non_executable=path):
                path.chmod(0o600)
                try:
                    with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                         mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                        with self.assertRaisesRegex(ValueError, "not executable"):
                            config.main()
                    self.assertFalse((checkout / "__pycache__").exists())
                    self.assertEqual((state / "marker").read_text(), "unchanged\n")
                finally:
                    path.chmod(0o755)
        intermediate = self.base / "forwarder checkout/.hermes/bin/hermes"
        intermediate.parent.mkdir(parents=True)
        intermediate.write_text("#!/bin/sh\nexec " + shlex.quote(str(inner)) + ' "$@"\n')
        intermediate.chmod(0o600)
        executable.write_text("#!/bin/sh\nexec " + shlex.quote(str(intermediate)) + ' "$@"\n')
        with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
             mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
            with self.assertRaisesRegex(ValueError, "not executable"):
                config.main()
        executable.write_text("#!/bin/sh\nexec " + shlex.quote(str(inner)) + ' "$@"\n')
        root = self.base / "probe-external"
        root.mkdir()
        env = config.hermes_probe_environment(self.home, root, root / "runtime", executable=executable)
        copied = Path(env["HERMES_HOME"]) / "installs" / key
        copied_facts = json.loads((copied / "facts.json").read_text())
        self.assertEqual(copied_facts["packages"]["venv"]["environment"],
                         str(copied / "environments/gen/venv"))
        self.assertEqual((copied / "environments/gen/venv/lib64").resolve(),
                         (copied / "environments/gen/venv/lib").resolve())
        with mock.patch.object(config.subprocess, "run", wraps=REAL_RUN):
            with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                 mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                config.main()
            self.assertFalse((checkout / "__pycache__").exists())
            marker = checkout / ".update-incomplete"
            marker.write_text("pending\n")
            with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                 mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                with self.assertRaisesRegex(ValueError, "recovery"):
                    config.main()
            self.assertEqual(marker.read_text(), "pending\n")
            self.assertFalse((checkout / "recovery-ran").exists())
            marker.unlink()
            original = executable.read_bytes()

            def change_launcher(staged, *, env, cwd):
                self.assertNotEqual(staged, executable)
                self.assertNotEqual(staged, inner)
                original_tokens = shlex.split(inner.read_text(), comments=True)
                staged_tokens = shlex.split(staged.read_text(), comments=True)
                self.assertEqual(staged_tokens, original_tokens[:2] + ["-B"] + original_tokens[2:])
                executable.write_text("#!/bin/sh\nexit 1\n")
                return "Hermes Agent v0.23.6"

            with mock.patch.object(config, "probe_hermes", side_effect=change_launcher), \
                 mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                 mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                with self.assertRaisesRegex(ValueError, "launcher changed"):
                    config.main()
            executable.write_bytes(original)

            def remove_execute(staged, *, env, cwd):
                inner.chmod(0o600)
                return "Hermes Agent v0.23.6"

            with mock.patch.object(config, "probe_hermes", side_effect=remove_execute), \
                 mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                 mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                with self.assertRaisesRegex(ValueError, "launcher changed"):
                    config.main()
            inner.chmod(0o755)
        self.assertEqual((state / "marker").read_text(), "unchanged\n")
        self.assertEqual(json.loads((state / "facts.json").read_text()), facts)
        self.assertEqual((self.hermes / "config.yaml").read_text(), "keep: true\n")

    def test_external_state_pending_publication_is_preserved(self):
        state = self.hermes / "installs" / config.hermes_install_paths(self.home)[4]
        state.mkdir(parents=True)
        (state / "publication.json").write_text("pending\n")
        root = self.base / "probe-pending"
        root.mkdir()
        with self.assertRaisesRegex(ValueError, "publication is pending"):
            config.hermes_probe_environment(self.home, root, root / "runtime")
        self.assertEqual((state / "publication.json").read_text(), "pending\n")

    def test_external_state_unsafe_link_and_checkout_recovery_are_preserved(self):
        _, _, checkout, _, key = config.hermes_install_paths(self.home)
        checkout.mkdir(parents=True)
        state = self.hermes / "installs" / key
        state.mkdir(parents=True)
        external = self.base / "untouched"
        external.write_text("unchanged\n")
        (state / "unsafe").symlink_to(external)
        root = self.base / "probe-link"
        root.mkdir()
        with self.assertRaisesRegex(ValueError, "external or broken symlinks"):
            config.hermes_probe_environment(self.home, root, root / "runtime")
        (state / "unsafe").unlink()
        (checkout / ".update-incomplete").write_text("pending\n")
        root = self.base / "probe-recovery"
        root.mkdir()
        with self.assertRaisesRegex(ValueError, "recovery"):
            config.hermes_probe_environment(self.home, root, root / "runtime")
        self.assertEqual(external.read_text(), "unchanged\n")
        self.assertEqual((checkout / ".update-incomplete").read_text(), "pending\n")

    def test_unrecognized_forwarders_symlinks_and_cycles_are_not_executed(self):
        executable = self.home / ".local/bin/hermes"
        executable.parent.mkdir(parents=True)
        first = self.base / "first/.hermes/bin/hermes"
        second = self.base / "second/.hermes/bin/hermes"
        first.parent.mkdir(parents=True)
        second.parent.mkdir(parents=True)
        sentinel = self.base / "should-not-exist"
        bad = (
            f'#!/bin/sh\ntouch {shlex.quote(str(sentinel))}\necho "Hermes Agent v0.23.6"\n',
            f'#!/bin/sh\nexec {shlex.quote(str(first))} "$@"; touch {shlex.quote(str(sentinel))}\n',
            '#!/bin/sh\nexec relative/.hermes/bin/hermes "$@"\n',
        )
        for content in bad:
            with self.subTest(content=content):
                executable.write_text(content)
                executable.chmod(0o755)
                with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                     mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                    with self.assertRaisesRegex(ValueError, "Cannot safely identify"):
                        config.main()
                self.assertFalse(sentinel.exists())
        first.write_text("#!/bin/sh\nexec " + shlex.quote(str(second)) + ' "$@"\n')
        second.write_text("#!/bin/sh\nexec " + shlex.quote(str(first)) + ' "$@"\n')
        first.chmod(0o755)
        second.chmod(0o755)
        executable.write_text("#!/bin/sh\nexec " + shlex.quote(str(first)) + ' "$@"\n')
        with self.assertRaisesRegex(ValueError, "Cannot safely identify"):
            config.hermes_probe_checkout(executable, executable, self.base, managed=False)
        first.unlink()
        first.symlink_to(second)
        with self.assertRaisesRegex(ValueError, "Cannot safely identify"):
            config.hermes_probe_checkout(executable, executable, self.base, managed=False)
        first.unlink()
        script = ("import os, re, sys\nimport contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                  "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n"
                  f"sys.path.insert(0, {str(second.parent.parent.parent)!r})\n"
                  f"pathlib.Path({str(sentinel)!r}).touch()\n")
        first.write_text("#!/bin/sh\nexec " +
                         shlex.join([sys.executable, "-I", "-c", script]) + ' "$@"\n')
        first.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "Cannot safely identify"):
            config.hermes_probe_checkout(executable, executable, self.base, managed=False)
        executable.unlink()
        executable.symlink_to(second)
        with self.assertRaisesRegex(ValueError, "Cannot safely identify"):
            config.hermes_probe_checkout(executable, executable, self.base, managed=False)
        self.assertFalse(sentinel.exists())

    def test_unrecognized_managed_launcher_fails_closed(self):
        config.install_hermes(self.home)
        target = self.home / ".local/bin/hermes"
        target.write_text(target.read_text() + "# user edit\n")
        with self.assertRaisesRegex(ValueError, "Cannot safely identify"):
            config.plan_hermes(self.home, defer_yaml=True)
        self.assertEqual((self.hermes / "config.yaml").read_text(), "keep: true\n")

    def test_non_executable_managed_launcher_is_rejected(self):
        config.install_hermes(self.home)
        target = self.home / ".local/bin/hermes"
        target.chmod(0o600)
        with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
             mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(target)]):
            with self.assertRaisesRegex(ValueError, "not executable"):
                config.main()
        self.assertEqual((self.hermes / "config.yaml").read_text(), "keep: true\n")


if __name__ == "__main__":
    unittest.main()
