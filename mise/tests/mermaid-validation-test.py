import importlib.util
import io
import json
from pathlib import Path
import shutil
import struct
import tomllib
import unittest
from unittest.mock import patch
import zlib


spec = importlib.util.spec_from_file_location(
    "validation", Path(__file__).with_name("mermaid-validation.py")
)
validation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validation)


def chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload)))


class MermaidValidationTest(unittest.TestCase):
    def test_hostile_environment_cannot_override_installer_policy(self):
        hostile = {
            "PATH": "/usr/bin",
            "NPM_CONFIG_TRUST_POLICY": "off",
            "npm_config_trust_policy": "off",
            "NPM_CONFIG_TRUST_POLICY_EXCLUDE": "*",
            "npm_config_trust_policy_ignore_after": "1",
            "AUBE_TRUST_POLICY": "off",
            "AUBE_TRUST_POLICY_EXCLUDE": "*",
            "AUBE_MANAGED_CONFIG_PATH": "/hostile/config",
            "PNPM_CONFIG_TRUST_POLICY": "off",
            "MISE_NPM_SHELL_OUT": "true",
            "MISE_NPM_PROVENANCE": "false",
            "NPM_CONFIG_USERCONFIG": "/hostile/npmrc",
            "NODE_OPTIONS": "--require /hostile/script.js",
            "NODE_PATH": "/hostile/modules",
        }
        destination = Path(".mermaid-validation").resolve()
        env = validation.isolated_environment(hostile, destination)
        self.assertEqual(env["NPM_CONFIG_TRUST_POLICY"], "no-downgrade")
        self.assertEqual(env["NPM_CONFIG_TRUST_POLICY_EXCLUDE"], "[]")
        self.assertEqual(env["NPM_CONFIG_USERCONFIG"], str(destination / "home/.npmrc"))
        self.assertEqual(env["PATH"], hostile["PATH"])
        self.assertEqual(env, validation.isolated_environment(env, destination))
        for key in hostile.keys() - {"PATH", "NPM_CONFIG_TRUST_POLICY",
                                     "NPM_CONFIG_TRUST_POLICY_EXCLUDE",
                                     "NPM_CONFIG_USERCONFIG"}:
            with self.subTest(key=key):
                self.assertNotIn(key, env)

    def test_mise_receives_clean_environment_and_preserves_failure(self):
        hostile = {
            "VALIDATION_DIR": str(Path(".mermaid-validation").resolve()),
            "NPM_CONFIG_TRUST_POLICY": "off",
            "NPM_CONFIG_TRUST_POLICY_EXCLUDE": "*",
            "AUBE_TRUST_POLICY_IGNORE_AFTER": "1",
        }
        with patch.dict(validation.os.environ, hostile, clear=True), \
                patch.object(Path, "exists", return_value=False), \
                patch.object(validation.subprocess, "run") as run:
            run.return_value.returncode = 7
            with self.assertRaises(SystemExit) as raised:
                validation.run_mise(["settings", "get", "npm.shell_out"])
        self.assertEqual(raised.exception.code, 7)
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["NPM_CONFIG_TRUST_POLICY"], "no-downgrade")
        self.assertEqual(env["NPM_CONFIG_TRUST_POLICY_EXCLUDE"], "[]")
        self.assertNotIn("AUBE_TRUST_POLICY_IGNORE_AFTER", env)
        self.assertEqual(run.call_args.args[0][0], hostile["VALIDATION_DIR"] + "/bin/mise")

    def test_managed_policy_blocks_mise_before_execution(self):
        with patch.dict(validation.os.environ, {"VALIDATION_DIR": ".mermaid-validation"}), \
                patch.object(Path, "exists", return_value=True), \
                patch.object(validation.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "managed aube configuration"):
                validation.run_mise(["install"])
        run.assert_not_called()

    def test_install_traces_only_browser_downloader_and_preserves_failure(self):
        inherited = {"VALIDATION_DIR": ".mermaid-validation", "DEBUG": "*"}
        with patch.dict(validation.os.environ, inherited, clear=True), \
                patch.object(Path, "exists", return_value=False), \
                patch.object(validation.subprocess, "run") as run, \
                patch.object(validation.sys, "stderr", io.StringIO()):
            run.return_value.returncode = 7
            with self.assertRaises(SystemExit) as raised:
                validation.run_mise(["install"])
        self.assertEqual(raised.exception.code, 7)
        env = run.call_args.kwargs["env"]
        self.assertEqual(env["DEBUG"], "puppeteer:browsers:install")
        self.assertEqual(env["NPM_CONFIG_TRUST_POLICY"], "no-downgrade")
        self.assertEqual(env["NPM_CONFIG_TRUST_POLICY_EXCLUDE"], "[]")

    def test_scoped_config_preserves_production_and_rejects_bypasses(self):
        repository = Path(__file__).resolve().parents[2]
        production = (repository / "mise/config.toml").read_text()
        test = (repository / "mise/config-test.toml").read_text()
        result = validation.scoped_config(production, test)
        parsed = tomllib.loads(result)["tools"]
        self.assertEqual(parsed["node"], "latest")
        self.assertEqual(parsed[validation.TOOL]["node"], "24")
        self.assertIn(production[production.index("[settings]"):], result)
        self.assertNotIn("cargo:", result)
        version = tomllib.loads(production)["tools"][validation.TOOL]["version"]
        with self.assertRaises(ValueError):
            validation.scoped_config(production, test.replace(version, "0.0.0"))
        for option in ('trust_policy_excludes = ["chromium-bidi"]',
                       "allow_builds = true"):
            altered = production.replace('allow_builds = ["puppeteer"]', option)
            with self.subTest(option=option), self.assertRaises(ValueError):
                validation.scoped_config(altered, altered)
        altered = production.replace("[settings]", "[settings]\nnpm.shell_out = true")
        with self.assertRaises(ValueError):
            validation.scoped_config(altered, altered)

    def test_scoped_runtime_rejects_global_pin_and_missing_or_wrong_binding(self):
        repository = Path(__file__).resolve().parents[2]
        production = (repository / "mise/config.toml").read_text()
        for altered in (
            production.replace("node = 'latest'", "node = '24'"),
            production.replace('node = "24", ', ""),
            production.replace('node = "24"', 'node = "26"'),
        ):
            with self.subTest(config=altered), self.assertRaises(ValueError):
                validation.scoped_config(altered, altered)
        with self.assertRaises(ValueError):
            validation.scoped_config(
                production, production.replace("node = 'latest'", "node = '24'")
            )

    def test_scoped_config_preserves_hard_minimum_and_rejects_missing_soft_or_mismatched(self):
        repository = Path(__file__).resolve().parents[2]
        production = (repository / "mise/config.toml").read_text()
        test = (repository / "mise/config-test.toml").read_text()
        result = tomllib.loads(validation.scoped_config(production, test))
        self.assertEqual(result["min_version"], tomllib.loads(production)["min_version"])
        for replacement in ("", 'min_version = { soft = "2026.11.15" }',
                            'min_version = "2026.11.0"'):
            altered = production.replace('min_version = "2026.11.15"', replacement)
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                validation.scoped_config(altered, altered)
        with self.assertRaises(ValueError):
            validation.scoped_config(
                production, test.replace('min_version = "2026.11.15"',
                                         'min_version = "2026.11.16"')
            )

    def test_prepare_exports_exact_runtime_options_and_refuses_cache_reuse(self):
        directory = Path(f".mermaid-prepare-test-{validation.os.getpid()}")
        self.assertFalse(directory.exists())
        try:
            with patch.object(validation.sys, "stdout", io.StringIO()):
                validation.prepare(directory)
            config = tomllib.loads((directory / "config/mise/config.toml").read_text())
            self.assertEqual(
                json.loads((directory / "project/expected-tools.json").read_text()),
                config["tools"],
            )
            with self.assertRaises(FileExistsError):
                validation.prepare(directory)
        finally:
            if directory.exists():
                shutil.rmtree(directory)

    def test_svg_requires_real_labels_and_geometry(self):
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/>'
               b'<text>HostedStart HostedFinish</text></svg>')
        validation.verify_svg(svg)
        for bad in (b"<html/>", svg.replace(b"HostedFinish", b"Other"),
                    svg.replace(b'<path d="M0 0L1 1"/>', b"")):
            with self.subTest(data=bad), self.assertRaises(ValueError):
                validation.verify_svg(bad)

    def test_png_rejects_corruption_truncation_and_blank_content(self):
        header = chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
        prefix = b"\x89PNG\r\n\x1a\n" + header
        end = chunk(b"IEND", b"")
        rows = (b"\x00" + b"\x00" * 6 + b"\xff" * 6) * 4
        png = prefix + chunk(b"IDAT", zlib.compress(rows)) + end
        validation.verify_png(png)
        blank = prefix + chunk(b"IDAT", zlib.compress((b"\x00" + b"\xff" * 12) * 4)) + end
        for bad in (b"not PNG", png[:-1], png[:-12], blank,
                    png.replace(b"IHDR", b"JHDR")):
            with self.subTest(data=bad), self.assertRaises((ValueError, struct.error)):
                validation.verify_png(bad)

    def test_png_blank_varied_row_filters_is_rejected(self):
        # Five different encodings of the same four white RGB pixels.
        rows = (b"\x00" + b"\xff" * 12
                + b"\x01" + b"\xff" * 3 + b"\x00" * 9
                + b"\x02" + b"\x00" * 12
                + b"\x03" + b"\x80" * 3 + b"\x00" * 9
                + b"\x04" + b"\x00" * 12)
        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 5, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
        self.assertGreater(len(set(rows)), 2)
        with self.assertRaisesRegex(ValueError, "nonblank rendered pixels"):
            validation.verify_png(png)

    def test_png_nonblank_pixels_survive_all_five_row_filters(self):
        # Each decoded row is two black pixels followed by two white pixels.
        rows = (b"\x00" + b"\x00" * 6 + b"\xff" * 6
                + b"\x01" + b"\x00" * 6 + b"\xff" * 3 + b"\x00" * 3
                + b"\x02" + b"\x00" * 12
                + b"\x03" + b"\x00" * 6 + b"\x80" * 3 + b"\x00" * 3
                + b"\x04" + b"\x00" * 12)
        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 5, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
        validation.verify_png(png)

    def test_png_invisible_rgba_variation_is_blank(self):
        rows = (b"\x00" + bytes((0, 0, 0, 0, 255, 255, 255, 0)) * 2) * 4
        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 6, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
        with self.assertRaisesRegex(ValueError, "nonblank rendered pixels"):
            validation.verify_png(png)

    def test_pdf_requires_complete_structure_and_extracted_labels(self):
        pdf = b"%PDF-1.7\n/Type /Page\nstartxref\n123\n%%EOF\n"
        labels = "HostedStart\nHostedFinish\n"
        validation.verify_pdf(pdf, labels)
        for data, text in ((b"not PDF", labels), (pdf[:-7], labels),
                           (pdf.replace(b"/Page", b"/Pages"), labels), (pdf, "blank")):
            with self.subTest(data=data, text=text), self.assertRaises(ValueError):
                validation.verify_pdf(data, text)

    def test_markdown_requires_rewriting_preserved_prose_and_correct_reference(self):
        rewritten = validation.MARKDOWN.replace(
            "```mermaid\n" + validation.DIAGRAM + "```",
            "![diagram](./rewritten-1.svg)",
        )
        validation.verify_markdown(rewritten)
        for bad in (validation.MARKDOWN, rewritten.replace("Before diagram.", ""),
                    rewritten.replace("rewritten-1.svg", "missing.svg")):
            with self.subTest(text=bad), self.assertRaises(ValueError):
                validation.verify_markdown(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
