#!/usr/bin/env python3
"""Exercise the global alias only in disposable Git repositories."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class DiscardTrackedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / ".gitconfig").symlink_to(ROOT / "gitconfig")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                        GIT_ATTR_NOSYSTEM="1", LC_ALL="C")
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.write(".gitignore", "*.ignored\n")
        self.write("tracked", "base\n")
        self.write("nested name/target", "base\n")
        self.write("nested name/target.ignored", "base\n")
        self.git("add", ".")
        self.git("add", "-f", "nested name/target.ignored")
        self.git("commit", "-qm", "base")

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def git(self, *args, check=True, cwd=None):
        return subprocess.run(
            ["git", *args], cwd=cwd or self.repo, env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check,
        )

    def alias(self, cwd=None):
        return self.git("discard-tracked", check=False, cwd=cwd)

    def test_normal_changes_stash_only_untracked(self):
        self.write("tracked", "staged\n")
        self.git("add", "tracked")
        self.write("tracked", "worktree\n")
        self.write("staged addition", "staged addition\n")
        self.git("add", "staged addition")
        self.write("new file", "untracked\n")
        self.write("keep.ignored", "ignored\n")
        result = self.alias(cwd=self.repo / "nested name")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.repo / "tracked").read_text(), "base\n")
        self.assertFalse((self.repo / "staged addition").exists())
        self.assertEqual((self.repo / "keep.ignored").read_text(), "ignored\n")
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, b"")
        self.assertEqual(self.git("show", "stash@{0}:tracked").stdout, b"base\n")
        self.assertEqual(self.git("show", "stash@{0}^2:tracked").stdout, b"base\n")
        for revision in ("stash@{0}:staged addition", "stash@{0}^2:staged addition"):
            self.assertNotEqual(self.git("cat-file", "-e", revision, check=False).returncode, 0)
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", "stash@{0}^3").stdout, b"new file\n")
        self.git("stash", "pop")
        self.assertEqual((self.repo / "new file").read_text(), "untracked\n")

    def test_empty_untracked_list_does_not_create_stash(self):
        self.write("tracked", "staged\n")
        self.git("add", "tracked")
        self.write("tracked", "worktree\n")
        self.write("keep.ignored", "ignored\n")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.repo / "tracked").read_text(), "base\n")
        self.assertEqual((self.repo / "keep.ignored").read_text(), "ignored\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_clean_repo_is_noop(self):
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git("status", "--porcelain").stdout, b"")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_changed_ignore_rules_do_not_stash_initially_ignored_file(self):
        self.write(".gitignore", "*.ignored\n*.cache\n")
        self.write("keep.cache", "ignored before reset\n")
        self.write("new file", "untracked\n")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.repo / "keep.cache").read_text(), "ignored before reset\n")
        self.assertEqual((self.repo / ".gitignore").read_text(), "*.ignored\n")
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", "stash@{0}^3").stdout, b"new file\n")

    def test_special_literal_paths(self):
        names = ["-dash", ":(glob)*", "bracket[1]", "new\nline", "space name", "sub dir/nested file"]
        for name in names:
            self.write(name, "payload\n")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = self.git("ls-tree", "-r", "--name-only", "-z", "stash@{0}^3").stdout.split(b"\0")
        self.assertEqual(set(saved), {os.fsencode(name) for name in names} | {b""})
        self.git("stash", "pop")
        for name in names:
            self.assertEqual((self.repo / name).read_text(), "payload\n")

    def test_file_and_directory_obstructions_abort_without_changes(self):
        for ignored in (False, True):
            for directory in (False, True):
                with self.subTest(ignored=ignored, directory=directory):
                    target = "nested name/target.ignored" if ignored else "nested name/target"
                    self.git("rm", "-q", target)
                    path = self.repo / target
                    if directory:
                        path.mkdir()
                        (path / ("keep.ignored" if ignored else "keep")).write_text("replacement\n")
                    else:
                        path.write_text("replacement\n")
                    self.write("other new", "keep\n")
                    index = (self.repo / ".git" / "index").read_bytes()
                    result = self.alias()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"obstruction", result.stderr)
                    self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
                    self.assertEqual(self.git("stash", "list").stdout, b"")
                    self.assertEqual((self.repo / "other new").read_text(), "keep\n")
                    actual = path / ("keep.ignored" if ignored else "keep") if directory else path
                    self.assertEqual(actual.read_text(), "replacement\n")
                    if directory:
                        actual.unlink()
                        path.rmdir()
                    else:
                        path.unlink()
                    (self.repo / "other new").unlink()
                    self.git("restore", "--staged", "--worktree", target)

    def test_unstaged_directory_obstruction_aborts(self):
        path = self.repo / "nested name/target"
        path.unlink()
        path.mkdir()
        (path / "keep.ignored").write_text("ignored\n")
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"obstruction", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((path / "keep.ignored").read_text(), "ignored\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_staged_addition_replaced_by_directory_aborts(self):
        self.write("staged", "added\n")
        self.git("add", "staged")
        path = self.repo / "staged"
        path.unlink()
        path.mkdir()
        (path / "keep.ignored").write_text("ignored\n")
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"obstruction", result.stderr)
        self.assertEqual((path / "keep.ignored").read_text(), "ignored\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_special_file_obstruction_aborts(self):
        path = self.repo / "nested name/target"
        path.unlink()
        os.mkfifo(path)
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"obstruction", result.stderr)
        self.assertTrue(path.exists())
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_untracked_files_use_normal_stash_filters(self):
        self.write(".gitattributes", "*.dat filter=uppercase\n")
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "attributes")
        self.git("config", "filter.uppercase.clean", "tr a-z A-Z")
        self.git("config", "filter.uppercase.smudge", "cat")
        self.write("new.dat", "lowercase\n")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.git("stash", "pop")
        self.assertEqual((self.repo / "new.dat").read_text(), "LOWERCASE\n")

    def test_untracked_nested_repository_aborts_before_reset(self):
        self.write("tracked", "keep tracked change\n")
        nested = self.repo / "nested repo"
        nested.mkdir()
        self.git("init", "-q", cwd=nested)
        (nested / "new").write_text("keep\n")
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"nested repositories", result.stderr)
        self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
        self.assertEqual((nested / "new").read_text(), "keep\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_stash_failure_does_not_reset_tracked_changes(self):
        self.write(".gitattributes", "*.dat filter=fail\n")
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "attributes")
        self.git("config", "filter.fail.clean", "false")
        self.git("config", "filter.fail.required", "true")
        self.write("tracked", "keep tracked change\n")
        self.write("new.dat", "keep untracked\n")
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
        self.assertEqual((self.repo / "new.dat").read_text(), "keep untracked\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
