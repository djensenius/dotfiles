"""Focused tests for Linux Tree-sitter prebuilt/source selection."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "linux/tree-sitter-compat.sh"

CARGO_MOCK = """#!/usr/bin/env python3
import os
from pathlib import Path
import shutil
import sys

args = sys.argv[1:]
Path(os.environ["CARGO_LOG"]).write_text("\\n".join(args) + "\\n")
if os.environ.get("CARGO_FAIL"):
    raise SystemExit(17)
root = Path(args[args.index("--root") + 1])
(root / "bin").mkdir(parents=True, exist_ok=True)
binary = root / "bin/tree-sitter"
shutil.copyfile(os.environ["CARGO_BINARY"], binary)
binary.chmod(0o755)
if os.environ.get("CHANGE_LINK"):
    link = Path(os.environ["MISE_TOOL_INSTALL_PATH"]) / "tree-sitter"
    link.unlink()
    link.symlink_to("user-custom")
"""


class TreeSitterCompatibilityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tree-sitter-compat-test-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.install = self.directory / "installs/tree-sitter/0.27.2"
        self.install.mkdir(parents=True)
        self.prebuilt = self.install / "tree-sitter-linux-arm64"
        self.executable(self.prebuilt, "printf 'GLIBC_2.39 missing\\n' >&2\nexit 1")
        self.original = self.prebuilt.read_bytes()
        self.link = self.install / "tree-sitter"
        self.link.symlink_to(self.prebuilt.name)
        self.source = self.directory / "source-binary"
        self.executable(self.source, "printf 'tree-sitter 0.27.2\\n'")
        self.bin = self.directory / "bin"
        self.bin.mkdir()
        cargo = self.bin / "cargo"
        cargo.write_text(CARGO_MOCK)
        cargo.chmod(0o755)
        self.log = self.directory / "cargo.log"
        self.env = {
            "HOME": str(self.directory),
            "PATH": f"{self.bin}:{Path(sys.executable).parent}:/usr/bin:/bin:/usr/sbin:/sbin",
            "TMPDIR": str(self.directory),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LC_ALL": "C",
            "MISE_TOOL_NAME": "tree-sitter",
            "MISE_TOOL_VERSION": "0.27.2",
            "MISE_TOOL_INSTALL_PATH": str(self.install),
            "CARGO_LOG": str(self.log),
            "CARGO_BINARY": str(self.source),
        }

    @staticmethod
    def executable(path, commands):
        path.write_text("#!/bin/sh\n" + commands + "\n")
        path.chmod(0o755)

    def run_helper(self, **extra):
        return subprocess.run(
            ["bash", str(HELPER)], env={**self.env, **extra},
            text=True, capture_output=True, check=False,
        )

    def assert_prebuilt_preserved(self):
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(os.readlink(self.link), self.prebuilt.name)
        self.assertEqual(self.prebuilt.read_bytes(), self.original)
        self.assertEqual(list(self.install.glob(".dotfiles-tree-sitter.*")), [])

    def test_working_prebuilt_is_untouched(self):
        self.executable(self.prebuilt, "printf 'tree-sitter 0.27.2\\n'")
        before = self.prebuilt.read_bytes()
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("existing CLI works (tree-sitter 0.27.2)", result.stdout)
        self.assertFalse(self.log.exists())
        self.assertEqual(os.readlink(self.link), self.prebuilt.name)
        self.assertEqual(self.prebuilt.read_bytes(), before)

    def test_working_prebuilt_with_weak_glibc_warning_is_retained(self):
        self.executable(self.prebuilt, "printf 'weak GLIBC_2.39 not found\\n' >&2\n"
                                      "printf 'tree-sitter 0.27.2\\n'")
        before = self.prebuilt.read_bytes()
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("weak GLIBC_2.39 not found", result.stdout)
        self.assertFalse(self.log.exists())
        self.assertEqual(os.readlink(self.link), self.prebuilt.name)
        self.assertEqual(self.prebuilt.read_bytes(), before)

    def test_incompatible_prebuilt_builds_exact_version_and_preserves_original(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("GLIBC_2.39 missing", result.stderr)
        self.assertIn("source-built 0.27.2; prebuilt preserved", result.stdout)
        args = self.log.read_text().splitlines()
        self.assertEqual(args[:4], ["install", "--locked", "--version", "=0.27.2"])
        self.assertEqual(args[-1], "tree-sitter-cli")
        self.assertEqual(self.prebuilt.read_bytes(), self.original)
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual(os.readlink(self.link), f"{stages[0].name}/tree-sitter")
        self.assertEqual(os.readlink(stages[0] / "prebuilt"), f"../{self.prebuilt.name}")
        self.assertEqual(subprocess.check_output([self.link, "--version"], text=True).strip(),
                         "tree-sitter 0.27.2")

    def test_rerun_keeps_existing_source_without_building_again(self):
        first = self.run_helper()
        self.assertEqual(first.returncode, 0, first.stderr)
        selected = os.readlink(self.link)
        self.log.unlink()
        second = self.run_helper()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual(os.readlink(self.link), selected)
        self.assertEqual(self.prebuilt.read_bytes(), self.original)

    def test_source_build_failure_preserves_prebuilt(self):
        result = self.run_helper(CARGO_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("source build failed; the prebuilt is unchanged", result.stderr)
        self.assert_prebuilt_preserved()

    def test_wrong_source_version_preserves_prebuilt(self):
        self.executable(self.source, "printf 'tree-sitter 0.27.1\\n'")
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("source-built tree-sitter reports the wrong version", result.stderr)
        self.assert_prebuilt_preserved()

    def test_unrecognized_link_is_not_replaced(self):
        custom = self.install / "user-custom"
        self.executable(custom, "exit 1")
        self.link.unlink()
        self.link.symlink_to(custom.name)
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unrecognized tree-sitter link; preserving it", result.stderr)
        self.assertEqual(os.readlink(self.link), custom.name)
        self.assertFalse(self.log.exists())

    def test_unrecognized_regular_binary_is_not_replaced(self):
        self.link.unlink()
        self.executable(self.link, "exit 1")
        before = self.link.read_bytes()
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unrecognized tree-sitter executable; preserving it", result.stderr)
        self.assertEqual(self.link.read_bytes(), before)
        self.assertFalse(self.log.exists())

    def test_changed_link_during_build_is_not_replaced(self):
        custom = self.install / "user-custom"
        self.executable(custom, "exit 1")
        before = custom.read_bytes()
        result = self.run_helper(CHANGE_LINK="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tree-sitter changed during the build; preserving it", result.stderr)
        self.assertEqual(os.readlink(self.link), custom.name)
        self.assertEqual(custom.read_bytes(), before)
        self.assertEqual(self.prebuilt.read_bytes(), self.original)
        self.assertEqual(list(self.install.glob(".dotfiles-tree-sitter.*")), [])

    def test_offline_mise_requests_offline_cargo(self):
        result = self.run_helper(MISE_OFFLINE="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--offline", self.log.read_text().splitlines())

    def test_invalid_version_and_symlinked_install_path_are_rejected(self):
        result = self.run_helper(MISE_TOOL_VERSION="0.27.2/other")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid tree-sitter version", result.stderr)
        alias = self.directory / "install-link"
        alias.symlink_to(self.install, target_is_directory=True)
        result = self.run_helper(MISE_TOOL_INSTALL_PATH=str(alias))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid or symlinked tree-sitter install directory", result.stderr)
        self.assertFalse(self.log.exists())
        self.assert_prebuilt_preserved()

    def test_manifest_limits_hook_to_linux_and_leaves_sandbox_profile_alone(self):
        config = tomllib.loads((ROOT / "mise/config.toml").read_text())
        tool = config["tools"]["tree-sitter"]
        self.assertEqual(tool["version"], "latest")
        self.assertEqual(tool["os"], ["linux"])
        self.assertEqual(tool["depends"], ["rust"])
        self.assertEqual(tool["postinstall"]["when"], "always")
        self.assertIn("linux/tree-sitter-compat.sh", tool["postinstall"]["run"])
        sandbox = tomllib.loads((ROOT / "linux/sandbox-mise.toml").read_text())
        self.assertNotIn("tree-sitter", sandbox["tools"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
