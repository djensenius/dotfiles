"""Hosted Mermaid smoke assertions; no installation occurs in this helper."""

import json
from pathlib import Path
import re
import struct
import sys
import tomllib
import xml.etree.ElementTree as ET
import zlib


TOOL = "npm:@mermaid-js/mermaid-cli"
LABELS = ("HostedStart", "HostedFinish")
DIAGRAM = "flowchart LR\n  A[HostedStart] --> B[HostedFinish]\n"
MARKDOWN = "# Hosted Mermaid validation\n\nBefore diagram.\n\n```mermaid\n"
MARKDOWN += DIAGRAM + "```\n\nAfter diagram.\n"


def scoped_config(production, test_config):
    config = tomllib.loads(production)
    test = tomllib.loads(test_config)
    tool = config["tools"][TOOL]
    if tool != test["tools"][TOOL]:
        raise ValueError("Production and test Mermaid configurations differ")
    if set(tool) != {"version", "allow_builds"}:
        raise ValueError("Unexpected Mermaid options; trust exceptions are forbidden")
    if not re.fullmatch(r"\d+\.\d+\.\d+", tool["version"]):
        raise ValueError("Mermaid must use an exact version")
    if tool["allow_builds"] != ["puppeteer"]:
        raise ValueError("Only Puppeteer's dependency script may run")
    if config["settings"].get("npm", {}) or test["settings"].get("npm", {}):
        raise ValueError("npm must retain its default trust settings")
    # Preserve the actual production lines and settings, not a second CI pin.
    lines = production.splitlines()
    selected = [
        line for line in lines
        if re.match(r'^node\s*=', line) or line.startswith(f'"{TOOL}" =')
    ]
    if len(selected) != 2:
        raise ValueError("Expected single-line Node and Mermaid tool declarations")
    result = "[tools]\n" + "\n".join(selected) + "\n\n"
    result += production[production.index("[settings]"):]
    parsed = tomllib.loads(result)
    if parsed["tools"] != {"node": config["tools"]["node"], TOOL: tool}:
        raise ValueError("Scoped configuration must match production exactly")
    return result


def verify_svg(data):
    root = ET.fromstring(data)
    if root.tag != "{http://www.w3.org/2000/svg}svg":
        raise ValueError("Not an SVG document")
    text = "".join(root.itertext())
    if not all(label in text for label in LABELS):
        raise ValueError("SVG is missing rendered diagram labels")
    if not root.findall(".//{http://www.w3.org/2000/svg}path"):
        raise ValueError("SVG is missing diagram geometry")


def verify_png(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Not a PNG")
    position, compressed, dimensions, ended = 8, bytearray(), None, False
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        payload = data[position + 8:position + 8 + length]
        crc = struct.unpack(">I", data[position + 8 + length:position + 12 + length])[0]
        if zlib.crc32(kind + payload) != crc:
            raise ValueError("PNG chunk checksum mismatch")
        if kind == b"IHDR":
            dimensions = struct.unpack(">II", payload[:8])
        if kind == b"IDAT":
            compressed.extend(payload)
        position += length + 12
        if kind == b"IEND":
            ended = True
            break
    if not ended or position != len(data) or not dimensions or min(dimensions) <= 0:
        raise ValueError("Incomplete PNG or empty dimensions")
    pixels = zlib.decompress(compressed)
    if len(pixels) <= dimensions[1] or len(set(pixels)) <= 2:
        raise ValueError("PNG has no nontrivial rendered image data")


def verify_pdf(data, text):
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError("Not a complete PDF")
    if not re.search(rb"/Type\s*/Page\b", data) or b"startxref" not in data:
        raise ValueError("PDF is missing page structure")
    if not all(label in text for label in LABELS):
        raise ValueError("PDF is missing rendered diagram labels")


def verify_markdown(text):
    expected = MARKDOWN.replace("```mermaid\n" + DIAGRAM + "```",
                                "![diagram](./rewritten-1.svg)")
    if text != expected:
        raise ValueError("Markdown must replace the fence and preserve surrounding text")


def prepare(destination):
    repository = Path(__file__).resolve().parents[2]
    config = scoped_config(
        (repository / "mise/config.toml").read_text(),
        (repository / "mise/config-test.toml").read_text(),
    )
    destination.mkdir()  # Fail rather than reuse any cached install or browser.
    for directory in ("bin", "home", "config/mise", "project"):
        (destination / directory).mkdir(parents=True)
    (destination / "config/mise/config.toml").write_text(config)
    for file in ("system.toml", "global.npmrc", "home/.npmrc", "project/.npmrc",
                 "project/.env", "config/mise/.env"):
        (destination / file).write_text("")
    (destination / "project/diagram.mmd").write_text(DIAGRAM)
    (destination / "project/input.md").write_text(MARKDOWN)
    print("PASS: exact production Mermaid/Node configuration; no trust exceptions")
    print(json.dumps(tomllib.loads(config)["tools"]))


def verify(directory):
    verify_svg((directory / "diagram.svg").read_bytes())
    print("PASS: SVG structure, diagram labels and geometry")
    verify_png((directory / "diagram.png").read_bytes())
    print("PASS: PNG signature, dimensions, checksums and compressed image content")
    verify_pdf((directory / "diagram.pdf").read_bytes(),
               (directory / "diagram-pdf.txt").read_text())
    print("PASS: PDF signature, page structure and extracted diagram labels")
    verify_markdown((directory / "rewritten.md").read_text())
    verify_svg((directory / "rewritten-1.svg").read_bytes())
    print("PASS: Markdown rewriting, preserved prose and referenced SVG content")


if __name__ == "__main__":
    command, directory = sys.argv[1:]
    {"prepare": prepare, "verify": verify}[command](Path(directory))
