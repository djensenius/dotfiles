#!/usr/bin/env python3
"""Offline static and shell-recipe tests for the OpenCode 2.6.7 personal workstation guide.

Static checks compare the example JSON and docs against expected values transcribed
manually from tagged OpenCode v2.6.7 source (`e78283a2217c8c7501c5b45a4687ab1781f8e8c2`).
They do NOT load upstream source, run upstream JSON Schema validation, or evaluate the
native OpenCode runtime.

Functional recipe checks extract the setup and launch bash blocks from README.md and run
them in temporary HOME/repo directories with a fake `opencode` stub on PATH. They never
invoke real `opencode`, `brew`, interactive OAuth/login, or live network diagnostics.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXAMPLE_PATH = ROOT / "workstation.example.json"
README_PATH = ROOT / "README.md"

PROVIDER_ID = "aperture-personal-anthropic"
V1_FORBIDDEN_ROOT_KEYS = {
    "provider",
    "enabled_providers",
    "disabled_providers",
    "permission",
    "plugin",
    "snapshot",
}
ALLOWED_TOP_LEVEL_KEYS = {
    "$schema",
    "model",
    "automations",
    "share",
    "warming",
    "update",
    "permissions",
    "policies",
    "providers",
}
SECRET_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|Bearer\s+\S+)"
)
LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def extract_bash_block_under_heading(readme: str, heading: str) -> str:
    """Return the first fenced bash block immediately beneath an exact Markdown heading."""
    pattern = re.compile(
        rf"^{re.escape(heading)}\n+(?:(?!^#).*\n)*?```bash\n([\s\S]*?)\n```",
        re.MULTILINE,
    )
    matches = pattern.findall(readme)
    if len(matches) != 1:
        raise AssertionError(f"Expected exactly 1 bash block under {heading!r}, found {len(matches)}")
    return matches[0]


class WorkstationExampleStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_example = EXAMPLE_PATH.read_text(encoding="utf-8")
        cls.example = json.loads(cls.raw_example)
        cls.readme = README_PATH.read_text(encoding="utf-8")

    def test_example_outside_autodiscovery_and_allowed_top_level_keys(self) -> None:
        self.assertNotIn(EXAMPLE_PATH.name, {"opencode.json", "opencode.jsonc"})
        self.assertNotIn(".opencode", EXAMPLE_PATH.parts)
        self.assertEqual(set(self.example.keys()), ALLOWED_TOP_LEVEL_KEYS)
        self.assertTrue(V1_FORBIDDEN_ROOT_KEYS.isdisjoint(self.example.keys()))
        self.assertEqual(self.example["$schema"], "https://opencode.ai/config.json")
        self.assertEqual(self.example["model"], f"{PROVIDER_ID}/claude-sonnet-5.6")

    def test_personal_aperture_provider_and_sonnet_metadata(self) -> None:
        providers = self.example["providers"]
        self.assertEqual(list(providers.keys()), [PROVIDER_ID])
        self.assertNotIn("aperture-anthropic", providers)
        self.assertNotIn("github-copilot", providers)

        aperture = providers[PROVIDER_ID]
        self.assertEqual(
            set(aperture.keys()),
            {"name", "package", "settings", "models"},
        )
        self.assertEqual(
            aperture["package"],
            "@opencode/ai/providers/anthropic-compatible",
        )
        self.assertEqual(
            aperture["settings"],
            {"baseURL": "http://ai/v1", "apiKey": "not-required"},
        )

        models = aperture["models"]
        self.assertEqual(list(models.keys()), ["claude-sonnet-5.6"])
        sonnet = models["claude-sonnet-5.6"]
        self.assertEqual(
            sonnet,
            {
                "modelID": "anthropic/claude-sonnet-5.6",
                "name": "Claude Sonnet 5.6",
                "type": "chat",
                "capabilities": {
                    "tools": True,
                    "reasoning": {"supported": True},
                },
                "limit": {
                    "context": 1_000_000,
                    "output": 128_000,
                },
            },
        )
        self.assertNotIn("cost", sonnet)
        self.assertNotIn("settings", sonnet)
        for model in models.values():
            self.assertNotEqual(model.get("type"), "decision")

    def test_permissions_policy_order_and_conservative_flags(self) -> None:
        self.assertIs(self.example["automations"], False)
        self.assertEqual(self.example["share"], "disabled")
        self.assertIs(self.example["warming"], False)
        self.assertEqual(self.example["update"], "notify")

        permissions = self.example["permissions"]
        self.assertEqual(
            permissions,
            [
                {"action": "external_directory", "resource": "*", "effect": "ask"},
                {"action": "classify", "resource": "*", "effect": "deny"},
            ],
        )
        self.assertTrue(all(rule["effect"] != "allow" for rule in permissions))

        policies = self.example["policies"]
        provider_policies = [p for p in policies if p["action"] == "provider.use"]
        self.assertEqual(
            provider_policies,
            [
                {"action": "provider.use", "resource": "*", "effect": "deny"},
                {
                    "action": "provider.use",
                    "resource": PROVIDER_ID,
                    "effect": "allow",
                },
                {
                    "action": "provider.use",
                    "resource": "github-copilot",
                    "effect": "allow",
                },
            ],
        )
        self.assertIn(
            {"action": "experimental.server.pair", "resource": "*", "effect": "deny"},
            policies,
        )
        # Ineffective v2.6.7 `tool.use` classify:* deny must not be present.
        self.assertFalse(
            any(p["action"] == "tool.use" and "classify" in p["resource"] for p in policies)
        )
        forbidden_actions = {"experimental.tool.auto", "experimental.permission.save"}
        self.assertTrue(all(p["action"] not in forbidden_actions for p in policies))

    def test_no_credentials_or_corporate_sandbox_endpoint_in_example(self) -> None:
        self.assertIsNone(SECRET_PATTERN.search(self.raw_example))
        self.assertIsNone(SECRET_PATTERN.search(self.readme))
        self.assertNotIn("ai.corp.ts.net", self.raw_example)
        self.assertNotIn("qwen3.8-max", self.raw_example)
        self.assertNotIn("GITHUB_TOKEN", self.raw_example)

    def test_readme_relative_links_and_concise_length(self) -> None:
        lines = self.readme.splitlines()
        self.assertGreaterEqual(len(lines), 120)
        self.assertLessEqual(len(lines), 260)

        rel_links = []
        for target in LINK_PATTERN.findall(self.readme):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            rel_path = (ROOT / target.split("#", 1)[0]).resolve()
            self.assertTrue(rel_path.exists(), f"Broken relative link: {target}")
            rel_path.relative_to(ROOT.parent.parent)
            rel_links.append(target)
        self.assertIn("./workstation.example.json", rel_links)
        self.assertIn("./workstation.test.py", rel_links)

    def test_readme_documents_required_boundaries(self) -> None:
        required_fragments = [
            "2.6.7",
            "anomalyco/tap/opencode-v2",
            "https://raw.githubusercontent.com/anomalyco/homebrew-tap/master/opencode-v2.rb",
            "conflicts_with",
            "2.5.1",
            "XDG_CONFIG_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
            "XDG_CACHE_HOME",
            "TMPDIR",
            "os.tmpdir()/opencode",
            "OPENCODE_CONFIG_DIR",
            "-u OPENCODE_FLAGS -u COPILOT_GITHUB_TOKEN",
            "cmp -s",
            "deliberate personal edits",
            "Profile-path symlink guards",
            "$HOME/.local",
            "without walking OS symlink ancestors above `$HOME`",
            "--standalone",
            "per-process local backend",
            "$HOME/.opencode",
            "No OS, DLP, or ZDR isolation",
            PROVIDER_ID,
            "http://ai/v1",
            "earlier-loaded policy wins",
            "system or MDM policy",
            "PermissionPolicy.isActionDenied",
            "GitHub Copilot can advertise decision models",
            "source-backed from v2.6.7, not empirically qualified",
            "arbitrary API, plugin, or shell classifications impossible",
            "#595",
            "tailscale switch --list",
            "dscacheutil -q host -a name ai",
            "getent hosts ai",
            "curl -sS -o /dev/null -w '%{http_code} %{remote_ip}\\n' http://ai/v1/models",
            "independently known personal gateway",
            "proxy's IP",
            "bare `ai` may resolve to a corporate gateway",
            "no authentication, TLS, retention, or ZDR guarantee",
            "ai.corp.ts.net",
            "/connect",
            "GitHub Copilot",
            "/models",
            "device OAuth",
            "V1 plugin implementations",
            "/goal <objective> | pause | resume | clear",
            "50 rounds",
            "3 consecutive stalls",
            "30 minutes",
            "no dollar or token cap",
            "expected values transcribed manually from tagged OpenCode v2.6.7 source",
            "does not load upstream source",
        ]
        normalized_readme = re.sub(r"\s+", " ", self.readme.replace("**", ""))
        for fragment in required_fragments:
            normalized_fragment = re.sub(r"\s+", " ", fragment)
            self.assertIn(
                normalized_fragment,
                normalized_readme,
                f"Missing documented boundary: {normalized_fragment}",
            )


class WorkstationRecipeFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.readme = README_PATH.read_text(encoding="utf-8")
        cls.setup_block = extract_bash_block_under_heading(cls.readme, "### One-time profile setup")
        cls.launch_block = extract_bash_block_under_heading(cls.readme, "### Launch isolated session")
        cls.bash = shutil.which("bash", path="/bin:/usr/bin") or shutil.which("bash")
        if not cls.bash:
            raise unittest.SkipTest("bash executable not available")

    def _make_sandbox(self) -> tuple[tempfile.TemporaryDirectory[str], dict[str, Path]]:
        tmp = tempfile.TemporaryDirectory(prefix="opencode-recipe-test-")
        base = Path(tmp.name)
        home = base / "home"
        repo = base / "repo"
        cwd = base / "unrelated-cwd"
        fake_bin = base / "bin"
        for path in (home, repo / "ai-tools" / "opencode", cwd, fake_bin):
            path.mkdir(parents=True)

        starter = repo / "ai-tools" / "opencode" / "workstation.example.json"
        shutil.copyfile(EXAMPLE_PATH, starter)

        call_log = base / "opencode-calls.jsonl"
        fake_opencode = fake_bin / "opencode"
        fake_opencode.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            f"log_path = {str(call_log)!r}\n"
            "keys = [\n"
            "    'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME',\n"
            "    'XDG_CACHE_HOME', 'TMPDIR', 'OPENCODE_CONFIG',\n"
            "    'OPENCODE_CONFIG_DIR', 'OPENCODE_CONFIG_CONTENT',\n"
            "    'OPENCODE_FLAGS', 'COPILOT_GITHUB_TOKEN',\n"
            "]\n"
            "record = {\n"
            "    'argv': sys.argv[1:],\n"
            "    'env': {k: os.environ[k] for k in keys if k in os.environ},\n"
            "}\n"
            "with open(log_path, 'a', encoding='utf-8') as handle:\n"
            "    handle.write(json.dumps(record) + '\\n')\n",
            encoding="utf-8",
        )
        fake_opencode.chmod(0o700)

        paths = {
            "base": base,
            "home": home,
            "repo": repo,
            "starter": starter,
            "cwd": cwd,
            "bin": fake_bin,
            "call_log": call_log,
            "personal_root": home / ".local" / "opencode-personal",
            "config": home / ".local" / "opencode-personal" / "config" / "opencode" / "opencode.json",
        }
        return tmp, paths

    def _run_block(
        self,
        block: str,
        paths: dict[str, Path],
        *,
        extra_env: dict[str, str | None] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {
            "HOME": str(paths["home"]),
            "PATH": f"{paths['bin']}:/usr/bin:/bin",
            "DOTFILES_DIR": str(paths["repo"]),
        }
        if extra_env:
            for key, value in extra_env.items():
                if value is None:
                    env.pop(key, None)
                else:
                    env[key] = value
        return subprocess.run(
            [self.bash, "-c", block],
            cwd=paths["cwd"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _read_calls(self, call_log: Path) -> list[dict[str, object]]:
        if not call_log.exists():
            return []
        return [json.loads(line) for line in call_log.read_text(encoding="utf-8").splitlines() if line]

    def test_setup_creates_private_profile_from_unrelated_cwd(self) -> None:
        tmp, paths = self._make_sandbox()
        self.addCleanup(tmp.cleanup)

        result = self._run_block(self.setup_block, paths)
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(self._read_calls(paths["call_log"]), [])

        root = paths["personal_root"]
        for rel in ("", "config", "config/opencode", "data", "state", "cache", "tmp"):
            target = root / rel if rel else root
            self.assertTrue(target.is_dir() and not target.is_symlink(), f"Expected real dir: {target}")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700, f"Expected 0700 on {target}")

        cfg = paths["config"]
        self.assertTrue(cfg.is_file() and not cfg.is_symlink())
        self.assertEqual(stat.S_IMODE(cfg.stat().st_mode), 0o600)
        self.assertEqual(cfg.read_bytes(), EXAMPLE_PATH.read_bytes())

    def test_setup_refuses_bad_source_existing_dangling_symlink_and_preserves_caller_shell(self) -> None:
        cases = (
            "relative_dotfiles_dir",
            "unset_dotfiles_dir",
            "missing_source",
            "symlink_source",
            "existing_root",
            "dangling_symlink_root",
            "truncated_copy_failure",
            "silent_truncation_caught_by_cmp",
        )
        for case in cases:
            with self.subTest(case=case):
                tmp, paths = self._make_sandbox()
                self.addCleanup(tmp.cleanup)
                extra_env: dict[str, str | None] = {}
                sentinel: Path | None = None
                dangling_target: Path | None = None

                if case == "relative_dotfiles_dir":
                    extra_env["DOTFILES_DIR"] = "relative/dotfiles"
                elif case == "unset_dotfiles_dir":
                    extra_env["DOTFILES_DIR"] = None
                elif case == "missing_source":
                    paths["starter"].unlink()
                elif case == "symlink_source":
                    real_copy = paths["base"] / "real-example.json"
                    shutil.copyfile(EXAMPLE_PATH, real_copy)
                    paths["starter"].unlink()
                    paths["starter"].symlink_to(real_copy)
                elif case == "existing_root":
                    paths["personal_root"].mkdir(parents=True)
                    sentinel = paths["personal_root"] / "keep.txt"
                    sentinel.write_text("keep-me", encoding="utf-8")
                elif case == "dangling_symlink_root":
                    paths["personal_root"].parent.mkdir(parents=True)
                    dangling_target = paths["base"] / "does-not-exist"
                    paths["personal_root"].symlink_to(dangling_target)
                elif case in {"truncated_copy_failure", "silent_truncation_caught_by_cmp"}:
                    # Use a truncating `install` stub so copy-failure coverage works
                    # reliably even if tests run as root (where chmod 000 is readable).
                    exit_code = 1 if case == "truncated_copy_failure" else 0
                    fake_install = paths["bin"] / "install"
                    fake_install.write_text(
                        f"#!{sys.executable}\n"
                        "import pathlib, sys\n"
                        "dest = pathlib.Path(sys.argv[-1])\n"
                        "dest.write_bytes(b'{\"partial\":')\n"
                        f"sys.exit({exit_code})\n",
                        encoding="utf-8",
                    )
                    fake_install.chmod(0o700)

                result = self._run_block(self.setup_block, paths, extra_env=extra_env)
                self.assertNotEqual(result.returncode, 0, f"Expected failure for {case}")
                self.assertEqual(self._read_calls(paths["call_log"]), [])

                if case in {"relative_dotfiles_dir", "unset_dotfiles_dir", "missing_source", "symlink_source"}:
                    self.assertFalse(paths["personal_root"].exists() or paths["personal_root"].is_symlink())
                elif case == "existing_root":
                    assert sentinel is not None
                    self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep-me")
                    self.assertFalse(paths["config"].exists())
                elif case == "dangling_symlink_root":
                    assert dangling_target is not None
                    self.assertTrue(paths["personal_root"].is_symlink())
                    self.assertFalse(dangling_target.exists())
                elif case in {"truncated_copy_failure", "silent_truncation_caught_by_cmp"}:
                    # Even if launch is attempted against the leftover partial state, it must refuse.
                    launch_after = self._run_block(self.launch_block, paths)
                    self.assertNotEqual(launch_after.returncode, 0)
                    self.assertEqual(self._read_calls(paths["call_log"]), [])

                # Subshell failure must never terminate the caller's interactive shell.
                wrapped = f"{self.setup_block}\necho CALLER_SHELL_ALIVE"
                shell_check = self._run_block(wrapped, paths, extra_env=extra_env)
                self.assertEqual(shell_check.returncode, 0)
                self.assertIn("CALLER_SHELL_ALIVE", shell_check.stdout)
                self.assertEqual(self._read_calls(paths["call_log"]), [])

    def test_launch_uses_expected_roots_tmpdir_args_and_unsets_ambient_vars(self) -> None:
        tmp, paths = self._make_sandbox()
        self.addCleanup(tmp.cleanup)

        setup_res = self._run_block(self.setup_block, paths)
        self.assertEqual(setup_res.returncode, 0, msg=setup_res.stderr)

        ambient = {
            "OPENCODE_CONFIG": "/tmp/ambient-config.json",
            "OPENCODE_CONFIG_DIR": "/tmp/ambient-config-dir",
            "OPENCODE_CONFIG_CONTENT": '{"automations": true}',
            "OPENCODE_FLAGS": "machines",
            "COPILOT_GITHUB_TOKEN": "dummy-sentinel-never-read",
        }
        launch_res = self._run_block(self.launch_block, paths, extra_env=ambient)
        self.assertEqual(launch_res.returncode, 0, msg=launch_res.stderr)

        calls = self._read_calls(paths["call_log"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["argv"], ["--standalone"])

        root = paths["personal_root"]
        self.assertEqual(
            calls[0]["env"],
            {
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_DATA_HOME": str(root / "data"),
                "XDG_STATE_HOME": str(root / "state"),
                "XDG_CACHE_HOME": str(root / "cache"),
                "TMPDIR": str(root / "tmp"),
            },
        )

    def test_launch_refuses_missing_nonregular_partial_or_modified_config_and_never_invokes_cli(self) -> None:
        cases = (
            "missing_config",
            "empty_config",
            "partial_config",
            "modified_config",
            "symlink_config",
            "directory_config",
            "missing_tmp_dir",
            "symlink_tmp_dir",
            "dangling_symlink_root",
            "missing_starter_source",
            "relative_dotfiles_dir",
        )
        for case in cases:
            with self.subTest(case=case):
                tmp, paths = self._make_sandbox()
                self.addCleanup(tmp.cleanup)
                setup_res = self._run_block(self.setup_block, paths)
                self.assertEqual(setup_res.returncode, 0, msg=setup_res.stderr)

                extra_env: dict[str, str | None] = {}
                cfg = paths["config"]
                if case == "missing_config":
                    cfg.unlink()
                elif case == "empty_config":
                    cfg.write_bytes(b"")
                elif case == "partial_config":
                    cfg.write_bytes(EXAMPLE_PATH.read_bytes()[:24])
                elif case == "modified_config":
                    cfg.write_text('{"automations": true}\n', encoding="utf-8")
                elif case == "symlink_config":
                    cfg.unlink()
                    cfg.symlink_to(paths["starter"])
                elif case == "directory_config":
                    cfg.unlink()
                    cfg.mkdir()
                elif case == "missing_tmp_dir":
                    (paths["personal_root"] / "tmp").rmdir()
                elif case == "symlink_tmp_dir":
                    real_tmp = paths["base"] / "other-tmp"
                    real_tmp.mkdir()
                    (paths["personal_root"] / "tmp").rmdir()
                    (paths["personal_root"] / "tmp").symlink_to(real_tmp)
                elif case == "dangling_symlink_root":
                    shutil.rmtree(paths["personal_root"])
                    paths["personal_root"].symlink_to(paths["base"] / "missing-root")
                elif case == "missing_starter_source":
                    paths["starter"].unlink()
                elif case == "relative_dotfiles_dir":
                    extra_env["DOTFILES_DIR"] = "relative/dotfiles"

                res = self._run_block(self.launch_block, paths, extra_env=extra_env)
                self.assertNotEqual(res.returncode, 0, f"Expected launch refusal for {case}")
                self.assertEqual(
                    self._read_calls(paths["call_log"]),
                    [],
                    f"Fake opencode must never be invoked for {case}",
                )

                wrapped = f"{self.launch_block}\necho CALLER_SHELL_ALIVE"
                shell_check = self._run_block(wrapped, paths, extra_env=extra_env)
                self.assertEqual(shell_check.returncode, 0)
                self.assertIn("CALLER_SHELL_ALIVE", shell_check.stdout)
                self.assertEqual(self._read_calls(paths["call_log"]), [])

    def test_setup_refuses_symlinked_or_non_dir_local_parent_and_allows_home_os_ancestor_symlink(self) -> None:
        starter_bytes = EXAMPLE_PATH.read_bytes()
        for case in ("dangling_local_symlink", "populated_local_symlink", "regular_file_local"):
            with self.subTest(case=case):
                tmp, paths = self._make_sandbox()
                self.addCleanup(tmp.cleanup)
                local_dir = paths["home"] / ".local"
                target: Path | None = None
                sentinel: Path | None = None

                if case == "dangling_local_symlink":
                    target = paths["base"] / "missing-local-target"
                    local_dir.symlink_to(target)
                elif case == "populated_local_symlink":
                    target = paths["base"] / "external-local"
                    target.mkdir()
                    sentinel = target / "keep.txt"
                    sentinel.write_text("keep-local", encoding="utf-8")
                    local_dir.symlink_to(target)
                elif case == "regular_file_local":
                    local_dir.write_text("not-a-dir", encoding="utf-8")

                res = self._run_block(self.setup_block, paths)
                self.assertNotEqual(res.returncode, 0, f"Expected setup refusal for {case}")
                self.assertEqual(self._read_calls(paths["call_log"]), [])
                self.assertEqual(paths["starter"].read_bytes(), starter_bytes)

                if case == "dangling_local_symlink":
                    assert target is not None
                    self.assertTrue(local_dir.is_symlink())
                    self.assertFalse(target.exists())
                elif case == "populated_local_symlink":
                    assert target is not None and sentinel is not None
                    self.assertTrue(local_dir.is_symlink())
                    self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep-local")
                    self.assertFalse((target / "opencode-personal").exists())
                elif case == "regular_file_local":
                    self.assertTrue(local_dir.is_file() and not local_dir.is_symlink())
                    self.assertEqual(local_dir.read_text(encoding="utf-8"), "not-a-dir")

                wrapped = f"{self.setup_block}\necho CALLER_SHELL_ALIVE"
                shell_check = self._run_block(wrapped, paths)
                self.assertEqual(shell_check.returncode, 0)
                self.assertIn("CALLER_SHELL_ALIVE", shell_check.stdout)
                self.assertEqual(self._read_calls(paths["call_log"]), [])

        # Positive private control: real $HOME/.local and an OS symlink ancestor above $HOME succeed.
        tmp, paths = self._make_sandbox()
        self.addCleanup(tmp.cleanup)
        real_parent = paths["base"] / "private-parent"
        real_home = real_parent / "home"
        real_local = real_home / ".local"
        real_local.mkdir(parents=True, mode=0o700)
        unrelated = real_local / "unrelated.txt"
        unrelated.write_text("untouched", encoding="utf-8")
        os_ancestor = paths["base"] / "os-ancestor-alias"
        os_ancestor.symlink_to(real_parent)
        aliased_home = os_ancestor / "home"

        setup_res = self._run_block(self.setup_block, paths, extra_env={"HOME": str(aliased_home)})
        self.assertEqual(setup_res.returncode, 0, msg=setup_res.stderr)
        self.assertEqual(self._read_calls(paths["call_log"]), [])
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "untouched")
        self.assertEqual(paths["starter"].read_bytes(), starter_bytes)

        launch_res = self._run_block(self.launch_block, paths, extra_env={"HOME": str(aliased_home)})
        self.assertEqual(launch_res.returncode, 0, msg=launch_res.stderr)
        calls = self._read_calls(paths["call_log"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["argv"], ["--standalone"])
        aliased_root = aliased_home / ".local" / "opencode-personal"
        self.assertEqual(
            calls[0]["env"],
            {
                "XDG_CONFIG_HOME": str(aliased_root / "config"),
                "XDG_DATA_HOME": str(aliased_root / "data"),
                "XDG_STATE_HOME": str(aliased_root / "state"),
                "XDG_CACHE_HOME": str(aliased_root / "cache"),
                "TMPDIR": str(aliased_root / "tmp"),
            },
        )

    def test_launch_refuses_symlinked_local_and_config_parent_with_valid_starter(self) -> None:
        starter_bytes = EXAMPLE_PATH.read_bytes()
        for case in (
            "dangling_local_symlink",
            "populated_local_symlink",
            "dangling_config_symlink",
            "populated_config_symlink",
        ):
            with self.subTest(case=case):
                tmp, paths = self._make_sandbox()
                self.addCleanup(tmp.cleanup)
                setup_res = self._run_block(self.setup_block, paths)
                self.assertEqual(setup_res.returncode, 0, msg=setup_res.stderr)

                local_dir = paths["home"] / ".local"
                config_dir = paths["personal_root"] / "config"
                preserved_cfg: Path | None = None

                if case == "dangling_local_symlink":
                    shutil.rmtree(local_dir)
                    local_dir.symlink_to(paths["base"] / "missing-local")
                elif case == "populated_local_symlink":
                    external_local = paths["base"] / "external-local"
                    shutil.move(str(local_dir), str(external_local))
                    local_dir.symlink_to(external_local)
                    preserved_cfg = external_local / "opencode-personal" / "config" / "opencode" / "opencode.json"
                elif case == "dangling_config_symlink":
                    shutil.rmtree(config_dir)
                    config_dir.symlink_to(paths["base"] / "missing-config")
                elif case == "populated_config_symlink":
                    shared_config = paths["base"] / "shared-config"
                    shutil.move(str(config_dir), str(shared_config))
                    config_dir.symlink_to(shared_config)
                    preserved_cfg = shared_config / "opencode" / "opencode.json"

                res = self._run_block(self.launch_block, paths)
                self.assertNotEqual(res.returncode, 0, f"Expected launch refusal for {case}")
                self.assertEqual(self._read_calls(paths["call_log"]), [])
                self.assertEqual(paths["starter"].read_bytes(), starter_bytes)
                if preserved_cfg is not None:
                    self.assertTrue(preserved_cfg.is_file() and not preserved_cfg.is_symlink())
                    self.assertEqual(preserved_cfg.read_bytes(), starter_bytes)

                wrapped = f"{self.launch_block}\necho CALLER_SHELL_ALIVE"
                shell_check = self._run_block(wrapped, paths)
                self.assertEqual(shell_check.returncode, 0)
                self.assertIn("CALLER_SHELL_ALIVE", shell_check.stdout)
                self.assertEqual(self._read_calls(paths["call_log"]), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
