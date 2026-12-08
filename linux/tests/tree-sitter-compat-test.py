"""Focused tests for Linux Tree-sitter prebuilt/source selection."""

import os
from pathlib import Path
import shutil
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

MV_WRAPPER = """#!/usr/bin/env python3
import os
from pathlib import Path
import sys

args = sys.argv[1:]
binary = Path(os.environ["MISE_TOOL_INSTALL_PATH"]) / "tree-sitter"
kind = os.environ.get("REPLACE_BEFORE_MOVE")
if kind and (args[-2] == str(binary) or args[-1] == str(binary)):
    binary.unlink()
    if kind == "file":
        binary.write_text("user file before move\\n")
    elif kind == "same-link":
        binary.symlink_to("tree-sitter-linux-arm64")
    elif kind == "directory-link":
        binary.symlink_to(os.environ["USER_DIR"], target_is_directory=True)
    elif kind == "directory":
        binary.mkdir()
        (binary / "user-file").write_text("user directory data\\n")
    else:
        raise RuntimeError(f"unknown move race {kind}")
    Path(os.environ["RACE_LOG"]).write_text(str(binary.lstat().st_ino))
os.execv(os.environ["REAL_MV"], [os.environ["REAL_MV"], *args])
"""

LN_WRAPPER = """#!/usr/bin/env python3
import os
from pathlib import Path
import sys

args = sys.argv[1:]
binary = Path(os.environ["MISE_TOOL_INSTALL_PATH"]) / "tree-sitter"
kind = None
if args[-1] == str(binary) and "-sT" in args:
    kind = os.environ.get("REPLACE_BEFORE_SELECT")
elif args[-1] == str(binary) and "-PT" in args:
    kind = os.environ.get("REPLACE_BEFORE_RESTORE")
if kind == "file":
    binary.write_text("user file at destination\\n")
elif kind == "directory-link":
    binary.symlink_to(os.environ["USER_DIR"], target_is_directory=True)
elif kind:
    raise RuntimeError(f"unknown link race {kind}")

# GNU ln is used on Linux. On macOS, emulate only its no-target-directory
# operations with atomic syscalls so these Linux-focused tests remain portable.
if sys.platform == "darwin" and ("-sT" in args or "-PT" in args):
    try:
        if "-sT" in args:
            os.symlink(args[-2], args[-1])
        else:
            os.link(args[-2], args[-1], follow_symlinks=False)
    except OSError as error:
        print(f"ln: {error}", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(0)
os.execv(os.environ["REAL_LN"], [os.environ["REAL_LN"], *args])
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
        for name, script in (("mv", MV_WRAPPER), ("ln", LN_WRAPPER)):
            path = self.bin / name
            path.write_text(script)
            path.chmod(0o755)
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
            "REAL_MV": shutil.which("mv", path=os.defpath),
            "REAL_LN": shutil.which("ln", path=os.defpath),
            "RACE_LOG": str(self.directory / "race.log"),
            "USER_DIR": str(self.directory / "user-directory"),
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
        self.assertIn("weak GLIBC_2.39 not found", result.stderr)
        self.assertIn("existing CLI works (tree-sitter 0.27.2)", result.stdout)
        self.assertFalse(self.log.exists())
        self.assertEqual(os.readlink(self.link), self.prebuilt.name)
        self.assertEqual(self.prebuilt.read_bytes(), before)

    def test_working_wrong_version_is_preserved_even_with_a_glibc_warning(self):
        self.link.unlink()
        self.executable(self.link, "printf 'weak GLIBC_2.39 not found\\n' >&2\n"
                                   "printf 'tree-sitter 0.27.1\\n'")
        before = self.link.read_bytes()
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing tree-sitter reports the wrong version: tree-sitter 0.27.1",
                      result.stderr)
        self.assertIn("weak GLIBC_2.39 not found", result.stderr)
        self.assertEqual(self.link.read_bytes(), before)
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.install.glob(".dotfiles-tree-sitter.*")), [])

    def test_working_wrong_version_in_managed_link_is_preserved(self):
        self.executable(self.prebuilt, "printf 'tree-sitter 0.27.1\\n'")
        before = self.prebuilt.read_bytes()
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing tree-sitter reports the wrong version: tree-sitter 0.27.1",
                      result.stderr)
        self.assertEqual(os.readlink(self.link), self.prebuilt.name)
        self.assertEqual(self.prebuilt.read_bytes(), before)
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.install.glob(".dotfiles-tree-sitter.*")), [])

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
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual(os.readlink(stages[0] / "held/tree-sitter"), custom.name)

    def test_file_replaced_after_check_is_restored_without_clobbering(self):
        result = self.run_helper(REPLACE_BEFORE_MOVE="file")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tree-sitter changed during the build; preserving it",
                      result.stderr)
        self.assertEqual(self.link.read_text(), "user file before move\n")
        self.assertEqual(self.link.lstat().st_ino,
                         int(Path(self.env["RACE_LOG"]).read_text()))
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual((stages[0] / "held/tree-sitter").read_text(),
                         "user file before move\n")
        self.assertEqual(self.prebuilt.read_bytes(), self.original)

    def test_replaced_link_with_same_target_is_not_mistaken_for_original(self):
        original_inode = self.link.lstat().st_ino
        result = self.run_helper(REPLACE_BEFORE_MOVE="same-link")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tree-sitter changed during the build; preserving it",
                      result.stderr)
        self.assertEqual(os.readlink(self.link), self.prebuilt.name)
        self.assertEqual(self.link.lstat().st_ino,
                         int(Path(self.env["RACE_LOG"]).read_text()))
        self.assertNotEqual(self.link.lstat().st_ino, original_inode)

    def test_directory_link_replaced_after_check_is_not_followed(self):
        user_dir = Path(self.env["USER_DIR"])
        user_dir.mkdir()
        sentinel = user_dir / "new-link"
        sentinel.write_text("user directory sentinel\n")
        result = self.run_helper(REPLACE_BEFORE_MOVE="directory-link")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(os.readlink(self.link), str(user_dir))
        self.assertEqual(self.link.lstat().st_ino,
                         int(Path(self.env["RACE_LOG"]).read_text()))
        self.assertEqual(sentinel.read_text(), "user directory sentinel\n")
        self.assertEqual(list(user_dir.iterdir()), [sentinel])
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual(os.readlink(stages[0] / "held/tree-sitter"), str(user_dir))

    def test_selection_does_not_replace_a_raced_file(self):
        result = self.run_helper(REPLACE_BEFORE_SELECT="file")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tree-sitter changed during selection; displaced entry preserved",
                      result.stderr)
        self.assertEqual(self.link.read_text(), "user file at destination\n")
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual(os.readlink(stages[0] / "held/tree-sitter"), self.prebuilt.name)
        self.assertEqual(self.prebuilt.read_bytes(), self.original)

    def test_selection_does_not_follow_a_raced_directory_symlink(self):
        user_dir = Path(self.env["USER_DIR"])
        user_dir.mkdir()
        sentinel = user_dir / "new-link"
        sentinel.write_text("user directory sentinel\n")
        result = self.run_helper(REPLACE_BEFORE_SELECT="directory-link")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("tree-sitter changed during selection; displaced entry preserved",
                      result.stderr)
        self.assertEqual(os.readlink(self.link), str(user_dir))
        self.assertEqual(sentinel.read_text(), "user directory sentinel\n")
        self.assertEqual(list(user_dir.iterdir()), [sentinel])
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        self.assertEqual(os.readlink(stages[0] / "held/tree-sitter"), self.prebuilt.name)
        self.assertEqual(self.prebuilt.read_bytes(), self.original)

    def test_restore_conflict_preserves_both_raced_files(self):
        result = self.run_helper(REPLACE_BEFORE_MOVE="file", REPLACE_BEFORE_RESTORE="file")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.link.read_text(), "user file at destination\n")
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        held = stages[0] / "held/tree-sitter"
        self.assertEqual(held.read_text(), "user file before move\n")
        self.assertIn(str(held), result.stderr)
        self.assertEqual(self.prebuilt.read_bytes(), self.original)

    def test_raced_directory_is_retained_when_it_cannot_be_hard_linked(self):
        result = self.run_helper(REPLACE_BEFORE_MOVE="directory")
        self.assertNotEqual(result.returncode, 0)
        stages = list(self.install.glob(".dotfiles-tree-sitter.*"))
        self.assertEqual(len(stages), 1)
        held = stages[0] / "held/tree-sitter"
        self.assertEqual((held / "user-file").read_text(), "user directory data\n")
        self.assertIn(str(held), result.stderr)
        self.assertEqual(self.prebuilt.read_bytes(), self.original)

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
