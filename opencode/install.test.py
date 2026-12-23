#!/usr/bin/env python3
"""Offline stdlib-only tests for opencode/opencode.json and opencode/install.sh.

Uses isolated temporary HOME and source fixture directories only. Never touches
the real user HOME or invokes opencode, brew, git, or any model/network call.
"""

from __future__ import annotations

import hashlib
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
from unittest import mock

OPENCODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = OPENCODE_DIR.parent
CONFIG_PATH = OPENCODE_DIR / "opencode.json"
INSTALLER_PATH = OPENCODE_DIR / "install.sh"
README_PATH = OPENCODE_DIR / "README.md"
ROOT_README_PATH = REPO_ROOT / "README.md"
STARTER_PATH = REPO_ROOT / "ai-tools" / "opencode" / "workstation.example.json"

EXPECTED_CONFIG_SHA = "bd3893fc6258f426be0063c75c67248df6e2c2712d49b8cb13daf202367b7e82"
EXPECTED_STARTER_SHA = "fe316de5f31de8a12847a31fa6582824f5e7050579f03147706c3d4ad1db79eb"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|Bearer\s+\S+)"
)


def load_installer_module() -> dict:
    text = INSTALLER_PATH.read_text(encoding="utf-8")
    marker = "<<'PY'\n"
    start = text.index(marker) + len(marker)
    end = text.rindex("\nPY\n")
    py_src = text[start:end]
    code = compile(py_src, str(INSTALLER_PATH), "exec")
    ns: dict = {"__name__": "opencode_install_embedded"}
    exec(code, ns)
    return ns


def run_installer(
    installer: Path,
    args: list[str],
    *,
    home: str | None,
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "NO_COLOR": "1"}
    if home is not None:
        env["HOME"] = home
    return subprocess.run(
        ["bash", str(installer), *args],
        env=env,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )


class PersonalOpenCodeConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw = CONFIG_PATH.read_bytes()
        cls.text = cls.raw.decode("utf-8")

        def no_dupes(pairs):
            obj = {}
            for k, v in pairs:
                if k in obj:
                    raise AssertionError(f"Duplicate JSON key: {k}")
                obj[k] = v
            return obj

        cls.cfg = json.loads(cls.text, object_pairs_hook=no_dupes)
        cls.readme = README_PATH.read_text(encoding="utf-8")
        cls.root_readme = ROOT_README_PATH.read_text(encoding="utf-8")

    def test_exact_reviewed_sha_and_no_secrets(self) -> None:
        self.assertEqual(hashlib.sha256(self.raw).hexdigest(), EXPECTED_CONFIG_SHA)
        self.assertEqual(hashlib.sha256(STARTER_PATH.read_bytes()).hexdigest(), EXPECTED_STARTER_SHA)
        self.assertIsNone(SECRET_RE.search(self.text))
        self.assertNotIn("ai.corp.ts.net", self.text)

    def test_top_level_defaults_and_safety_flags(self) -> None:
        self.assertEqual(
            set(self.cfg.keys()),
            {
                "$schema",
                "default_agent",
                "model",
                "automations",
                "share",
                "warming",
                "update",
                "permissions",
                "policies",
                "providers",
                "agents",
            },
        )
        self.assertEqual(self.cfg["$schema"], "https://opencode.ai/config.json")
        self.assertEqual(self.cfg["default_agent"], "coordinator")
        self.assertEqual(self.cfg["model"], "aperture-personal-openai/gpt-6.2-sol")
        self.assertIs(self.cfg["automations"], False)
        self.assertEqual(self.cfg["share"], "disabled")
        self.assertIs(self.cfg["warming"], False)
        self.assertEqual(self.cfg["update"], "notify")
        self.assertEqual(
            self.cfg["permissions"],
            [
                {"action": "external_directory", "resource": "*", "effect": "ask"},
                {"action": "classify", "resource": "*", "effect": "deny"},
            ],
        )
        self.assertEqual(
            self.cfg["policies"],
            [
                {"action": "provider.use", "resource": "*", "effect": "deny"},
                {"action": "provider.use", "resource": "aperture-personal-anthropic", "effect": "allow"},
                {"action": "provider.use", "resource": "aperture-personal-openai", "effect": "allow"},
                {"action": "provider.use", "resource": "github-copilot", "effect": "allow"},
                {"action": "experimental.server.pair", "resource": "*", "effect": "deny"},
            ],
        )

    def test_personal_providers_and_six_models(self) -> None:
        providers = self.cfg["providers"]
        self.assertEqual(
            list(providers.keys()),
            ["aperture-personal-anthropic", "aperture-personal-openai"],
        )
        self.assertNotIn("github-copilot", providers)

        anth = providers["aperture-personal-anthropic"]
        self.assertEqual(anth["package"], "@opencode/ai/providers/anthropic-compatible")
        self.assertEqual(anth["settings"], {"baseURL": "http://ai/v1", "apiKey": "not-required"})
        self.assertEqual(list(anth["models"].keys()), ["claude-sonnet-5.6", "claude-opus-5.5"])
        self.assertEqual(anth["models"]["claude-sonnet-5.6"]["modelID"], "anthropic/claude-sonnet-5.6")
        self.assertEqual(anth["models"]["claude-opus-5.5"]["modelID"], "anthropic/claude-opus-5.5")

        oai = providers["aperture-personal-openai"]
        self.assertEqual(oai["package"], "@opencode/ai/providers/openai/responses")
        self.assertEqual(oai["settings"], {"baseURL": "http://ai/v1", "apiKey": "not-required"})
        self.assertEqual(
            list(oai["models"].keys()),
            ["gpt-6.2-sol", "gpt-6-luna", "gpt-6.2-astra", "gemini-4-neon"],
        )
        self.assertEqual(oai["models"]["gpt-6.2-sol"]["modelID"], "openai/gpt-6.2-sol")
        self.assertEqual(oai["models"]["gpt-6-luna"]["modelID"], "openai/gpt-6-luna")
        self.assertEqual(oai["models"]["gpt-6.2-astra"]["modelID"], "openai/gpt-6.2-astra")
        self.assertEqual(oai["models"]["gemini-4-neon"]["modelID"], "google/gemini-4-neon")

        all_refs = {f"{pid}/{mid}" for pid, p in providers.items() for mid in p["models"]}
        self.assertEqual(len(all_refs), 6)
        self.assertIn(self.cfg["model"], all_refs)
        for p in providers.values():
            for m in p["models"].values():
                self.assertEqual(m["type"], "chat")

    def test_seven_native_roles_and_read_only_permissions(self) -> None:
        agents = self.cfg["agents"]
        expected_roles = {
            "coordinator": ("primary", "aperture-personal-openai/gpt-6.2-sol", 24),
            "plan": ("primary", "aperture-personal-openai/gpt-6.2-sol", 16),
            "explore": ("subagent", "aperture-personal-openai/gpt-6-luna", 12),
            "general": ("subagent", "aperture-personal-openai/gemini-4-neon", 20),
            "worker": ("subagent", "aperture-personal-openai/gemini-4-neon", 32),
            "reviewer": ("subagent", "aperture-personal-anthropic/claude-opus-5.5", 16),
            "oracle": ("subagent", "aperture-personal-openai/gpt-6.2-astra", 12),
        }
        self.assertEqual(list(agents.keys()), list(expected_roles.keys()))

        valid_models = {
            f"{pid}/{mid}" for pid, p in self.cfg["providers"].items() for mid in p["models"]
        }
        read_only_roles = {"plan", "explore", "general", "reviewer", "oracle"}

        for role, (mode, model, steps) in expected_roles.items():
            agent = agents[role]
            self.assertEqual(agent["mode"], mode)
            self.assertEqual(agent["model"], model)
            self.assertIn(model, valid_models)
            self.assertEqual(agent["steps"], steps)
            perms = agent["permissions"]
            self.assertEqual(perms[0], {"action": "*", "resource": "*", "effect": "deny"})
            self.assertIn({"action": "read", "resource": "*.env", "effect": "ask"}, perms)
            self.assertIn({"action": "read", "resource": "*.env.*", "effect": "ask"}, perms)
            self.assertIn({"action": "read", "resource": "*.env.example", "effect": "allow"}, perms)

            actions_allowed = {p["action"] for p in perms if p["effect"] == "allow"}
            actions_asked = {p["action"] for p in perms if p["effect"] == "ask"}
            if role in read_only_roles:
                self.assertNotIn("edit", actions_allowed | actions_asked)
                self.assertNotIn("shell", actions_allowed | actions_asked)
                self.assertNotIn("subagent", actions_allowed | actions_asked)
            elif role == "coordinator":
                self.assertIn({"action": "edit", "resource": "*", "effect": "deny"}, perms)
                self.assertIn({"action": "shell", "resource": "*", "effect": "ask"}, perms)
                allowed_subs = {
                    p["resource"]
                    for p in perms
                    if p["action"] == "subagent" and p["effect"] == "allow"
                }
                self.assertEqual(allowed_subs, {"explore", "general", "worker", "reviewer", "oracle"})
            elif role == "worker":
                self.assertIn({"action": "edit", "resource": "*", "effect": "ask"}, perms)
                self.assertIn({"action": "shell", "resource": "*", "effect": "ask"}, perms)
                self.assertNotIn("subagent", actions_allowed | actions_asked)

    def test_docs_links_and_required_warnings(self) -> None:
        self.assertIn("[`opencode/README.md`](opencode/README.md)", self.root_readme)
        for target in LINK_RE.findall(self.readme):
            if target.startswith(("http://", "https://", "#")):
                continue
            resolved = (OPENCODE_DIR / target.split("#", 1)[0]).resolve()
            self.assertTrue(resolved.exists(), f"Broken relative link in opencode/README.md: {target}")
        for phrase in (
            "dirty this Git checkout or replace the symlink",
            "atomic temp-file rename",
            "Project auto-discovery under `opencode/`",
            "stay outside Git",
            "not work, ZDR, or OS/DLP isolation",
            "not automatic in `./install-mac`",
            "./opencode/install.sh --check",
            "./opencode/install.sh --apply",
        ):
            self.assertIn(phrase, self.readme)

    def test_installer_is_bounded_and_compiles(self) -> None:
        lines = INSTALLER_PATH.read_text(encoding="utf-8").splitlines()
        non_blank = [line for line in lines if line.strip()]
        self.assertLessEqual(len(non_blank), 160)
        ns = load_installer_module()
        self.assertIn("run", ns)


class OpenCodeInstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="opencode-inst-test-")).resolve()
        self.addCleanup(self._cleanup)
        self.home = self.tmp / "home"
        self.home.mkdir(mode=0o700)
        self.src_dir = self.tmp / "repo" / "opencode"
        self.src_dir.mkdir(parents=True, mode=0o755)
        self.installer = self.src_dir / "install.sh"
        self.source = self.src_dir / "opencode.json"
        shutil.copy2(INSTALLER_PATH, self.installer)
        shutil.copy2(CONFIG_PATH, self.source)
        self.dest_dir = self.home / ".config" / "opencode"
        self.dest = self.dest_dir / "opencode.json"

    def _cleanup(self) -> None:
        for root, dirs, _files in os.walk(self.tmp):
            os.chmod(root, 0o700)
            for d in dirs:
                p = os.path.join(root, d)
                if not os.path.islink(p):
                    try:
                        os.chmod(p, 0o700)
                    except OSError:
                        pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cli_help_and_invalid_arguments(self) -> None:
        res = run_installer(self.installer, ["--help"], home=str(self.home))
        self.assertEqual(res.returncode, 0)
        self.assertIn("--check", res.stdout)
        for bad in ([], ["--bogus"], ["--check", "--apply"]):
            with self.subTest(args=bad):
                r = run_installer(self.installer, bad, home=str(self.home))
                self.assertEqual(r.returncode, 2)
                self.assertFalse((self.home / ".config").exists())

    def test_check_zero_changes_apply_fresh_and_idempotence(self) -> None:
        chk = run_installer(self.installer, ["--check"], home=str(self.home))
        self.assertEqual(chk.returncode, 0, chk.stderr)
        self.assertIn(f"WOULD_LINK: {self.dest} -> {self.source}", chk.stdout)
        self.assertEqual(list(self.home.iterdir()), [])

        app = run_installer(self.installer, ["--apply"], home=str(self.home))
        self.assertEqual(app.returncode, 0, app.stderr)
        self.assertIn(f"LINKED: {self.dest} -> {self.source}", app.stdout)
        self.assertEqual(stat.S_IMODE((self.home / ".config").lstat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.dest_dir.lstat().st_mode), 0o700)
        self.assertTrue(self.dest.is_symlink())
        self.assertEqual(os.readlink(self.dest), str(self.source))
        self.assertEqual([p.name for p in self.dest_dir.iterdir()], ["opencode.json"])

        chk2 = run_installer(self.installer, ["--check"], home=str(self.home))
        self.assertEqual(chk2.returncode, 0, chk2.stderr)
        self.assertIn(f"LINKED: {self.dest} -> {self.source}", chk2.stdout)

        app2 = run_installer(self.installer, ["--apply"], home=str(self.home))
        self.assertEqual(app2.returncode, 0, app2.stderr)
        self.assertIn(f"LINKED: {self.dest} -> {self.source}", app2.stdout)
        self.assertEqual([p.name for p in self.dest_dir.iterdir()], ["opencode.json"])

    def test_known_regular_file_backup_preserves_bytes_and_metadata(self) -> None:
        cases = [
            ("tracked_config", CONFIG_PATH.read_bytes()),
            ("starter_example", STARTER_PATH.read_bytes()),
        ]
        for label, payload in cases:
            with self.subTest(case=label):
                h = self.tmp / f"home-{label}"
                ddir = h / ".config" / "opencode"
                ddir.mkdir(parents=True, mode=0o700)
                os.chmod(h, 0o700)
                os.chmod(h / ".config", 0o700)
                os.chmod(ddir, 0o700)
                dst = ddir / "opencode.json"
                dst.write_bytes(payload)
                os.chmod(dst, 0o644)
                fixed_ns = 1_700_000_123_000_000_000
                os.utime(dst, ns=(fixed_ns, fixed_ns))

                chk = run_installer(self.installer, ["--check"], home=str(h))
                self.assertEqual(chk.returncode, 0, chk.stderr)
                self.assertIn("WOULD_LINK:", chk.stdout)
                self.assertIn("would back up known regular file", chk.stdout)
                self.assertFalse(dst.is_symlink())
                self.assertEqual([p.name for p in ddir.iterdir()], ["opencode.json"])

                app = run_installer(self.installer, ["--apply"], home=str(h))
                self.assertEqual(app.returncode, 0, app.stderr)
                self.assertIn("BACKUP:", app.stdout)
                self.assertIn(f"LINKED: {dst} -> {self.source}", app.stdout)
                self.assertTrue(dst.is_symlink())
                self.assertEqual(os.readlink(dst), str(self.source))

                backups = [p for p in ddir.iterdir() if p.name.startswith("opencode.json.bak.")]
                self.assertEqual(len(backups), 1)
                bak = backups[0]
                self.assertEqual(bak.read_bytes(), payload)
                self.assertEqual(stat.S_IMODE(bak.lstat().st_mode), 0o600)
                self.assertEqual(bak.lstat().st_mtime_ns, fixed_ns)
                self.assertFalse(any(p.name.startswith(".opencode.json.tmp.") for p in ddir.iterdir()))

                app_again = run_installer(self.installer, ["--apply"], home=str(h))
                self.assertEqual(app_again.returncode, 0, app_again.stderr)
                backups_after = [p for p in ddir.iterdir() if p.name.startswith("opencode.json.bak.")]
                self.assertEqual(len(backups_after), 1)

    def test_unknown_regular_file_conflict_refused(self) -> None:
        self.dest_dir.mkdir(parents=True, mode=0o700)
        os.chmod(self.home / ".config", 0o700)
        os.chmod(self.dest_dir, 0o700)
        custom = b'{"$schema":"https://opencode.ai/config.json","custom":true}\n'
        self.dest.write_bytes(custom)

        for flag in ("--check", "--apply"):
            res = run_installer(self.installer, [flag], home=str(self.home))
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("CONFLICT:", res.stderr)
            self.assertFalse(self.dest.is_symlink())
            self.assertEqual(self.dest.read_bytes(), custom)
            self.assertEqual([p.name for p in self.dest_dir.iterdir()], ["opencode.json"])

    def test_unknown_symlink_targets_refused(self) -> None:
        other = self.tmp / "other.json"
        other.write_bytes(CONFIG_PATH.read_bytes())
        rel_target = os.path.relpath(self.source, self.dest_dir)
        cases = {
            "other_file": str(other),
            "relative_to_source": rel_target,
            "dangling": str(self.tmp / "missing.json"),
        }
        for name, target in cases.items():
            with self.subTest(case=name):
                h = self.tmp / f"home-sym-{name}"
                ddir = h / ".config" / "opencode"
                ddir.mkdir(parents=True, mode=0o700)
                os.chmod(h, 0o700)
                os.chmod(h / ".config", 0o700)
                os.chmod(ddir, 0o700)
                dst = ddir / "opencode.json"
                dst.symlink_to(target)
                for flag in ("--check", "--apply"):
                    r = run_installer(self.installer, [flag], home=str(h))
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("CONFLICT:", r.stderr)
                    self.assertTrue(dst.is_symlink())
                    self.assertEqual(os.readlink(dst), target)

    def test_non_regular_final_destination_dir_and_fifo_refused(self) -> None:
        for kind in ("directory", "fifo"):
            with self.subTest(kind=kind):
                h = self.tmp / f"home-{kind}"
                ddir = h / ".config" / "opencode"
                ddir.mkdir(parents=True, mode=0o700)
                os.chmod(h, 0o700)
                os.chmod(h / ".config", 0o700)
                os.chmod(ddir, 0o700)
                dst = ddir / "opencode.json"
                if kind == "directory":
                    dst.mkdir(mode=0o700)
                else:
                    os.mkfifo(dst, 0o600)
                for flag in ("--check", "--apply"):
                    r = run_installer(self.installer, [flag], home=str(h))
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("REFUSED:", r.stderr)
                    if kind == "directory":
                        self.assertTrue(dst.is_dir() and not dst.is_symlink())
                    else:
                        self.assertTrue(stat.S_ISFIFO(dst.lstat().st_mode))

    def test_symlinked_parents_and_script_refused(self) -> None:
        # 1. Symlinked HOME
        real_home = self.tmp / "real-home"
        real_home.mkdir(mode=0o700)
        sym_home = self.tmp / "sym-home"
        sym_home.symlink_to(real_home)
        r = run_installer(self.installer, ["--apply"], home=str(sym_home))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(list(real_home.iterdir()), [])

        # 2. Symlinked ~/.config
        h2 = self.tmp / "h-sym-cfg"
        h2.mkdir(mode=0o700)
        real_cfg = self.tmp / "real-cfg"
        real_cfg.mkdir(mode=0o700)
        (h2 / ".config").symlink_to(real_cfg)
        r2 = run_installer(self.installer, ["--apply"], home=str(h2))
        self.assertNotEqual(r2.returncode, 0)
        self.assertEqual(list(real_cfg.iterdir()), [])

        # 3. Symlinked ~/.config/opencode
        h3 = self.tmp / "h-sym-oc"
        (h3 / ".config").mkdir(parents=True, mode=0o700)
        os.chmod(h3, 0o700)
        os.chmod(h3 / ".config", 0o700)
        real_oc = self.tmp / "real-oc"
        real_oc.mkdir(mode=0o700)
        (h3 / ".config" / "opencode").symlink_to(real_oc)
        r3 = run_installer(self.installer, ["--apply"], home=str(h3))
        self.assertNotEqual(r3.returncode, 0)
        self.assertEqual(list(real_oc.iterdir()), [])

        # 4. Symlinked source parent
        sym_repo = self.tmp / "sym-repo"
        sym_repo.symlink_to(self.tmp / "repo")
        r4 = run_installer(sym_repo / "opencode" / "install.sh", ["--check"], home=str(self.home))
        self.assertNotEqual(r4.returncode, 0)

        # 5. Symlinked install.sh itself
        sym_script = self.src_dir / "link-install.sh"
        sym_script.symlink_to(self.installer)
        r5 = run_installer(sym_script, ["--check"], home=str(self.home))
        self.assertNotEqual(r5.returncode, 0)

    def test_mutable_parent_directories_refused(self) -> None:
        for which in (".config", "opencode"):
            for mode in (0o770, 0o777):
                with self.subTest(parent=which, mode=oct(mode)):
                    h = self.tmp / f"home-mut-{which}-{mode:o}"
                    ddir = h / ".config" / "opencode"
                    ddir.mkdir(parents=True, mode=0o700)
                    os.chmod(h, 0o700)
                    os.chmod(h / ".config", 0o700)
                    os.chmod(ddir, 0o700)
                    target = (h / ".config") if which == ".config" else ddir
                    os.chmod(target, mode)
                    r = run_installer(self.installer, ["--apply"], home=str(h))
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("REFUSED:", r.stderr)
                    self.assertFalse((ddir / "opencode.json").exists())

    def test_unsafe_home_components_refused(self) -> None:
        bad_homes = [
            None,
            "",
            "relative/home",
            "/",
            f"{self.home}/../home",
            f"{self.home}/./sub",
            f"{self.home}//",
            f"{self.home}\n",
        ]
        for bad in bad_homes:
            with self.subTest(home=bad):
                r = run_installer(self.installer, ["--check"], home=bad)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("REFUSED:", r.stderr)

    def test_source_dest_identity_protects_self_unlink(self) -> None:
        # Case A: repo opencode dir IS $HOME/.config/opencode
        h_same = self.tmp / "home-same-dir"
        same_dir = h_same / ".config" / "opencode"
        same_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_same, 0o700)
        os.chmod(h_same / ".config", 0o700)
        os.chmod(same_dir, 0o700)
        same_inst = same_dir / "install.sh"
        same_cfg = same_dir / "opencode.json"
        shutil.copy2(INSTALLER_PATH, same_inst)
        shutil.copy2(CONFIG_PATH, same_cfg)
        for flag in ("--check", "--apply"):
            r = run_installer(same_inst, [flag], home=str(h_same))
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(same_cfg.is_file() and not same_cfg.is_symlink())
            self.assertEqual(same_cfg.read_bytes(), CONFIG_PATH.read_bytes())

        # Case B: destination is a hardlink to source
        h_hl = self.tmp / "home-hardlink"
        hl_dir = h_hl / ".config" / "opencode"
        hl_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_hl, 0o700)
        os.chmod(h_hl / ".config", 0o700)
        os.chmod(hl_dir, 0o700)
        os.link(self.source, hl_dir / "opencode.json")
        for flag in ("--check", "--apply"):
            r = run_installer(self.installer, [flag], home=str(h_hl))
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(self.source.is_file() and not self.source.is_symlink())
            self.assertEqual(self.source.read_bytes(), CONFIG_PATH.read_bytes())

    def test_malformed_and_credential_sources_refused(self) -> None:
        base_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

        def make_variant(mutator) -> bytes:
            obj = json.loads(json.dumps(base_cfg))
            mutator(obj)
            return json.dumps(obj).encode("utf-8")

        cases: dict[str, bytes | str] = {
            "invalid_json": b"{not-json",
            "duplicate_keys": b'{"$schema":"https://opencode.ai/config.json","$schema":"https://opencode.ai/config.json"}',
            "missing_providers": make_variant(lambda o: o.pop("providers")),
            "missing_agents": make_variant(lambda o: o.pop("agents")),
            "wrong_schema": make_variant(lambda o: o.__setitem__("$schema", "https://example.com/bad")),
            "auth_token_key": make_variant(
                lambda o: o["providers"]["aperture-personal-openai"]["settings"].__setitem__("authToken", "x")
            ),
            "secret_key": make_variant(lambda o: o.__setitem__("secret", "nope")),
            "non_placeholder_apikey": make_variant(
                lambda o: o["providers"]["aperture-personal-openai"]["settings"].__setitem__("apiKey", "sk-real-key")
            ),
            "misplaced_apikey": make_variant(lambda o: o.__setitem__("apiKey", "not-required")),
            "env_substitution": make_variant(
                lambda o: o["providers"]["aperture-personal-openai"]["settings"].__setitem__(
                    "baseURL", "http://{env:HOST}/v1"
                )
            ),
            "file_substitution": make_variant(
                lambda o: o["providers"]["aperture-personal-openai"]["settings"].__setitem__(
                    "baseURL", "{file:/tmp/url}"
                )
            ),
            "symlink_source": "SYMLINK",
            "dir_source": "DIR",
        }

        for name, spec in cases.items():
            with self.subTest(case=name):
                sdir = self.tmp / f"bad-src-{name}"
                sdir.mkdir(mode=0o755)
                inst = sdir / "install.sh"
                shutil.copy2(INSTALLER_PATH, inst)
                src = sdir / "opencode.json"
                if spec == "SYMLINK":
                    src.symlink_to(self.source)
                elif spec == "DIR":
                    src.mkdir(mode=0o755)
                else:
                    assert isinstance(spec, bytes)
                    src.write_bytes(spec)
                r = run_installer(inst, ["--apply"], home=str(self.home))
                self.assertNotEqual(r.returncode, 0, f"Expected failure for {name}")
                self.assertFalse((self.home / ".config").exists())

    def test_failure_preserves_original_and_backup_with_no_temp_junk(self) -> None:
        # 1. Read-only destination dir prevents partial write on known file
        h_ro = self.tmp / "home-ro"
        ro_dir = h_ro / ".config" / "opencode"
        ro_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_ro, 0o700)
        os.chmod(h_ro / ".config", 0o700)
        ro_dst = ro_dir / "opencode.json"
        ro_dst.write_bytes(CONFIG_PATH.read_bytes())
        os.chmod(ro_dir, 0o500)
        r = run_installer(self.installer, ["--apply"], home=str(h_ro))
        os.chmod(ro_dir, 0o700)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(ro_dst.is_symlink())
        self.assertEqual(ro_dst.read_bytes(), CONFIG_PATH.read_bytes())
        self.assertEqual([p.name for p in ro_dir.iterdir()], ["opencode.json"])

        # 2. Concurrent edit during temp-symlink creation preserves the edit via capture & restore
        ns = load_installer_module()
        h_race = self.tmp / "home-race"
        race_dir = h_race / ".config" / "opencode"
        race_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_race, 0o700)
        os.chmod(h_race / ".config", 0o700)
        os.chmod(race_dir, 0o700)
        race_dst = race_dir / "opencode.json"
        orig_bytes = CONFIG_PATH.read_bytes()
        race_dst.write_bytes(orig_bytes)

        orig_symlink = os.symlink
        modified = b'{"$schema":"https://opencode.ai/config.json","edited":true}\n'

        def symlink_with_concurrent_edit(src, dst, *args, **kwargs):
            orig_symlink(src, dst, *args, **kwargs)
            race_dst.write_bytes(modified)

        with mock.patch.dict(os.environ, {"HOME": str(h_race)}):
            with mock.patch.object(os, "symlink", side_effect=symlink_with_concurrent_edit):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
        self.assertIn("changed during apply", str(ctx.exception))

        self.assertFalse(race_dst.is_symlink())
        self.assertEqual(race_dst.read_bytes(), modified)
        self.assertEqual([p.name for p in race_dir.iterdir()], ["opencode.json"])

        # 3. Simulated os.link publish failure restores original and cleans temp symlink
        h_fail = self.tmp / "home-link-fail"
        fail_dir = h_fail / ".config" / "opencode"
        fail_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_fail, 0o700)
        os.chmod(h_fail / ".config", 0o700)
        os.chmod(fail_dir, 0o700)
        fail_dst = fail_dir / "opencode.json"
        fail_dst.write_bytes(orig_bytes)
        os.chmod(fail_dst, 0o644)

        orig_link = os.link

        def failing_publish(src, dst, *args, **kwargs):
            if Path(src).name.startswith(".opencode.json.tmp."):
                raise OSError("simulated publish failure")
            return orig_link(src, dst, *args, **kwargs)

        with mock.patch.dict(os.environ, {"HOME": str(h_fail)}):
            with mock.patch.object(os, "link", side_effect=failing_publish) as mocked_link:
                with mock.patch.object(os, "supports_follow_symlinks", {mocked_link}):
                    with self.assertRaises(OSError):
                        ns["run"](str(self.src_dir), "install.sh", ["--apply"])

        self.assertFalse(fail_dst.is_symlink())
        self.assertEqual(fail_dst.read_bytes(), orig_bytes)
        self.assertEqual(stat.S_IMODE(fail_dst.lstat().st_mode), 0o644)
        self.assertEqual([p.name for p in fail_dir.iterdir()], ["opencode.json"])

    def test_mutable_or_foreign_source_config_refused(self) -> None:
        for mode in (0o664, 0o666):
            with self.subTest(source_mode=oct(mode)):
                os.chmod(self.source, mode)
                for flag in ("--check", "--apply"):
                    r = run_installer(self.installer, [flag], home=str(self.home))
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("REFUSED:", r.stderr)
                    self.assertFalse((self.home / ".config").exists())

        # Positive control after restoring safe 0644 permissions
        os.chmod(self.source, 0o644)
        ok = run_installer(self.installer, ["--check"], home=str(self.home))
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("WOULD_LINK:", ok.stdout)

        # Foreign-owned source config (st_uid != geteuid) refused
        ns = load_installer_module()
        orig_read_regular = ns["read_regular"]
        real_bytes, real_st = orig_read_regular(self.source, "source config")
        fake_st = os.stat_result(
            (
                real_st.st_mode,
                real_st.st_ino,
                real_st.st_dev,
                real_st.st_nlink,
                os.geteuid() + 1,
                real_st.st_gid,
                real_st.st_size,
                real_st.st_atime,
                real_st.st_mtime,
                real_st.st_ctime,
            )
        )
        ns["read_regular"] = lambda p, lbl: (real_bytes, fake_st) if p == self.source else orig_read_regular(p, lbl)
        try:
            with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
            self.assertIn("unsafe source config", str(ctx.exception))
            self.assertFalse((self.home / ".config").exists())
        finally:
            ns["read_regular"] = orig_read_regular

    def test_temp_symlink_collision_preserves_foreign_temp_and_original_dest(self) -> None:
        ns = load_installer_module()
        h_col = self.tmp / "home-tmp-collision"
        col_dir = h_col / ".config" / "opencode"
        col_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_col, 0o700)
        os.chmod(h_col / ".config", 0o700)
        os.chmod(col_dir, 0o700)
        col_dst = col_dir / "opencode.json"
        orig_bytes = CONFIG_PATH.read_bytes()
        col_dst.write_bytes(orig_bytes)

        foreign_tmp = col_dir / f".opencode.json.tmp.{os.getpid()}.deadbeef"
        sentinel = b"foreign-temp-do-not-delete\n"
        foreign_tmp.write_bytes(sentinel)
        os.chmod(foreign_tmp, 0o600)

        with mock.patch.dict(os.environ, {"HOME": str(h_col)}):
            with mock.patch.object(ns["secrets"], "token_hex", side_effect=["deadbeef"]):
                with self.assertRaises(FileExistsError):
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])

        self.assertTrue(foreign_tmp.is_file() and not foreign_tmp.is_symlink())
        self.assertEqual(foreign_tmp.read_bytes(), sentinel)
        self.assertTrue(col_dst.is_file() and not col_dst.is_symlink())
        self.assertEqual(col_dst.read_bytes(), orig_bytes)
        self.assertFalse(any(p.name.startswith("opencode.json.bak.") for p in col_dir.iterdir()))

    def test_edit_during_temp_symlink_creation_preserves_edit_without_loss(self) -> None:
        ns = load_installer_module()
        orig_bytes = CONFIG_PATH.read_bytes()

        # Case A: atomic temp-file rename edit during os.symlink creation
        h_ren = self.tmp / "home-edit-rename"
        ren_dir = h_ren / ".config" / "opencode"
        ren_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_ren, 0o700)
        os.chmod(h_ren / ".config", 0o700)
        os.chmod(ren_dir, 0o700)
        ren_dst = ren_dir / "opencode.json"
        ren_dst.write_bytes(orig_bytes)
        os.chmod(ren_dst, 0o640)
        edited = b'{"$schema":"https://opencode.ai/config.json","concurrent_rename":true}\n'

        orig_symlink = os.symlink

        def symlink_then_atomic_edit(src, dst, *args, **kwargs):
            orig_symlink(src, dst, *args, **kwargs)
            staging = ren_dir / "editor.tmp"
            staging.write_bytes(edited)
            os.chmod(staging, 0o640)
            os.replace(staging, ren_dst)

        with mock.patch.dict(os.environ, {"HOME": str(h_ren)}):
            with mock.patch.object(os, "symlink", side_effect=symlink_then_atomic_edit):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
        self.assertIn("changed during apply", str(ctx.exception))
        self.assertTrue(ren_dst.is_file() and not ren_dst.is_symlink())
        self.assertEqual(ren_dst.read_bytes(), edited)
        self.assertEqual(stat.S_IMODE(ren_dst.lstat().st_mode), 0o640)
        self.assertEqual([p.name for p in ren_dir.iterdir()], ["opencode.json"])

        # Case B: edited file captured AND a third file appears at dest before restore -> preserve BOTH
        h_both = self.tmp / "home-edit-both"
        both_dir = h_both / ".config" / "opencode"
        both_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_both, 0o700)
        os.chmod(h_both / ".config", 0o700)
        os.chmod(both_dir, 0o700)
        both_dst = both_dir / "opencode.json"
        both_dst.write_bytes(orig_bytes)
        edit1 = b'{"$schema":"https://opencode.ai/config.json","edit":1}\n'
        edit2 = b'{"$schema":"https://opencode.ai/config.json","edit":2}\n'

        orig_capture = ns["capture_dest"]

        def capture_after_edit_then_new_dest(ddir, dst):
            both_dst.write_bytes(edit1)
            bak = orig_capture(ddir, dst)
            both_dst.write_bytes(edit2)
            return bak

        ns["capture_dest"] = capture_after_edit_then_new_dest
        try:
            with mock.patch.dict(os.environ, {"HOME": str(h_both)}):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
            self.assertIn("preserved new destination and captured file", str(ctx.exception))
        finally:
            ns["capture_dest"] = orig_capture

        self.assertTrue(both_dst.is_file() and not both_dst.is_symlink())
        self.assertEqual(both_dst.read_bytes(), edit2)
        baks = [p for p in both_dir.iterdir() if p.name.startswith("opencode.json.bak.")]
        self.assertEqual(len(baks), 1)
        self.assertEqual(baks[0].read_bytes(), edit1)
        self.assertFalse(any(p.name.startswith(".opencode.json.tmp.") for p in both_dir.iterdir()))

    def test_new_dest_created_after_capture_before_publish_not_clobbered(self) -> None:
        ns = load_installer_module()
        h_new = self.tmp / "home-new-after-capture"
        new_dir = h_new / ".config" / "opencode"
        new_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_new, 0o700)
        os.chmod(h_new / ".config", 0o700)
        os.chmod(new_dir, 0o700)
        new_dst = new_dir / "opencode.json"
        orig_bytes = CONFIG_PATH.read_bytes()
        new_dst.write_bytes(orig_bytes)
        fixed_ns = 1_700_000_456_000_000_000
        os.utime(new_dst, ns=(fixed_ns, fixed_ns))
        brand_new = b'{"$schema":"https://opencode.ai/config.json","brand_new":true}\n'

        orig_capture = ns["capture_dest"]

        def capture_then_spawn_new_dest(ddir, dst):
            bak = orig_capture(ddir, dst)
            new_dst.write_bytes(brand_new)
            return bak

        ns["capture_dest"] = capture_then_spawn_new_dest
        try:
            with mock.patch.dict(os.environ, {"HOME": str(h_new)}):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
            self.assertIn("preserved new destination and backup", str(ctx.exception))
        finally:
            ns["capture_dest"] = orig_capture

        self.assertTrue(new_dst.is_file() and not new_dst.is_symlink())
        self.assertEqual(new_dst.read_bytes(), brand_new)
        baks = [p for p in new_dir.iterdir() if p.name.startswith("opencode.json.bak.")]
        self.assertEqual(len(baks), 1)
        self.assertEqual(baks[0].read_bytes(), orig_bytes)
        self.assertEqual(stat.S_IMODE(baks[0].lstat().st_mode), 0o600)
        self.assertEqual(baks[0].lstat().st_mtime_ns, fixed_ns)
        self.assertFalse(any(p.name.startswith(".opencode.json.tmp.") for p in new_dir.iterdir()))

    def test_fresh_dest_publish_collision_and_unsupported_link_guard(self) -> None:
        ns = load_installer_module()
        h_fresh = self.tmp / "home-fresh-collision"
        h_fresh.mkdir(mode=0o700)
        fresh_dst = h_fresh / ".config" / "opencode" / "opencode.json"
        concurrent = b'{"$schema":"https://opencode.ai/config.json","created_concurrently":true}\n'

        orig_symlink = os.symlink

        def symlink_then_create_dest(src, dst, *args, **kwargs):
            orig_symlink(src, dst, *args, **kwargs)
            fresh_dst.write_bytes(concurrent)

        with mock.patch.dict(os.environ, {"HOME": str(h_fresh)}):
            with mock.patch.object(os, "symlink", side_effect=symlink_then_create_dest):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
        self.assertIn("was created during apply", str(ctx.exception))
        self.assertTrue(fresh_dst.is_file() and not fresh_dst.is_symlink())
        self.assertEqual(fresh_dst.read_bytes(), concurrent)
        self.assertFalse(any(p.name.startswith(".opencode.json.tmp.") for p in fresh_dst.parent.iterdir()))

        # Unsupported os.link(follow_symlinks=False) fails closed before any write
        h_unsup = self.tmp / "home-unsup"
        h_unsup.mkdir(mode=0o700)
        with mock.patch.dict(os.environ, {"HOME": str(h_unsup)}):
            with mock.patch.object(os, "supports_follow_symlinks", set()):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
        self.assertIn("follow_symlinks=False", str(ctx.exception))
        self.assertFalse((h_unsup / ".config").exists())

    def test_unsafe_ancestors_refused_and_trusted_root_sticky_temp_allowed(self) -> None:
        # 1. Group/world-writable and sticky user-owned checkout root refused
        repo_root = self.src_dir.parent
        for mode in (0o775, 0o777, 0o1777):
            with self.subTest(checkout_root_mode=oct(mode)):
                os.chmod(repo_root, mode)
                try:
                    for flag in ("--check", "--apply"):
                        r = run_installer(self.installer, [flag], home=str(self.home))
                        self.assertNotEqual(r.returncode, 0)
                        self.assertIn("unsafe ancestor in source path", r.stderr)
                        self.assertFalse((self.home / ".config").exists())
                finally:
                    os.chmod(repo_root, 0o755)
        ok_src = run_installer(self.installer, ["--check"], home=str(self.home))
        self.assertEqual(ok_src.returncode, 0, ok_src.stderr)

        # 2. Group/world-writable and sticky user-owned HOME ancestor refused
        home_parent = self.tmp / "home-parent"
        nested_home = home_parent / "user"
        nested_home.mkdir(parents=True, mode=0o700)
        os.chmod(home_parent, 0o700)
        os.chmod(nested_home, 0o700)
        for mode in (0o775, 0o777, 0o1777):
            with self.subTest(home_ancestor_mode=oct(mode)):
                os.chmod(home_parent, mode)
                try:
                    for flag in ("--check", "--apply"):
                        r = run_installer(self.installer, [flag], home=str(nested_home))
                        self.assertNotEqual(r.returncode, 0)
                        self.assertIn("unsafe ancestor in HOME path", r.stderr)
                        self.assertFalse((nested_home / ".config").exists())
                finally:
                    os.chmod(home_parent, 0o700)
        ok_home = run_installer(self.installer, ["--check"], home=str(nested_home))
        self.assertEqual(ok_home.returncode, 0, ok_home.stderr)

        # 3. Production is_safe_ancestor_stat & run() checks for root, sticky temp, and foreign UID
        ns = load_installer_module()
        euid = os.geteuid()

        def mk_dir_stat(uid: int, mode: int) -> os.stat_result:
            return os.stat_result((stat.S_IFDIR | mode, 1, 1, 2, uid, 0, 0, 0, 0, 0))

        self.assertTrue(ns["is_safe_ancestor_stat"](mk_dir_stat(0, 0o755), euid))
        self.assertTrue(ns["is_safe_ancestor_stat"](mk_dir_stat(0, 0o1777), euid))
        self.assertFalse(ns["is_safe_ancestor_stat"](mk_dir_stat(0, 0o775), euid))
        self.assertFalse(ns["is_safe_ancestor_stat"](mk_dir_stat(0, 0o777), euid))
        self.assertTrue(ns["is_safe_ancestor_stat"](mk_dir_stat(euid, 0o755), euid))
        self.assertTrue(ns["is_safe_ancestor_stat"](mk_dir_stat(euid, 0o750), euid))
        self.assertFalse(ns["is_safe_ancestor_stat"](mk_dir_stat(euid, 0o775), euid))
        self.assertFalse(ns["is_safe_ancestor_stat"](mk_dir_stat(euid, 0o1777), euid))
        self.assertFalse(ns["is_safe_ancestor_stat"](mk_dir_stat(euid + 1, 0o755), euid))
        self.assertFalse(ns["is_safe_ancestor_stat"](mk_dir_stat(euid + 1, 0o1777), euid))

        # Foreign-owned checkout root refused through production run()
        orig_lstat = os.lstat

        def lstat_foreign_repo_root(path, *args, **kwargs):
            st = orig_lstat(path, *args, **kwargs)
            if Path(path) == repo_root:
                return os.stat_result(
                    (st.st_mode, st.st_ino, st.st_dev, st.st_nlink, euid + 1, st.st_gid, st.st_size, st.st_atime, st.st_mtime, st.st_ctime)
                )
            return st

        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            with mock.patch.object(os, "lstat", side_effect=lstat_foreign_repo_root):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
        self.assertIn("unsafe ancestor in source path", str(ctx.exception))
        self.assertFalse((self.home / ".config").exists())

        # 4. Real filesystem positive control under root-owned sticky system temp (/tmp or /private/tmp)
        sys_tmp = Path("/tmp").resolve()
        sys_tmp_st = os.lstat(sys_tmp)
        self.assertEqual(sys_tmp_st.st_uid, 0)
        self.assertTrue(bool(sys_tmp_st.st_mode & stat.S_ISVTX))
        sticky_root = Path(tempfile.mkdtemp(prefix="opencode-sticky-ok-", dir=str(sys_tmp)))
        try:
            os.chmod(sticky_root, 0o700)
            sticky_home = sticky_root / "home"
            sticky_home.mkdir(mode=0o700)
            r_chk = run_installer(self.installer, ["--check"], home=str(sticky_home))
            self.assertEqual(r_chk.returncode, 0, r_chk.stderr)
            r_app = run_installer(self.installer, ["--apply"], home=str(sticky_home))
            self.assertEqual(r_app.returncode, 0, r_app.stderr)
            self.assertTrue((sticky_home / ".config" / "opencode" / "opencode.json").is_symlink())
        finally:
            shutil.rmtree(sticky_root, ignore_errors=True)

    def test_capture_dest_interrupt_after_rename_preserves_sole_copy_and_oserror_cleans_slot(self) -> None:
        ns = load_installer_module()
        orig_bytes = CONFIG_PATH.read_bytes()

        # Case A: KeyboardInterrupt arriving right after real os.rename preserves sole copy in backup,
        # cleans up only the temp symlink, and propagates the interruption (no completion claimed).
        h_int = self.tmp / "home-rename-interrupt"
        int_dir = h_int / ".config" / "opencode"
        int_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_int, 0o700)
        os.chmod(h_int / ".config", 0o700)
        os.chmod(int_dir, 0o700)
        int_dst = int_dir / "opencode.json"
        int_dst.write_bytes(orig_bytes)

        orig_rename = os.rename

        def rename_then_interrupt(src, dst, *args, **kwargs):
            orig_rename(src, dst, *args, **kwargs)
            raise KeyboardInterrupt("simulated interrupt after rename")

        with mock.patch.dict(os.environ, {"HOME": str(h_int)}):
            with mock.patch.object(os, "rename", side_effect=rename_then_interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])

        self.assertFalse(int_dst.exists() or int_dst.is_symlink())
        baks = [p for p in int_dir.iterdir() if p.name.startswith("opencode.json.bak.")]
        self.assertEqual(len(baks), 1)
        self.assertEqual(baks[0].read_bytes(), orig_bytes)
        self.assertFalse(any(p.name.startswith(".opencode.json.tmp.") for p in int_dir.iterdir()))

        # Case B: Failed os.rename (OSError) cleans empty reserved backup slot and preserves original dest.
        h_err = self.tmp / "home-rename-oserror"
        err_dir = h_err / ".config" / "opencode"
        err_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_err, 0o700)
        os.chmod(h_err / ".config", 0o700)
        os.chmod(err_dir, 0o700)
        err_dst = err_dir / "opencode.json"
        err_dst.write_bytes(orig_bytes)

        with mock.patch.dict(os.environ, {"HOME": str(h_err)}):
            with mock.patch.object(os, "rename", side_effect=OSError("simulated rename failure")):
                with self.assertRaises(OSError):
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])

        self.assertTrue(err_dst.is_file() and not err_dst.is_symlink())
        self.assertEqual(err_dst.read_bytes(), orig_bytes)
        self.assertEqual([p.name for p in err_dir.iterdir()], ["opencode.json"])

    def test_foreign_owned_recognized_dest_refused_before_capture(self) -> None:
        ns = load_installer_module()
        h_for = self.tmp / "home-foreign-dest"
        for_dir = h_for / ".config" / "opencode"
        for_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_for, 0o700)
        os.chmod(h_for / ".config", 0o700)
        os.chmod(for_dir, 0o700)
        for_dst = for_dir / "opencode.json"
        orig_bytes = CONFIG_PATH.read_bytes()
        for_dst.write_bytes(orig_bytes)

        orig_read_regular = ns["read_regular"]
        real_bytes, real_st = orig_read_regular(for_dst, "destination config")
        foreign_st = os.stat_result(
            (
                real_st.st_mode,
                real_st.st_ino,
                real_st.st_dev,
                real_st.st_nlink,
                os.geteuid() + 1,
                real_st.st_gid,
                real_st.st_size,
                real_st.st_atime,
                real_st.st_mtime,
                real_st.st_ctime,
            )
        )
        ns["read_regular"] = lambda p, lbl: (real_bytes, foreign_st) if p == for_dst else orig_read_regular(p, lbl)
        try:
            for flag in ("--check", "--apply"):
                with self.subTest(flag=flag):
                    with mock.patch.dict(os.environ, {"HOME": str(h_for)}):
                        with self.assertRaises(ns["GuardError"]) as ctx:
                            ns["run"](str(self.src_dir), "install.sh", [flag])
                    self.assertIn("not owned by current user", str(ctx.exception))
                    self.assertTrue(for_dst.is_file() and not for_dst.is_symlink())
                    self.assertEqual(for_dst.read_bytes(), orig_bytes)
                    self.assertEqual([p.name for p in for_dir.iterdir()], ["opencode.json"])
        finally:
            ns["read_regular"] = orig_read_regular

    def test_hardlinked_recognized_dest_refused_before_and_after_capture(self) -> None:
        orig_bytes = CONFIG_PATH.read_bytes()

        # Case A: Pre-existing hardlink to an unrelated file (nlink=2) refused before capture/chmod
        h_hl = self.tmp / "home-hardlink-other"
        hl_dir = h_hl / ".config" / "opencode"
        hl_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_hl, 0o700)
        os.chmod(h_hl / ".config", 0o700)
        os.chmod(hl_dir, 0o700)
        hl_dst = hl_dir / "opencode.json"
        hl_dst.write_bytes(orig_bytes)
        os.chmod(hl_dst, 0o644)
        alias = self.tmp / "unrelated-alias.json"
        os.link(hl_dst, alias)

        for flag in ("--check", "--apply"):
            r = run_installer(self.installer, [flag], home=str(h_hl))
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("multiple hard links", r.stderr)
            self.assertTrue(hl_dst.is_file() and not hl_dst.is_symlink())
            self.assertEqual(hl_dst.read_bytes(), orig_bytes)
            self.assertEqual(stat.S_IMODE(hl_dst.lstat().st_mode), 0o644)
            self.assertEqual(hl_dst.lstat().st_nlink, 2)
            self.assertEqual(alias.read_bytes(), orig_bytes)
            self.assertEqual(stat.S_IMODE(alias.lstat().st_mode), 0o644)
            self.assertEqual(alias.lstat().st_nlink, 2)
            self.assertEqual([p.name for p in hl_dir.iterdir()], ["opencode.json"])

        # Case B: Hardlink created after capture before chmod refused & restored without changing mode
        ns = load_installer_module()
        h_race = self.tmp / "home-hardlink-race"
        race_dir = h_race / ".config" / "opencode"
        race_dir.mkdir(parents=True, mode=0o700)
        os.chmod(h_race, 0o700)
        os.chmod(h_race / ".config", 0o700)
        os.chmod(race_dir, 0o700)
        race_dst = race_dir / "opencode.json"
        race_dst.write_bytes(orig_bytes)
        os.chmod(race_dst, 0o644)
        race_alias = self.tmp / "race-alias.json"

        orig_capture = ns["capture_dest"]

        def capture_then_add_hardlink(ddir, dst):
            bak = orig_capture(ddir, dst)
            os.link(bak, race_alias)
            return bak

        ns["capture_dest"] = capture_then_add_hardlink
        try:
            with mock.patch.dict(os.environ, {"HOME": str(h_race)}):
                with self.assertRaises(ns["GuardError"]) as ctx:
                    ns["run"](str(self.src_dir), "install.sh", ["--apply"])
            self.assertIn("changed during apply", str(ctx.exception))
        finally:
            ns["capture_dest"] = orig_capture

        self.assertTrue(race_dst.is_file() and not race_dst.is_symlink())
        self.assertEqual(race_dst.read_bytes(), orig_bytes)
        self.assertEqual(stat.S_IMODE(race_dst.lstat().st_mode), 0o644)
        self.assertEqual(race_dst.lstat().st_nlink, 2)
        self.assertEqual(stat.S_IMODE(race_alias.lstat().st_mode), 0o644)
        self.assertEqual(race_alias.lstat().st_nlink, 2)
        self.assertEqual([p.name for p in race_dir.iterdir()], ["opencode.json"])


if __name__ == "__main__":
    unittest.main()
