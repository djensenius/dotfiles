"""Native config minima; set MERMAID_MISE_OLD and MERMAID_MISE_SUPPORTED."""

import hashlib
import importlib.util
import os
from pathlib import Path
import platform
import shutil
import subprocess
import unittest


REPOSITORY = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "validation", Path(__file__).with_name("mermaid-validation.py")
)
validation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validation)
PRODUCTION = (REPOSITORY / "mise/config.toml").read_text()
TEST_CONFIG = (REPOSITORY / "mise/config-test.toml").read_text()
SCOPED = validation.scoped_config(PRODUCTION, TEST_CONFIG)
DIGESTS = {
    ("Linux", "x86_64"): (
        "71eb4f1b66b8bd69eb44cedcf0b22205859ea1ae2b2f557e48b35656079a94a9",
        "e73c31d180fce11e0852f354f112b1b0d7412f666d725fe3fbb39d1dfb147676",
    ),
    ("Darwin", "arm64"): (
        "0eee88353f31cf6f598084eb5fcd81191ae40e0a918ca449c45041d50ab81fcc",
        "ea7a9f1d75156348bfd334c784c9a6e5c29f9e9edf4567555d552ce3d48a571d",
    ),
}


class MermaidMiseVersionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binaries = [
            Path(os.environ[name]).resolve()
            for name in ("MERMAID_MISE_OLD", "MERMAID_MISE_SUPPORTED")
        ]
        digests = DIGESTS[(platform.system(), platform.machine())]
        for binary, digest, version in zip(cls.binaries, digests, ("2026.11.0", "2026.11.15")):
            if hashlib.sha256(binary.read_bytes()).hexdigest() != digest:
                raise ValueError("Native tests require checksum-verified official mise binaries")
            result = subprocess.run([str(binary), "--version"], text=True, capture_output=True)
            if result.returncode or not result.stdout.startswith(version + " "):
                raise ValueError("Unexpected native mise fixture version")

    def setUp(self):
        self.directory = Path(f".mermaid-version-test-{os.getpid()}-{self._testMethodName}").resolve()
        self.directory.mkdir()
        self.home = self.directory / "home"
        self.project = self.directory / "project"
        self.bin = self.directory / "bin"
        for folder in (self.home / ".config/mise", self.project, self.bin,
                       self.directory / "scratch", self.directory / "system"):
            folder.mkdir(parents=True)
        self.config = self.home / ".config/mise/config.toml"
        self.config.write_text(SCOPED)
        (self.directory / "system.toml").write_text("")
        (self.project / ".env").write_text("")
        self.log = self.directory / "commands.log"
        self.log.write_text("")
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "TMPDIR": str(self.directory / "scratch"),
            "MISE_CONFIG_DIR": str(self.home / ".config/mise"),
            "MISE_GLOBAL_CONFIG_FILE": str(self.config),
            "MISE_SYSTEM_CONFIG_FILE": str(self.directory / "system.toml"),
            "MISE_SYSTEM_CONFIG_DIR": str(self.directory / "system"),
            "MISE_OVERRIDE_CONFIG_FILENAMES": "native-probe-only.toml",
            "MISE_TRUSTED_CONFIG_PATHS": str(self.directory),
            "MISE_DATA_DIR": str(self.directory / "data"),
            "MISE_CACHE_DIR": str(self.directory / "cache"),
            "MISE_STATE_DIR": str(self.directory / "state"),
            "MISE_OFFLINE": "true",
            "MISE_AUTO_INSTALL": "false",
            "FAKE_LOG": str(self.log),
            "REAL_MISE": str(self.binaries[1]),
            "INSTALL_MAC_HOMEBREW_PREFIXES": str(self.directory / "no-homebrew"),
        }
        self.source_hashes = self.source_snapshot()
        # Only installation/trust actions are mocked; config loads use real mise.
        self.write_mock("mise", """case "${1:-}" in
    config|--version) exec "$REAL_MISE" "$@" ;;
    install) "$REAL_MISE" config ls >/dev/null ;;
esac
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
        os_release.write_text('ID=debian\nPRETTY_NAME="Native Version Test"\n')
        self.env["INSTALL_LINUX_OS_RELEASE"] = str(os_release)

    def tearDown(self):
        try:
            self.assertEqual(self.source_snapshot(), self.source_hashes)
        finally:
            shutil.rmtree(self.directory)

    def source_snapshot(self):
        return [(REPOSITORY / file).read_bytes()
                for file in ("mise/config.toml", "mise/config-test.toml")]

    def config_snapshot(self):
        return {str(file.relative_to(self.directory)): file.read_bytes()
                for file in self.directory.rglob("*.toml")}

    def write_mock(self, name, script):
        destination = self.bin / name
        destination.write_text("#!/usr/bin/env bash\nset -eu\n" + script)
        destination.chmod(0o755)

    def run_command(self, *command, old=False, env=None):
        environment = self.env.copy()
        environment["REAL_MISE"] = str(self.binaries[0 if old else 1])
        environment.update(env or {})
        return subprocess.run(
            command, env=environment, text=True, capture_output=True, cwd=self.project
        )

    def native(self, *arguments, old=False, env=None):
        before = self.config_snapshot()
        result = self.run_command(
            str(self.binaries[0 if old else 1]), *arguments, old=old, env=env
        )
        self.assertEqual(self.config_snapshot(), before)
        self.assertFalse((self.directory / "data/installs").exists())
        return result

    def require_native_failure(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("mise version 2026.11.15 is required", result.stderr)
        self.assertIn("using 2026.11.0", result.stderr)

    def test_old_direct_loads_fail_for_production_test_and_extracted_configs(self):
        for body in (PRODUCTION, TEST_CONFIG, SCOPED):
            with self.subTest(config=body):
                self.config.write_text(body)
                self.require_native_failure(self.native("config", "ls", old=True))

    def test_old_automatic_missing_command_fails_before_provisioning(self):
        self.require_native_failure(self.native("hook-not-found", "mmdc", old=True))

    def test_supported_release_loads_production_test_and_extracted_configs(self):
        for body in (PRODUCTION, TEST_CONFIG, SCOPED):
            with self.subTest(config=body):
                self.config.write_text(body)
                result = self.native("config", "ls")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_local_overrides_cannot_escape_inherited_global_minimum(self):
        (self.project / "native-probe-only.toml").write_text('[tools]\nnode = "26.14.0"\n')
        self.require_native_failure(self.native("ls", "node", "--current", old=True))
        result = self.native("ls", "node", "--current")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("26.14.0", result.stdout)

    def test_separate_user_config_still_works_with_old_mise(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        result = self.native("ls", "node", "--current", old=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_manual_context_selects_pinned_config_not_user_or_project_overrides(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        (self.home / "mise.toml").write_text(
            '[tools]\n"npm:@mermaid-js/mermaid-cli" = "latest"\n'
        )
        context = {
            "MISE_CONFIG_DIR": str(REPOSITORY / "mise"),
            "MISE_GLOBAL_CONFIG_FILE": str(REPOSITORY / "mise/config.toml"),
            "MISE_OVERRIDE_CONFIG_FILENAMES": "mermaid-manual-only.toml",
        }
        self.require_native_failure(
            self.native("-C", str(self.home), "config", "ls", old=True, env=context)
        )
        result = self.native("-C", str(self.home), "ls", validation.TOOL,
                             "--current", "--no-header", env=context)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("11.15.0", result.stdout)

    def test_linux_rejects_incompatible_adoption_before_replacing_user_config(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        before = self.config_snapshot()
        result = self.run_command(
            "bash", str(REPOSITORY / "linux/install.sh"), "--skip-packages",
            "--skip-links", "--force", "--yes", old=True
        )
        self.require_native_failure(result)
        self.assertEqual(self.config_snapshot(), before)
        self.assertFalse((self.home / ".config/mise").is_symlink())
        self.assertEqual(self.log.read_text(), "")

    def test_linux_skip_tools_preserves_separate_config_on_old_mise(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        before = self.config_snapshot()
        result = self.run_command(
            "bash", str(REPOSITORY / "linux/install.sh"), "--skip-packages",
            "--skip-links", "--skip-mise-tools", "--yes", old=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.config_snapshot(), before)
        self.assertEqual(self.log.read_text(), "")

    def test_supported_linux_adoption_loads_managed_config_without_upgrade(self):
        result = self.run_command(
            "bash", str(REPOSITORY / "linux/install.sh"), "--skip-packages",
            "--skip-links", "--force", "--yes"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.home / ".config/mise").resolve(), REPOSITORY / "mise")
        self.assertIn(f"install -C {self.home}", self.log.read_text())
        self.assertNotIn("self-update", self.log.read_text())

    def test_mac_rejects_adoption_before_any_user_configuration_changes(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        manifest = self.directory / "links.txt"
        manifest.write_text("mise ~/.config/mise\n")
        before = {str(file.relative_to(self.home)): file.read_bytes()
                  for file in self.home.rglob("*") if file.is_file()}
        result = self.run_command(
            "bash", str(REPOSITORY / "mac/install.sh"), "--only", "links", old=True,
            env={"FAKE_OS": "Darwin", "INSTALL_MAC_LINKS_FILE": str(manifest)}
        )
        self.require_native_failure(result)
        after = {str(file.relative_to(self.home)): file.read_bytes()
                 for file in self.home.rglob("*") if file.is_file()}
        self.assertEqual(after, before)
        self.assertFalse((self.home / ".config/mise").is_symlink())
        self.assertEqual(self.log.read_text(), "")

    def test_mac_only_mise_keeps_separate_old_user_config_usable(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        before = self.config_snapshot()
        result = self.run_command(
            "bash", str(REPOSITORY / "mac/install.sh"), "--only", "mise", old=True,
            env={"FAKE_OS": "Darwin"}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.config_snapshot(), before)
        self.assertIn(f"install -C {self.home}", self.log.read_text())
        self.assertNotIn("self-update", self.log.read_text())

    def test_supported_mac_adopts_managed_config(self):
        manifest = self.directory / "links.txt"
        manifest.write_text("mise ~/.config/mise\n")
        result = self.run_command(
            "bash", str(REPOSITORY / "mac/install.sh"), "--only", "links",
            env={"FAKE_OS": "Darwin", "INSTALL_MAC_LINKS_FILE": str(manifest)}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.home / ".config/mise").resolve(), REPOSITORY / "mise")


if __name__ == "__main__":
    unittest.main()
