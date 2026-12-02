#!/usr/bin/env python3
"""Install user-owned Fish and optional Aperture configuration."""

import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile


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
CODEX_PROVIDER = {
    "name": "Aperture Proxy",
    "base_url": "https://ai.corp.ts.net/v1",
    "wire_api": "responses",
}
CODEX_SERVER = {"url": "https://ai.corp.ts.net/v1/mcp"}
CODEX_INCOMPATIBLE_MCP_FIELDS = ("command", "args", "env", "env_vars", "cwd", "bearer_token")
OPENCODE_VERSION = "1.19.6"
OPENCODE_ASSETS = {
    "x86_64": ("opencode-linux-x64-baseline.tar.gz",
               "8443113b3f3dfebf8b0fa91c4377e5519a62b9231732d9344a5df001e4a852b3"),
    "aarch64": ("opencode-linux-arm64.tar.gz",
                "5b68c1f4c5e75b4134e664cc8f36d634d64208d4fcfe5bcf3b48bab699c2dbac"),
}


def fail(message):
    raise ValueError(message)


def safe_path(path):
    if not path.is_absolute():
        fail(f"Path must be absolute: {path}")
    if ".." in path.parts:
        fail(f"Refusing parent-directory component in configuration path: {path}")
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


def codex_install_paths(home):
    codex = safe_path(Path(os.environ.get("CODEX_HOME") or home / ".codex"))
    if ":" in str(home) or ":" in str(codex):
        fail("Codex installation does not support ':' in HOME or CODEX_HOME")
    standalone = safe_path(codex / "packages/standalone")
    local_bin = safe_path(home / ".local/bin")
    target = safe_path(local_bin / "codex")
    return standalone, local_bin, target


def check_codex_install(home):
    standalone, local_bin, target = codex_install_paths(home)
    if standalone.exists():
        fail(f"Existing Codex standalone installation or partial state: {standalone}")
    if local_bin.exists() and not local_bin.is_dir():
        fail(f"Expected a directory: {local_bin}")
    if target.exists():
        fail(f"Existing Codex executable: {target}")
    return standalone, local_bin, target


def reserve_codex_install(home):
    standalone, _, _ = check_codex_install(home)
    ensure_private_directory(standalone.parent)
    safe_path(standalone)
    with private_creation_umask():
        standalone.mkdir(mode=0o700)
        (standalone / "dotfiles-bin").mkdir(mode=0o700)
        (standalone / "dotfiles-home").mkdir(mode=0o700)


def publish_codex_install(home):
    standalone, local_bin, target = codex_install_paths(home)
    executable = safe_path(standalone / "dotfiles-bin") / "codex"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail(f"Installed Codex executable is unavailable: {executable}")
    try:
        executable.resolve(strict=True).relative_to(standalone)
    except ValueError:
        fail(f"Installed Codex executable escapes its standalone directory: {executable}")
    ensure_private_directory(local_bin)
    os.symlink(executable, target)


def check_opencode_install(home):
    local_bin = safe_path(home / ".local/bin")
    target = safe_path(local_bin / "opencode")
    for path in (local_bin, *local_bin.parents):
        if path.exists() and not path.is_dir():
            fail(f"Expected a directory: {path}")
    if target.exists():
        fail(f"Existing OpenCode executable: {target}")
    if os.uname().machine not in OPENCODE_ASSETS:
        fail("OpenCode requires Linux x86_64 or aarch64")
    return local_bin, target


