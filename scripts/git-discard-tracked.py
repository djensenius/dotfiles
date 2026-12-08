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


def metadata_preflight():
    # Discover independently of Git's inherited repository selection. Shell
    # aliases in linked worktrees naturally receive GIT_DIR from Git itself.
    clean_env = {key: value for key, value in os.environ.items()
                 if not key.startswith("GIT_")}

    def discover(*args):
        output = git("rev-parse", *args, env=clean_env)
        if not output.endswith(b"\n"):
            fail("cannot verify Git metadata; no changes made")
        return os.path.abspath(os.fsdecode(output[:-1]))

    root = os.path.realpath(discover("--show-toplevel"))
    gitdir = discover("--absolute-git-dir")
    common = discover("--git-common-dir")
    dotgit = os.path.join(root, ".git")

    def within(path, parent):
        return os.path.commonpath((path, parent)) == parent

    def safe_metadata_path(path):
        # Reject symlinked paths, including chains through the worktree.
        if os.path.realpath(path) != path:
            fail("symlinked Git metadata path is not supported; no changes made")
        if within(path, root) and not within(path, dotgit):
            fail("Git metadata inside the worktree is not supported; no changes made")

    if os.path.islink(dotgit):
        fail("symlinked .git is not supported; no changes made")
    if os.path.isfile(dotgit):
        with open(dotgit, "rb") as file:
            gitfile = file.read()
        if not gitfile.startswith(b"gitdir: ") or not gitfile.endswith(b"\n"):
            fail("unrecognized .git file; no changes made")
        target = os.fsdecode(gitfile[8:-1])
        if ".." in target.split(os.sep):
            fail("ambiguous .git path; no changes made")
        target = os.path.abspath(os.path.join(root, target))
        safe_metadata_path(target)
        # Only ordinary linked worktrees are supported, not separate gitdirs.
        if target != gitdir or os.path.dirname(gitdir) != os.path.join(common, "worktrees"):
            fail("separate Git metadata is not supported; no changes made")
        with open(os.path.join(gitdir, "commondir"), "rb") as file:
            common_file = file.read()
        if not common_file.endswith(b"\n"):
            fail("unrecognized common Git directory; no changes made")
        common_path = os.path.join(gitdir, os.fsdecode(common_file[:-1]))
        if os.path.realpath(common_path) != os.path.abspath(common_path):
            fail("symlinked common Git directory; no changes made")
        if os.path.abspath(common_path) != common:
            fail("inconsistent common Git directory; no changes made")
        linked = True
    elif os.path.isdir(dotgit) and gitdir == dotgit and common == dotgit:
        linked = False
    else:
        fail("unrecognized Git metadata layout; no changes made")

    safe_metadata_path(gitdir)
    safe_metadata_path(common)
    inherited = os.environ.get("GIT_DIR")
    if inherited and (not linked or os.path.abspath(inherited) != gitdir):
        fail("GIT_DIR does not match the linked worktree; no changes made")

    # Git can follow symlinks at any depth (including loose-object fanout
    # directories), not just at objects/ or index. Do not follow them here.
    def walk_error(error):
        raise error

    for metadata in {gitdir, common}:
        for directory, dirs, files in os.walk(metadata, onerror=walk_error):
            for name in dirs + files:
                path = os.path.join(directory, name)
                mode = os.lstat(path).st_mode
                if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    fail("symlink or special file in Git metadata; no changes made")
            if directory == os.path.join(common, "objects", "info") and "alternates" in files:
                fail("alternate object stores are not supported; no changes made")
    return root


def config_preflight(root):
    protected = os.path.join(root, ".git")

    def check_path(value, base):
        path = os.path.abspath(os.path.join(base, os.path.expanduser(value)))
        # Check both the directory entry and its final target.
        entry = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
        for candidate in (path, entry, os.path.realpath(path)):
            if (os.path.commonpath((root, candidate)) == root and
                    os.path.commonpath((protected, candidate)) != protected):
                fail("Git config path inside the worktree is not supported; no changes made")

    data = git("config", "--includes", "--null", "--show-origin", "--list").split(b"\0")
    if data[-1] != b"" or len(data) % 2 != 1:
        fail("cannot verify Git config paths; no changes made")
    for origin, item in zip(data[0:-1:2], data[1:-1:2]):
        if not origin.startswith(b"file:"):
            fail("unrecognized Git config origin; no changes made")
        source = os.fsdecode(origin[5:])
        check_path(source, root)
        name, separator, value = item.partition(b"\n")
        if not separator:
            continue
        key = name.lower()
        if key == b"include.path" or (key.startswith(b"includeif.") and key.endswith(b".path")):
            check_path(os.fsdecode(value), os.path.dirname(os.path.abspath(source)))
        elif key in (b"core.attributesfile", b"core.excludesfile", b"core.hookspath"):
            check_path(os.fsdecode(value), root)


def main():
    if len(sys.argv) != 1:
        fail("arguments are not supported")

    # These can put Git's mutable metadata in the worktree, where it could
    # otherwise be mistaken for an untracked file by the temporary index.
    for name in ("GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                 "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_CONFIG",
                 "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"):
        if os.environ.get(name):
            fail(f"{name} is not supported; no changes made")

    try:
        root = metadata_preflight()
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        fail(f"cannot verify Git metadata: {error}; no changes made")
    os.chdir(root)
    os.environ.pop("GIT_DIR", None)
    for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
        value = os.environ.get(name)
        if value:
            path = os.path.abspath(value)
            link_path = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
            for path in (link_path, os.path.realpath(path)):
                if os.path.commonpath((os.getcwd(), path)) == os.getcwd():
                    fail(f"{name} inside the worktree is not supported; no changes made")
    try:
        config_preflight(root)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        fail(f"cannot verify Git config: {error}; no changes made")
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
