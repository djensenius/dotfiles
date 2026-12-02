#!/usr/bin/env python3
"""Install user-owned Fish and optional Aperture configuration."""

import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import json
import os
from pathlib import Path
import stat
import sys


OLD_PATH_PROFILE = """# Linux AI sandbox: make the user-local Copilot CLI available.
fish_add_path --path "$HOME/.local/bin"
"""
PATH_PROFILE = """# Linux AI sandbox: make the user-local Copilot CLI available.
fish_add_path --path --move "$HOME/.local/bin"
"""
APERTURE_PROFILE = """# Opt-in Copilot provider for the private Aperture gateway.
set -gx COPILOT_PROVIDER_TYPE anthropic
set -gx COPILOT_PROVIDER_BASE_URL https://ai.corp.ts.net
set -gx COPILOT_PROVIDER_API_KEY not-needed
set -gx COPILOT_OFFLINE true
set -gx COPILOT_MODEL anthropic/claude-opus-5-5
"""
SERVER = {"type": "http", "url": "https://ai.corp.ts.net/v1/mcp"}


def fail(message):
    raise ValueError(message)


def safe_path(path):
    if not path.is_absolute():
        fail(f"Path must be absolute: {path}")
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        if part.is_symlink():
            fail(f"Refusing symlink in configuration path: {part}")
    return path


def read_file(path):
    if not path.exists():
        return None
    if not path.is_file():
        fail(f"Expected a regular file: {path}")
    return path.read_text(encoding="utf-8")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


@contextmanager
def configuration_lock(home):
    lock = safe_path(home / ".dotfiles-ai-sandbox.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    safe_path(lock)
    with lock.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def write_file(path, content, expected=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_path(path)
    current = read_file(path)
    if current != expected:
        fail(f"Configuration changed during setup; refusing to overwrite {path}")
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    # Create an exclusive sibling before replacement; never follow a destination link.
    candidate = path.with_name(f".{path.name}.{os.getpid()}.new")
    created = False
    try:
        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        created = True
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(content)
        safe_path(path)
        os.replace(candidate, path)
        created = False
    finally:
        if created and candidate.exists():
            candidate.unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--aperture", action="store_true")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    home = safe_path(Path(os.environ["HOME"]))
    config = safe_path(Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config"))
    profiles = [(safe_path(config / "fish/conf.d/dotfiles-ai-sandbox.fish"), PATH_PROFILE)]
    if args.aperture:
        copilot = safe_path(Path(os.environ.get("COPILOT_HOME") or home / ".copilot"))
        profiles.append((safe_path(config / "fish/conf.d/dotfiles-aperture.fish"), APERTURE_PROFILE))
    lock = configuration_lock(home) if args.apply else nullcontext()
    with lock:
        pending = []
        for path, content in profiles:
            existing = read_file(path)
            if existing is not None and existing != content and not (
                content == PATH_PROFILE and existing == OLD_PATH_PROFILE
            ):
                fail(f"Conflicting Fish profile: {path}")
            if existing != content:
                pending.append((path, content, existing))

        if args.aperture:
            path = safe_path(copilot / "mcp-config.json")
            existing = read_file(path)
            data = {} if existing is None else json.loads(
                existing, object_pairs_hook=unique_object,
                parse_constant=lambda value: fail(f"Invalid JSON constant: {value}"),
            )
            if not isinstance(data, dict):
                fail(f"Expected a JSON object in {path}")
            servers = data.get("mcpServers", {})
            if not isinstance(servers, dict):
                fail(f"Expected mcpServers to be an object in {path}")
            if "aperture" in servers and servers["aperture"] != SERVER:
                fail(f"Conflicting aperture MCP server in {path}")
            if "aperture" not in servers:
                servers["aperture"] = SERVER
                data["mcpServers"] = servers
                pending.insert(0, (path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", existing))

        if args.apply:
            for path, content, expected in pending:
                write_file(path, content, expected)
                print(f"Configured {path}")
            print(
                "Fish startup files can override the sandbox PATH. In a new Fish shell, "
                "run `command -s copilot` and verify it resolves to your intended Copilot executable; "
                "if not, update your Fish configuration or PATH.",
                file=sys.stderr,
            )
            if args.aperture:
                print(
                    "Fish startup files can override the Aperture provider settings. In a new "
                    "Fish shell, check COPILOT_PROVIDER_TYPE, COPILOT_PROVIDER_BASE_URL, "
                    "COPILOT_PROVIDER_API_KEY, COPILOT_OFFLINE, and COPILOT_MODEL against "
                    f"the values in {profiles[1][0]}; resolve any overrides in your Fish configuration.",
                    file=sys.stderr,
                )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, UnicodeError, KeyError) as error:
        print(f"Sandbox configuration error: {error}", file=sys.stderr)
        sys.exit(1)
