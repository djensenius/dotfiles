import importlib.util
from pathlib import Path
import struct
import tomllib
import unittest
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
    def test_scoped_config_preserves_production_and_rejects_bypasses(self):
        repository = Path(__file__).resolve().parents[2]
        production = (repository / "mise/config.toml").read_text()
        test = (repository / "mise/config-test.toml").read_text()
        result = validation.scoped_config(production, test)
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

    def test_svg_requires_real_labels_and_geometry(self):
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/>'
               b'<text>HostedStart HostedFinish</text></svg>')
        validation.verify_svg(svg)
        for bad in (b"<html/>", svg.replace(b"HostedFinish", b"Other"),
                    svg.replace(b'<path d="M0 0L1 1"/>', b"")):
            with self.subTest(data=bad), self.assertRaises(ValueError):
                validation.verify_svg(bad)

    def test_png_rejects_corruption_truncation_and_blank_content(self):
        header = chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
        prefix = b"\x89PNG\r\n\x1a\n" + header
        end = chunk(b"IEND", b"")
        png = prefix + chunk(b"IDAT", zlib.compress(bytes(range(7)))) + end
        validation.verify_png(png)
        blank = prefix + chunk(b"IDAT", zlib.compress(b"\x00" * 7)) + end
        for bad in (b"not PNG", png[:-1], png[:-12], blank,
                    png.replace(b"IHDR", b"JHDR")):
            with self.subTest(data=bad), self.assertRaises((ValueError, struct.error)):
                validation.verify_png(bad)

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