def install_opencode(home):
    local_bin, target = check_opencode_install(home)
    asset, expected = OPENCODE_ASSETS[os.uname().machine]
    ensure_private_directory(local_bin)
    with private_creation_umask():
        temporary = tempfile.TemporaryDirectory(prefix=".opencode-install-", dir=local_bin)
    with temporary as staging:
        stage = Path(staging)
        archive = stage / "release.tar.gz"
        url = f"https://github.com/anomalyco/opencode/releases/download/v{OPENCODE_VERSION}/{asset}"
        subprocess.run(["curl", "-fsSL", "--output", str(archive), url], check=True)
        digest = hashlib.sha256()
        with archive.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            fail("OpenCode release checksum mismatch; refusing to install")
        binary = stage / "opencode"
        with tarfile.open(archive, "r:gz") as release:
            members = release.getmembers()
            if len(members) != 1 or members[0].name != "opencode" or not members[0].isfile():
                fail("Unexpected OpenCode release archive contents")
            with release.extractfile(members[0]) as source, binary.open("xb") as destination:
                shutil.copyfileobj(source, destination)
        binary.chmod(0o755)
        result = subprocess.run([str(binary), "--version"], check=True, capture_output=True,
                                text=True, env={"HOME": staging, "TMPDIR": staging, "PATH": os.defpath})
        if result.stdout.strip() != OPENCODE_VERSION:
            fail("Installed OpenCode reports an unexpected version")
        check_opencode_install(home)
        os.link(binary, target)
    print(f"Installed OpenCode {OPENCODE_VERSION} to {target}")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def merge_codex(existing, path):
    try:
        import tomlkit
    except ImportError:
        fail("python3 tomlkit is required for Aperture Codex configuration")
    try:
        document = tomlkit.parse(existing or "")
    except Exception as error:
        fail(f"Invalid TOML in {path}: {error}")
    original = document.unwrap()

    def merge_table(parent, key, values):
        if key not in parent:
            parent[key] = (tomlkit.inline_table() if isinstance(parent, tomlkit.items.InlineTable)
                           else tomlkit.table())
        table = parent[key]
        if not isinstance(table, (
            tomlkit.items.Table, tomlkit.items.InlineTable, tomlkit.container.OutOfOrderTableProxy,
        )):
            fail(f"Conflicting Codex table {key} in {path}")
        for name, value in values.items():
            if name in table and table[name] != value:
                fail(f"Conflicting Codex setting {key}.{name} in {path}")
            if name not in table:
                table[name] = value
        return table

    if "model_provider" in document and document["model_provider"] != "aperture":
        fail(f"Conflicting Codex model_provider in {path}")
    if "model_provider" not in document:
        document = tomlkit.parse('model_provider = "aperture"\n' + (existing or ""))
    providers = merge_table(document, "model_providers", {})
    merge_table(providers, "aperture", CODEX_PROVIDER)
    servers = merge_table(document, "mcp_servers", {})
    server = merge_table(servers, "aperture", {})
    for field in CODEX_INCOMPATIBLE_MCP_FIELDS:
        if field in server:
            fail(f"Conflicting Codex MCP transport setting aperture.{field} in {path}")
    if "enabled" in server and server["enabled"] is not True:
        fail(f"Conflicting Codex MCP setting aperture.enabled in {path}")
    merge_table(servers, "aperture", CODEX_SERVER)
    result = tomlkit.dumps(document)
    try:
        checked = tomlkit.parse(result)
        def preserves(before, after):
            if isinstance(before, dict):
                return isinstance(after, dict) and all(
                    key in after and preserves(value, after[key])
                    for key, value in before.items()
                )
            if isinstance(before, list):
                return isinstance(after, list) and len(before) == len(after) and all(
                    preserves(left, right) for left, right in zip(before, after)
                )
            if isinstance(before, float) and math.isnan(before):
                return isinstance(after, float) and math.isnan(after)
            return before == after

        if not preserves(original, checked.unwrap()):
            fail(f"Codex TOML merge would change existing settings in {path}")
        if (checked.get("model_provider") != "aperture"
                or any(checked["model_providers"]["aperture"].get(k) != v
                       for k, v in CODEX_PROVIDER.items())
                or any(checked["mcp_servers"]["aperture"].get(k) != v
                       for k, v in CODEX_SERVER.items())):
            fail(f"Codex TOML merge did not produce the requested settings in {path}")
    except Exception as error:
        fail(f"Cannot safely merge Codex TOML in {path}: {error}")
    return result


@contextmanager
def private_creation_umask():
    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)


