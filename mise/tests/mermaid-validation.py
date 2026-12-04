"""Hosted Mermaid assertions and isolated mise command execution."""

import json
from collections import Counter
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
import zlib


TOOL = "npm:@mermaid-js/mermaid-cli"
LABELS = ("HostedStart", "HostedFinish")
DIAGRAM = "flowchart LR\n  A[HostedStart] --> B[HostedFinish]\n"
MARKDOWN = "# Hosted Mermaid validation\n\nBefore diagram.\n\n```mermaid\n"
MARKDOWN += DIAGRAM + "```\n\nAfter diagram.\n"


def isolated_environment(inherited, destination):
    destination = destination.resolve()
    env = {
        key: value for key, value in inherited.items()
        if not key.upper().startswith(("MISE_", "AUBE_", "NPM_CONFIG_", "PNPM_CONFIG_"))
        and key.upper() not in {"NODE_OPTIONS", "NODE_PATH"}
    }
    paths = {
        "HOME": "home",
        "XDG_CONFIG_HOME": "config",
        "XDG_CACHE_HOME": "cache",
        "XDG_DATA_HOME": "data",
        "XDG_STATE_HOME": "state",
        "MISE_CONFIG_DIR": "config/mise",
        "MISE_DATA_DIR": "data/mise",
        "MISE_CACHE_DIR": "cache/mise",
        "MISE_STATE_DIR": "state/mise",
        "MISE_GLOBAL_CONFIG_FILE": "config/mise/config.toml",
        "MISE_SYSTEM_CONFIG_FILE": "system.toml",
        "NPM_CONFIG_USERCONFIG": "home/.npmrc",
        "NPM_CONFIG_GLOBALCONFIG": "global.npmrc",
        "PUPPETEER_CACHE_DIR": "browser",
    }
    env.update({key: str(destination / path) for key, path in paths.items()})
    env["MISE_OVERRIDE_CONFIG_FILENAMES"] = "mermaid-validation-only.toml"
    # These neutral aliases outrank file settings in embedded aube 2.11.1.
    # Explicitly enforce its defaults after dropping every inherited alias.
    env["NPM_CONFIG_TRUST_POLICY"] = "no-downgrade"
    env["NPM_CONFIG_TRUST_POLICY_EXCLUDE"] = "[]"
    return env


def run_mise(arguments):
    destination = Path(os.environ["VALIDATION_DIR"]).resolve()
    # Managed exclusions outrank even env settings; do not silently ignore them.
    if Path("/etc/aube/managed.toml").exists():
        raise ValueError("Unexpected managed aube configuration on hosted runner")
    env = isolated_environment(os.environ, destination)
    if arguments[0] == "install":
        env["DEBUG"] = "puppeteer:browsers:install"
        print("Verified installer inputs: trustPolicy=no-downgrade; "
              "trustPolicyExclude=[]; no ignore-after override or managed config.",
              file=sys.stderr)
        print("Aube's built-in exceptions remain unchanged.", file=sys.stderr)
    result = subprocess.run([str(destination / "bin/mise"), *arguments], env=env)
    raise SystemExit(result.returncode)


