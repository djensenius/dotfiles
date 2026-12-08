#!/usr/bin/env python3
"""Stash untracked files before discarding tracked changes, without obstructions."""

import os
import stat
import subprocess
import sys
import tempfile


def git(*args, input=None, env=None, capture=True):
    return subprocess.run(
        ["git", *args], input=input, env=env, check=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def entries(data):
    return [entry for entry in data.split(b"\0") if entry]


def fail(message):
    raise RuntimeError(message)


def main():
    if len(sys.argv) != 1:
        fail("arguments are not supported")

    # These can put Git's mutable metadata in the worktree, where it could
    # otherwise be mistaken for an untracked file by the temporary index.
    for name in ("GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_DIR", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                 "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_CONFIG",
                 "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"):
        if os.environ.get(name):
            fail(f"{name} is not supported; no changes made")

    root = git("rev-parse", "--show-toplevel")
    if not root.endswith(b"\n"):
        fail("cannot determine worktree root")
    os.chdir(os.fsdecode(root[:-1]))
    for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
        value = os.environ.get(name)
        if value:
            path = os.path.abspath(value)
            link_path = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
            for path in (link_path, os.path.realpath(path)):
                if os.path.commonpath((os.getcwd(), path)) == os.getcwd():
                    fail(f"{name} inside the worktree is not supported; no changes made")
    head = git("rev-parse", "--verify", "HEAD").strip()

    # Intent-to-add entries look like ordinary indexed paths in ls-files.
    # Compare both index views so even a missing or empty intent-to-add file
    # is detected, without misclassifying a genuinely staged empty file.
    diff_args = ("diff", "--cached", "--raw", "-z", "--no-renames", "--no-ext-diff")
    visible = git(*diff_args, "--ita-visible-in-index", "HEAD", "--")
    invisible = git(*diff_args, "--ita-invisible-in-index", "HEAD", "--")
    if visible != invisible:
        fail("intent-to-add entries are not supported; no changes made")

    indexed = set()
    for entry in entries(git("ls-files", "--stage", "-z")):
        metadata, path = entry.split(b"\t", 1)
        mode, _, stage = metadata.split()
        if stage != b"0" or mode == b"160000":
            fail("unmerged entries and submodules are not supported")
        indexed.add(path)
    for entry in entries(git("ls-files", "-v", "-z")):
        if not entry.startswith(b"H "):
            fail("skip-worktree or assume-unchanged entries are not supported")

    committed = set()
    for entry in entries(git("ls-tree", "-r", "-z", "--full-tree", "HEAD")):
        metadata, path = entry.split(b"\t", 1)
        mode, _, _ = metadata.split()
        if mode == b"160000":
            fail("submodules are not supported")
        committed.add(path)

    indexed_dirs = set()
    for path in indexed:
        parts = path.split(b"/")
        indexed_dirs.update(b"/".join(parts[:i]) for i in range(1, len(parts)))

    directory_names = {}

    def exact_entry(path):
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return None
        parent, name = os.path.split(path)
        parent = parent or b"."
        if parent not in directory_names:
            with os.scandir(parent) as directory:
                directory_names[parent] = {entry.name for entry in directory}
        # A successful lookup with a different spelling can resolve an
        # untracked or ignored name on case-folding/normalizing filesystems.
        if name not in directory_names[parent]:
            fail(f"filesystem-equivalent obstruction at {os.fsdecode(path)!r}; no changes made")
        return mode

    def check_indexed_directory(path):
        if path not in indexed_dirs:
            fail(f"obstruction at {os.fsdecode(path)!r}; no changes made")
        pending = [path]
        while pending:
            parent = pending.pop()
            with os.scandir(parent) as directory:
                for entry in directory:
                    child = parent + b"/" + entry.name
                    mode = entry.stat(follow_symlinks=False).st_mode
                    if stat.S_ISDIR(mode):
                        if child not in indexed_dirs:
                            fail(f"obstruction at {os.fsdecode(child)!r}; no changes made")
                        pending.append(child)
                    elif (child not in indexed or
                          not (stat.S_ISREG(mode) or stat.S_ISLNK(mode))):
                        fail(f"obstruction at {os.fsdecode(child)!r}; no changes made")

    # Check actual filesystem paths, including ignored entries and special
    # files that Git's untracked-file enumeration may not report.
    for path in committed | indexed:
        parts = path.split(b"/")
        for i in range(1, len(parts) + 1):
            current = b"/".join(parts[:i])
            mode = exact_entry(current)
            if mode is None:
                break
            if i < len(parts):
                if not stat.S_ISDIR(mode):
                    if (current not in indexed or
                            not (stat.S_ISREG(mode) or stat.S_ISLNK(mode))):
                        fail(f"obstruction at {os.fsdecode(current)!r}; no changes made")
                    break
            elif stat.S_ISDIR(mode):
                check_indexed_directory(current)
            elif (not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)) or
                  (path in committed and path not in indexed)):
                fail(f"obstruction at {os.fsdecode(current)!r}; no changes made")

    untracked = git("ls-files", "--others", "--exclude-standard", "-z")
    paths = entries(untracked)
    if any(path.endswith(b"/") for path in paths):
        fail("untracked nested repositories are not supported; no changes made")
    if git("rev-parse", "--verify", "HEAD").strip() != head:
        fail("HEAD changed during preflight; no changes made")

    if paths:
        # A normal path-limited stash still records the entire real index in
        # its parents. Use an index seeded from HEAD so tracked staged changes
        # are not retained in the untracked-files stash.
        with tempfile.TemporaryDirectory(prefix="git-discard-tracked-") as tmp:
            env = os.environ.copy()
            env["GIT_INDEX_FILE"] = os.path.join(tmp, "index")
            git("read-tree", "HEAD", env=env)
            git("--literal-pathspecs", "stash", "push", "--include-untracked",
                "-m", "new files", "--pathspec-from-file=-", "--pathspec-file-nul",
                input=untracked, env=env, capture=False)
        saved = set(entries(git("ls-tree", "-r", "--name-only", "-z", "refs/stash^3")))
        remaining = set(entries(git("ls-files", "--others", "--exclude-standard", "-z")))
        if not set(paths).issubset(saved) or set(paths) & remaining:
            fail("stash did not save all requested paths; tracked changes were not reset")

    if git("rev-parse", "--verify", "HEAD").strip() != head:
        fail("HEAD changed; tracked changes were not reset")
    git("reset", "--hard", capture=False)
    git("diff", "--no-ext-diff", "--quiet")
    git("diff", "--no-ext-diff", "--cached", "--quiet")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        print(f"discard-tracked: {error}", file=sys.stderr)
        sys.exit(1)