def ensure_private_directory(path):
    safe_path(path)
    with private_creation_umask():
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    safe_path(path)


@contextmanager
def configuration_lock(home):
    lock = safe_path(home / ".dotfiles-ai-sandbox.lock")
    ensure_private_directory(lock.parent)
    with private_creation_umask():
        try:
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            created = True
        except FileExistsError:
            fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW)
            created = False
    with os.fdopen(fd, "r+", encoding="utf-8") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            fail(f"Expected a regular file: {lock}")
        if created:
            os.fchmod(handle.fileno(), 0o600)
            if stat.S_IMODE(os.fstat(handle.fileno()).st_mode) != 0o600:
                fail(f"Could not set private lock mode: {lock}")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def write_file(path, content, expected=None):
    ensure_private_directory(path.parent)
    safe_path(path)

    def file_identity():
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode):
            fail(f"Expected a regular file: {path}")
        return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns)

    identity = file_identity()
    current = read_file(path)
    if current != expected or file_identity() != identity:
        fail(f"Configuration changed during setup; refusing to overwrite {path}")
    mode = stat.S_IMODE(identity[2]) if identity is not None else 0o600
    # Create an exclusive sibling before replacement; never follow a destination link.
    candidate = path.with_name(f".{path.name}.{os.getpid()}.new")
    created = False
    try:
        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        created = True
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(content)
            output.flush()
            os.fchmod(output.fileno(), mode)
            if stat.S_IMODE(os.fstat(output.fileno()).st_mode) != mode:
                fail(f"Could not preserve configuration mode: {path}")
        safe_path(path)
        if (file_identity() != identity or read_file(path) != expected
                or file_identity() != identity):
            fail(f"Configuration changed during setup; refusing to overwrite {path}")
        os.replace(candidate, path)
        created = False
    finally:
        if created and candidate.exists():
            candidate.unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--aperture", action="store_true")
    parser.add_argument("--defer-codex-check", action="store_true", help=argparse.SUPPRESS)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--apply", action="store_true")
    action.add_argument("--check-codex-install", action="store_true")
    action.add_argument("--reserve-codex-install", action="store_true")
    action.add_argument("--publish-codex-install", action="store_true")
    action.add_argument("--check-opencode-install", action="store_true")
    action.add_argument("--install-opencode", action="store_true")
    args = parser.parse_args()
    if args.defer_codex_check and (not args.check or not args.aperture):
        parser.error("--defer-codex-check requires --check --aperture")

    home = safe_path(Path(os.environ["HOME"]))
    if args.check_opencode_install or args.install_opencode:
        if args.aperture:
            parser.error("OpenCode installation actions cannot be combined with --aperture")
        if args.check_opencode_install:
            check_opencode_install(home)
        else:
            install_opencode(home)
        return
    if args.check_codex_install or args.reserve_codex_install or args.publish_codex_install:
        if args.aperture:
            parser.error("Codex installation actions cannot be combined with --aperture")
        if args.check_codex_install:
            check_codex_install(home)
        elif args.reserve_codex_install:
            reserve_codex_install(home)
        else:
            publish_codex_install(home)
        return
    config = safe_path(Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config"))
    profiles = [(safe_path(config / "fish/conf.d/dotfiles-ai-sandbox.fish"), PATH_PROFILE)]
    if args.aperture:
        copilot = safe_path(Path(os.environ.get("COPILOT_HOME") or home / ".copilot"))
        codex = safe_path(Path(os.environ.get("CODEX_HOME") or home / ".codex"))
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
            if not args.defer_codex_check:
                codex_path = safe_path(codex / "config.toml")
                codex_existing = read_file(codex_path)
                codex_content = merge_codex(codex_existing, codex_path)
                if codex_content != codex_existing:
                    pending.insert(0, (codex_path, codex_content, codex_existing))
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
    except (ValueError, OSError, UnicodeError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        print(f"Sandbox configuration error: {error}", file=sys.stderr)
        sys.exit(1)