def scoped_config(production, test_config):
    config = tomllib.loads(production)
    test = tomllib.loads(test_config)
    if (config.get("min_version") != "2026.11.15"
            or test.get("min_version") != config["min_version"]):
        raise ValueError("Both managed configs must enforce the same hard mise minimum")
    tool = config["tools"][TOOL]
    if tool != test["tools"][TOOL]:
        raise ValueError("Production and test Mermaid configurations differ")
    if set(tool) != {"version", "node", "allow_builds"}:
        raise ValueError("Unexpected Mermaid options; trust exceptions are forbidden")
    if not re.fullmatch(r"\d+\.\d+\.\d+", tool["version"]):
        raise ValueError("Mermaid must use an exact version")
    if tool["allow_builds"] != ["puppeteer"]:
        raise ValueError("Only Puppeteer's dependency script may run")
    if tool["node"] != "24":
        raise ValueError("Mermaid's installer and CLI must use the scoped Node 24 runtime")
    if config["tools"]["node"] != "latest" or test["tools"]["node"] != "latest":
        raise ValueError("Global Node must remain latest, not inherit Mermaid's runtime pin")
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
    minimum = [line for line in lines if re.match(r"^min_version\s*=", line)]
    if len(minimum) != 1:
        raise ValueError("Expected one single-line native mise minimum")
    result = minimum[0] + "\n\n[tools]\n" + "\n".join(selected) + "\n\n"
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
    channels = None
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        payload = data[position + 8:position + 8 + length]
        crc = struct.unpack(">I", data[position + 8 + length:position + 12 + length])[0]
        if zlib.crc32(kind + payload) != crc:
            raise ValueError("PNG chunk checksum mismatch")
        if kind == b"IHDR":
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            if depth != 8 or color not in (2, 6) or (compression, filtering, interlace) != (0, 0, 0):
                raise ValueError("Expected noninterlaced 8-bit RGB/RGBA browser PNG")
            dimensions, channels = (width, height), 3 if color == 2 else 4
        if kind == b"IDAT":
            compressed.extend(payload)
        position += length + 12
        if kind == b"IEND":
            ended = True
            break
    if not ended or position != len(data) or not dimensions or min(dimensions) <= 0:
        raise ValueError("Incomplete PNG or empty dimensions")
    raw = zlib.decompress(compressed)
    stride = dimensions[0] * channels
    if len(raw) != dimensions[1] * (stride + 1):
        raise ValueError("Incorrect PNG scanline length")
    previous = bytearray(stride)
    pixels = Counter()
    for offset in range(0, len(raw), stride + 1):
        row_filter = raw[offset]
        if row_filter > 4:
            raise ValueError("Invalid PNG row filter")
        row = bytearray(raw[offset + 1:offset + stride + 1])
        for index, encoded in enumerate(row):
            left = row[index - channels] if index >= channels else 0
            above = previous[index]
            upper_left = previous[index - channels] if index >= channels else 0
            if row_filter == 4:
                prediction = left + above - upper_left
                distances = [abs(prediction - value) for value in (left, above, upper_left)]
                predictor = (left, above, upper_left)[distances.index(min(distances))]
            else:
                predictor = (0, left, above, (left + above) // 2)[row_filter]
            row[index] = (encoded + predictor) % 256
        for index in range(0, stride, channels):
            rgb = tuple(row[index:index + 3])
            if channels == 4:
                alpha = row[index + 3]
                rgb = tuple((value * alpha + 255 * (255 - alpha) + 127) // 255
                            for value in rgb)
            pixels[rgb] += 1
        previous = row
    area = dimensions[0] * dimensions[1]
    variation = area - pixels.most_common(1)[0][1]
    contrast = max(max(rgb[channel] for rgb in pixels) - min(rgb[channel] for rgb in pixels)
                   for channel in range(3))
    if variation < max(8, area // 1000) or contrast <= 10:
        raise ValueError("PNG has no meaningful nonblank rendered pixels")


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
    (destination / "project/expected-tools.json").write_text(
        json.dumps(tomllib.loads(config)["tools"])
    )
    print("PASS: exact production Mermaid/Node configuration; no trust exceptions")
    print(json.dumps(tomllib.loads(config)["tools"]))


def verify(directory):
    verify_svg((directory / "diagram.svg").read_bytes())
    print("PASS: SVG structure, diagram labels and geometry")
    verify_png((directory / "diagram.png").read_bytes())
    print("PASS: PNG signature, dimensions, checksums and decoded nonblank pixels")
    verify_pdf((directory / "diagram.pdf").read_bytes(),
               (directory / "diagram-pdf.txt").read_text())
    print("PASS: PDF signature, page structure and extracted diagram labels")
    verify_markdown((directory / "rewritten.md").read_text())
    verify_svg((directory / "rewritten-1.svg").read_bytes())
    print("PASS: Markdown rewriting, preserved prose and referenced SVG content")


if __name__ == "__main__":
    command, *arguments = sys.argv[1:]
    if command == "mise":
        run_mise(arguments)
    else:
        {"prepare": prepare, "verify": verify}[command](Path(arguments[0]))
