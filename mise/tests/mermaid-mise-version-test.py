"""Mermaid mise prerequisites, using only repository-local mocked installations."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest


REPOSITORY = Path(__file__).resolve().parents[2]
GUARD = REPOSITORY / "mise/require-mermaid-mise.sh"


class MermaidMiseVersionTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(f".mermaid-version-test-{os.getpid()}-{self._testMethodName}").resolve()
        self.directory.mkdir()
        self.bin = self.directory / "bin"
        self.home = self.directory / "home"
        self.bin.mkdir()
        self.home.mkdir()
        self.log = self.directory / "commands.log"
        self.log.write_text("")
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "FAKE_LOG": str(self.log),
            "FAKE_MISE_VERSION": "2026.11.15 linux-x64 (test)",
            "INSTALL_MAC_HOMEBREW_PREFIXES": str(self.directory / "no-homebrew"),
        }
        self.write_mock("mise", """if [ "${1:-}" = --version ]; then
    printf '%s\\n' "$FAKE_MISE_VERSION"
    exit "${FAKE_MISE_EXIT:-0}"
fi
printf '%s\\n' "$*" >>"$FAKE_LOG"
""")
        self.write_mock("id", """if [ "${1:-}" = -u ]; then
    printf '1000\\n'
else
    exec /usr/bin/id "$@"
fi
""")
        self.write_mock("uname", """case "${1:-}" in
    -m) printf 'x86_64\\n' ;;
    *) printf '%s\\n' "${FAKE_OS:-Linux}" ;;
esac
""")
        self.write_mock("sudo", """if [ "${1:-}" = -n ] && [ "${2:-}" = true ]; then
    exit 0
fi
exec "$@"
""")
        os_release = self.directory / "os-release"
        os_release.write_text('ID=debian\nPRETTY_NAME="Version Test"\n')
        self.env["INSTALL_LINUX_OS_RELEASE"] = str(os_release)

    def tearDown(self):
        shutil.rmtree(self.directory)

    def write_mock(self, name, script):
        destination = self.bin / name
        destination.write_text("#!/usr/bin/env bash\nset -eu\n" + script)
        destination.chmod(0o755)

    def run_command(self, *command, version=None):
        env = self.env.copy()
        if version is not None:
            env["FAKE_MISE_VERSION"] = version
        return subprocess.run(
            command, env=env, text=True, capture_output=True, cwd=self.directory
        )

    def test_first_supporting_release_and_newer_versions_pass(self):
        for version in ("2026.11.15", "mise 2026.11.15", "2026.11.16",
                        "2026.12.0 linux-x64 (release)", "2027.1.0"):
            with self.subTest(version=version):
                result = self.run_command("bash", str(GUARD), version=version)
                self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_older_unknown_prerelease_and_failed_version_probes_fail_closed(self):
        for version in ("2026.11.0", "2026.11.14", "mise 2026.11.14",
                        "2026.11.15-dev", "", "unrecognized", "2026.99.1"):
            with self.subTest(version=version):
                result = self.run_command("bash", str(GUARD), version=version)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Mermaid requires mise >=2026.11.15", result.stderr)
        self.env["FAKE_MISE_EXIT"] = "7"
        self.assertNotEqual(self.run_command("bash", str(GUARD)).returncode, 0)
        self.assertEqual(self.log.read_text(), "")

    def test_linux_old_mise_is_rejected_before_link_trust_or_install(self):
        existing = self.home / ".config/mise"
        existing.mkdir(parents=True)
        config = existing / "config.toml"
        config.write_text('[tools]\nnode = "26.14.0"\n')
        result = self.run_command(
            "bash", str(REPOSITORY / "linux/install.sh"),
            "--skip-packages", "--skip-links", "--yes", version="2026.11.0"
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Mermaid requires mise >=2026.11.15", result.stderr)
        self.assertFalse(existing.is_symlink())
        self.assertEqual(config.read_text(), '[tools]\nnode = "26.14.0"\n')
        self.assertEqual(self.log.read_text(), "")

    def test_linux_supported_mise_installs_without_upgrading(self):
        result = self.run_command(
            "bash", str(REPOSITORY / "linux/install.sh"),
            "--skip-packages", "--skip-links", "--yes"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.log.read_text()
        self.assertIn(f"trust {REPOSITORY}/mise/config.toml", commands)
        self.assertIn(f"install -C {self.home}", commands)
        self.assertNotIn("upgrade", commands)
        self.assertNotIn("self-update", commands)

    def test_linux_skipped_tools_do_not_require_new_mise(self):
        result = self.run_command(
            "bash", str(REPOSITORY / "linux/install.sh"),
            "--skip-packages", "--skip-links", "--skip-mise-tools", "--yes",
            version="2026.11.0"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_mac_old_mise_is_rejected_before_trust_install_or_cleanup(self):
        self.env["FAKE_OS"] = "Darwin"
        result = self.run_command(
            "bash", str(REPOSITORY / "mac/install.sh"), "--only", "mise",
            version="2026.11.14"
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Mermaid requires mise >=2026.11.15", result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_mac_supported_mise_installs_without_upgrading(self):
        self.env["FAKE_OS"] = "Darwin"
        result = self.run_command(
            "bash", str(REPOSITORY / "mac/install.sh"), "--only", "mise"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.log.read_text()
        self.assertIn(f"trust {REPOSITORY}/mise/config.toml", commands)
        self.assertIn(f"install -C {self.home}", commands)
        self.assertNotIn("upgrade", commands)
        self.assertNotIn("self-update", commands)

    def test_mac_excluded_mise_section_does_not_require_new_mise(self):
        self.env["FAKE_OS"] = "Darwin"
        result = self.run_command(
            "bash", str(REPOSITORY / "mac/install.sh"),
            "--only", "mise", "--skip", "mise", version="2026.11.0"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.log.read_text(), "")


if __name__ == "__main__":
    unittest.main()
