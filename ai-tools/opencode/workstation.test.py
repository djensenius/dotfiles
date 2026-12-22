#!/usr/bin/env python3
"""Static, source-backed tests for the OpenCode 2.6.7 personal workstation docs/example.

These checks use only the Python standard library to validate example JSON structure,
relative Markdown links, and documented safety boundaries against OpenCode v2.6.7 source.
They are NOT full upstream JSON Schema validator execution, native OpenCode CLI runtime
qualification, interactive OAuth testing, or live gateway verification.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXAMPLE_PATH = ROOT / "workstation.example.json"
README_PATH = ROOT / "README.md"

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


class WorkstationExampleStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_example = EXAMPLE_PATH.read_text(encoding="utf-8")
        cls.example = json.loads(cls.raw_example)
        cls.readme = README_PATH.read_text(encoding="utf-8")

    def test_example_outside_autodiscovery_and_valid_v2_top_level(self) -> None:
        self.assertNotIn(EXAMPLE_PATH.name, {"opencode.json", "opencode.jsonc"})
        self.assertNotIn(".opencode", EXAMPLE_PATH.parts)
        self.assertEqual(set(self.example.keys()), ALLOWED_TOP_LEVEL_KEYS)
        self.assertTrue(V1_FORBIDDEN_ROOT_KEYS.isdisjoint(self.example.keys()))
        self.assertEqual(self.example["$schema"], "https://opencode.ai/config.json")
        self.assertEqual(self.example["model"], "aperture-anthropic/claude-sonnet-5.6")

    def test_aperture_provider_and_sonnet_model_metadata(self) -> None:
        providers = self.example["providers"]
        self.assertEqual(list(providers.keys()), ["aperture-anthropic"])
        self.assertNotIn("github-copilot", providers)

        aperture = providers["aperture-anthropic"]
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
        self.assertNotIn("cache", sonnet.get("settings", {}))
        for model in models.values():
            self.assertNotEqual(model.get("type"), "decision")

    def test_policies_last_match_wins_and_security_flags(self) -> None:
        self.assertIs(self.example["automations"], False)
        self.assertEqual(self.example["share"], "disabled")
        self.assertIs(self.example["warming"], False)
        self.assertEqual(self.example["update"], "notify")
        self.assertEqual(
            self.example["permissions"],
            [{"action": "external_directory", "resource": "*", "effect": "ask"}],
        )

        policies = self.example["policies"]
        provider_policies = [p for p in policies if p["action"] == "provider.use"]
        self.assertEqual(
            provider_policies,
            [
                {"action": "provider.use", "resource": "*", "effect": "deny"},
                {
                    "action": "provider.use",
                    "resource": "aperture-anthropic",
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
        self.assertIn(
            {"action": "tool.use", "resource": "classify:*", "effect": "deny"},
            policies,
        )
        forbidden_actions = {"experimental.tool.auto", "experimental.permission.save"}
        self.assertTrue(all(p["action"] not in forbidden_actions for p in policies))

    def test_no_credentials_or_corporate_sandbox_endpoint_in_example(self) -> None:
        self.assertIsNone(SECRET_PATTERN.search(self.raw_example))
        self.assertIsNone(SECRET_PATTERN.search(self.readme))
        self.assertNotIn("ai.corp.ts.net", self.raw_example)
        self.assertNotIn("qwen3.8-max", self.raw_example)
        self.assertNotIn("GITHUB_TOKEN", self.raw_example)

    def test_readme_relative_links_and_line_budget(self) -> None:
        lines = self.readme.splitlines()
        self.assertGreaterEqual(len(lines), 100)
        self.assertLessEqual(len(lines), 220)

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
            "OPENCODE_CONFIG_DIR",
            "--standalone",
            "per-process local backend",
            "$HOME/.opencode",
            "No OS, DLP, or ZDR isolation",
            "http://ai/v1",
            "no authentication, TLS, retention, or ZDR guarantee",
            "ai.corp.ts.net",
            "classify:*",
            "#595",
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
            "static, source-backed",
            "not full upstream JSON Schema validator execution",
        ]
        normalized_readme = re.sub(r"\s+", " ", self.readme.replace("**", ""))
        for fragment in required_fragments:
            normalized_fragment = re.sub(r"\s+", " ", fragment)
            self.assertIn(
                normalized_fragment,
                normalized_readme,
                f"Missing documented boundary: {normalized_fragment}",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
