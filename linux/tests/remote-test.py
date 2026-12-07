#!/usr/bin/env python3
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
REPO = "https://github.com/djensenius/dotfiles.git"


class RemoteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tempdir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tempdir.cleanup)
        cls.fixture = Path(tempdir.name)

    def setUp(self):
        self.case = self.fixture / self._testMethodName
        self.home = self.case / "remote home's space"
        self.bin = self.case / "bin"
        self.home.mkdir(parents=True)
        self.bin.mkdir()
        self.env = os.environ.copy()
        self.env.update(HOME=str(self.case / "operator-home"),
                        REMOTE_HOME=str(self.home), PATH=f"{self.bin}:/usr/bin:/bin",
                        LOG=str(self.case / "log"), SSH_LOG=str(self.case / "ssh-log"))
        self.mock("ssh", """#!/usr/bin/python3
import json, os, subprocess, sys
with open(os.environ["SSH_LOG"], "w") as f:
    json.dump(sys.argv[1:], f)
if os.environ.get("SSH_FAILURE"):
    sys.exit(255)
os.environ["HOME"] = os.environ["REMOTE_HOME"]
if os.environ.get("REMOTE_PATH"):
    os.environ["PATH"] = os.environ["REMOTE_PATH"]
shell = os.environ.get("MOCK_SHELL", "/usr/bin/fish" if os.path.exists("/usr/bin/fish") else "/bin/sh")
sys.exit(subprocess.call([shell, "-c", sys.argv[-1]]))
""")
        self.mock("id", '#!/bin/sh\n[ "$1" = -u ] && echo "${REMOTE_UID:-1000}"\n')
        self.mock("git", """#!/usr/bin/python3
import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ["LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if os.environ.get("GIT_FAIL"):
    sys.exit(1)
if args[0] == "clone":
    if args[1:3] != ["--", "https://github.com/djensenius/dotfiles.git"]:
        sys.exit(2)
    checkout = pathlib.Path(args[3])
    checkout.mkdir()
    (checkout / "setup-local").write_text(
        '#!/bin/bash\\nprintf "local:%s\\\\n" "$*" >>"$LOG"\\nexit "${LOCAL_EXIT:-0}"\\n')
elif args[0] == "-C" and args[2:] == ["rev-parse", "--show-toplevel"]:
    print(os.environ.get("GIT_ROOT", args[1]))
elif args[0] == "-C" and args[2:] == ["remote", "get-url", "origin"]:
    print(os.environ.get("GIT_ORIGIN", "https://github.com/djensenius/dotfiles.git"))
else:
    sys.exit(2)
""")

    def mock(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)

    def run_setup(self, user="", host="example.test", args=(), status=0, stdin=""):
        result = subprocess.run([str(ROOT / "setup-remote"), *args],
                                input=f"{user}\n{host}\n{stdin}", text=True,
                                capture_output=True, env=self.env)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def log(self):
        return (self.case / "log").read_text()

    def test_default_username_clone_and_fish_quoting(self):
        self.run_setup()
        args = json.loads((self.case / "ssh-log").read_text())
        self.assertEqual(args[:5], ["-t", "-l", "ubuntu", "--", "example.test"])
        self.assertIn(REPO, self.log())
        self.assertIn("local:\n", self.log())
        self.assertTrue((self.home / "dotfiles/setup-local").is_file())

    def test_custom_user_aperture_and_existing_checkout(self):
        self.run_setup("alice", "host_alias", ("--aperture",))
        setup = self.home / "dotfiles/setup-local"
        setup.write_text(setup.read_text() + "# user change\n")
        self.run_setup("alice", "host_alias", ("--aperture",))
        args = json.loads((self.case / "ssh-log").read_text())
        self.assertEqual(args[:5], ["-t", "-l", "alice", "--", "host_alias"])
        self.assertEqual(self.log().count('["clone"'), 1)
        self.assertEqual(self.log().count("local:--aperture"), 2)
        self.assertIn("# user change", setup.read_text())

    def test_forwards_only_whitelisted_options(self):
        options = ("--skip-packages", "--skip-mise", "--skip-mise-tools", "--skip-shell", "--force",
                   "--dry-run", "--yes", "--aperture")
        for option in options:
            with self.subTest(option=option):
                self.run_setup(args=(option,))
                self.assertIn(f"local:{option}\n", self.log())
        self.run_setup(args=options)
        self.assertIn("local:" + " ".join(options) + "\n", self.log())
        (self.case / "ssh-log").unlink()
        for option in ("--unknown", "--yes;touch injected", "--skip-packages=1",
                       "--aperture $(touch injected)"):
            with self.subTest(invalid=option):
                self.assertIn("Unknown option", self.run_setup(args=(option,), status=2))
                self.assertFalse((self.case / "ssh-log").exists())

    def test_rejects_unsafe_inputs_without_ssh(self):
        for user, host in [("-oProxyCommand=x", "good"), ("x;touch X", "good"),
                           ("valid", "-oProxyCommand=x"), ("valid", "x;touch X"),
                           ("valid", ""), ("valid", "user@host")]:
            with self.subTest(user=user, host=host):
                self.run_setup(user, host, status=2)
                self.assertFalse((self.case / "ssh-log").exists())

    def test_ssh_failure_propagates(self):
        self.env["SSH_FAILURE"] = "1"
        output = self.run_setup(status=255)
        self.assertIn("Remote SSH or setup failed", output)
        self.assertNotIn("completed successfully", output)

    def test_clone_failure_and_setup_failure(self):
        self.env["GIT_FAIL"] = "1"
        self.assertIn("Remote clone failed", self.run_setup(status=1))
        del self.env["GIT_FAIL"]
        self.env["LOCAL_EXIT"] = "7"
        self.assertIn("Remote setup-local failed", self.run_setup(status=1))
        self.assertNotIn("completed successfully", self.run_setup(status=1))

    def test_rejects_unrelated_or_nested_checkout(self):
        checkout = self.home / "dotfiles"
        checkout.mkdir()
        (checkout / "setup-local").write_text("exit 0\n")
        for key, value, message in [
                ("GIT_FAIL", "1", "not a Git checkout"),
                ("GIT_ROOT", str(self.home), "not the checkout root"),
                ("GIT_ORIGIN", "https://example.com/other.git", "unexpected origin")]:
            with self.subTest(key=key):
                self.env[key] = value
                self.assertIn(message, self.run_setup(status=1))
                del self.env[key]
        self.assertEqual((checkout / "setup-local").read_text(), "exit 0\n")
        self.assertNotIn("local:", self.log())

    def test_rejects_symlink_and_root(self):
        (self.home / "dotfiles").symlink_to(self.case, target_is_directory=True)
        self.assertIn("Unsafe existing checkout", self.run_setup(status=1))
        self.env["REMOTE_UID"] = "0"
        self.assertIn("non-root user", self.run_setup(status=1))

    def test_rejects_invalid_remote_home_and_option(self):
        self.env["MOCK_SHELL"] = "/bin/sh"
        self.env["REMOTE_HOME"] = "relative"
        self.assertIn("Remote HOME must be", self.run_setup(status=1))
        self.env["REMOTE_HOME"] = str(self.case / "missing")
        self.assertIn("Remote HOME must be", self.run_setup(status=1))
        (self.case / "ssh-log").unlink()
        self.assertIn("Unknown option", self.run_setup(args=("--unknown",), status=2))
        self.assertFalse((self.case / "ssh-log").exists())

    def test_missing_git_and_missing_setup(self):
        isolated = self.case / "isolated"
        isolated.mkdir()
        (isolated / "bash").symlink_to("/bin/bash")
        (isolated / "id").symlink_to(self.bin / "id")
        self.env["REMOTE_PATH"] = str(isolated)
        self.assertIn("Git is required", self.run_setup(status=1))
        del self.env["REMOTE_PATH"]
        (self.home / "dotfiles").mkdir()
        self.mock("git", """#!/bin/sh
if [ "$3" = rev-parse ]; then printf '%s\\n' "$2"; else
    printf '%s\\n' 'https://github.com/djensenius/dotfiles.git'
fi
""")
        self.assertIn("setup-local is missing", self.run_setup(status=1))

    def test_installer_receives_remaining_stdin(self):
        self.run_setup()
        setup = self.home / "dotfiles/setup-local"
        setup.write_text('read -r answer\nprintf "answer:%s\\n" "$answer" >>"$LOG"\n')
        self.run_setup(stdin="sudo-input\n")
        self.assertIn("answer:sudo-input", self.log())


if __name__ == "__main__":
    unittest.main(verbosity=2)
