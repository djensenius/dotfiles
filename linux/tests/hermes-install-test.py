#!/usr/bin/env python3
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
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
        executable = self.base / "hermes"
        executable.write_text("#!/bin/sh\n")
        executable.chmod(0o755)
        previous = os.umask(0o777)
        try:
            with mock.patch.object(config.tempfile, "tempdir", str(self.base)), \
                 mock.patch("sys.argv", ["sandbox-config.py", "--probe-hermes", str(executable)]):
                config.main()
        finally:
            os.umask(previous)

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
        self.assertEqual((Path(env["HERMES_HOME"]) / "installs" / state.name).resolve(), state)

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

    def test_unrecognized_managed_launcher_fails_closed(self):
        config.install_hermes(self.home)
        target = self.home / ".local/bin/hermes"
        target.write_text(target.read_text() + "# user edit\n")
        with self.assertRaisesRegex(ValueError, "Cannot safely identify"):
            config.plan_hermes(self.home, defer_yaml=True)
        self.assertEqual((self.hermes / "config.yaml").read_text(), "keep: true\n")


if __name__ == "__main__":
    unittest.main()
