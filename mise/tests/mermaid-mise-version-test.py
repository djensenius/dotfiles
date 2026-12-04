"""Native config minima; set MERMAID_MISE_OLD and MERMAID_MISE_SUPPORTED."""

import hashlib
import importlib.util
import json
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
            # The parent's -B does not reach child /usr/bin/python3. Apple's
            # interpreter otherwise writes framework bytecode into isolated HOME.
            "PYTHONDONTWRITEBYTECODE": "1",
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
            "FAKE_SELECTION": str(self.directory / "selection.json"),
            "REAL_MISE": str(self.binaries[1]),
            "INSTALL_MAC_HOMEBREW_PREFIXES": str(self.directory / "no-homebrew"),
        }
        self.source_hashes = self.source_snapshot()
        # Only installation/trust actions are mocked; config loads use real mise.
        self.write_mock("mise", """case "${1:-}" in
    config|--version) exec "$REAL_MISE" "$@" ;;
    install)
        "$REAL_MISE" config ls >/dev/null
        if [ "${2:-}" = npm:@mermaid-js/mermaid-cli ]; then
            "$REAL_MISE" config ls --json >"$FAKE_SELECTION"
            "$REAL_MISE" config get --global 'tools."npm:@mermaid-js/mermaid-cli"' >>"$FAKE_LOG"
        fi ;;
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

    def managed(self, *operations, old=False, env=None, candidate=None):
        before = self.config_snapshot()
        result = self.run_command(
            "bash", str(REPOSITORY / "mise/check-config.sh"),
            str(candidate or REPOSITORY / "mise/config.toml"), "mise", *operations,
            old=old, env=env
        )
        self.assertEqual(self.config_snapshot(), before)
        self.assertFalse((self.directory / "data/installs").exists())
        return result

    def require_native_failure(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("mise version 2026.11.15 is required", result.stderr)
        self.assertIn("using 2026.11.0", result.stderr)

    def test_child_python_cannot_populate_user_home_bytecode_cache(self):
        (self.project / "fresh_module.py").write_text("value = 42\n")
        cache = self.home / "Library/Caches/com.apple.python"
        before = {str(file.relative_to(self.home)): file.read_bytes()
                  for file in self.home.rglob("*") if file.is_file()}
        result = self.run_command(
            "python3", "-c",
            "import sys; import fresh_module; "
            "assert sys.dont_write_bytecode; assert fresh_module.value == 42",
            env={"PYTHONPYCACHEPREFIX": str(cache)}
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(cache.exists())
        after = {str(file.relative_to(self.home)): file.read_bytes()
                 for file in self.home.rglob("*") if file.is_file()}
        self.assertEqual(after, before)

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

    def test_manual_operations_isolate_ignore_and_all_alternate_selectors(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        candidate = self.directory / 'selected config "quoted"/config.toml'
        candidate.parent.mkdir()
        candidate.write_text(SCOPED)
        shadow = (
            '[tools]\n"npm:@mermaid-js/mermaid-cli" = "latest"\n'
        )
        for name in ("mise.toml", "shadow.toml", "mise.shadow.toml"):
            (self.project / name).write_text(shadow)
        (self.project / "shadow.versions").write_text("mermaid-cli latest\n")
        (candidate.parent / "miserc.toml").write_text(
            f"ignored_config_paths = [{json.dumps(str(candidate.parent))}]\n"
            'env = ["shadow"]\nauto_env = true\nenv_conf_d = true\n'
            'override_config_filenames = ["shadow.toml"]\n'
            'override_tool_versions_filenames = ["shadow.versions"]\n'
        )
        # Authentic old mise silently succeeds when the explicit candidate is hidden.
        invisible = self.native("config", "ls", "--json", old=True, env={
            "MISE_CONFIG_DIR": str(candidate.parent),
            "MISE_GLOBAL_CONFIG_FILE": str(candidate),
            "MISE_IGNORED_CONFIG_PATHS": str(candidate.parent),
        })
        self.assertEqual(invisible.returncode, 0, invisible.stderr)
        self.assertNotIn(str(candidate), [row["path"] for row in json.loads(invisible.stdout)])
        hostile = {
            "MISE_IGNORED_CONFIG_PATHS": str(candidate.parent),
            "MISE_NO_CONFIG": "true",
            "MISE_CONFIG_DIR": str(self.config.parent),
            "MISE_GLOBAL_CONFIG_FILE": str(self.config),
            "MISE_CONFIG_FILE": str(self.config),
            "MISE_GLOBAL_CONFIG_ROOT": str(self.project),
            "MISE_SYSTEM_CONFIG_FILE": str(self.config),
            "MISE_SYSTEM_CONFIG_DIR": str(self.config.parent),
            "MISE_SYSTEM_DIR": str(self.config.parent),
            "MISE_OVERRIDE_CONFIG_FILENAMES": "shadow.toml",
            "MISE_DEFAULT_CONFIG_FILENAME": "shadow.toml",
            "MISE_OVERRIDE_TOOL_VERSIONS_FILENAMES": "shadow.versions",
            "MISE_DEFAULT_TOOL_VERSIONS_FILENAME": "shadow.versions",
            "MISE_USE_TOML": "false",
            "MISE_ENV": "shadow",
            "MISE_AUTO_ENV": "true",
            "MISE_ENV_CONF_D": "true",
            "MISE_CEILING_PATHS": str(candidate.parent),
        }
        for old in (True, False):
            for operation in ("--trust", "--install-mermaid"):
                with self.subTest(operation=operation, old=old):
                    result = self.managed(operation, old=old, env=hostile, candidate=candidate)
                    if old:
                        self.require_native_failure(result)
                        self.assertEqual(self.log.read_text(), "")
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
        selected = json.loads((self.directory / "selection.json").read_text())
        self.assertEqual([row["path"] for row in selected],
                         [str(candidate), str(self.project / ".env")])
        self.assertEqual(selected[1]["tools"], [])
        self.assertIn('version = "11.15.0"', self.log.read_text())
        self.assertIn('node = "24"', self.log.read_text())
        self.assertIn('allow_builds = ["puppeteer"]', self.log.read_text())
        self.assertIn(f"install {validation.TOOL}", self.log.read_text())

    def test_miserc_fallback_ignores_cannot_hide_selected_candidate(self):
        candidate = self.directory / "selected/config.toml"
        candidate.parent.mkdir()
        candidate.write_text(SCOPED)
        (candidate.parent / "miserc.toml").write_text(
            f"ignored_config_paths = [{json.dumps(str(candidate.parent))}]\n"
        )
        self.require_native_failure(self.managed(old=True, candidate=candidate))
        result = self.managed(candidate=candidate)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_persisted_ignore_is_refused_without_unignore_or_operations(self):
        candidate = REPOSITORY / "mise/config.toml"
        context = {"MISE_TRUSTED_CONFIG_PATHS": ""}
        ignored = self.native("trust", "--ignore", str(candidate), env=context)
        self.assertEqual(ignored.returncode, 0, ignored.stderr)
        state = self.directory / "state/ignored-configs"
        before = {file.name: os.readlink(file) for file in state.iterdir()}
        self.assertTrue(before)
        for old in (True, False):
            for operation in ("check", "--trust", "--install-mermaid"):
                with self.subTest(old=old, operation=operation):
                    result = self.managed(operation, old=old, env=context)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("has a persisted ignore", result.stderr)
                    self.assertEqual({file.name: os.readlink(file) for file in state.iterdir()},
                                     before)
                    self.assertEqual(self.log.read_text(), "")

    def test_unexpected_loaded_system_config_blocks_manual_operations(self):
        candidate = self.directory / "selected/config.toml"
        candidate.parent.mkdir()
        candidate.write_text(SCOPED)
        (candidate.parent / ".compatibility-system.toml").write_text(
            '[tools]\n"npm:@mermaid-js/mermaid-cli" = "latest"\n'
        )
        for operation in ("--trust", "--install-mermaid"):
            result = self.managed(operation, candidate=candidate)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("not exclusively loaded", result.stderr)
            self.assertEqual(self.log.read_text(), "")

    def test_persisted_ignore_uses_native_state_directory_fallbacks(self):
        candidate = REPOSITORY / "mise/config.toml"
        cases = (
            {"MISE_STATE_DIR": "", "XDG_STATE_HOME": str(self.directory / "xdg-state")},
            {"MISE_STATE_DIR": "~/refused-state"},
            {"MISE_STATE_DIR": "../relative-state"},
            {"MISE_STATE_DIR": "", "XDG_STATE_HOME": ""},
        )
        for state_environment in cases:
            with self.subTest(environment=state_environment):
                context = {"MISE_TRUSTED_CONFIG_PATHS": "", **state_environment}
                ignored = self.native("trust", "--ignore", str(candidate), env=context)
                self.assertEqual(ignored.returncode, 0, ignored.stderr)
                result = self.managed("--install-mermaid", env=context)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("has a persisted ignore", result.stderr)
                self.assertEqual(self.log.read_text(), "")

    def test_exact_options_are_type_checked_without_order_dependency(self):
        candidate = self.directory / "selected.toml"
        options = 'version = "11.15.0", node = "24", allow_builds = ["puppeteer"]'
        reordered = 'allow_builds = ["puppeteer"], node = "24", version = "11.15.0"'
        for valid in (reordered, options.replace('"', "'")):
            candidate.write_text(SCOPED.replace(options, valid))
            result = self.managed(candidate=candidate)
            self.assertEqual(result.returncode, 0, result.stderr)
        for invalid in (
            options.replace('"11.15.0"', '"latest"'),
            options.replace('node = "24"', 'node = 24'),
            options.replace('node = "24"', 'node = "26"'),
            options.replace('["puppeteer"]', '["*"]'),
            options + ', trust_policy_exclude = ["*"]',
        ):
            with self.subTest(options=invalid):
                candidate.write_text(SCOPED.replace(options, invalid))
                result = self.managed("--install-mermaid", candidate=candidate)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.log.read_text(), "")

    def test_linux_rejects_incompatible_adoption_before_replacing_user_config(self):
        self.config.write_text('[tools]\nnode = "26.14.0"\n')
        before = self.config_snapshot()
        result = self.run_command(
            "bash", str(REPOSITORY / "linux/install.sh"), "--skip-packages",
            "--skip-links", "--force", "--yes", old=True,
            env={"MISE_IGNORED_CONFIG_PATHS": str(REPOSITORY)}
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
            env={"FAKE_OS": "Darwin", "INSTALL_MAC_LINKS_FILE": str(manifest),
                 "MISE_IGNORED_CONFIG_PATHS": str(REPOSITORY)}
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
