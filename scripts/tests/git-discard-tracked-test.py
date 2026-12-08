#!/usr/bin/env python3
"""Exercise the global alias only in disposable Git repositories."""

import os
from pathlib import Path
import subprocess
import sys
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

    def test_alias_isolates_bootstrap_and_helper_imports(self):
        install = self.root / "install"
        scripts = install / "scripts"
        scripts.mkdir(parents=True)
        (install / "gitconfig").write_bytes((ROOT / "gitconfig").read_bytes())
        (scripts / "git-discard-tracked.py").write_bytes(
            (ROOT / "scripts/git-discard-tracked.py").read_bytes()
        )
        (self.home / ".gitconfig").unlink()
        (self.home / ".gitconfig").symlink_to(install / "gitconfig")
        pythonpath = self.root / "pythonpath"
        pythonpath.mkdir()
        self.env["PYTHONPATH"] = str(pythonpath)
        for directory in (self.repo, scripts, pythonpath):
            marker = self.root / (directory.name + "-imported")
            source = f"open({str(marker)!r}, 'w').write('imported')\n"
            (directory / "subprocess.py").write_text(source)
        self.write("tracked", "staged\n")
        self.git("add", "tracked")
        self.write("tracked", "unstaged\n")
        self.write("new file", "untracked\n")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        for directory in (self.repo, scripts, pythonpath):
            self.assertFalse((self.root / (directory.name + "-imported")).exists())
        self.assertEqual((self.repo / "tracked").read_text(), "base\n")
        self.git("stash", "pop")
        self.assertEqual((self.repo / "new file").read_text(), "untracked\n")
        self.assertTrue((self.repo / "subprocess.py").is_file())

    def make_separate_repo(self, metadata_in_worktree):
        repo = self.root / "separate"
        repo.mkdir()
        metadata = repo / "metadata" if metadata_in_worktree else self.root / "metadata"
        self.git("init", "-q", "--separate-git-dir", str(metadata), cwd=repo)
        self.git("config", "user.name", "Fixture", cwd=repo)
        self.git("config", "user.email", "fixture@example.test", cwd=repo)
        (repo / "tracked").write_text("base\n")
        self.git("add", "tracked", cwd=repo)
        self.git("commit", "-qm", "base", cwd=repo)
        (repo / "tracked").write_text("worktree\n")
        (repo / "new file").write_text("untracked\n")
        return repo, metadata

    def assert_metadata_abort(self, repo, metadata):
        index = (metadata / "index").read_bytes()
        git_entry = (repo / ".git").read_bytes()
        head = self.git("cat-file", "-p", "HEAD", cwd=repo).stdout
        result = self.alias(cwd=repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"no changes made", result.stderr)
        self.assertEqual((metadata / "index").read_bytes(), index)
        self.assertEqual((repo / ".git").read_bytes(), git_entry)
        self.assertEqual((repo / "tracked").read_text(), "worktree\n")
        self.assertEqual((repo / "new file").read_text(), "untracked\n")
        self.assertEqual(self.git("stash", "list", cwd=repo).stdout, b"")
        self.assertEqual(self.git("cat-file", "-p", "HEAD", cwd=repo).stdout, head)

    def test_separate_git_dir_inside_worktree_aborts(self):
        repo, metadata = self.make_separate_repo(True)
        self.assert_metadata_abort(repo, metadata)

    def test_gitfile_symlink_inside_worktree_aborts(self):
        repo, metadata = self.make_separate_repo(False)
        link = repo / "metadata-link"
        link.symlink_to(metadata, target_is_directory=True)
        (repo / ".git").write_text(f"gitdir: {link}\n")
        self.assert_metadata_abort(repo, metadata)
        self.assertTrue(link.is_symlink())

    def test_gitfile_external_symlink_into_worktree_aborts(self):
        repo, metadata = self.make_separate_repo(True)
        link = self.root / "metadata-link"
        link.symlink_to(metadata, target_is_directory=True)
        (repo / ".git").write_text(f"gitdir: {link}\n")
        self.assert_metadata_abort(repo, metadata)
        self.assertTrue(link.is_symlink())

    def test_gitfile_symlink_chain_crossing_worktree_aborts(self):
        repo, metadata = self.make_separate_repo(False)
        inner = repo / "metadata-link"
        inner.symlink_to(metadata, target_is_directory=True)
        outer = self.root / "metadata-link"
        outer.symlink_to(inner, target_is_directory=True)
        (repo / ".git").write_text(f"gitdir: {outer}\n")
        self.assert_metadata_abort(repo, metadata)
        self.assertTrue(inner.is_symlink())
        self.assertTrue(outer.is_symlink())

    def test_object_directory_symlink_into_worktree_aborts(self):
        metadata = self.repo / ".git"
        objects = metadata / "objects"
        exposed = self.repo / "object-store"
        objects.rename(exposed)
        objects.symlink_to(exposed, target_is_directory=True)
        self.write("tracked", "worktree\n")
        self.write("new file", "untracked\n")
        index = (metadata / "index").read_bytes()
        head = self.git("cat-file", "-p", "HEAD").stdout
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"no changes made", result.stderr)
        self.assertEqual((metadata / "index").read_bytes(), index)
        self.assertTrue(objects.is_symlink())
        self.assertEqual((self.repo / "tracked").read_text(), "worktree\n")
        self.assertEqual((self.repo / "new file").read_text(), "untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")
        self.assertEqual(self.git("cat-file", "-p", "HEAD").stdout, head)

    def test_loose_object_directory_symlink_into_worktree_aborts(self):
        head = self.git("rev-parse", "HEAD").stdout.decode().strip()
        objects = self.repo / ".git/objects" / head[:2]
        exposed = self.repo / "loose-objects"
        objects.rename(exposed)
        objects.symlink_to(exposed, target_is_directory=True)
        original = (exposed / head[2:]).read_bytes()
        index = (self.repo / ".git/index").read_bytes()
        self.write("tracked", "worktree\n")
        self.write("new file", "untracked\n")
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"no changes made", result.stderr)
        self.assertEqual((exposed / head[2:]).read_bytes(), original)
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertTrue(objects.is_symlink())
        self.assertEqual((self.repo / "tracked").read_text(), "worktree\n")
        self.assertEqual((self.repo / "new file").read_text(), "untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")
        self.assertEqual(self.git("rev-parse", "HEAD").stdout.decode().strip(), head)

    def test_index_symlink_into_worktree_aborts(self):
        metadata = self.repo / ".git"
        index = metadata / "index"
        exposed = self.repo / "live-index"
        index.rename(exposed)
        index.symlink_to(exposed)
        self.write("tracked", "worktree\n")
        self.write("new file", "untracked\n")
        before = exposed.read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"no changes made", result.stderr)
        self.assertEqual(exposed.read_bytes(), before)
        self.assertTrue(index.is_symlink())
        self.assertEqual((self.repo / "tracked").read_text(), "worktree\n")
        self.assertEqual((self.repo / "new file").read_text(), "untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_alternate_object_directory_aborts(self):
        alternate = self.repo / "alternate objects"
        (alternate / "info").mkdir(parents=True)
        (alternate / "pack").mkdir()
        (alternate / "info" / "keep").write_text("metadata\n")
        alternates = self.repo / ".git/objects/info/alternates"
        alternates.write_text(f"{alternate}\n")
        self.write("tracked", "worktree\n")
        self.write("new file", "untracked\n")
        index = (self.repo / ".git/index").read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"no changes made", result.stderr)
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked").read_text(), "worktree\n")
        self.assertEqual((self.repo / "new file").read_text(), "untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")
        self.assertEqual(alternates.read_text(), f"{alternate}\n")
        self.assertEqual((alternate / "info" / "keep").read_text(), "metadata\n")

    def test_regular_linked_worktree_succeeds(self):
        linked = self.root / "linked worktree"
        self.git("worktree", "add", "-qb", "linked-fixture", str(linked))
        (linked / "tracked").write_text("worktree\n")
        (linked / "new file").write_text("untracked\n")
        result = self.alias(cwd=linked)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((linked / "tracked").read_text(), "base\n")
        self.git("stash", "pop", cwd=linked)
        self.assertEqual((linked / "new file").read_text(), "untracked\n")

    def test_mismatched_inherited_git_dir_aborts_in_linked_worktree(self):
        linked = self.root / "linked worktree"
        self.git("worktree", "add", "-qb", "linked-fixture", str(linked))
        (linked / "tracked").write_text("worktree\n")
        (linked / "new file").write_text("untracked\n")
        linked_index = linked / os.fsdecode(self.git("rev-parse", "--git-path", "index", cwd=linked).stdout[:-1])
        index = linked_index.read_bytes()
        env = self.env.copy()
        env["GIT_DIR"] = str(self.repo / ".git")
        result = subprocess.run(
            [sys.executable, "-I", str(ROOT / "scripts/git-discard-tracked.py")],
            cwd=linked, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"GIT_DIR", result.stderr)
        self.assertIn(b"no changes made", result.stderr)
        self.assertEqual(linked_index.read_bytes(), index)
        self.assertEqual((linked / "tracked").read_text(), "worktree\n")
        self.assertEqual((linked / "new file").read_text(), "untracked\n")
        self.assertEqual(self.git("stash", "list", cwd=linked).stdout, b"")

    def test_config_paths_inside_worktree_abort(self):
        self.write("tracked", "worktree\n")
        self.write("new file", "untracked\n")
        self.write("config-data", "# configuration data\n")
        index = (self.repo / ".git/index").read_bytes()
        for key in ("include.path", "core.attributesfile", "core.excludesfile", "core.hookspath"):
            with self.subTest(key=key):
                self.git("config", key, str(self.repo / "config-data"))
                result = self.alias()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"no changes made", result.stderr)
                self.assertEqual((self.repo / ".git/index").read_bytes(), index)
                self.assertEqual((self.repo / "tracked").read_text(), "worktree\n")
                self.assertEqual((self.repo / "new file").read_text(), "untracked\n")
                self.assertEqual((self.repo / "config-data").read_text(), "# configuration data\n")
                self.assertEqual(self.git("stash", "list").stdout, b"")
                self.git("config", "--unset", key)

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

    def test_staged_file_to_directory_is_discarded(self):
        self.git("rm", "-q", "tracked")
        self.write("tracked/child", "staged child\n")
        self.git("add", "tracked/child")
        self.write("tracked/child", "unstaged child change\n")
        self.write("other new", "keep untracked\n")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.repo / "tracked").read_text(), "base\n")
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, b"")
        self.git("stash", "pop")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")

    def check_file_to_directory_obstruction(self, name):
        self.git("rm", "-q", "tracked")
        self.write("tracked/child", "staged child\n")
        self.git("add", "tracked/child")
        self.write("tracked/" + name, "keep obstruction\n")
        self.write("other new", "keep untracked\n")
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"obstruction", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked/child").read_text(), "staged child\n")
        self.assertEqual((self.repo / "tracked" / name).read_text(), "keep obstruction\n")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_file_to_directory_with_untracked_child_aborts(self):
        self.check_file_to_directory_obstruction("extra")

    def test_file_to_directory_with_ignored_child_aborts(self):
        self.check_file_to_directory_obstruction("extra.ignored")

    def test_file_to_directory_with_nested_ignored_child_aborts(self):
        self.git("rm", "-q", "tracked")
        self.write("tracked/staged/child", "staged child\n")
        self.git("add", "tracked/staged/child")
        self.write("tracked/staged/extra.ignored", "keep ignored\n")
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"obstruction", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked/staged/extra.ignored").read_text(), "keep ignored\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_file_to_directory_with_differently_cased_child_aborts(self):
        self.git("rm", "-q", "tracked")
        self.write("tracked/child", "staged child\n")
        self.git("add", "tracked/child")
        (self.repo / "tracked/child").unlink()
        self.write("tracked/CHILD", "keep replacement\n")
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"obstruction", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked/CHILD").read_text(), "keep replacement\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_staged_directory_to_file_is_discarded(self):
        self.git("rm", "-qr", "nested name")
        self.write("nested name", "staged file\n")
        self.git("add", "nested name")
        self.write("nested name", "unstaged file change\n")
        self.write("other new", "keep untracked\n")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.repo / "nested name/target").read_text(), "base\n")
        self.assertEqual((self.repo / "nested name/target.ignored").read_text(), "base\n")
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, b"")
        self.git("stash", "pop")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")

    def check_directory_to_file_obstruction(self, name):
        self.git("rm", "-qr", "nested name")
        self.write("nested name", "staged file\n")
        self.git("add", "nested name")
        (self.repo / "nested name").unlink()
        self.write("nested name/" + name, "keep obstruction\n")
        self.write("other new", "keep untracked\n")
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"obstruction", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "nested name" / name).read_text(), "keep obstruction\n")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_directory_to_file_with_untracked_child_aborts(self):
        self.check_directory_to_file_obstruction("extra")

    def test_directory_to_file_with_ignored_child_aborts(self):
        self.check_directory_to_file_obstruction("extra.ignored")

    def check_equivalent_name(self, original, replacement, ignored):
        if original != "tracked":
            self.write(original, "base\n")
            self.git("add", original)
            self.git("commit", "-qm", "name fixture")
        self.write(".gitignore", "*.ignored\n" + (replacement + "\n" if ignored else ""))
        (self.repo / original).unlink()
        self.write(replacement, "keep replacement\n")
        self.write("other new", "keep untracked\n")
        equivalent = (self.repo / original).exists()
        index = (self.repo / ".git" / "index").read_bytes()
        ignore = (self.repo / ".gitignore").read_bytes()
        result = self.alias()
        if equivalent:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"filesystem-equivalent obstruction", result.stderr)
            self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
            self.assertEqual((self.repo / ".gitignore").read_bytes(), ignore)
            self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
            self.assertEqual(self.git("stash", "list").stdout, b"")
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.repo / original).read_text(), "base\n")
            self.git("stash", "pop")
        self.assertEqual((self.repo / replacement).read_text(), "keep replacement\n")

    def test_case_equivalent_ignored_name(self):
        self.check_equivalent_name("tracked", "TRACKED", True)

    def test_case_equivalent_untracked_name(self):
        self.check_equivalent_name("tracked", "TRACKED", False)

    def test_unicode_equivalent_ignored_name(self):
        self.check_equivalent_name("café", "cafe\u0301", True)

    def test_unicode_equivalent_untracked_name(self):
        self.check_equivalent_name("café", "cafe\u0301", False)

    def test_case_equivalent_parent_directory(self):
        (self.repo / "nested name").rename(self.repo / "NESTED NAME")
        self.write("tracked", "keep tracked change\n")
        self.write("other new", "keep untracked\n")
        equivalent = (self.repo / "nested name").exists()
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.alias()
        if equivalent:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"filesystem-equivalent obstruction", result.stderr)
            self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
            self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
            self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
            self.assertEqual(self.git("stash", "list").stdout, b"")
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.git("stash", "pop")
        self.assertEqual((self.repo / "NESTED NAME/target").read_text(), "base\n")
        self.assertEqual((self.repo / "NESTED NAME/target.ignored").read_text(), "base\n")

    def test_intent_to_add_replacement_aborts_without_changes(self):
        self.git("rm", "--cached", "-q", "tracked")
        self.write("tracked", "replacement\n")
        self.git("add", "-N", "tracked")
        self.write("other new", "keep\n")
        index = (self.repo / ".git" / "index").read_bytes()
        head = self.git("rev-parse", "HEAD").stdout
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"intent-to-add", result.stderr)
        self.assertEqual((self.repo / "tracked").read_text(), "replacement\n")
        self.assertEqual((self.repo / "other new").read_text(), "keep\n")
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual(self.git("rev-parse", "HEAD").stdout, head)
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_empty_and_missing_intent_to_add_abort(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                self.write("empty intent", "")
                self.git("add", "-N", "empty intent")
                path = self.repo / "empty intent"
                if missing:
                    path.unlink()
                index = (self.repo / ".git" / "index").read_bytes()
                result = self.alias()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"intent-to-add", result.stderr)
                self.assertEqual(path.exists(), not missing)
                self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
                self.assertEqual(self.git("stash", "list").stdout, b"")
                self.git("rm", "-f", "--cached", "-q", "empty intent")
                if not missing:
                    path.unlink()

    def test_regular_staged_empty_file_is_not_intent_to_add(self):
        self.write("staged empty", "")
        self.git("add", "staged empty")
        result = self.alias()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.repo / "staged empty").exists())

    def test_alternate_index_in_worktree_aborts_without_changes(self):
        self.write("tracked", "keep tracked change\n")
        self.write("other new", "keep untracked\n")
        default_index = (self.repo / ".git" / "index").read_bytes()
        alternate = self.repo / "alt-index"
        self.env["GIT_INDEX_FILE"] = str(alternate)
        self.git("read-tree", "HEAD")
        alternate_index = alternate.read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"GIT_INDEX_FILE", result.stderr)
        self.assertEqual(alternate.read_bytes(), alternate_index)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), default_index)
        self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_alternate_metadata_environments_abort_without_changes(self):
        self.write("tracked", "keep tracked change\n")
        self.write("other new", "keep untracked\n")
        self.write("shallow", "")
        self.write("grafts", "")
        index = (self.repo / ".git" / "index").read_bytes()
        values = {
            "GIT_DIR": self.repo / ".git",
            "GIT_WORK_TREE": self.repo,
            "GIT_COMMON_DIR": self.repo / ".git",
            "GIT_OBJECT_DIRECTORY": self.repo / ".git" / "objects",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": self.repo / ".git" / "objects",
            "GIT_SHALLOW_FILE": self.repo / "shallow",
            "GIT_GRAFT_FILE": self.repo / "grafts",
            "GIT_CONFIG": self.home / ".gitconfig",
        }
        for name, value in values.items():
            with self.subTest(name=name):
                self.env[name] = str(value)
                result = self.alias()
                del self.env[name]
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertIn(name.encode(), result.stderr)
                self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
                self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
                self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
                self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_command_line_config_overrides_abort_without_changes(self):
        self.write("tracked", "keep tracked change\n")
        self.write("other new", "keep untracked\n")
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.git("-c", "core.quotepath=false", "discard-tracked", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"GIT_CONFIG_PARAMETERS", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_config_count_environment_aborts_without_changes(self):
        self.write("tracked", "keep tracked change\n")
        self.write("other new", "keep untracked\n")
        index = (self.repo / ".git" / "index").read_bytes()
        self.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.quotepath",
                        GIT_CONFIG_VALUE_0="false")
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"GIT_CONFIG_COUNT", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
        self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_config_environment_files_in_worktree_abort(self):
        self.write("tracked", "keep tracked change\n")
        self.write("other new", "keep untracked\n")
        system = self.repo / "system config"
        system.write_text("# fixture\n")
        global_config = self.repo / "global config"
        global_config.symlink_to(self.home / ".gitconfig")
        outside_link = self.root / "system-link"
        outside_link.symlink_to(system)
        index = (self.repo / ".git" / "index").read_bytes()
        for name, path in (("GIT_CONFIG_SYSTEM", system), ("GIT_CONFIG_GLOBAL", global_config),
                           ("GIT_CONFIG_SYSTEM", outside_link)):
            with self.subTest(name=name):
                self.env[name] = str(path)
                result = self.alias()
                del self.env[name]
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertIn(name.encode(), result.stderr)
                self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
                self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
                self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
                self.assertEqual(system.read_text(), "# fixture\n")
                self.assertTrue(global_config.is_symlink())
                self.assertEqual(self.git("stash", "list").stdout, b"")

    def test_copied_config_without_helper_fails_clearly(self):
        config = self.home / ".gitconfig"
        config.unlink()
        config.write_bytes((ROOT / "gitconfig").read_bytes())
        self.write("tracked", "keep tracked change\n")
        self.write("other new", "keep untracked\n")
        index = (self.repo / ".git" / "index").read_bytes()
        result = self.alias()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"link your global gitconfig to the repository gitconfig", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((self.repo / "tracked").read_text(), "keep tracked change\n")
        self.assertEqual((self.repo / "other new").read_text(), "keep untracked\n")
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
