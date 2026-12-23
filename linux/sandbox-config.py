#!/usr/bin/env python3
"""Install user-owned Fish and optional Aperture configuration."""

import argparse
import ast
import copy
import ctypes
from contextlib import closing, contextmanager, nullcontext
import fcntl
import fnmatch
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import shlex
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import textwrap
from urllib.parse import unquote, urlsplit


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
OPENCODE_VERSION = "2.6.7"
OPENCODE_VERSION_OUTPUT = f"opencode v{OPENCODE_VERSION}"
# Published v2.6.7 SHA256SUMS from anomalyco/opencode (tag e78283a2217c8c7501c5b45a4687ab1781f8e8c2).
OPENCODE_ASSETS = {
    "x86_64": ("opencode-linux-x64-baseline.tar.gz",
               "528ca8f31e1260ac12e3a1898227637fec5254fd0286f0b56dbe740b8ba87217"),
    "aarch64": ("opencode-linux-arm64.tar.gz",
                "0dfa90d9c80b232d017b6d14432306e47ed491eb9e99efdf2a8c2b4e261ee184"),
}
PI_VERSION = "1.7.0"
PI_ASSETS = {
    "x86_64": ("pi-linux-x64.tar.gz", "42f7ed67e83f727fe51dd2746d50dc45c7d1784159a9518296a282402ac68f4a"),
    "aarch64": ("pi-linux-arm64.tar.gz", "cd209cfc90fb94fb4b00ccd785a8d64a4a154f924e52f88febeb6cf36d5c9a24"),
}
PI_MCP_SERVER = {"url": "https://ai.corp.ts.net/v1/mcp"}
CLAUDE_VERSION = "2.1.335"
# Published v2.1.335 SHASUMS256.txt from anthropics/claude-code.
CLAUDE_ASSETS = {
    "x86_64": ("claude-linux-x64.tar.gz",
               "ccc2f6339c705bdc8dfc27ac667ee09043d14ff1363a99fca4e5daf43ec98aa5"),
    "aarch64": ("claude-linux-arm64.tar.gz",
                "763f46c185ab77ff9b6764f8e1ed70735a057ec928ef5440d19cadce1b2bbe7e"),
}
CLAUDE_SETTINGS = {
    "apiKeyHelper": "echo '-'",
    "env": {"ANTHROPIC_BASE_URL": "https://ai.corp.ts.net", "ENABLE_TOOL_SEARCH": "auto"},
}
KILO_VERSION = "7.8.40"
KILO_MANAGED_ROOT = Path("/etc/kilo")
KILO_ASSETS = {
    "x86_64": ("kilo-linux-x64-baseline.tar.gz",
               "b99e39784d8c1f9c18cf0fcabd5b425e5ce5ab68101e67a044393c64908fd656"),
    "aarch64": ("kilo-linux-arm64.tar.gz",
                "3e7b140cd446c09b1f48589085d7b4b975889e37255eb4d71ebf80b506f54661"),
}
KILO_PROVIDER_IDS = ("aperture-anthropic", "aperture-openai", "aperture-openai-compatible")
KILO_V1_KEYS = {
    "logLevel", "server", "command", "skills", "references", "reference", "watcher",
    "snapshot", "retention", "plugin", "share", "autoshare", "autoupdate",
    "disabled_providers", "enabled_providers", "remote_control", "auto_collapse_reasoning",
    "reasoning_display", "shared_agent_board", "indexing", "console",
    "terminal_command_display", "code_edit_display", "mcp_tool_display",
    "hide_prompt_training_models", "privacy_mode", "sandbox", "model", "small_model",
    "subagent_model", "subagent_variant", "subagent_variant_overrides", "memory_model",
    "default_agent", "subagent_depth", "username", "mode", "agent", "provider", "mcp",
    "formatter", "lsp", "permission", "tools", "attachment", "layout", "experimental",
    "instructions", "compaction", "tool_output", "enterprise",
}
KILO_V2_KEYS = {
    "providers", "permissions", "agents", "commands", "attachments", "snapshots", "plugins",
}
HERMES_CONFIG = "config.yaml"
HERMES_COMMIT = "a6d60eda2aa6d0bf59189a79647ca8e35600a141"
HERMES_INSTALLER_SHA256 = "8d965a522cc93defb2690c3928591fb0a2a8b85e8ed727efe385cf868a89068a"
HERMES_INSTALLER_URL = f"https://raw.githubusercontent.com/NousResearch/hermes-agent/{HERMES_COMMIT}/scripts/install.sh"
HERMES_MCP_URL = "https://ai.corp.ts.net/v1/mcp"
HERMES_PROVIDER_URL = "https://ai.corp.ts.net/v1"
OPENCODE_MODELS = """
alibaba/qwen3.8-max amazon/ergo-1.0 anthropic/claude-haiku-4.5 anthropic/claude-haiku-5.5
anthropic/claude-opus-4.5 anthropic/claude-opus-4.6 anthropic/claude-opus-4.7
anthropic/claude-opus-4.8 anthropic/claude-opus-5 anthropic/claude-opus-5-5
anthropic/claude-opus-5-5-fast anthropic/claude-opus-5-fast anthropic/claude-sonnet-4.5
anthropic/claude-sonnet-4.6 anthropic/claude-sonnet-5 anthropic/claude-sonnet-5.5
deepseek/deepseek-v4-flash deepseek/deepseek-v4-flash-0731 deepseek/deepseek-v4-pro
deepseek/deepseek-v4-pro-0813 deepseek/deepseek-v4.1-flash deepseek/deepseek-v4.1-flash-1017
deepseek/deepseek-v4.1-flash-1017-ultrafast google/gemini-3.1-flash-lite google/gemini-3.7-flash
google/gemini-3.8-flash google/gemini-4-argon google/gemini-4-carbon google/gemini-4-hydrogen
google/gemini-4-neon meta/muse-wonder-1.0 minimax/minimax-m2.5 mistral/mistral-large-4
moonshotai/kimi-k3 moonshotai/kimi-k3.1-pro openai/gpt-5.4 openai/gpt-5.4-mini openai/gpt-5.4-nano
openai/gpt-5.4-pro openai/gpt-5.5 openai/gpt-5.5-pro openai/gpt-5.6-luna openai/gpt-5.6-sol
openai/gpt-5.6-terra openai/gpt-6-astra openai/gpt-6-luna openai/gpt-6-luna-fast openai/gpt-6-sol
openai/gpt-6-sol-fast openai/gpt-6.1-sol openai/gpt-6.1-sol-fast openai/gpt-6.1-terra
openai/gpt-6.2-astra openai/gpt-6.2-sol openai/gpt-6.2-sol-fast tencent/hy4-flash
thinkingmachines/inkling-2-mini thinkingmachines/inkling-2-small xai/grok-4.5 xai/grok-4.6
xai/grok-4.7 xiaomi/mimo-v2.5-pro xiaomi/mimo-v2.6-flash xiaomi/mimo-v2.6-pro
zai/glm-5.2 zai/glm-5.3 zai/glm-5.3-flash zai/glm-5.4
""".split()
HERMES_MODELS = tuple(OPENCODE_MODELS)
OPENCODE_NO_REASONING = set("""
alibaba/qwen3.8-max anthropic/claude-opus-5-5 anthropic/claude-opus-5-5-fast
minimax/minimax-m2.5 mistral/mistral-large-4 xai/grok-4.5 xai/grok-4.6 xai/grok-4.7
xiaomi/mimo-v2.5-pro zai/glm-5.2 zai/glm-5.3 zai/glm-5.3-flash zai/glm-5.4
""".split())
OPENCODE_PROVIDERS = {
    "aperture-anthropic": ("@ai-sdk/anthropic", "Aperture (Claude API)"),
    "aperture-openai": ("@ai-sdk/openai", "Aperture (Responses API)"),
    "aperture-openai-compatible": ("@ai-sdk/openai-compatible", "Aperture (Completions API)"),
}
OPENCODE_V2_PROVIDERS = {
    "aperture-anthropic": ("@opencode/ai/providers/anthropic-compatible", "Aperture (Claude API)"),
    "aperture-openai": ("@opencode/ai/providers/openai/responses", "Aperture (Responses API)"),
    "aperture-openai-compatible": ("@opencode/ai/providers/openai-compatible", "Aperture (Completions API)"),
}
OPENCODE_V2_PERMISSIONS = [
    {"action": "external_directory", "resource": "*", "effect": "ask"},
]
OPENCODE_V2_POLICIES = [
    {"action": "experimental.server.pair", "resource": "*", "effect": "deny"},
    {"action": "provider.use", "resource": "*", "effect": "deny"},
    {"action": "provider.use", "resource": "aperture-anthropic", "effect": "allow"},
    {"action": "provider.use", "resource": "aperture-openai", "effect": "allow"},
    {"action": "provider.use", "resource": "aperture-openai-compatible", "effect": "allow"},
]
# Owner-supplied maxTokens for models whose v1.19.6 Anthropic variants need a budget.
OPENCODE_OUTPUT_LIMIT_MODELS = {
    **dict.fromkeys("""
anthropic/claude-haiku-4.5 anthropic/claude-sonnet-4.5 anthropic/claude-opus-4.5 tencent/hy4-flash
""".split(), 64000),
    **dict.fromkeys("""
openai/gpt-5.4 openai/gpt-5.4-mini openai/gpt-5.4-nano openai/gpt-5.4-pro openai/gpt-5.5
openai/gpt-5.5-pro openai/gpt-5.6-luna openai/gpt-5.6-sol openai/gpt-5.6-terra openai/gpt-6-astra
openai/gpt-6-luna openai/gpt-6-luna-fast openai/gpt-6-sol openai/gpt-6-sol-fast openai/gpt-6.1-sol
openai/gpt-6.1-sol-fast openai/gpt-6.1-terra openai/gpt-6.2-astra openai/gpt-6.2-sol
openai/gpt-6.2-sol-fast
""".split(), 128000),
    **dict.fromkeys("""
amazon/ergo-1.0 xiaomi/mimo-v2.6-flash xiaomi/mimo-v2.6-pro
""".split(), 131072),
    **dict.fromkeys("""
deepseek/deepseek-v4-flash deepseek/deepseek-v4-flash-0731
""".split(), 384000),
    **dict.fromkeys("""
deepseek/deepseek-v4-pro deepseek/deepseek-v4-pro-0813
""".split(), 1048600),
    **dict.fromkeys("""
deepseek/deepseek-v4.1-flash deepseek/deepseek-v4.1-flash-1017-ultrafast meta/muse-wonder-1.0
""".split(), 1048576),
    **dict.fromkeys("""
deepseek/deepseek-v4.1-flash-1017 thinkingmachines/inkling-2-small
""".split(), 262144),
    **dict.fromkeys("""
google/gemini-3.7-flash google/gemini-3.8-flash
""".split(), 65535),
    **dict.fromkeys("""
google/gemini-4-argon google/gemini-4-carbon google/gemini-4-hydrogen google/gemini-4-neon
thinkingmachines/inkling-2-mini
""".split(), 1000000),
    "google/gemini-3.1-flash-lite": 65000,
}
# Adaptive variants have no budgetTokens calculation; retain valid user limits.
OPENCODE_ADAPTIVE_OUTPUT_LIMIT_MODELS = {
    **dict.fromkeys("""
anthropic/claude-haiku-5.5 anthropic/claude-opus-4.6 anthropic/claude-opus-4.7
anthropic/claude-opus-4.8 anthropic/claude-opus-5 anthropic/claude-opus-5-fast
anthropic/claude-sonnet-4.6 anthropic/claude-sonnet-5 anthropic/claude-sonnet-5.5
""".split(), 128000),
    "moonshotai/kimi-k3": 131072,
    "moonshotai/kimi-k3.1-pro": 262144,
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


def fish_profile_directory(path):
    path = safe_path(path)
    existing = path
    while not existing.exists():
        existing = existing.parent
    if not existing.is_dir() or existing.stat().st_uid != os.geteuid():
        fail(f"Fish profile directory must have a user-owned directory ancestor: {existing}")
    return path


def read_file(path, *, preserve_newlines=False):
    if not path.exists():
        return None
    if not path.is_file():
        fail(f"Expected a regular file: {path}")
    with path.open(encoding="utf-8", newline="" if preserve_newlines else None) as source:
        return source.read()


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


def hermes_wrapper(home, hermes_home):
    root = home / ".local/share/dotfiles-sandbox/hermes"
    executable = root / "checkout/.hermes/bin/hermes"
    return ("#!/bin/sh\n"
            f"export HERMES_RUNTIME_DIR={shlex.quote(str(root / 'runtime'))}\n"
            f"[ -n \"${{HERMES_HOME:-}}\" ] || HERMES_HOME={shlex.quote(str(hermes_home))}\n"
            "export HERMES_HOME\n"
            f"exec {shlex.quote(str(executable))} \"$@\"\n")


def selected_hermes_home(home):
    if os.environ.get("HERMES_DATA_DIR_SUFFIX", ""):
        fail("HERMES_DATA_DIR_SUFFIX is not supported during Hermes setup")
    requested = os.environ.get("HERMES_HOME")
    if requested and (requested != requested.strip() or requested.startswith("~") or "$" in requested):
        fail("HERMES_HOME must be a literal path without environment expansion")
    selected = safe_path(Path(requested)) if requested else None
    root = home / ".local/share/dotfiles-sandbox/hermes"
    target = home / ".local/bin/hermes"
    snapshot = None
    if os.path.lexists(root) and os.path.lexists(target):
        safe_path(root)
        target = safe_path(target)
        if not target.is_file() or target.stat().st_size > 16384:
            fail(f"Cannot safely identify the existing managed Hermes launcher: {target}")
        try:
            content = read_file(target, preserve_newlines=True)
            prefix = ("#!/bin/sh\n"
                      f"export HERMES_RUNTIME_DIR={shlex.quote(str(root / 'runtime'))}\n"
                      '[ -n "${HERMES_HOME:-}" ] || HERMES_HOME=')
            suffix = ("\nexport HERMES_HOME\n"
                      f"exec {shlex.quote(str(root / 'checkout/.hermes/bin/hermes'))} \"$@\"\n")
            if not content.startswith(prefix) or not content.endswith(suffix):
                raise ValueError("unrecognized launcher")
            parts = shlex.split("HERMES_HOME=" + content[len(prefix):-len(suffix)])
            if len(parts) != 1 or not parts[0].startswith("HERMES_HOME="):
                raise ValueError("invalid launcher home")
            installed = safe_path(Path(parts[0][len("HERMES_HOME="):]))
            if content != hermes_wrapper(home, installed):
                raise ValueError("noncanonical launcher")
        except (UnicodeError, ValueError):
            fail(f"Cannot safely identify the existing managed Hermes launcher: {target}")
        if requested and selected != installed:
            fail("HERMES_HOME conflicts with the installed Hermes home; use the installed home or unset it")
        selected = installed
        snapshot = (target, content)
    return selected or safe_path(home / ".hermes"), snapshot


def hermes_install_paths(home):
    hermes_home, _ = selected_hermes_home(home)
    # A profile's shared root is not necessarily its HERMES_HOME.
    if hermes_home.parent.name == "profiles":
        fail("Hermes profile homes are not supported by this installer; install from the root home")
    native_home = home / ".hermes"
    if native_home in hermes_home.parents:
        fail("Nested Hermes homes under the default home are not supported by this installer")
    root = safe_path(home / ".local/share/dotfiles-sandbox/hermes")
    if hermes_home == root or hermes_home in root.parents or root in hermes_home.parents:
        fail("Hermes home and the reserved installation directory must not overlap")
    checkout = safe_path(root / "checkout")
    key = hashlib.sha256(os.fsencode(str(checkout))).hexdigest()[:16]
    return hermes_home, root, checkout, safe_path(home / ".local/bin/hermes"), key


def check_hermes_install(home, *, defer_dependencies=False):
    hermes_home, root, checkout, target, key = hermes_install_paths(home)
    paths = (root, target, hermes_home / "logs/install.log",
             hermes_home / "logs/update_receipts", hermes_home / "cache/uv",
             hermes_home / "cache/partials", hermes_home / "installs" / key,
             hermes_home / "tools/facts.json")
    for path in paths:
        safe_path(path)
        if os.path.lexists(path):
            fail(f"Existing Hermes installation or partial state: {path}; preserve or move it before retrying")
        for parent in path.parents:
            if parent.exists() and not parent.is_dir():
                fail(f"Expected a directory: {parent}")
    # PM's launcher repair can touch already-owned conveniences even with create=False.
    for name in ("hermes", "hermes-acp", "hermes-agent"):
        path = safe_path(hermes_home / "bin" / name)
        if os.path.lexists(path):
            fail(f"Existing Hermes convenience may be repaired by upstream: {path}")
        global_path = Path("/usr/local/bin") / name
        if os.path.lexists(global_path):
            fail(f"Existing Hermes convenience may be repaired by upstream: {global_path}")
    try:
        ctypes.CDLL("libatomic.so.1")
    except OSError:
        if not defer_dependencies:
            fail("Hermes requires libatomic.so.1; install it or rerun without --skip-packages")
        print("Hermes libatomic.so.1 check deferred until after package installation", file=sys.stderr)
    return hermes_home, root, checkout, target, key


def hermes_environment(root, hermes_home, runtime):
    env = {key: value for key, value in os.environ.items()
           if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy",
                              "ssl_cert_file", "ssl_cert_dir", "curl_ca_bundle",
                              "requests_ca_bundle", "git_ssl_cainfo", "git_ssl_capath"}}
    env.update(HOME=str(root / "home"), HERMES_HOME=str(hermes_home),
               HERMES_RUNTIME_DIR=str(runtime), TMPDIR=str(root / "tmp"),
               XDG_CONFIG_HOME=str(root / "config"), XDG_CACHE_HOME=str(root / "cache"),
               XDG_DATA_HOME=str(root / "data"), XDG_STATE_HOME=str(root / "state"),
               PATH=str(root / "bin") + ":" + os.environ.get("PATH", os.defpath),
               GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", CI="1")
    return env


def probe_hermes(executable, *, env=None, cwd=None):
    result = subprocess.run([str(executable), "--version"], env=env, cwd=cwd,
                            capture_output=True, text=True, check=True, timeout=60)
    if not re.search(r"Hermes Agent v?(?:\d+\.\d+\.\d+|git\.[0-9a-f]{7,40})",
                     result.stdout, re.I):
        fail(f"Cannot verify Hermes version from {executable}; preserving existing installation")
    return result.stdout.strip()


def hermes_probe_checkout(executable, managed_target, managed_checkout, *, managed):
    if executable is None:
        return managed_checkout, None, []
    snapshots = []
    not_executable = None
    try:
        launcher = safe_path(Path(executable))
        if managed and launcher == managed_target:
            if not os.access(launcher, os.X_OK, effective_ids=True):
                not_executable = launcher
            else:
                content = launcher.read_bytes()
                if content != managed[1].encode("utf-8"):
                    fail("Hermes launcher changed during the probe; retry setup")
                snapshots.append((launcher, content))
                launcher = managed_checkout / ".hermes/bin/hermes"
        seen = set()
        for _ in range(8):
            if not_executable is not None:
                break
            launcher = safe_path(launcher)
            if launcher in seen or not launcher.is_file() or launcher.stat().st_size > 512000:
                break
            if not os.access(launcher, os.X_OK, effective_ids=True):
                not_executable = launcher
                break
            seen.add(launcher)
            content = launcher.read_bytes()
            snapshots.append((launcher, content))
            text = content.decode("utf-8")
            tokens = shlex.split(text, comments=True)
            if len(tokens) == 3 and tokens[0] == "exec" and tokens[2] == "$@":
                target = Path(tokens[1])
                expected = "#!/bin/sh\nexec " + shlex.quote(tokens[1]) + ' "$@"\n'
                if (text != expected or not target.is_absolute() or ".." in target.parts
                        or target.parts[-3:] != (".hermes", "bin", "hermes")):
                    break
                launcher = target
                continue
            if len(tokens) != 6 or tokens[0] != "exec" or tokens[2:4] != ["-I", "-c"] or tokens[5] != "$@":
                break
            if text != "#!/bin/sh\nexec " + shlex.join(tokens[1:5]) + ' "$@"\n':
                break
            script = tokens[4]
            prefix = ("import os, re, sys\nimport contextlib, hashlib, io, pathlib, shutil, subprocess\n"
                      "os.environ.pop('PYTHONHOME', None)\nos.environ.pop('PYTHONPATH', None)\n")
            if not script.startswith(prefix):
                break
            parsed = ast.parse(script)
            if len(parsed.body) < 5:
                break
            node = parsed.body[4]
            if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute)
                    and ast.unparse(node.value.func) == "sys.path.insert"
                    and len(node.value.args) == 2
                    and isinstance(node.value.args[0], ast.Constant)
                    and node.value.args[0].value == 0
                    and isinstance(node.value.args[1], ast.Constant)
                    and isinstance(node.value.args[1].value, str)):
                candidate = safe_path(Path(node.value.args[1].value))
                if (candidate.is_dir()
                        and (launcher.parts[-3:] != (".hermes", "bin", "hermes")
                             or candidate == launcher.parent.parent.parent)):
                    return candidate, content, snapshots
            break
    except (OSError, UnicodeError, ValueError, SyntaxError):
        pass
    if not_executable is not None:
        fail(f"Hermes launcher is not executable: {not_executable}")
    fail("Cannot safely identify the existing Hermes launcher and checkout; preserve it and resolve the conflict")


def check_hermes_probe_recovery(checkout, state):
    git_dir = checkout / ".git"
    if git_dir.is_file():
        try:
            data = git_dir.read_text(encoding="utf-8").strip()
            if not data.startswith("gitdir: ") or "\n" in data:
                raise ValueError()
            git_dir = (checkout / data[len("gitdir: "):]).resolve(strict=True)
        except (OSError, UnicodeError, ValueError):
            fail("Cannot safely identify Hermes checkout recovery state")
    for marker in (checkout / ".update-incomplete", checkout / ".lazy-refresh-incomplete",
                   checkout / ".hermes-update-zip-swap", git_dir / "hermes-update-pull",
                   state / ".repair-incomplete", state / "publication.json"):
        if os.path.lexists(marker):
            fail("Hermes recovery or dependency publication is pending; resolve it before setup")


def hermes_probe_environment(home, root, runtime, *, executable=None, owned_state=False, probe_plan=None):
    hermes_home, _, checkout, target, _ = hermes_install_paths(home)
    _, launcher_snapshot = selected_hermes_home(home)
    if probe_plan is None:
        probe_plan = hermes_probe_checkout(executable, target, checkout, managed=launcher_snapshot)
    checkout = probe_plan[0]
    probe_home = root / "probe-hermes"
    with private_creation_umask():
        for name in ("home", "tmp", "config", "cache", "data", "state"):
            (root / name).mkdir(mode=0o700, exist_ok=True)
    if checkout is not None:
        key = hashlib.sha256(str(checkout.resolve()).encode("utf-8")).hexdigest()[:16]
        state = safe_path(hermes_home / "installs" / key)
        if not owned_state:
            check_hermes_probe_recovery(checkout, state)
        if state.is_dir():
            destination = probe_home / "installs" / key
            ensure_private_directory(destination.parent)
            if owned_state:
                os.symlink(state, destination)
            else:
                rebased_links = []
                for item in state.rglob("*"):
                    if not item.is_symlink():
                        continue
                    try:
                        resolved = item.resolve(strict=True)
                        relative = resolved.relative_to(state.resolve())
                    except (OSError, RuntimeError, ValueError):
                        if (item.parent.name == "bin" and re.fullmatch(r"python(?:3(?:\.\d+)?)?", item.name)
                                and item.is_file()):
                            continue
                        fail("Cannot safely copy Hermes dependency state with external or broken symlinks")
                    rebased_links.append((item.relative_to(state), relative))
                facts = safe_path(state / "facts.json")
                before = facts.read_bytes() if facts.exists() else None
                shutil.copytree(state, destination, symlinks=True)
                for link, relative in rebased_links:
                    (destination / link).unlink()
                    (destination / link).symlink_to(destination / relative)
                if before is not None:
                    try:
                        data = json.loads(before)
                        venv = data.get("packages", {}).get("venv", {})
                        environment = venv.get("environment")
                        if environment is not None:
                            source_env = Path(environment).resolve()
                            relative = source_env.relative_to((state / "environments").resolve())
                            cfg = source_env / "pyvenv.cfg"
                            if not cfg.is_file():
                                raise ValueError()
                            version = None
                            for line in cfg.read_text(encoding="utf-8-sig").splitlines():
                                key_name, _, value = line.partition("=")
                                match = re.match(r"(\d+)\.(\d+)(?:\.|$)", value.strip())
                                if key_name.strip() in ("version", "version_info") and match:
                                    version = f"{match[1]}.{match[2]}"
                                    break
                            if version is None:
                                candidates = sorted((source_env / "lib").glob("python3*"))
                                version = next((p.name.removeprefix("python") for p in candidates
                                                if re.fullmatch(r"python\d+\.\d+", p.name)), None)
                            if version is None or not (source_env / "lib" / f"python{version}" / "site-packages").is_dir():
                                raise ValueError()
                            venv["environment"] = str(destination / "environments" / relative)
                        else:
                            raise ValueError()
                        (destination / "facts.json").write_text(json.dumps(data), encoding="utf-8")
                    except (OSError, TypeError, ValueError, AttributeError):
                        fail("Cannot safely copy Hermes dependency environment")
                    if facts.read_bytes() != before:
                        fail("Hermes dependency state changed during the probe; retry setup")
    env = hermes_environment(root, probe_home, runtime)
    env["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def install_hermes(home):
    hermes_home, root, checkout, target, key = check_hermes_install(home)
    if os.geteuid() == 0:
        fail("Refusing to run the Hermes installer as root; run setup as an unprivileged user")
    installer = subprocess.run(["curl", "-fsSL", HERMES_INSTALLER_URL], check=True,
                               capture_output=True).stdout
    if hashlib.sha256(installer).hexdigest() != HERMES_INSTALLER_SHA256:
        fail("Hermes installer checksum mismatch; refusing to execute")
    check_hermes_install(home)
    owned = [root, hermes_home / "logs/install.log", hermes_home / "logs/update_receipts",
             hermes_home / "cache/uv", hermes_home / "cache/partials",
             hermes_home / "installs" / key]
    try:
        with private_creation_umask():
            for path in owned:
                ensure_private_directory(path.parent)
                safe_path(path)
                if path.name == "install.log":
                    with path.open("x", encoding="utf-8"):
                        pass
                else:
                    path.mkdir(mode=0o700)
            for name in ("home", "tmp", "config", "cache", "data", "state", "bin", "runtime"):
                (root / name).mkdir(mode=0o700)
            stub = root / "bin/sudo"
            stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            stub.chmod(0o700)
            script = root / "install.sh"
            script.write_bytes(installer)
        env = hermes_environment(root, hermes_home, root / "runtime")
        with private_creation_umask():
            for stage in ("prerequisites", "repository", "venv", "python-deps"):
                subprocess.run(["bash", str(script), "--stage", stage, "--commit", HERMES_COMMIT,
                                "--dir", str(checkout), "--hermes-home", str(hermes_home),
                                "--non-interactive", "--skip-browser", "--skip-computer-use"],
                               env=env, cwd=root, check=True, stdin=subprocess.DEVNULL)
        commit = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                                env=env, check=True, capture_output=True, text=True).stdout.strip()
        if commit != HERMES_COMMIT:
            fail("Hermes checkout does not match the pinned commit")
        executable = checkout / ".hermes/bin/hermes"
        if not executable.is_file() or not os.access(executable, os.X_OK):
            fail(f"Hermes launcher is unavailable: {executable}")
        probe_env = hermes_probe_environment(home, root, root / "runtime", owned_state=True)
        probe_hermes(executable, env=probe_env, cwd=root)
        ensure_private_directory(target.parent)
        wrapper = hermes_wrapper(home, hermes_home)
        with target.open("x", encoding="utf-8") as output:
            output.write(wrapper)
        target.chmod(0o755)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        fail(f"Hermes installation failed: {error}. Partial state is preserved; inspect and remove "
             f"only owned paths before retrying: {', '.join(map(str, owned))}; "
             f"also inspect {target}")
    print(f"Installed Hermes to {target}")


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
        fail(f"Existing OpenCode executable at {target}; preserving it. "
             f"Back up or remove/migrate it manually before installing {OPENCODE_VERSION}.")
    if os.uname().sysname != "Linux" or os.uname().machine not in OPENCODE_ASSETS:
        fail("OpenCode requires Linux x86_64 or aarch64")
    return local_bin, target


def probe_opencode(executable, *, staging=None):
    executable = Path(executable).resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail(f"OpenCode executable is unavailable: {executable}")
    probe_parent = Path(staging or tempfile.gettempdir()).resolve()
    if "\r" in str(probe_parent) or "\n" in str(probe_parent):
        fail("OpenCode probe path contains CR/LF; choose a different temporary directory")
    with private_creation_umask(), tempfile.TemporaryDirectory(
            prefix=".opencode-probe-", dir=probe_parent) as directory:
        root = Path(directory).resolve()
        env = {
            "HOME": str(root),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_STATE_HOME": str(root / "state"),
            "TMPDIR": str(root),
            "PATH": os.defpath if staging is not None else os.environ.get("PATH", os.defpath),
            "NO_COLOR": "1",
        }
        result = subprocess.run([str(executable), "--version"], cwd=str(root), env=env,
                                capture_output=True, text=True, check=True)
    version = result.stdout.strip()
    if version != OPENCODE_VERSION_OUTPUT:
        if staging is not None:
            fail("Installed OpenCode reports an unexpected version")
        fail(f"Existing OpenCode at {executable} is unusable or incompatible; expected {OPENCODE_VERSION}. "
             "Preserving it; back up or remove/migrate the existing OpenCode binary manually "
             f"before installing {OPENCODE_VERSION}.")
    return version


def install_opencode(home):
    local_bin, target = check_opencode_install(home)
    asset, expected = OPENCODE_ASSETS[os.uname().machine]
    ensure_private_directory(local_bin)
    with private_creation_umask(), tempfile.TemporaryDirectory(prefix=".opencode-install-", dir=local_bin) as staging:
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
        probe_opencode(binary, staging=staging)
        check_opencode_install(home)
        os.link(binary, target)
    print(f"Installed OpenCode {OPENCODE_VERSION} to {target}")


def check_claude_install(home):
    local_bin = safe_path(home / ".local/bin")
    target = safe_path(local_bin / "claude")
    for path in (local_bin, *local_bin.parents):
        if path.exists() and not path.is_dir():
            fail(f"Expected a directory: {path}")
    if target.exists():
        fail(f"Existing Claude Code executable: {target}")
    if os.uname().sysname != "Linux" or os.uname().machine not in CLAUDE_ASSETS:
        fail("Claude Code requires Linux x86_64 or aarch64")
    return local_bin, target


def probe_claude(executable, *, staging=None):
    executable = Path(executable).resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail(f"Claude Code executable is unavailable: {executable}")
    isolated = staging or "/proc/self"
    env = {"HOME": isolated, "CLAUDE_CONFIG_DIR": isolated, "TMPDIR": isolated,
           "XDG_CONFIG_HOME": isolated, "XDG_CACHE_HOME": isolated, "XDG_DATA_HOME": isolated,
           "PATH": os.environ.get("PATH", os.defpath), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    result = subprocess.run([str(executable), "--version"], cwd=staging or "/proc",
                            env=env, capture_output=True, text=True, check=True)
    if result.stdout.strip() != f"{CLAUDE_VERSION} (Claude Code)":
        fail(f"Existing Claude Code is unusable or incompatible; expected {CLAUDE_VERSION}. "
             "Preserving it; resolve the conflict before installing.")
    return result.stdout.strip()


def install_claude(home):
    local_bin, target = check_claude_install(home)
    asset, expected = CLAUDE_ASSETS[os.uname().machine]
    ensure_private_directory(local_bin)
    with private_creation_umask(), tempfile.TemporaryDirectory(prefix=".claude-install-", dir=local_bin) as staging:
        stage = Path(staging)
        archive = stage / "release.tar.gz"
        url = f"https://github.com/anthropics/claude-code/releases/download/v{CLAUDE_VERSION}/{asset}"
        subprocess.run(["curl", "-fsSL", "--output", str(archive), url], check=True)
        digest = hashlib.sha256()
        with archive.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            fail("Claude Code release checksum mismatch; refusing to install")
        binary = stage / "claude"
        with tarfile.open(archive, "r:gz") as release:
            members = release.getmembers()
            if len(members) != 1 or members[0].name != "claude" or not members[0].isfile():
                fail("Unexpected Claude Code release archive contents")
            with release.extractfile(members[0]) as source, binary.open("xb") as destination:
                shutil.copyfileobj(source, destination)
        binary.chmod(0o755)
        probe_claude(binary, staging=staging)
        check_claude_install(home)
        os.link(binary, target)
    print(f"Installed Claude Code {CLAUDE_VERSION} to {target}")


def plan_claude(home):
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        fail("Unset CLAUDE_CONFIG_DIR before configuring Claude Code user-scope Aperture settings")
    snapshots, pending = [], []
    for path, managed in (
        (home / ".claude/settings.json", CLAUDE_SETTINGS),
        (home / ".claude.json", {"mcpServers": {"aperture": SERVER}}),
    ):
        path = safe_path(path)
        for parent in path.parents:
            if parent.exists() and not parent.is_dir():
                fail(f"Expected a directory: {parent}")
        existing = read_file(path, preserve_newlines=True)
        snapshots.append((path, existing))
        data = {} if existing is None else json.loads(
            existing, object_pairs_hook=unique_object,
            parse_constant=lambda value: fail(f"Invalid JSON constant in {path}: {value}"),
        )
        if not isinstance(data, dict):
            fail(f"Expected a JSON object in {path}")
        original = copy.deepcopy(data)
        for key, value in managed.items():
            if isinstance(value, dict):
                section = data.setdefault(key, {})
                if not isinstance(section, dict):
                    fail(f"Expected Claude Code {key} to be an object in {path}")
                for name, desired in value.items():
                    if name in section and section[name] != desired:
                        fail(f"Conflicting Claude Code {key}.{name} in {path}")
                    section[name] = copy.deepcopy(desired)
            else:
                if key in data and data[key] != value:
                    fail(f"Conflicting Claude Code {key} in {path}")
                data[key] = value
        if data != original:
            pending.append((path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", existing))
    return snapshots, pending


def check_kilo_install(home):
    local_bin = safe_path(home / ".local/bin")
    target = safe_path(local_bin / "kilo")
    release_dir = safe_path(home / ".local/share/dotfiles-sandbox" / f"kilo-{KILO_VERSION}")
    for path in (local_bin, release_dir.parent, *release_dir.parents):
        if path.exists() and not path.is_dir():
            fail(f"Expected a directory: {path}")
    if target.exists() or release_dir.exists():
        fail(f"Existing Kilo executable or incomplete installation: {target}, {release_dir}")
    if os.uname().sysname != "Linux" or os.uname().machine not in KILO_ASSETS:
        fail("Kilo requires Linux x86_64 or aarch64")
    return local_bin, target, release_dir


def probe_kilo(executable, *, staging=None):
    executable = Path(executable).resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail(f"Kilo executable is unavailable: {executable}")
    probe_parent = Path(staging or tempfile.gettempdir()).resolve()
    if "\r" in str(probe_parent) or "\n" in str(probe_parent):
        fail("Kilo probe path contains CR/LF; choose a different temporary directory")
    with private_creation_umask(), tempfile.TemporaryDirectory(
            prefix=".kilo-probe-", dir=probe_parent) as directory:
        root = Path(directory).resolve()
        env = {
            "HOME": str(root), "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_DATA_HOME": str(root / "data"), "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_STATE_HOME": str(root / "state"),
            "TMPDIR": str(root),
            "PATH": os.environ.get("PATH", os.defpath),
            "KILO_DISABLE_AUTOUPDATE": "1",
        }
        result = subprocess.run([str(executable), "--version"], cwd=str(root), env=env,
                                capture_output=True, text=True, check=True)
    version = result.stdout.strip().removeprefix("kilo ")
    if version != KILO_VERSION:
        fail(f"Existing Kilo is unusable or incompatible; expected {KILO_VERSION}. "
             "Preserving it; resolve the conflict before installing.")
    return version


def install_kilo(home):
    with private_creation_umask():
        install_kilo_private(home)


def install_kilo_private(home):
    local_bin, target, release_dir = check_kilo_install(home)
    asset, expected = KILO_ASSETS[os.uname().machine]
    ensure_private_directory(release_dir.parent)
    ensure_private_directory(local_bin)
    with private_creation_umask():
        release_dir.mkdir(mode=0o700)
    try:
        archive = release_dir / "release.tar.gz"
        url = f"https://github.com/Kilo-Org/kilocode/releases/download/v{KILO_VERSION}/{asset}"
        subprocess.run(["curl", "-fsSL", "--output", str(archive), url], check=True)
        digest = hashlib.sha256()
        with archive.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            fail("Kilo release checksum mismatch; refusing to install")
        binary = release_dir / "kilo"
        with tarfile.open(archive, "r:gz") as release:
            members = release.getmembers()
            names = set()
            total = 0
            for entry in members:
                name = entry.name.rstrip("/")
                parts = name.split("/")
                if (not name or any(part in ("", ".", "..") for part in parts)
                        or name == "release.tar.gz" or name in names
                        or not (entry.isdir() or entry.isfile())
                        or entry.mode & 0o7000 or entry.size < 0
                        or (entry.isdir() and entry.size != 0)):
                    fail("Unexpected or unsafe Kilo release archive contents")
                names.add(name)
                total += entry.size
                if total > 1024 * 1024 * 1024:
                    fail("Kilo release archive is too large")
            candidates = [member for member in members if member.name == "kilo"]
            if len(candidates) != 1 or not candidates[0].isfile():
                fail("Unexpected Kilo release archive contents")
            for entry in members:
                destination = release_dir.joinpath(*entry.name.rstrip("/").split("/"))
                if entry.isdir():
                    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    source = release.extractfile(entry)
                    if source is None:
                        fail("Kilo release file is unreadable")
                    with source, destination.open("xb") as output:
                        shutil.copyfileobj(source, output)
                    destination.chmod(0o700 if entry.mode & 0o111 else 0o600)
        if not os.access(binary, os.X_OK):
            fail("Kilo release executable is not executable")
        probe_kilo(binary, staging=release_dir)
        safe_path(target)
        if target.exists() or target.is_symlink():
            fail(f"Existing Kilo executable: {target}")
        archive.unlink()
        os.symlink(binary, target)
    except BaseException:
        shutil.rmtree(release_dir)
        raise
    print(f"Installed Kilo {KILO_VERSION} to {target}")


def kilo_desired():
    _, catalog = pi_json(Path(__file__).with_name("pi-aperture-models.json"))
    limits = {model["id"]: {"context": model["contextWindow"], "output": model["maxTokens"]}
              for model in catalog["providers"]["aperture-anthropic"]["models"]}
    models = {
        model: dict({"name": model, "tool_call": True, "limit": limits[model]},
                    **({} if model in OPENCODE_NO_REASONING else {"reasoning": True}))
        for model in OPENCODE_MODELS
    }
    providers = {
        provider: {
            "npm": npm, "name": name,
            "options": {"baseURL": "https://ai.corp.ts.net/v1", "apiKey": "not-required"},
            "models": copy.deepcopy(models),
        }
        for provider, (npm, name) in OPENCODE_PROVIDERS.items()
    }
    return {
        "$schema": "https://app.kilo.ai/config.json",
        "model": "aperture-anthropic/alibaba/qwen3.8-max",
        "provider": providers,
        "mcp": {"aperture": {"type": "remote", "url": "https://ai.corp.ts.net/v1/mcp",
                             "oauth": False}},
    }


def merge_kilo_values(existing, desired, path):
    if isinstance(desired, dict):
        if not isinstance(existing, dict):
            fail(f"Conflicting Kilo setting {path}")
        result = copy.deepcopy(existing)
        for key, value in desired.items():
            if key in result:
                result[key] = merge_kilo_values(result[key], value, f"{path}.{key}")
            else:
                result[key] = copy.deepcopy(value)
        return result
    if existing != desired or (isinstance(desired, bool) and type(existing) is not bool):
        fail(f"Conflicting Kilo setting {path}")
    return copy.deepcopy(existing)


def check_kilo_schema(data, path):
    if not isinstance(data, dict):
        fail(f"Expected a Kilo configuration object in {path}")
    v1 = set(data).intersection(KILO_V1_KEYS)
    v2 = set(data).intersection(KILO_V2_KEYS)
    if v1 and v2:
        fail(f"Ambiguous mixed Kilo V1/V2 configuration in {path}")
    if v2:
        fail(f"Kilo V2 configuration is not supported by this integration: {path}")


def check_kilo_managed_overrides(data, desired, path):
    def check_fields(existing, expected, label):
        if not isinstance(existing, dict):
            fail(f"Conflicting Kilo setting {label} in {path}")
        if set(existing) - set(expected):
            fail(f"Cannot safely preserve Kilo overrides at {label} in {path}")
        for key in existing.keys() & expected.keys():
            if isinstance(expected[key], dict):
                check_fields(existing[key], expected[key], f"{label}.{key}")

    providers = data.get("provider", {})
    if not isinstance(providers, dict):
        fail(f"Invalid Kilo provider configuration in {path}")
    for name in providers.keys() & desired["provider"].keys():
        existing = providers[name]
        expected = desired["provider"][name]
        if not isinstance(existing, dict):
            fail(f"Invalid Kilo provider {name} in {path}")
        extra_models = existing.get("models", {})
        if not isinstance(extra_models, dict):
            fail(f"Invalid Kilo provider models in {path}")
        shallow = {key: value for key, value in existing.items() if key != "models"}
        check_fields(shallow, {key: value for key, value in expected.items() if key != "models"}, name)
        for model in extra_models.keys() & expected["models"].keys():
            check_fields(extra_models[model], expected["models"][model], f"{name}.models.{model}")
    mcp = data.get("mcp", {})
    if not isinstance(mcp, dict):
        fail(f"Invalid Kilo MCP configuration in {path}")
    if "servers" in mcp:
        fail(f"Kilo V2 mcp.servers envelope requires manual inspection: {path}")
    if "aperture" in mcp:
        check_fields(mcp["aperture"], desired["mcp"]["aperture"], "mcp.aperture")


def kilo_project_roots(project_root):
    parents = (project_root, *project_root.parents)
    try:
        result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=project_root,
                                capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return list(parents), []
    if result.returncode:
        return list(parents), []
    worktree = Path(result.stdout.strip())
    if not worktree.is_absolute() or worktree not in parents:
        fail("Cannot safely inspect Kilo project worktree")
    active = list(parents[:parents.index(worktree) + 1])
    listing = subprocess.run(["git", "worktree", "list", "--porcelain", "-z"],
                             cwd=project_root, capture_output=True, check=False)
    if listing.returncode:
        fail("Cannot inspect Kilo primary worktree configuration")
    fields = listing.stdout.split(b"\0\0", 1)[0].split(b"\0")
    if b"bare" in fields:
        return active, []
    paths = [field[9:] for field in fields if field.startswith(b"worktree ")]
    if len(paths) != 1:
        fail("Cannot inspect Kilo primary worktree configuration")
    primary = Path(os.fsdecode(paths[0]))
    if primary == worktree:
        return active, []
    relative = project_root.relative_to(worktree)
    mirror = primary / relative
    return active, [parent for parent in (mirror, *mirror.parents)
                    if parent == primary or primary in parent.parents]


def check_kilo_active_org(home):
    # Kilo strips CR/LF from all resolved XDG roots and trims its home root.
    for name in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
        value = os.environ.get(name, "")
        if ("\r" in value or "\n" in value
                or (name == "HOME" and re.search(r"^[\s\ufeff]|[\s\ufeff]$", value))):
            fail(f"{name} contains whitespace Kilo would normalize; resolve it before using --aperture")
    if "KILO_TEST_HOME" in os.environ:
        fail("KILO_TEST_HOME is set; resolve Kilo config precedence before using --aperture")
    if os.environ.get("KILO_DB"):
        fail("KILO_DB is set; resolve Kilo account database precedence before using --aperture")
    data = safe_path(Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share"))
    database = safe_path(data / "kilo/kilo.db")
    companions = [safe_path(Path(str(database) + suffix)) for suffix in ("-wal", "-shm", "-journal")]

    def check_companions():
        if any(path.exists() for path in companions):
            fail("Kilo account database has active or uncheckpointed journal files; close Kilo before using --aperture")

    check_companions()
    if not database.exists():
        return
    if not database.is_file():
        fail(f"Expected a regular Kilo account database: {database}")
    try:
        before = database.stat()
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(account_state)")}
            if not {"id", "active_account_id"}.issubset(columns):
                fail("Cannot inspect Kilo account database schema; resolve it before using --aperture")
            if "active_org_id" in columns:
                row = db.execute(
                    "SELECT active_account_id, active_org_id FROM account_state WHERE id = 1"
                ).fetchone()
                if row and row[0] and row[1]:
                    fail("Active Kilo Cloud organization may override Aperture; deselect it before using --aperture")
            else:
                row = db.execute("SELECT active_account_id FROM account_state WHERE id = 1").fetchone()
                if row and row[0]:
                    fail("Legacy Kilo account state requires manual inspection before using --aperture")
        after = database.stat()
    except (OSError, sqlite3.Error):
        fail("Cannot safely inspect Kilo account database before using --aperture")
    check_companions()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        fail("Kilo account database changed during inspection; retry after closing Kilo")


def check_kilo_legacy_mcp(path, snapshots):
    path = safe_path(path)
    content = read_file(path, preserve_newlines=True)
    snapshots.append((path, content))
    if content is None:
        return
    try:
        data = json.loads(content, object_pairs_hook=unique_object,
                          parse_constant=lambda value: fail(f"Invalid JSON constant: {value}"))
    except (ValueError, TypeError):
        fail(f"Invalid Kilo legacy MCP configuration in {path}")
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        fail(f"Invalid Kilo legacy MCP configuration in {path}")
    servers = data.get("mcpServers", {})
    if "aperture" not in servers:
        return
    server = servers["aperture"]
    if (not isinstance(server, dict)
            or set(server) - {"type", "url", "headers", "disabled"}
            or server.get("type") not in ("streamable-http", "sse")
            or server.get("url") != "https://ai.corp.ts.net/v1/mcp"
            or server.get("headers", {}) != {}
            or server.get("disabled", False) is not False):
        fail(f"Conflicting Kilo legacy aperture MCP server in {path}")


def check_kilo_auth(home, snapshots):
    if "KILO_AUTH_CONTENT" in os.environ:
        fail("KILO_AUTH_CONTENT is set; resolve Kilo auth precedence before using --aperture")
    data_root = safe_path(Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share"))
    path = safe_path(data_root / "kilo/auth.json")
    content = read_file(path, preserve_newlines=True)
    snapshots.append((path, content))
    if content is None:
        return
    try:
        data = json.loads(content, object_pairs_hook=unique_object,
                          parse_constant=lambda value: fail("Invalid JSON constant"))
    except (ValueError, TypeError):
        fail("Cannot safely inspect Kilo auth store; resolve it before using --aperture")
    if not isinstance(data, dict):
        fail("Cannot safely inspect Kilo auth store; resolve it before using --aperture")
    for entry in data.values():
        if not isinstance(entry, dict) or entry.get("type") not in ("api", "oauth"):
            fail("Kilo auth store contains a remote or unrecognized configuration source; "
                 "resolve it before using --aperture")


def plan_kilo(home, config):
    check_kilo_active_org(home)
    for name in ("KILO_CONFIG", "KILO_CONFIG_DIR", "KILO_CONFIG_CONTENT",
                 "KILO_TEST_MANAGED_CONFIG_DIR"):
        if os.environ.get(name):
            fail(f"{name} is set; resolve Kilo config precedence before using --aperture")
    root = safe_path(config / "kilo")
    for path in reversed((root, *root.parents)):
        if path.exists() and not path.is_dir():
            fail(f"Expected a directory: {path}")
    snapshots = []
    check_kilo_auth(home, snapshots)
    pending = []
    desired = kilo_desired()
    global_root = root
    legacy = safe_path(global_root / "config")
    if legacy.exists():
        fail(f"Kilo legacy config requires manual inspection: {legacy}")
    snapshots.append((legacy, None))
    project_root = safe_path(Path.cwd())
    names = ("kilo.json", "kilo.jsonc", "opencode.json", "opencode.jsonc")
    for directory in (".kilocode", ".kilo"):
        check_kilo_legacy_mcp(project_root / directory / "mcp.json", snapshots)
    check_kilo_legacy_mcp(
        home / ".config/Code/User/globalStorage/kilocode.kilo-code/settings/mcp_settings.json",
        snapshots,
    )
    active, primary = kilo_project_roots(project_root)
    roots = [global_root, *(path for parent in active
                            for path in (parent, parent / ".kilocode", parent / ".kilo")),
             *(path for parent in primary for path in (parent / ".kilocode", parent / ".kilo")),
             home / ".kilocode", home / ".kilo", KILO_MANAGED_ROOT]
    paths = list(dict.fromkeys([safe_path(global_root / "config.json"),
                                *(safe_path(root / name) for root in roots for name in names)]))
    managed = global_root / "kilo.jsonc"
    marker = safe_path(global_root / ".bash-permission-migrated")
    marker_content = read_file(marker, preserve_newlines=True)
    snapshots.append((marker, marker_content))
    global_paths = [safe_path(global_root / name) for name in ("config.json", *names)]
    global_contents = {path: read_file(path, preserve_newlines=True) for path in global_paths}
    fresh = marker_content is None
    for path, content in global_contents.items():
        if content is not None:
            data = parse_jsonc(content.lstrip("\ufeff"), path, kind="Kilo")
            if not isinstance(data, dict) or set(data) - {"$schema"}:
                fresh = False
    if fresh:
        desired["permission"] = {"bash": "ask"}
    for path in paths:
        writable = path == managed
        content = global_contents[path] if path in global_contents else read_file(path, preserve_newlines=True)
        if content is None:
            if writable:
                pending.append((path, json.dumps(desired, indent=2, ensure_ascii=False) + "\n", content))
            snapshots.append((path, content))
            continue
        source = content[1:] if content.startswith("\ufeff") else content
        data = parse_jsonc(source, path, kind="Kilo")
        check_kilo_schema(data, path)
        check_kilo_managed_overrides(data, desired, path)
        if (path in global_contents or path.parent == KILO_MANAGED_ROOT) and "model" in data:
            merge_kilo_values(data["model"], desired["model"], f"{path}.model")
        if re.search(r"\{(?:env|file):", source):
            fail(f"Kilo substitutions require manual precedence inspection: {path}")
        disabled = data.get("disabled_providers", [])
        if not isinstance(disabled, list) or not all(isinstance(item, str) for item in disabled):
            fail(f"Invalid Kilo disabled_providers in {path}")
        if set(disabled).intersection(KILO_PROVIDER_IDS):
            fail(f"Kilo Aperture provider disabled in {path}")
        enabled = data.get("enabled_providers")
        if "enabled_providers" in data:
            if not isinstance(enabled, list) or not all(isinstance(item, str) for item in enabled):
                fail(f"Invalid Kilo enabled_providers in {path}")
            if writable:
                desired["enabled_providers"] = [*enabled, *(name for name in KILO_PROVIDER_IDS if name not in enabled)]
            elif not set(KILO_PROVIDER_IDS).issubset(enabled):
                fail(f"Kilo enabled_providers restricts Aperture in {path}; resolve it manually")
        snapshots.append((path, content))
        if writable:
            base = copy.deepcopy(data)
            if enabled is not None:
                base["enabled_providers"] = desired["enabled_providers"]
            merged = merge_kilo_values(base, desired, str(path))
            if merged != data:
                pending.append((path, merge_pi_models_text(content, path, data, merged,
                                                           allow_trailing=True), content))
        else:
            for key in ("provider", "mcp"):
                if key in data:
                    merge_kilo_values(data[key], desired[key], f"{path}.{key}")
    return snapshots, pending


def check_pi_install(home):
    local_bin = safe_path(home / ".local/bin")
    target = safe_path(local_bin / "pi")
    release_dir = safe_path(home / ".local/share/dotfiles-sandbox" / f"pi-{PI_VERSION}")
    for path in (local_bin, release_dir.parent, *release_dir.parents):
        if path.exists() and not path.is_dir():
            fail(f"Expected a directory: {path}")
    if target.exists() or release_dir.exists():
        fail(f"Existing Pi executable or incomplete installation: {target}, {release_dir}")
    if os.uname().machine not in PI_ASSETS:
        fail("Pi requires Linux x86_64 or aarch64")
    return local_bin, target, release_dir


def install_pi(home):
    with private_creation_umask():
        install_pi_private(home)


def install_pi_private(home):
    local_bin, target, release_dir = check_pi_install(home)
    asset, expected = PI_ASSETS[os.uname().machine]
    ensure_private_directory(release_dir.parent)
    ensure_private_directory(local_bin)
    with private_creation_umask():
        release_dir.mkdir(mode=0o700)
    try:
        archive = release_dir / "release.tar.gz"
        url = f"https://github.com/earendil-works/pi/releases/download/v{PI_VERSION}/{asset}"
        subprocess.run(["curl", "-fsSL", "--output", str(archive), url], check=True)
        digest = hashlib.sha256()
        with archive.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            fail("Pi release checksum mismatch; refusing to install")
        with tarfile.open(archive, "r:gz") as release:
            members = release.getmembers()
            names = set()
            total = 0
            for member in members:
                parts = Path(member.name).parts
                if (not parts or parts[0] != "pi" or member.name.startswith("/")
                        or ".." in parts or member.name in names
                        or not (member.isdir() or member.isfile())):
                    fail("Unexpected Pi release archive contents")
                names.add(member.name)
                total += member.size
                if total > 512 * 1024 * 1024:
                    fail("Pi release archive is too large")
            for member in members:
                destination = release_dir.joinpath(*Path(member.name).parts)
                if member.isdir():
                    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    with release.extractfile(member) as source, destination.open("xb") as output:
                        shutil.copyfileobj(source, output)
                    destination.chmod(0o700 if member.mode & 0o111 else 0o600)
        archive.unlink()
        binary = release_dir / "pi/pi"
        if not binary.is_file() or not os.access(binary, os.X_OK):
            fail("Pi release does not contain an executable")
        result = subprocess.run([str(binary), "--version"], check=True, capture_output=True,
                                text=True, env={"HOME": str(release_dir), "TMPDIR": str(release_dir),
                                                "PATH": os.defpath})
        if result.stdout.strip() != PI_VERSION:
            fail("Installed Pi reports an unexpected version")
        os.symlink(binary, target)
    except BaseException:
        shutil.rmtree(release_dir)
        raise
    print(f"Installed Pi {PI_VERSION} to {target}")


def probe_pi(executable):
    executable = Path(executable).resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail(f"Pi executable is unavailable: {executable}")
    launch_dir = executable.parent
    launcher = launch_dir / "pi-launcher.js"
    managed_root = launch_dir.parent / "install"
    manifest_path = None
    command = [str(executable), "--version"]
    if launcher.is_file():
        marker_path = managed_root / "managed-install.json"
        marker = json.loads(marker_path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
        if not isinstance(marker, dict) or (marker.get("kind"), marker.get("schemaVersion"), marker.get("layout")) != (
            "pi-managed-install", 1, "releases-v1"
        ):
            fail(f"Unrecognized managed Pi marker: {marker_path}")
        version = (managed_root / "current-version").read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", version):
            fail(f"Invalid managed Pi version in {managed_root / 'current-version'}")
        package = managed_root / "releases" / version / "node_modules/@earendil-works/pi-coding-agent"
        manifest_path = package / "package.json"
    else:
        for directory in (launch_dir, *list(launch_dir.parents)[:5]):
            candidate = directory / "package.json"
            if candidate.is_file():
                try:
                    manifest = json.loads(candidate.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
                except ValueError:
                    continue
                if isinstance(manifest, dict) and manifest.get("name") == "@earendil-works/pi-coding-agent":
                    manifest_path = candidate
                    break
    if manifest_path is None:
        fail(f"Cannot safely identify Pi at {executable}; use a standalone, npm, or managed Pi installation.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
    if not isinstance(manifest, dict) or manifest.get("name") != "@earendil-works/pi-coding-agent":
        fail(f"Unexpected Pi package metadata: {manifest_path}")
    version = manifest.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", version):
        fail(f"Cannot determine Pi version from {manifest_path}")
    bin_value = manifest.get("bin")
    bin_path = bin_value.get("pi") if isinstance(bin_value, dict) else bin_value
    if not isinstance(bin_path, str) or not bin_path:
        fail(f"Missing Pi entrypoint in {manifest_path}")
    entry = (manifest_path.parent / bin_path).resolve()
    try:
        entry.relative_to(manifest_path.parent.resolve())
    except ValueError:
        fail(f"Pi entrypoint escapes its package: {manifest_path}")
    if launcher.is_file():
        recorded = (managed_root / "current-version").read_text(encoding="utf-8").strip()
        if version != recorded or not entry.is_file():
            fail(f"Managed Pi release does not match {managed_root / 'current-version'}")
        node = shutil.which("node", path=os.environ.get("PATH"))
        if not node:
            fail("Node.js is required on PATH to safely probe the existing managed Pi release.")
        command = [node, str(entry), "--version"]
    elif entry != executable:
        with executable.open("rb") as source:
            is_standalone = source.read(4) == b"\x7fELF"
        if executable.parent != manifest_path.parent or not is_standalone:
            fail(f"Pi executable does not match {manifest_path}")
    env = {"HOME": "/proc/self", "PI_CODING_AGENT_DIR": "/proc/self",
           "PI_PACKAGE_DIR": "/proc/self", "XDG_CONFIG_HOME": "/proc/self",
           "XDG_DATA_HOME": "/proc/self", "XDG_CACHE_HOME": "/proc/self",
           "TMPDIR": "/proc/self", "PI_OFFLINE": "1", "PATH": os.environ.get("PATH", os.defpath)}
    result = subprocess.run(command, cwd="/proc", env=env, capture_output=True, text=True, check=True)
    if result.stdout.strip() not in ("0.0.0", version):
        fail(f"Pi version probe does not match {manifest_path}")
    print(version)


def pi_json(path, *, allow_bom=True):
    existing = read_file(path, preserve_newlines=True)
    if existing is None:
        return None, {}
    try:
        content = existing[1:] if allow_bom and existing.startswith("\ufeff") else existing
        value = json.loads(content, object_pairs_hook=unique_object,
                           parse_constant=lambda value: fail(f"Invalid JSON constant: {value}"))
    except ValueError as error:
        fail(f"Invalid JSON in {path}: {error}")
    if not isinstance(value, dict):
        fail(f"Expected a JSON object in {path}")
    return existing, value


def pi_models_jsonc(text, path, *, allow_trailing=False, include_trailing=False):
    chars = list(text)
    if chars and chars[0] == "\ufeff":
        chars[0] = " "
    index = 0
    in_string = escaped = False
    while index < len(chars):
        char = chars[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
        elif char == '"':
            in_string = True
            index += 1
        elif char == "/" and index + 1 < len(chars) and chars[index + 1] in ("/", "*"):
            if chars[index + 1] == "*":
                end = text.find("*/", index + 2)
                if end < 0:
                    fail(f"Unterminated Pi models comment in {path}")
                end += 2
            else:
                end = index + 2
                while end < len(chars) and chars[end] not in "\r\n":
                    end += 1
            for position in range(index, end):
                if chars[position] not in "\r\n":
                    chars[position] = " "
            index = end
        else:
            index += 1
    trailing = set()
    if allow_trailing:
        in_string = escaped = False
        for index, char in enumerate(chars):
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char == ",":
                following = index + 1
                while following < len(chars) and chars[following] in " \t\r\n":
                    following += 1
                if following < len(chars) and chars[following] in "}]":
                    previous = index - 1
                    while previous >= 0 and chars[previous] in " \t\r\n":
                        previous -= 1
                    if previous < 0 or chars[previous] in "[{,:":
                        fail(f"Invalid trailing comma in {path}")
                    trailing.add(index)
                    chars[index] = " "
    masked = "".join(chars)
    try:
        value = json.loads(masked, object_pairs_hook=unique_object,
                           parse_constant=lambda value: fail(f"Invalid JSON constant: {value}"))
    except ValueError as error:
        fail(f"Invalid Pi models JSONC in {path}: {error}")
    if not isinstance(value, dict):
        fail(f"Expected a JSON object in {path}")
    return (masked, value, trailing) if include_trailing else (masked, value)


def merge_pi_models_text(text, path, original, desired, *, allow_trailing=False):
    masked, parsed, trailing = pi_models_jsonc(text, path, allow_trailing=allow_trailing,
                                              include_trailing=True)
    if parsed != original:
        fail(f"Pi models changed while planning: {path}")
    decoder = json.JSONDecoder()

    def space(index):
        while index < len(masked) and masked[index] in " \t\r\n":
            index += 1
        return index

    def node(index):
        index = space(index)
        if masked[index] == "{":
            children = {}
            index = space(index + 1)
            while masked[index] != "}":
                key, index = decoder.raw_decode(masked, index)
                index = space(index)
                child, index = node(index + 1)
                children[key] = child
                index = space(index)
                if masked[index] == ",":
                    index = space(index + 1)
                else:
                    break
            return ("object", index, children), index + 1
        if masked[index] == "[":
            children = []
            index = space(index + 1)
            while masked[index] != "]":
                child, index = node(index)
                children.append(child)
                index = space(index)
                if masked[index] == ",":
                    index = space(index + 1)
                else:
                    break
            return ("array", index, children), index + 1
        _, end = decoder.raw_decode(masked, index)
        return ("value", end, None), end

    tree, _ = node(0)
    inserts = []
    newline = "\r\n" if "\r\n" in text else "\n"

    def collect(old, new, current):
        kind, end, children = current
        if isinstance(old, dict) and isinstance(new, dict) and kind == "object":
            for key, value in old.items():
                collect(value, new[key], children[key])
            added = [f"{json.dumps(key, ensure_ascii=False)}: {json.dumps(value, ensure_ascii=False)}"
                     for key, value in new.items() if key not in old]
        elif isinstance(old, list) and isinstance(new, list) and kind == "array":
            if new[:len(old)] != old:
                fail(f"Cannot safely merge Pi models in {path}")
            added = [json.dumps(value, ensure_ascii=False) for value in new[len(old):]]
        elif old == new:
            return
        else:
            fail(f"Cannot safely merge Pi models in {path}")
        if added:
            previous = end - 1
            while previous >= 0 and masked[previous] in " \t\r\n":
                previous -= 1
            has_trailing = any(previous < position < end for position in trailing)
            inserts.append((end, ("," if old and not has_trailing else "") + newline +
                            ("," + newline).join(added) + newline))

    collect(original, desired, tree)
    for position, addition in sorted(inserts, reverse=True):
        text = text[:position] + addition + text[position:]
    if pi_models_jsonc(text, path, allow_trailing=allow_trailing)[1] != desired:
        fail(f"Pi models merge validation failed in {path}")
    return text


def pi_adapter_version_matches(spec):
    if not spec or (re.fullmatch(r"[a-zA-Z][a-zA-Z0-9._-]*", spec)
                    and not re.match(r"[vV]\d", spec)):
        return True
    version = (7, 0, 1)

    def matches(term):
        match = re.fullmatch(r"(\^|~|>=|<=|>|<|=)?v?(\d+|[xX*])(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?", term)
        if not match:
            fail("Cannot safely verify Pi MCP adapter npm version specifier; use a compatible version.")
        op = match.group(1) or ""
        fields = match.groups()[1:]
        parts = []
        wildcard = False
        for field in fields:
            if field is None or field in ("x", "X", "*"):
                wildcard = True
            elif wildcard:
                fail("Cannot safely verify Pi MCP adapter npm version specifier; use a compatible version.")
            else:
                parts.append(int(field))
        if not parts:
            return op not in ("<", ">")
        base = tuple((parts + [0, 0, 0])[:3])
        if op == "^":
            major, minor, patch = base
            upper = ((major + 1, 0, 0) if major else
                     (0, minor + 1, 0) if minor or len(parts) == 2 else (0, 0, patch + 1))
            return base <= version < upper
        if op == "~":
            upper = (base[0] + 1, 0, 0) if len(parts) == 1 else (base[0], base[1] + 1, 0)
            return base <= version < upper
        if len(parts) < 3:
            upper = ((base[0] + 1, 0, 0) if len(parts) == 1 else (base[0], base[1] + 1, 0))
            return {"": base <= version < upper, "=": base <= version < upper,
                    ">=": version >= base, ">": version >= upper,
                    "<": version < base, "<=": version < upper}[op]
        return {"": version == base, "=": version == base, ">=": version >= base,
                ">": version > base, "<": version < base, "<=": version <= base}[op]

    alternatives = spec.split("||")
    results = []
    for alternative in alternatives:
        terms = alternative.split()
        if not terms:
            fail("Cannot safely verify Pi MCP adapter npm version specifier; use a compatible version.")
        results.append(all([matches(term) for term in terms]))
    return any(results)


class PiPathSnapshot:
    def __init__(self, state):
        self.state = state


def pi_resource_state(path):
    try:
        return pi_resource_state_checked(path)
    except (OSError, RuntimeError, ValueError):
        fail("Cannot safely inspect a Pi package resource path; resolve it manually.")


def pi_resource_state_checked(path):
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            fail(f"Cannot safely inspect Pi resource path: {path}")
        safe_path(resolved)
        return ("missing", str(resolved))
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        fail(f"Cannot safely inspect Pi resource path: {path}")
    safe_path(resolved)
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns, str(resolved))


def snapshot_pi_resource(path, snapshots):
    state = pi_resource_state(path)
    snapshots.append((path, PiPathSnapshot(state)))
    return state[0] != "missing"


def check_pi_package_manifest(candidate, snapshots, kind):
    try:
        return check_pi_package_manifest_checked(candidate, snapshots, kind)
    except OSError:
        fail("Cannot safely inspect a Pi package manifest; resolve it manually.")


def check_pi_package_manifest_checked(candidate, snapshots, kind):
    if not snapshot_pi_resource(candidate, snapshots):
        return
    try:
        candidate = candidate.resolve()
    except (OSError, RuntimeError):
        return
    if not candidate.is_file():
        snapshot_pi_resource(candidate, snapshots)
        return
    try:
        content = read_file(candidate, preserve_newlines=True)
        if content is None:
            snapshot_pi_resource(candidate, snapshots)
            return
        snapshots.append((candidate, content))
        manifest = json.loads(content[1:] if content.startswith("\ufeff") else content)
    except (OSError, UnicodeError, ValueError):
        return
    if isinstance(manifest, dict) and manifest.get("name") == "pi-mcp-adapter":
        fail(f"Cannot verify a {kind} pi-mcp-adapter package; use the supported npm package or configure it manually.")


def pi_git_parts(source):
    hosts = {"github": "github.com", "gitlab": "gitlab.com", "bitbucket": "bitbucket.org",
             "gist": "gist.github.com", "sourcehut": "git.sr.ht"}
    known = set(hosts.values())

    def ambiguous():
        fail("Cannot safely inspect Pi Git source; use a recognizable package URL or resolve it manually.")

    def decode(value):
        if re.search(r"%(?![0-9a-fA-F]{2})", value):
            ambiguous()
        try:
            return unquote(value, errors="strict")
        except UnicodeError:
            ambiguous()

    def check_raw_path(path):
        if any(part in ("", ".", "..") for part in path.split("/")):
            ambiguous()
        for delimiter in ("@", "?", "#"):
            if delimiter in path and "/" in path.split(delimiter, 1)[1]:
                ambiguous()

    prefixed = source.startswith("git:")
    value = source[4:].strip() if prefixed else source
    if "%" in value:
        if "pi-mcp-adapter" in unquote(value).lower():
            fail("Cannot verify a Git pi-mcp-adapter source; use the supported npm package or configure it manually.")
        ambiguous()
    if re.search(r"\s", value) or "\\" in value:
        ambiguous()
    shortcut = re.match(r"^(github|gitlab|bitbucket|gist|sourcehut):(.*)$", value)
    hosted = False
    kind = None
    protocol = None
    implicit_git_url = False
    if shortcut:
        kind, path = shortcut.groups()
        check_raw_path(path)
        if "?" in path or (kind == "gist" and "/" not in path and "@" in path):
            ambiguous()
        host, hosted = hosts[kind], True
        path = re.split(r"[?#]", path, maxsplit=1)[0]
    else:
        scp = re.fullmatch(r"git@([^:]+):(.+)", value)
        if scp:
            host, path = scp.groups()
            check_raw_path(path)
            protocol = "git+ssh"
            if host != host.lower() or ":" in path:
                ambiguous()
        else:
            implicit_git_url = value.startswith("//") and source.startswith("git://")
            if implicit_git_url:
                value = "https:" + value
            if re.match(r"^(?:https?|ssh|git|git\+https|git\+ssh)://", value):
                try:
                    parsed = urlsplit(value)
                    host, path = parsed.hostname, parsed.path[1:] if parsed.path.startswith("/") else parsed.path
                    protocol = parsed.scheme
                    _ = parsed.port
                except ValueError:
                    ambiguous()
                check_raw_path(path)
                if "/" in parsed.query or "/" in parsed.fragment:
                    ambiguous()
                if not host:
                    ambiguous()
                raw_host = parsed.netloc.rsplit("@", 1)[-1].split(":", 1)[0]
                if protocol not in ("http", "https") and raw_host != raw_host.lower():
                    ambiguous()
                if protocol in ("http", "https") and re.search(r"(?:^|\.)(?:[0-9]+|0x[0-9a-f]+)$", host):
                    octets = host.split(".")
                    if (len(octets) != 4 or any(not re.fullmatch(r"0|[1-9][0-9]{0,2}", part)
                                                or int(part) > 255 for part in octets)):
                        ambiguous()
            elif prefixed and re.fullmatch(r"[^./:@?#\s][^/:@?#\s]*/[^/:?#\s]+(?:[#?].*)?", value):
                check_raw_path(value)
                if "?" in value:
                    ambiguous()
                host, path, hosted, kind = "github.com", re.split(r"[?#]", value, maxsplit=1)[0], True, "github"
            elif prefixed and "/" in value:
                host, path = value.split("/", 1)
                check_raw_path(path)
                if not host or ("." not in host and host != "localhost"):
                    ambiguous()
            else:
                ambiguous()

        if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            ambiguous()
        domain = host.lower()
        domain = domain[4:] if domain.startswith("www.") else domain
        if domain in known:
            kind = next(name for name, name_host in hosts.items() if name_host == domain)
            allowed = (protocol is None or protocol in ("https", "git+https", "git+ssh")
                       or (protocol == "ssh" and domain != "git.sr.ht")
                       or (domain in ("github.com", "gist.github.com") and protocol == "git")
                       or (domain == "github.com" and protocol == "http"))
            if allowed:
                host, hosted = domain, True
        if implicit_git_url and not hosted:
            ambiguous()
        if hosted:
            if kind == "gitlab" and not shortcut and path.endswith("/"):
                ambiguous()
            path = re.split(r"[?#]", path, maxsplit=1)[0]
        elif protocol is None and ("#" in path or "?" in path):
            ambiguous()

    if "@" in path:
        before, ref = path.split("@", 1)
        if not before or not ref:
            ambiguous()
        path = before
    if hosted:
        segments = path.split("/")
        if kind in ("github", "bitbucket", "sourcehut", "gist") and not shortcut:
            if kind == "gist" and len(segments) == 1:
                segments.insert(0, "null")
            if len(segments) > 2:
                if kind == "github" and segments[2] == "tree":
                    segments = segments[:2]
                elif all(not segment for segment in segments[2:]):
                    segments = segments[:2]
                else:
                    ambiguous()
        if kind == "gist" and len(segments) == 1:
            segments.insert(0, "null")
        if kind == "gitlab" and ("/-/" in path or "/archive.tar.gz" in path):
            ambiguous()
        path = decode("/".join(segments))
    path = path[:-4] if path.endswith(".git") else path
    path = path.rstrip("/")
    decoded = decode(path)
    if (not path or path.startswith("/") or "\0" in path or "\\" in path
            or decoded.startswith("/") or "\0" in decoded or "\\" in decoded
            or any(part in ("", ".", "..") for part in path.split("/"))
            or any(part in (".", "..") for part in decoded.split("/"))
            or len(path.split("/")) < 2):
        ambiguous()
    return host, path


def check_pi_non_npm_adapter(agent, source, snapshots):
    source = source.strip()
    remote = source.startswith("git:") or re.match(r"^(?:https?|ssh)://", source)
    if remote:
        host, path = pi_git_parts(source)
        if path.rsplit("/", 1)[-1].lower() == "pi-mcp-adapter":
            fail("Cannot verify a Git pi-mcp-adapter source; use the supported npm package or configure it manually.")
        candidate = agent / "git" / host / path / "package.json"
    else:
        if re.match(r"(?i)^(?:https?|ssh|git):", source):
            fail("Cannot safely inspect Pi Git source; use a recognizable package URL or resolve it manually.")
        if source.startswith("file://"):
            try:
                parsed = urlsplit(source)
            except ValueError:
                fail("Cannot safely inspect Pi local package source; resolve it manually.")
            if parsed.netloc not in ("", "localhost"):
                return
            source = unquote(parsed.path)
        source = os.path.expanduser(source)
        path = Path(source)
        candidate_path = path if path.is_absolute() else agent / path
        candidate_path = Path(os.path.abspath(candidate_path))
        if candidate_path.name.lower() == "pi-mcp-adapter":
            fail("Cannot verify a local pi-mcp-adapter source; use the supported npm package or configure it manually.")
        if not snapshot_pi_resource(candidate_path, snapshots):
            check_pi_package_manifest(candidate_path.parent / "package.json", snapshots, "non-npm")
            return
        try:
            candidate_path = candidate_path.resolve()
        except (OSError, RuntimeError):
            return
        if not candidate_path.exists():
            snapshot_pi_resource(candidate_path, snapshots)
            return
        if candidate_path.name.lower() == "pi-mcp-adapter":
            fail("Cannot verify a local pi-mcp-adapter source; use the supported npm package or configure it manually.")
        candidate = (candidate_path if candidate_path.is_dir() else candidate_path.parent) / "package.json"
    check_pi_package_manifest(candidate, snapshots, "non-npm")


def pi_npm_package(package):
    source = package.get("source") if isinstance(package, dict) else package
    if not isinstance(source, str) or not source.startswith("npm:"):
        return None
    npm_spec = source[len("npm:"):].strip()
    match = re.fullmatch(r"(@?[^@]+(?:/[^@]+)?)(?:@(.+))?", npm_spec)
    name = match.group(1) if match else npm_spec
    version = match.group(2).strip() if match and match.group(2) else None
    return source, npm_spec, name, version


def pi_project_npm_packages(agent, settings):
    packages = settings.get("packages", [])
    if not isinstance(packages, list):
        fail(f"Expected Pi packages to be a list in {agent / 'settings.json'}")
    selected = {}
    for index, package in enumerate(packages):
        parsed = pi_npm_package(package)
        if parsed is not None:
            selected[parsed[2]] = (index, isinstance(package, dict) and package.get("autoload") is False)
    return selected


def pi_adapter_active(agent, settings, snapshots, project_packages, *, project=False):
    packages = settings.get("packages", [])
    if not isinstance(packages, list):
        fail(f"Expected Pi packages to be a list in {agent / 'settings.json'}")
    found = False
    seen = set()
    for index, package in enumerate(packages):
        source = package.get("source") if isinstance(package, dict) else package
        if not isinstance(source, str):
            continue
        parsed = pi_npm_package(package)
        if parsed is None:
            check_pi_non_npm_adapter(agent, source, snapshots)
            continue
        source, npm_spec, name, version = parsed
        selected = project_packages.get(name)
        if project:
            if selected[0] != index:
                continue
        elif selected is not None:
            if not selected[1]:
                continue
        elif name in seen:
            continue
        seen.add(name)
        if name == "pi-mcp-adapter":
            if isinstance(package, dict) and any(key != "source" for key in package):
                fail("Cannot verify filtered Pi MCP adapter resources; resolve the package configuration manually.")
            if not pi_adapter_version_matches(version):
                fail("Pi MCP adapter source does not accept installed version 7.0.1; resolve it manually.")
            found = True
        elif npm_spec.startswith("pi-mcp-adapter@"):
            fail("Cannot safely identify Pi MCP adapter npm source; resolve it manually.")
        elif version and re.match(r"npm:\s*pi-mcp-adapter(?:@|$)", version):
            fail("Cannot verify an npm alias for pi-mcp-adapter; use the supported npm package or configure it manually.")
        elif re.fullmatch(r"(?:@[A-Za-z0-9._~-]+/)?[A-Za-z0-9._~-]+", name) and not any(
            part in (".", "..") for part in name.split("/")
        ):
            package_path = agent / "npm/node_modules" / name
            if snapshot_pi_resource(package_path, snapshots):
                check_pi_package_manifest(package_path / "package.json", snapshots, "renamed npm")
    extensions = settings.get("extensions", [])
    if any("pi-mcp-adapter" in entry for entry in extensions):
        fail("Cannot verify a manually loaded Pi MCP adapter extension; configure Aperture manually.")
    if not found:
        return False
    manifest_path = safe_path(agent / "npm/node_modules/pi-mcp-adapter/package.json")
    content, manifest = pi_json(manifest_path)
    snapshots.append((manifest_path, content))
    if manifest.get("name") != "pi-mcp-adapter" or manifest.get("version") != "7.0.1":
        fail(f"Pi MCP adapter must be installed as verified version 7.0.1 at {manifest_path}; preserve and resolve it manually.")
    return True


def pi_glob_may_match(pattern, candidates):
    # Replace minimatch constructs we cannot reproduce with wildcards, which
    # over-approximate matches (including across path separators).
    broadened = []
    uncertain = False
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            broadened.append("*")
            uncertain = True
            break
        if char in "[{(":
            if char == "(" and broadened and index and pattern[index - 1] in "@+?!*":
                broadened.pop()
            opening, closing = char, {"[": "]", "{": "}", "(": ")"}[char]
            depth = 1
            index += 1
            while index < len(pattern) and depth:
                if pattern[index] == "\\":
                    index = len(pattern)
                    break
                if pattern[index] == opening:
                    depth += 1
                elif pattern[index] == closing:
                    depth -= 1
                index += 1
            broadened.append("*")
            uncertain = True
            continue
        if char in "]})":
            broadened.append("*")
            uncertain = True
        elif char == "?":
            broadened.append("*")
            uncertain = True
        else:
            broadened.append(char)
        index += 1
    approximate = "".join(broadened)
    if "//" in approximate:
        approximate = re.sub(r"/+", "/", approximate)
        uncertain = True
    parts = approximate.split("/")
    for index in range(len(parts) - 1, -1, -1):
        if parts[index] in (".", ".."):
            approximate = "*" + "/".join(parts[index + 1:])
            uncertain = True
            break
    if "**/" in approximate:
        approximate = approximate.replace("**/", "*")
        uncertain = True
    return any(fnmatch.fnmatchcase(candidate, approximate) for candidate in candidates), uncertain


def pi_builtin_mcp_disabled(extensions, base, *, project=False):
    path = "builtin:mcp"
    relative = os.path.relpath(path, base)
    enabled = True
    project_override = None
    excluded = included = force_excluded = False
    for pattern in extensions:
        if not pattern or pattern[0] not in "!+-":
            continue
        op, target = pattern[0], pattern[1:]
        if target.startswith("file://"):
            try:
                url = urlsplit(target)
            except ValueError:
                fail("Cannot safely verify Pi built-in MCP extension pattern; resolve it manually.")
            if url.netloc not in ("", "localhost") or url.query or url.fragment:
                fail("Cannot safely verify Pi built-in MCP extension pattern; resolve it manually.")
            target = unquote(url.path)
        elif target == "~" or target.startswith("~/"):
            target = os.path.expanduser(target)
        normalized = target[2:] if op != "!" and target.startswith(("./", ".\\")) else target
        if op == "!":
            if normalized.startswith("!"):
                fail("Cannot safely verify Pi built-in MCP extension pattern; resolve it manually.")
            candidates = (path, relative)
            alternatives = [normalized]
            while (not any(char in normalized for char in "\\[()")
                   and any("{" in value or "}" in value for value in alternatives)):
                expanded = []
                for value in alternatives:
                    brace = re.search(r"\{([^{}]*,[^{}]*)\}", value)
                    if brace:
                        expanded.extend(value[:brace.start()] + item + value[brace.end():]
                                        for item in brace.group(1).split(","))
                    elif "{" in value or "}" in value:
                        expanded.append(value)
                    else:
                        expanded.append(value)
                if expanded == alternatives:
                    break
                alternatives = expanded
                if len(alternatives) > 64:
                    fail("Cannot safely verify Pi built-in MCP extension pattern; resolve it manually.")
            matched = False
            for value in alternatives:
                could_match, uncertain = pi_glob_may_match(value, candidates)
                if could_match and uncertain:
                    fail("Cannot safely verify Pi built-in MCP extension pattern; resolve it manually.")
                matched = matched or could_match
        else:
            matched = normalized in (path, relative)
        if not matched:
            continue
        if project:
            project_override = op == "+"
        elif op == "!":
            excluded = True
        elif op == "+":
            included = True
        else:
            force_excluded = True
    if project:
        return project_override
    enabled = (not excluded or included) and not force_excluded
    return not enabled


def check_pi_adapter_sources(home, agent, snapshots):
    if os.environ.get("PI_MCP_CONFIG_MODE", "").strip().lower() == "exclusive":
        fail("PI_MCP_CONFIG_MODE=exclusive prevents the adapter from reading Pi mcp.json; resolve it manually.")
    if os.environ.get("MCP_OAUTH_DIR"):
        fail("MCP_OAUTH_DIR enables an external adapter credential source; inspect and resolve it manually.")
    cwd = Path.cwd()
    paths = (
        home / ".config/mcp/mcp.json",
        home / ".agents/mcp.json",
        home / ".agents/mcp/mcp.json",
        agent / "mcp-adapter.json",
        cwd / ".mcp.json",
        cwd / ".pi/mcp.json",
        cwd / ".pi/mcp-adapter.json",
    )
    global_sources = set(paths[:4]) | {agent / "mcp.json"}
    project_aperture = []
    for candidate in paths:
        path = safe_path(candidate)
        content = read_file(path, preserve_newlines=True)
        snapshots.append((path, content))
        if content is None:
            continue
        data = parse_jsonc(content, path, kind="Pi adapter")
        project = candidate in paths[4:] and candidate not in global_sources
        effective_key = "mcpServers" if "mcpServers" in data else "mcp-servers"
        for key in ("mcpServers", "mcp-servers"):
            servers = data.get(key, {})
            if not isinstance(servers, dict):
                fail(f"Expected {key} to be an object in {path}")
            if "aperture" in servers:
                entry = servers["aperture"]
                if (not isinstance(entry, dict) or not entry
                        or any(name not in ("url", "auth") for name in entry)
                        or ("url" in entry and entry["url"] != PI_MCP_SERVER["url"])
                        or ("auth" in entry and entry["auth"] is not False)):
                    fail(f"Conflicting Aperture adapter override in {path}; resolve it manually.")
                if project and candidate == cwd / ".pi/mcp.json" and key == "mcpServers" and entry != PI_MCP_SERVER:
                    fail(f"Conflicting Pi project Aperture MCP server in {path}; resolve it manually.")
                if project and key == effective_key and (
                    candidate != cwd / ".pi/mcp.json" or key == "mcpServers"
                ):
                    project_aperture.append(path)
        if data.get("imports") or data.get("claudePlugins"):
            fail(f"Pi adapter imports or plugins in {path} require manual inspection before Aperture setup.")
        settings = data.get("settings", {})
        if not isinstance(settings, dict):
            fail(f"Expected adapter settings to be an object in {path}")
        if (settings.get("hostConfigDiscovery") == "on" or settings.get("ancestorConfigRoots")
                or settings.get("agentPluginPaths") or settings.get("oauthDir")):
            fail(f"Pi adapter external sources in {path} require manual inspection before Aperture setup.")
    return project_aperture


def plan_pi(home):
    agent = safe_path(Path(os.environ.get("PI_CODING_AGENT_DIR") or home / ".pi/agent"))
    for path in (agent, *agent.parents):
        if path.exists() and not path.is_dir():
            fail(f"Expected a directory in Pi agent path: {path}")

    desired_path = Path(__file__).with_name("pi-aperture-models.json")
    _, desired = pi_json(desired_path)
    expected_providers = desired["providers"]
    snapshots = []
    settings = {}
    for filename in ("settings.json", "auth.json", "mcp-auth.json", "mcp-adapter.json"):
        path = safe_path(agent / filename)
        if filename == "mcp-adapter.json":
            content = read_file(path, preserve_newlines=True)
            data = {} if content is None else parse_jsonc(content, path, kind="Pi adapter")
            if not isinstance(data, dict):
                fail(f"Expected a JSON object in {path}")
        elif filename == "mcp-auth.json":
            content = read_file(path, preserve_newlines=True)
            data = ({} if content is None or all(char.isspace() or char == "\ufeff" for char in content)
                    else pi_json(path, allow_bom=False)[1])
        else:
            content, data = pi_json(path)
        snapshots.append((path, content))
        if filename == "settings.json":
            settings = data
            extensions = data.get("extensions", [])
            if not isinstance(extensions, list) or not all(isinstance(item, str) for item in extensions):
                fail(f"Expected extensions to be a list of strings in {path}")
        elif filename == "auth.json":
            if any(name in data for name in expected_providers):
                fail(f"Existing Pi Aperture credentials in {path} override the supplied no-auth placeholder; resolve them manually.")
        elif filename == "mcp-auth.json":
            url = PI_MCP_SERVER["url"]
            if url in data or f"mcp__aperture|{url}" in data:
                fail(f"Existing Pi Aperture MCP credentials in {path} could be sent to the gateway; resolve them manually.")
        else:
            for key in ("mcpServers", "mcp-servers"):
                servers = data.get(key, {})
                if not isinstance(servers, dict):
                    fail(f"Expected {key} to be an object in {path}")
                if "aperture" in servers:
                    entry = servers["aperture"]
                    if (not isinstance(entry, dict) or not entry
                            or any(name not in ("url", "auth") for name in entry)
                            or ("url" in entry and entry["url"] != PI_MCP_SERVER["url"])
                            or ("auth" in entry and entry["auth"] is not False)):
                        fail(f"Conflicting Aperture adapter override in {path}; resolve it manually.")

    project_root = safe_path(Path.cwd() / ".pi")
    project_path = safe_path(project_root / "settings.json")
    project_content, project_settings = pi_json(project_path)
    snapshots.append((project_path, project_content))
    project_extensions = project_settings.get("extensions", [])
    if not isinstance(project_extensions, list) or not all(isinstance(item, str) for item in project_extensions):
        fail(f"Expected extensions to be a list of strings in {project_path}")
    global_adapter = pi_adapter_active(agent, settings, snapshots, {})
    global_builtin_enabled = (not pi_builtin_mcp_disabled(settings.get("extensions", []), agent)
                              if not global_adapter else False)
    if not (global_adapter or global_builtin_enabled):
        fail("Pi built-in MCP is disabled globally and no verified global adapter is installed; "
             "untrusted projects ignore project settings. Enable built-in MCP globally or install "
             "the supported global adapter.")
    project_packages = pi_project_npm_packages(project_root, project_settings)
    project_adapter = pi_adapter_active(project_root, project_settings, snapshots, project_packages, project=True)
    adapter_active = pi_adapter_active(agent, settings, snapshots, project_packages)
    # Adapter onboarding can disable the implicit built-in, including for a project-only install.
    if project_adapter and not global_adapter and "+builtin:mcp" not in settings.get("extensions", []):
        fail("Pi's project adapter can disable the implicit global built-in MCP at startup, leaving "
             "untrusted projects without MCP. Enable it explicitly with +builtin:mcp in global "
             "settings or install the supported global adapter.")
    if not (adapter_active or project_adapter):
        project_enabled = pi_builtin_mcp_disabled(project_extensions, project_root, project=True)
        enabled = global_builtin_enabled if project_enabled is None else project_enabled
        if not enabled:
            fail(f"Pi built-in MCP is disabled in {agent / 'settings.json'} and no verified adapter is installed.")
    adapter_active = global_adapter or adapter_active or project_adapter
    if adapter_active:
        project_aperture = check_pi_adapter_sources(home, agent, snapshots)
        if project_aperture:
            if global_adapter:
                fail("Pi adapter project Aperture entry in " + ", ".join(map(str, project_aperture)) +
                     " blocks the global adapter server when the project is untrusted. Pi suppresses "
                     "built-in MCP when the global adapter loads, even if explicitly enabled. "
                     "Remove the project override to use the global server, or remove the global "
                     "adapter and enable +builtin:mcp globally. Project adapter servers also "
                     "require trust and may need approval.")
            print("Pi adapter project Aperture entry in " + ", ".join(map(str, project_aperture)) +
                  " overrides the global server. It will not start in an untrusted project and "
                  "may require separate server approval in a trusted interactive Pi session. "
                  "Approve it there before noninteractive use, or remove the project override "
                  "to use the global server; setup does not approve or edit project entries.",
                  file=sys.stderr)
    else:
        project_mcp = safe_path(project_root / "mcp.json")
        content, data = pi_json(project_mcp, allow_bom=True)
        snapshots.append((project_mcp, content))
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            fail(f"Expected mcpServers to be an object in {project_mcp}")
        if "aperture" in servers and servers["aperture"] != PI_MCP_SERVER:
            fail(f"Conflicting Pi project Aperture MCP server in {project_mcp}; resolve it manually.")

    path = safe_path(agent / "models.json")
    existing = read_file(path, preserve_newlines=True)
    snapshots.append((path, existing))
    data = {} if existing is None else pi_models_jsonc(existing, path)[1]
    original = copy.deepcopy(data)
    providers = data.get("providers", {})
    if not isinstance(providers, dict):
        fail(f"Expected providers to be an object in {path}")
    changed = False
    for name, desired_provider in expected_providers.items():
        if name not in providers:
            providers[name] = desired_provider
            changed = True
            continue
        provider = providers[name]
        if not isinstance(provider, dict):
            fail(f"Expected Pi provider {name} to be an object in {path}")
        for key in provider:
            if key not in ("baseUrl", "api", "apiKey", "models", "name"):
                fail(f"Conflicting Pi provider field for {name} in {path}; resolve it manually.")
        if "name" in provider and (not isinstance(provider["name"], str) or not provider["name"]):
            fail(f"Invalid Pi provider name for {name} in {path}")
        for key in ("baseUrl", "api", "apiKey"):
            if key in provider and provider[key] != desired_provider[key]:
                fail(f"Conflicting Pi provider field {name}.{key} in {path}; resolve it manually.")
            if key not in provider:
                provider[key] = desired_provider[key]
                changed = True
        models = provider.get("models", [])
        if not isinstance(models, list):
            fail(f"Expected models to be a list for {name} in {path}")
        by_id = {}
        for model in models:
            if not isinstance(model, dict) or not isinstance(model.get("id"), str) or not model["id"]:
                fail(f"Invalid model entry for {name} in {path}")
            if model["id"] in by_id:
                fail(f"Duplicate model ID for {name} in {path}")
            by_id[model["id"]] = model
        for model in desired_provider["models"]:
            model_id = model["id"]
            if model_id in by_id:
                if json.dumps(by_id[model_id], sort_keys=True) != json.dumps(model, sort_keys=True):
                    fail(f"Conflicting Pi model {name}/{model_id} in {path}; resolve it manually.")
            else:
                models.append(model)
                changed = True
        if "models" not in provider:
            provider["models"] = models
            changed = True
    pending = []
    if changed:
        data["providers"] = providers
        content = (json.dumps(data, indent=2, ensure_ascii=False) + "\n" if existing is None
                   else merge_pi_models_text(existing, path, original, data))
        pending.append((path, content, existing))

    if adapter_active:
        path = safe_path(agent / "mcp-adapter.json")
        existing = read_file(path, preserve_newlines=True)
        data = {} if existing is None else pi_models_jsonc(existing, path, allow_trailing=True)[1]
        original = copy.deepcopy(data)
        key = "mcpServers" if "mcpServers" in data or "mcp-servers" not in data else "mcp-servers"
        servers = data.setdefault(key, {})
        aperture = servers.setdefault("aperture", {})
        aperture["auth"] = False
        if data != original:
            content = (json.dumps(data, indent=2, ensure_ascii=False) + "\n" if existing is None
                       else merge_pi_models_text(existing, path, original, data, allow_trailing=True))
            pending.append((path, content, existing))

    path = safe_path(agent / "mcp.json")
    existing, data = pi_json(path)
    snapshots.append((path, existing))
    servers = data.get("mcpServers", {})
    if not isinstance(servers, dict):
        fail(f"Expected mcpServers to be an object in {path}")
    if "aperture" in servers and servers["aperture"] != PI_MCP_SERVER:
        fail(f"Conflicting Pi Aperture MCP server in {path}; resolve it manually.")
    if "aperture" not in servers:
        servers["aperture"] = PI_MCP_SERVER
        data["mcpServers"] = servers
        bom = "\ufeff" if existing and existing.startswith("\ufeff") else ""
        pending.append((path, bom + json.dumps(data, indent=2, ensure_ascii=False) + "\n", existing))
    return snapshots, pending


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail("Duplicate JSON key")
        result[key] = value
    return result


def _hermes_yaml(text, path):
    """Parse the safe YAML subset used by Hermes through Ruby's bundled Psych parser."""
    ruby = r"""
begin
  require "json"
  require "psych"
rescue LoadError
  warn "Ruby with the Psych YAML parser and JSON library is required"
  exit 2
end

def scalar(node)
  case node.tag
  when nil, "tag:yaml.org,2002:str" then node.value
  when "tag:yaml.org,2002:null" then nil
  when "tag:yaml.org,2002:bool" then %w[true True TRUE yes Yes YES on On ON].include?(node.value)
  when "tag:yaml.org,2002:int" then Integer(node.value)
  when "tag:yaml.org,2002:float" then Float(node.value)
  else raise "unsupported YAML tag #{node.tag}"
  end
end

def convert(node, path = [])
  case node
  when Psych::Nodes::Mapping
    managed_provider = path.length == 2 && path[0] == "providers" &&
      %w[aperture-claude aperture-responses aperture-completions].include?(path[1])
    if node.style == Psych::Nodes::Mapping::FLOW &&
       (path.empty? || %w[model providers mcp_servers].any? { |key| path == [key] } ||
        managed_provider)
      raise "unsupported flow-style Hermes mapping at #{path.empty? ? '<root>' : path.join('.')}"
    end
    result = {}
    seen = {}
    (0...node.children.length).step(2) do |i|
      key_node, value_node = node.children[i, 2]
      key = scalar(key_node)
      raise "YAML mapping keys must be strings" unless key.is_a?(String)
      raise "duplicate YAML key at #{(path + [key]).join(".")}" if seen[key]
      seen[key] = true
      result[key] = convert(value_node, path + [key])
    end
    result
  when Psych::Nodes::Sequence
    node.children.map { |child| convert(child, path) }
  when Psych::Nodes::Scalar
    # Provider enablement and TLS settings depend on implicit YAML scalar types.
    typed_provider_field = (path.length == 3 && path[0] == "providers" &&
                            %w[enabled ssl_verify].include?(path[2])) ||
                           (path.length == 2 && path[0] == "custom_providers" &&
                            path[1] == "ssl_verify")
    if typed_provider_field && node.tag.nil? && node.plain
      value = Psych.safe_load(node.value, permitted_classes: [], aliases: false)
      raise "unsupported Hermes provider scalar value" unless
        value.nil? || [String, TrueClass, FalseClass, Integer, Float].any? { |type| value.is_a?(type) }
      return value
    end
    scalar(node)
  when Psych::Nodes::Alias
    raise "YAML aliases are not supported"
  else
    raise "unsupported YAML node"
  end
end

begin
  stream = Psych.parse_stream(STDIN.read)
  raise "expected at most one YAML document" if stream.children.length > 1
  root = stream.children.first&.children&.first
  value = root.nil? ? {} : convert(root)
  raise "top-level YAML value must be a mapping" unless value.is_a?(Hash)
  puts JSON.generate(value)
rescue StandardError => error
  warn error.message
  exit 1
end
"""
    try:
        result = subprocess.run(
            ["ruby", "-e", ruby], input=text, text=True, capture_output=True, check=True,
        )
        data = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as error:
        if (isinstance(error, OSError) or
                isinstance(error, subprocess.CalledProcessError) and error.returncode == 2):
            fail("Ruby with the Psych YAML parser and JSON library is required for Hermes --aperture configuration")
        detail = (error.stderr or "").strip() if isinstance(error, subprocess.CalledProcessError) else str(error)
        fail(f"Invalid or unsupported Hermes YAML in {path}: {detail}")
    if not isinstance(data, dict):
        fail(f"Expected a Hermes YAML mapping in {path}")
    return data


def _hermes_provider_models():
    return list(HERMES_MODELS)


def _hermes_desired():
    models = _hermes_provider_models()
    return {
        "model": {"default": "alibaba/qwen3.8-max", "provider": "custom:aperture-claude"},
        "providers": {
            "aperture-claude": {
                "api": HERMES_PROVIDER_URL, "api_key": "no-key-required",
                "default_model": "alibaba/qwen3.8-max", "transport": "anthropic_messages",
                "models": models,
            },
            "aperture-responses": {
                "api": HERMES_PROVIDER_URL, "api_key": "no-key-required",
                "default_model": "alibaba/qwen3.8-max", "transport": "codex_responses",
                "models": models,
            },
            "aperture-completions": {
                "api": HERMES_PROVIDER_URL, "api_key": "no-key-required",
                "default_model": "alibaba/qwen3.8-max", "transport": "chat_completions",
                "models": models,
            },
        },
        "mcp_servers": {"aperture": {"url": HERMES_MCP_URL}},
    }


def _hermes_provider_aliases(name, key):
    aliases = set()
    for value in (name, key):
        raw = str(value or "").strip().lower()
        if not raw:
            continue
        normalized = raw.replace(" ", "-")
        aliases.update((raw, normalized, normalized if normalized.startswith("custom:")
                        else f"custom:{normalized}"))
        if normalized.startswith("custom:"):
            suffix = normalized.split(":", 1)[1]
            if suffix:
                aliases.update((suffix, f"custom:{normalized}"))
    return aliases


def _hermes_provider_enabled(entry):
    enabled = entry.get("enabled", True)
    if isinstance(enabled, str):
        return enabled.strip().lower() not in {"false", "0", "no", "off"}
    return bool(enabled)


def _hermes_route_may_match(entry):
    # Hermes picks the first valid base_url, url or api, and expands ${...} at runtime.
    base_url = entry.get("base_url") if "base_url" in entry else entry.get("baseUrl")
    for candidate in (base_url, entry.get("url"), entry.get("api")):
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        candidate = candidate.strip()
        if re.search(r"\$\{[^}]+\}", candidate):
            return True
        try:
            parsed = urlsplit(candidate)
        except ValueError:
            continue
        if not parsed.scheme or not parsed.netloc:
            continue
        try:
            return (parsed.scheme.lower() == "https"
                    and parsed.hostname == "ai.corp.ts.net"
                    and parsed.port in (None, 443)
                    and parsed.username is None and parsed.password is None
                    and parsed.path in ("/v1", "/v1/")
                    and "?" not in candidate.split("#", 1)[0])
        except ValueError:
            return False
    return False


def _hermes_tls_conflict(entry):
    value = entry.get("ssl_verify")
    return (value is False or isinstance(value, str) and
            (value.strip().lower() in {"false", "0", "no", "off"}
             or re.search(r"\$\{[^}]+\}", value) is not None))


def _hermes_extra_body_model_conflict(entry):
    body = entry.get("extra_body")
    return isinstance(body, dict) and "model" in body


def _hermes_route_conflicts(data, providers, managed, path):
    legacy = data.get("custom_providers")
    entries = []
    if isinstance(legacy, list):
        entries.extend(entry for entry in legacy
                       if isinstance(entry, dict) and entry.get("name") is not None
                       and str(entry["name"]).strip())
    entries.extend(entry for key, entry in providers.items()
                   if key not in managed and isinstance(entry, dict)
                   and _hermes_provider_enabled(entry))
    for entry in entries:
        headers = entry.get("extra_headers")
        unsafe_headers = isinstance(headers, dict) and bool(headers)
        if (unsafe_headers or _hermes_tls_conflict(entry) or _hermes_extra_body_model_conflict(entry)) \
                and _hermes_route_may_match(entry):
            fail(f"Conflicting Hermes same-endpoint headers, TLS, or model override in {path}")


def _hermes_env_conflicts(hermes_home, snapshots):
    names = {
        "OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN",
        "ANTHROPIC_BASE_URL", "HERMES_MODEL", "HERMES_PROVIDER",
        "HERMES_INFERENCE_MODEL", "HERMES_TUI_PROVIDER", "HERMES_DATA_DIR_SUFFIX",
    }
    for name in names:
        if os.environ.get(name):
            fail(f"{name} can override Hermes Aperture routing or authentication; unset it before --aperture")
    for filename in (".env", ".op.env"):
        env_path = safe_path(hermes_home / filename)
        content = read_file(env_path, preserve_newlines=True)
        snapshots.append((env_path, content))
        if content is None:
            continue
        # Hermes strips a UTF-8 BOM and NUL padding before parsing dotenv.
        for line in content.lstrip("\ufeff").replace("\0", "").splitlines():
            match = re.match(
                r"^[ \t]*(?:export[ \t]+)?(?:'([A-Za-z_][A-Za-z0-9_]*)'|"
                r"([A-Za-z_][A-Za-z0-9_]*))[ \t]*=(.*)$", line,
            )
            if not match:
                continue
            name, value = match.group(1) or match.group(2), match.group(3)
            empty = re.fullmatch(r"[ \t]*(?:''|\"\")?(?:[ \t]+#.*)?[ \t]*", value)
            if name in names and not empty:
                fail(f"{name} in {env_path} can override Hermes Aperture routing or authentication")


def _hermes_add_mapping(text, path, additions, indent):
    """Append YAML mapping entries without reserializing user comments or settings."""
    lines = text.splitlines(keepends=True)
    region_start, end = 0, len(lines)
    for depth, key in enumerate(path):
        level = 0 if depth == 0 else indent
        pattern = re.compile(r"^" + " " * level + re.escape(key) + r"\s*:")
        start = next((i for i in range(region_start, end) if pattern.match(lines[i])), None)
        if start is None:
            fail(f"Cannot safely locate Hermes YAML mapping {'.'.join(path)}")
        for i in range(start + 1, end):
            stripped = lines[i].lstrip(" ")
            actual = len(lines[i]) - len(stripped)
            if stripped.strip() and not stripped.startswith("#") and actual <= level:
                end = i
                break
        region_start = start + 1
    newline = "\r\n" if "\r\n" in text else "\n"
    if end and not lines[end - 1].endswith(("\n", "\r")):
        lines[end - 1] += newline
    prefix = " " * (indent + 2)
    body = "".join(prefix + line + newline for line in additions)
    lines.insert(end, body)
    return "".join(lines)


def _hermes_validate_merge(content, path, original, desired):
    expected = copy.deepcopy(original)

    def merge(current, managed):
        for key, value in managed.items():
            if key not in current:
                current[key] = copy.deepcopy(value)
            elif isinstance(current[key], dict) and isinstance(value, dict):
                merge(current[key], value)
            elif type(current[key]) is not type(value) or current[key] != value:
                fail(f"Conflicting Hermes YAML merge setting in {path}")

    def equal(actual, wanted):
        if type(actual) is not type(wanted):
            return False
        if isinstance(wanted, dict):
            return actual.keys() == wanted.keys() and all(
                equal(actual[key], value) for key, value in wanted.items()
            )
        if isinstance(wanted, list):
            return len(actual) == len(wanted) and all(
                equal(left, right) for left, right in zip(actual, wanted)
            )
        return actual == wanted

    merge(expected, desired)
    parsed = _hermes_yaml(content, path)
    if not equal(parsed, expected):
        fail(f"Hermes YAML merge would change existing settings or omit managed values in {path}")


def plan_hermes(home, *, defer_yaml=False):
    hermes_home, launcher_snapshot = selected_hermes_home(home)
    path = safe_path(hermes_home / HERMES_CONFIG)
    snapshots = [launcher_snapshot] if launcher_snapshot else []
    _hermes_env_conflicts(hermes_home, snapshots)
    existing = read_file(path, preserve_newlines=True)
    snapshots.append((path, existing))
    if defer_yaml:
        return snapshots, None
    data = _hermes_yaml(existing if existing is not None else "", path)
    desired = _hermes_desired()
    if existing is None:
        def indent_provider(block):
            return "".join("  " + line if line.strip() else line
                           for line in block.splitlines(keepends=True))

        content = (textwrap.dedent("""\
            model:
              default: alibaba/qwen3.8-max
              provider: custom:aperture-claude
            providers:
              aperture-claude:
                api: https://ai.corp.ts.net/v1
                api_key: no-key-required
                default_model: alibaba/qwen3.8-max
                transport: anthropic_messages
                models:
        """) + "".join(f"      - {model}\n" for model in HERMES_MODELS) +
            indent_provider(textwrap.dedent("""\
              aperture-responses:
                api: https://ai.corp.ts.net/v1
                api_key: no-key-required
                default_model: alibaba/qwen3.8-max
                transport: codex_responses
                models:
        """) + "".join(f"      - {model}\n" for model in HERMES_MODELS)) +
            indent_provider(textwrap.dedent("""\
              aperture-completions:
                api: https://ai.corp.ts.net/v1
                api_key: no-key-required
                default_model: alibaba/qwen3.8-max
                transport: chat_completions
                models:
        """) + "".join(f"      - {model}\n" for model in HERMES_MODELS)) +
            "mcp_servers:\n  aperture:\n    url: https://ai.corp.ts.net/v1/mcp\n")
        _hermes_validate_merge(content, path, data, desired)
        return snapshots, (path, content, None)
    model = data.get("model")
    if "model" in data:
        if not isinstance(model, dict):
            fail(f"Conflicting Hermes model configuration in {path}")
        for key in ("default_headers", "extra_headers"):
            if isinstance(model.get(key), dict) and model[key]:
                fail(f"Conflicting Hermes model.{key} in {path}")
        runtime = model.get("openai_runtime")
        if isinstance(runtime, str) and (runtime.strip().lower() == "codex_app_server"
                                         or re.search(r"\$\{[^}]+\}", runtime)):
            fail(f"Conflicting Hermes model.openai_runtime in {path}")
        for key, value in desired["model"].items():
            if key in model and model[key] != value:
                fail(f"Conflicting Hermes model.{key} in {path}")
    default_model = desired["model"]["default"]
    for location, aliases in (("model_aliases", data.get("model_aliases")),
                              ("model.aliases", model.get("aliases") if isinstance(model, dict) else None)):
        if isinstance(aliases, dict) and any(key.strip().lower() == default_model for key in aliases):
            fail(f"Conflicting Hermes {location} for the Aperture default model in {path}")
    providers = data.get("providers", {})
    if "providers" in data and not isinstance(providers, dict):
        fail(f"Conflicting Hermes providers configuration in {path}")
    if any(key.strip().lower() == "alibaba" for key in providers):
        fail(f"Conflicting Hermes provider prefix for the Aperture default model in {path}")
    _hermes_route_conflicts(data, providers, desired["providers"], path)
    for key, entry in providers.items():
        if not isinstance(entry, dict):
            continue
        display_name = entry.get("name")
        if (_hermes_provider_enabled(entry) and isinstance(display_name, str)
                and re.search(r"\$\{[^}]+\}", display_name)):
            fail(f"Conflicting Hermes dynamic provider name in {path}")
        aliases = _hermes_provider_aliases(entry.get("name") or key, key)
        for name in desired["providers"]:
            if key != name and f"custom:{name}" in aliases:
                fail(f"Conflicting Hermes provider alias for {name} in {path}")
    for name, provider in desired["providers"].items():
        if name in providers:
            current = providers[name]
            if not isinstance(current, dict):
                fail(f"Conflicting Hermes providers.{name} in {path}")
            enabled = current.get("enabled")
            if (not _hermes_provider_enabled(current) or
                    isinstance(enabled, str) and re.search(r"\$\{[^}]+\}", enabled)):
                fail(f"Conflicting Hermes providers.{name}.enabled in {path}")
            if _hermes_tls_conflict(current):
                fail(f"Conflicting Hermes providers.{name}.ssl_verify in {path}")
            if _hermes_extra_body_model_conflict(current):
                fail(f"Conflicting Hermes providers.{name}.extra_body.model in {path}")
            for key in ("key_env", "api_key_env", "key_cmd", "keyEnv", "apiKeyEnv",
                        "apiKey", "extra_headers"):
                if key in current:
                    fail(f"Conflicting Hermes providers.{name}.{key} in {path}")
            mode = current.get("api_mode", current.get("apiMode"))
            if mode is not None and mode != "":
                aliases = {
                    "anthropic": "anthropic_messages", "anthropic-messages": "anthropic_messages",
                    "messages": "anthropic_messages", "responses": "codex_responses",
                    "openai_responses": "codex_responses", "openai-responses": "codex_responses",
                    "openai": "chat_completions", "openai_chat": "chat_completions",
                    "openai-chat": "chat_completions", "chat-completions": "chat_completions",
                    "chatcompletions": "chat_completions",
                }
                normalized = mode.strip().lower() if isinstance(mode, str) else ""
                if aliases.get(normalized, normalized) != provider["transport"]:
                    fail(f"Conflicting Hermes providers.{name}.api_mode in {path}")
            for key, value in provider.items():
                if key in current and current[key] != value:
                    fail(f"Conflicting Hermes providers.{name}.{key} in {path}")
    mcp = data.get("mcp_servers", {})
    if "mcp_servers" in data and not isinstance(mcp, dict):
        fail(f"Conflicting Hermes mcp_servers configuration in {path}")
    if isinstance(mcp, dict) and "aperture" in mcp and mcp["aperture"] != desired["mcp_servers"]["aperture"]:
        fail(f"Conflicting Hermes mcp_servers.aperture in {path}")
    if model and "provider" in model and model["provider"] != desired["model"]["provider"]:
        fail(f"Conflicting Hermes model.provider in {path}")
    content = existing
    if "model" not in data:
        content += ("" if content.endswith("\n") else "\n") + "model:\n  default: alibaba/qwen3.8-max\n  provider: custom:aperture-claude\n"
    else:
        missing = [f"{key}: {value}" for key, value in desired["model"].items() if key not in model]
        if missing:
            content = _hermes_add_mapping(content, ("model",), missing, 0)
    if "providers" not in data:
        content += ("" if content.endswith("\n") else "\n") + "providers:\n"
        for name, provider in desired["providers"].items():
            content += f"  {name}:\n" + "".join(f"    {key}: {json.dumps(value) if isinstance(value, str) else value}\n"
                                                  for key, value in provider.items() if key != "models")
            content += "    models:\n" + "".join(f"      - {model}\n" for model in HERMES_MODELS)
    else:
        for name, provider in desired["providers"].items():
            if name not in providers:
                block = [f"{name}:"] + [
                    f"  {key}: {value}" for key, value in provider.items() if key != "models"
                ] + ["  models:"] + [f"    - {model}" for model in HERMES_MODELS]
                content = _hermes_add_mapping(content, ("providers",), block, 0)
            else:
                missing = [f"{key}: {value}" for key, value in provider.items()
                           if key != "models" and key not in providers[name]]
                if "models" not in providers[name]:
                    missing += ["models:"] + [f"  - {model}" for model in HERMES_MODELS]
                if missing:
                    content = _hermes_add_mapping(content, ("providers", name), missing, 2)
    if "mcp_servers" not in data:
        content += ("" if content.endswith("\n") else "\n") + "mcp_servers:\n  aperture:\n    url: https://ai.corp.ts.net/v1/mcp\n"
    elif "aperture" not in mcp:
        content = _hermes_add_mapping(
            content, ("mcp_servers",), ["aperture:", f"  url: {HERMES_MCP_URL}"], 0,
        )
    _hermes_validate_merge(content, path, data, desired)
    if content == existing:
        return snapshots, None
    return snapshots, (path, content, existing)


def parse_jsonc(text, path, *, kind="OpenCode"):
    chars = list(text)
    if kind == "Pi adapter" and chars and chars[0] == "\ufeff":
        chars[0] = " "
    index = 0
    in_string = False
    escaped = False
    while index < len(chars):
        char = chars[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            index += 1
        elif char == "/" and index + 1 < len(chars) and chars[index + 1] in ("/", "*"):
            block = chars[index + 1] == "*"
            if block:
                end = text.find("*/", index + 2)
                if end < 0:
                    fail(f"Unterminated JSONC comment in {path}")
                end += 2
            else:
                end = index + 2
                while end < len(chars) and text[end] not in "\r\n":
                    end += 1
            # File contents are substituted before parsing and can close a block comment.
            if kind == "OpenCode" and block and re.search(r"\{file:[^}]+\}", text[index:end]):
                fail(f"Resolve OpenCode file substitutions in block comments in {path}")
            for position in range(index, end):
                if chars[position] not in "\r\n":
                    chars[position] = " "
            index = end
        else:
            index += 1
    in_string = escaped = False
    for index, char in enumerate(chars):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == ",":
            rest = index + 1
            while rest < len(chars) and chars[rest] in " \t\r\n":
                rest += 1
            if rest < len(chars) and chars[rest] in "}]":
                previous = index - 1
                while previous >= 0 and chars[previous] in " \t\r\n":
                    previous -= 1
                if previous < 0 or chars[previous] in "[{,:":
                    fail(f"Invalid trailing comma in {path}")
                chars[index] = " "
    try:
        result = json.loads("".join(chars), object_pairs_hook=unique_object,
                            parse_constant=lambda value: fail(f"Invalid JSON constant: {value}"))
    except ValueError as error:
        fail(f"Invalid {kind} JSONC in {path}: {error}")
    if not isinstance(result, dict):
        fail(f"Expected a {kind} configuration object in {path}")
    return result


def opencode_desired():
    return {
        "$schema": "https://opencode.ai/config.json",
        "model": "aperture-anthropic/alibaba/qwen3.8-max",
        "automations": False,
        "share": "disabled",
        "warming": False,
        "permissions": copy.deepcopy(OPENCODE_V2_PERMISSIONS),
        "policies": copy.deepcopy(OPENCODE_V2_POLICIES),
        "providers": {
            key: {
                "name": name,
                "package": package,
                "settings": {"baseURL": "https://ai.corp.ts.net/v1", "apiKey": "not-required"},
                "models": {
                    model: dict(
                        {
                            "modelID": model,
                            "type": "chat",
                            "name": model,
                            "capabilities": {
                                "tools": True,
                                "reasoning": {"supported": model not in OPENCODE_NO_REASONING},
                            },
                        },
                        **({"limit": {"output": OPENCODE_OUTPUT_LIMIT_MODELS[model]}}
                           if key == "aperture-anthropic" and model in OPENCODE_OUTPUT_LIMIT_MODELS
                           else {}),
                    )
                    for model in OPENCODE_MODELS
                },
            }
            for key, (package, name) in OPENCODE_V2_PROVIDERS.items()
        },
        "mcp": {
            "servers": {
                "aperture": {
                    "type": "remote",
                    "url": "https://ai.corp.ts.net/v1/mcp",
                    "pool": False,
                },
            },
        },
    }


def opencode_equal(existing, desired):
    if type(existing) in (int, float) and type(desired) in (int, float):
        return existing == desired
    if isinstance(existing, list) and isinstance(desired, list):
        return len(existing) == len(desired) and all(
            opencode_equal(left, right) for left, right in zip(existing, desired)
        )
    if isinstance(existing, dict) and isinstance(desired, dict):
        return set(existing) == set(desired) and all(
            opencode_equal(existing[key], desired[key]) for key in desired
        )
    return type(existing) is type(desired) and existing == desired


def normalize_opencode_model(data, desired, path):
    model = data.get("model")
    expected = desired["model"]
    provider_id, model_id = expected.split("/", 1)
    if isinstance(model, str):
        if "#" in model:
            fail(f"Unsupported OpenCode model variant selection {model!r} in {path}; "
                 "generated Aperture catalog defines no variants — remove the variant before using --aperture")
        return data
    if isinstance(model, dict):
        if "variant" in model:
            fail(f"Unsupported OpenCode model variant selection in {path}.model; "
                 "generated Aperture catalog defines no variants — remove variant before using --aperture")
        if (set(model) == {"providerID", "model"}
                and model.get("providerID") == provider_id
                and model.get("model") == model_id):
            return {**data, "model": expected}
    return data


def check_opencode_values(existing, desired, location):
    if isinstance(desired, dict):
        if not isinstance(existing, dict):
            fail(f"Conflicting OpenCode setting {location}")
        for key, value in desired.items():
            if key in existing:
                check_opencode_values(existing[key], value, f"{location}.{key}")
    elif not opencode_equal(existing, desired):
        fail(f"Conflicting OpenCode setting {location}")


def contains_opencode_values(existing, desired):
    if isinstance(desired, dict):
        return isinstance(existing, dict) and all(
            key in existing and contains_opencode_values(existing[key], value)
            for key, value in desired.items()
        )
    return opencode_equal(existing, desired)


def preserves_opencode_values(before, after, desired):
    if not isinstance(desired, dict):
        return opencode_equal(before, after)
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    return all(
        key not in before or (
            key in after and preserves_opencode_values(before[key], after[key], value)
        )
        for key, value in desired.items()
    )


def check_opencode_substitutions(data, path):
    pattern = re.compile(r"\{(?:env|file):[^}]+\}")

    def reject(value):
        if isinstance(value, str) and pattern.search(value):
            fail(f"Resolve OpenCode substitutions in managed settings or keys in {path}")
        if isinstance(value, list):
            for item in value:
                reject(item)
        if isinstance(value, dict):
            for key, item in value.items():
                reject(key)
                reject(item)

    def fields(obj, names):
        if not isinstance(obj, dict):
            return
        for key in obj:
            if pattern.search(key):
                fail(f"Resolve OpenCode substitutions in managed settings or keys in {path}")
        for key in names:
            if key in obj:
                reject(obj[key])

    def auth_headers(headers):
        fields(headers, ())
        if isinstance(headers, dict):
            for key, value in headers.items():
                if isinstance(value, str) and re.search(r"\{file:[^}]+\}", value):
                    fail(f"Resolve OpenCode substitutions in managed headers, including file references, in {path}")
                if key.lower() in ("authorization", "x-api-key"):
                    reject(value)

    def cache_settings(settings):
        if isinstance(settings, dict) and "cache" in settings:
            cache = settings["cache"]
            if isinstance(cache, dict):
                fields(cache, ("warming",))
            else:
                reject(cache)

    fields(data, (
        "$schema", "model", "small_model", "default_agent",
        "automations", "share", "autoshare", "warming",
        "permissions", "permission", "policies",
        "plugin", "plugins", "enabled_providers", "disabled_providers",
    ))
    fields(data.get("experimental"), ("policies",))
    for section in ("agent", "agents", "mode"):
        agents = data.get(section, {})
        fields(agents, ())
        if isinstance(agents, dict):
            for value in agents.values():
                fields(value, ("model", "variant", "disable", "disabled", "hidden", "mode"))
    v2_providers = data.get("providers", {})
    fields(v2_providers, ())
    if isinstance(v2_providers, dict):
        for provider in OPENCODE_V2_PROVIDERS:
            config = v2_providers.get(provider, {})
            fields(config, ("package", "name", "canonical", "identity", "discovery", "env", "body"))
            if not isinstance(config, dict):
                continue
            fields(config.get("settings"), ("baseURL", "apiKey", "authToken", "body", "extraBody", "headers"))
            cache_settings(config.get("settings"))
            auth_headers(config.get("headers"))
            models = config.get("models", {})
            fields(models, ())
            if not isinstance(models, dict):
                continue
            for model, value in models.items():
                fields(value, ("modelID", "type", "name", "package", "disabled",
                               "capabilities", "limit", "variants", "body"))
                if isinstance(value, dict):
                    auth_headers(value.get("headers"))
                    fields(value.get("settings"), ("baseURL", "apiKey", "authToken", "body", "extraBody", "headers"))
                    cache_settings(value.get("settings"))
    providers = data.get("provider", {})
    fields(providers, ())
    if isinstance(providers, dict):
        for provider in OPENCODE_PROVIDERS:
            config = providers.get(provider, {})
            fields(config, ("npm", "name", "api", "whitelist", "blacklist"))
            if not isinstance(config, dict):
                continue
            fields(config.get("options"), ("baseURL", "apiKey", "authToken"))
            if isinstance(config.get("options"), dict):
                auth_headers(config["options"].get("headers"))
            models = config.get("models", {})
            fields(models, ())
            if not isinstance(models, dict):
                continue
            for model in OPENCODE_MODELS:
                value = models.get(model, {})
                fields(value, ("id", "name", "status", "reasoning", "tool_call", "limit", "variants"))
                if isinstance(value, dict):
                    auth_headers(value.get("headers"))
                    fields(value.get("provider"), ("npm", "api"))
                    fields(value.get("options"), ("baseURL", "apiKey", "authToken"))
    mcp = data.get("mcp", {})
    fields(mcp, ())
    if isinstance(mcp, dict):
        fields(mcp.get("aperture"), ("type", "url", "enabled", "disabled", "oauth"))
        servers = mcp.get("servers", {})
        fields(servers, ())
        if isinstance(servers, dict):
            fields(servers.get("aperture"), (
                "type", "url", "pool", "enabled", "disabled", "oauth",
                "command", "cwd", "environment", "headers",
            ))


def check_opencode_file_references(text, path):
    for match in re.finditer(r"\{file:([^}]+)\}", text):
        prefix = text[text.rfind("\n", 0, match.start()) + 1:match.start()].lstrip()
        if prefix.startswith("//"):
            continue
        reference = match.group(1)
        if reference.startswith("~/"):
            reference = os.path.expanduser(reference)
        target = Path(reference)
        if not target.is_absolute():
            target = path.parent / target
        try:
            if not stat.S_ISREG(target.stat().st_mode):
                raise OSError("not a regular file")
            fd = os.open(target, os.O_RDONLY | os.O_NONBLOCK)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError("not a regular file")
            finally:
                os.close(fd)
        except OSError:
            fail(f"Missing, unreadable or non-regular OpenCode file reference in {path}")


def is_opencode_header_path(path):
    return (
        (len(path) == 3 and path[0] == "providers" and path[1] in OPENCODE_V2_PROVIDERS and path[2] == "headers")
        or (len(path) == 5 and path[0] == "providers" and path[1] in OPENCODE_V2_PROVIDERS
            and path[2] == "models" and path[4] == "headers")
    )


def merge_opencode_headers(left, right):
    merged = {}
    for mapping in (left, right):
        for key, value in mapping.items():
            merged[key.lower()] = (key, value)
    return dict(merged.values())


def merge_opencode_layers(left, right, path=()):
    if is_opencode_header_path(path):
        return merge_opencode_headers(left, right)
    result = dict(left)
    for key, value in right.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_opencode_layers(result[key], value, (*path, key))
        else:
            result[key] = value
    return result


def valid_opencode_limit_int(value):
    return (type(value) in (int, float) and value >= 0
            and (type(value) is not float or (math.isfinite(value) and value.is_integer()))
            and (type(value) is not int or value <= sys.float_info.max))


def check_opencode_limit(limit, provider, model, path):
    if not isinstance(limit, dict) or set(limit) - {"context", "input", "output"}:
        fail(f"Invalid OpenCode model limit for {provider}/{model} in {path}")
    for value in limit.values():
        if not valid_opencode_limit_int(value):
            fail(f"Invalid OpenCode model limit for {provider}/{model} in {path}")


def check_opencode_capabilities(capabilities, provider, model, path):
    def invalid():
        fail(f"Invalid OpenCode model capabilities for {provider}/{model} in {path}")

    def string_list(value):
        return isinstance(value, list) and all(isinstance(item, str) for item in value)

    if (not isinstance(capabilities, dict)
            or set(capabilities) - {"tools", "freeform", "input", "output", "temperature", "reasoning"}):
        invalid()
    if any(field in capabilities and type(capabilities[field]) is not bool for field in ("tools", "temperature")):
        invalid()
    if "freeform" in capabilities and (
            not string_list(capabilities["freeform"])
            or any(item not in ("text", "regex", "lark") for item in capabilities["freeform"])):
        invalid()
    if any(field in capabilities and not string_list(capabilities[field]) for field in ("input", "output")):
        invalid()
    if "reasoning" in capabilities:
        reasoning = capabilities["reasoning"]
        if not isinstance(reasoning, dict) or type(reasoning.get("supported")) is not bool:
            invalid()
        allowed = {"supported", "toggle", "effort", "budget"} if reasoning["supported"] else {"supported"}
        if (set(reasoning) - allowed
                or ("toggle" in reasoning and type(reasoning["toggle"]) is not bool)
                or ("effort" in reasoning and not string_list(reasoning["effort"]))):
            invalid()
        if "budget" in reasoning:
            budget = reasoning["budget"]
            if (not isinstance(budget, dict) or set(budget) - {"min", "max"}
                    or any(not valid_opencode_limit_int(item) or item > 9007199254740991
                           for item in budget.values())):
                invalid()


def check_opencode_v1_managed(data, path):
    if "plugin" in data:
        fail(f"Existing OpenCode V1 plugin configuration in {path} requires manual migration "
             "to V2 before using --aperture; preserving existing files untouched")
    if "permission" in data:
        fail(f"Existing OpenCode V1 permission configuration in {path} requires manual migration "
             "to V2 permissions before using --aperture; preserving existing files untouched")
    if "autoshare" in data and data["autoshare"] is not False:
        fail(f"Conflicting OpenCode autoshare setting in {path}; preserving existing config for manual migration")
    has_v1_managed = False
    if "provider" in data:
        legacy_providers = data["provider"]
        if not isinstance(legacy_providers, dict):
            fail(f"Invalid OpenCode provider configuration in {path}")
        v2_providers = data.get("providers", {})
        for key, config in legacy_providers.items():
            if key not in OPENCODE_PROVIDERS:
                fail(f"Existing OpenCode provider {key!r} in {path} conflicts with Aperture-only "
                     "sandbox policy; preserving existing config for manual migration")
            if isinstance(v2_providers, dict) and key in v2_providers:
                fail(f"Ambiguous mixed OpenCode V1 provider and V2 providers for {key} in {path}; "
                     "migrate manually before using --aperture")
            has_v1_managed = True
            npm, name = OPENCODE_PROVIDERS[key]
            if not isinstance(config, dict) or set(config) - {"npm", "name", "options", "models"}:
                fail(f"Unsupported or unknown OpenCode V1 provider fields for {key} in {path}; "
                     "preserving existing config for manual migration")
            if "npm" in config and config["npm"] != npm:
                fail(f"Conflicting OpenCode setting {path}.provider.{key}.npm")
            if "name" in config and config["name"] != name:
                fail(f"Conflicting OpenCode setting {path}.provider.{key}.name")
            if "options" in config:
                options = config["options"]
                if not isinstance(options, dict) or set(options) - {"baseURL", "apiKey"}:
                    fail(f"Unsupported or conflicting OpenCode V1 options for {key} in {path}; "
                         "preserving existing config for manual migration")
                if "baseURL" in options and options["baseURL"] != "https://ai.corp.ts.net/v1":
                    fail(f"Conflicting OpenCode setting {path}.provider.{key}.options.baseURL")
                if "apiKey" in options and options["apiKey"] != "not-required":
                    fail(f"Conflicting OpenCode setting {path}.provider.{key}.options.apiKey")
            if "models" in config:
                models = config["models"]
                if not isinstance(models, dict):
                    fail(f"Invalid OpenCode V1 models for {key} in {path}")
                for model, value in models.items():
                    if model not in OPENCODE_MODELS:
                        fail(f"Unsupported OpenCode V1 model {key}/{model} in {path}; "
                             "preserving existing config for manual migration")
                    if not isinstance(value, dict) or set(value) - {"name", "tool_call", "reasoning", "limit"}:
                        fail(f"Unsupported OpenCode V1 model fields for {key}/{model} in {path}; "
                             "preserving existing config for manual migration")
                    if "name" in value and value["name"] != model:
                        fail(f"Conflicting OpenCode setting {path}.provider.{key}.models.{model}.name")
                    if "tool_call" in value and value["tool_call"] is not True:
                        fail(f"Conflicting OpenCode setting {path}.provider.{key}.models.{model}.tool_call")
                    if "reasoning" in value:
                        expected_reasoning = model not in OPENCODE_NO_REASONING
                        if value["reasoning"] is not expected_reasoning:
                            fail(f"Conflicting OpenCode reasoning setting for {key}/{model} in {path}")
                    if "limit" in value:
                        if key != "aperture-anthropic" or model not in (
                            OPENCODE_OUTPUT_LIMIT_MODELS.keys() | OPENCODE_ADAPTIVE_OUTPUT_LIMIT_MODELS.keys()
                        ):
                            fail(f"Unsupported OpenCode V1 model limit for {key}/{model} in {path}; "
                                 "preserving existing config for manual migration")
                        check_opencode_limit(value["limit"], key, model, path)
                        if (model in OPENCODE_OUTPUT_LIMIT_MODELS and "output" in value["limit"]
                                and not opencode_equal(value["limit"]["output"], OPENCODE_OUTPUT_LIMIT_MODELS[model])):
                            fail(f"Conflicting OpenCode setting {path}.provider.{key}.models.{model}.limit.output")
    mcp_config = data.get("mcp", {})
    if isinstance(mcp_config, dict) and "aperture" in mcp_config:
        v2_servers = mcp_config.get("servers", {})
        if isinstance(v2_servers, dict) and "aperture" in v2_servers:
            fail(f"Ambiguous mixed OpenCode V1 mcp.aperture and V2 mcp.servers.aperture in {path}; "
                 "migrate manually before using --aperture")
        has_v1_managed = True
        mcp = mcp_config["aperture"]
        if not isinstance(mcp, dict) or set(mcp) - {"type", "url", "enabled", "oauth"}:
            fail(f"Conflicting or unsupported OpenCode V1 mcp.aperture in {path}; "
                 "preserving existing config for manual migration")
        if mcp.get("type") != "remote" or mcp.get("url") != "https://ai.corp.ts.net/v1/mcp":
            fail(f"Conflicting OpenCode setting {path}.mcp.aperture")
        if "enabled" in mcp and mcp["enabled"] is not True:
            fail(f"OpenCode aperture MCP is disabled in {path}")
        if "oauth" in mcp and mcp["oauth"] is not False:
            fail(f"Conflicting OpenCode aperture MCP transport or authentication in {path}")
    return has_v1_managed


def check_opencode_body_overlay(container, key, label, path):
    if key not in container:
        return
    value = container[key]
    if not isinstance(value, dict):
        fail(f"Invalid OpenCode {label}.{key} in {path}; preserving existing config for manual migration")
    if value:
        fail(f"Unsupported OpenCode {label}.{key} override in {path}; preserving existing config for manual migration")


def check_opencode_settings_headers(settings, label, path):
    if "headers" not in settings:
        return
    value = settings["headers"]
    if not isinstance(value, dict):
        fail(f"Invalid OpenCode {label}.headers in {path}; preserving existing config for manual migration")
    if value:
        fail(f"Unsupported OpenCode {label}.headers override in {path}; "
             "V2 promotes settings.headers into request headers — preserving existing config for manual migration")


def check_opencode_cache_warming(settings, label, path):
    if "cache" not in settings:
        return
    cache = settings["cache"]
    if not isinstance(cache, dict):
        fail(f"Invalid OpenCode {label}.cache in {path}; preserving existing config for manual migration")
    if "warming" in cache and cache["warming"] is not False:
        fail(f"Conflicting or unsupported OpenCode {label}.cache.warming in {path}; "
             "only false or omitted is allowed — preserving existing config for manual migration")


def check_opencode_model_overrides(data, path):
    providers = data.get("providers", {})
    if not isinstance(providers, dict):
        fail(f"Invalid OpenCode providers configuration in {path}")
    required = set(OPENCODE_MODELS)
    for provider in providers:
        if provider not in OPENCODE_V2_PROVIDERS:
            fail(f"Existing OpenCode provider {provider!r} in {path} conflicts with Aperture-only "
                 "sandbox policy; preserving existing config for manual migration")
    for provider, (package, _) in OPENCODE_V2_PROVIDERS.items():
        config = providers.get(provider, {})
        if not isinstance(config, dict):
            fail(f"Invalid OpenCode providers.{provider} configuration in {path}")
        for forbidden in ("discovery", "identity", "canonical", "env"):
            if forbidden in config:
                fail(f"Unsupported or conflicting OpenCode providers.{provider}.{forbidden} in {path}; "
                     "preserving existing config for manual migration")
        if "headers" in config and (
                not isinstance(config["headers"], dict)
                or any(not isinstance(item, str) for item in config["headers"].values())):
            fail(f"Invalid OpenCode provider headers for {provider} in {path}; "
                 "native V2 requires an object with string values — preserving existing config for manual migration")
        check_opencode_body_overlay(config, "body", f"providers.{provider}", path)
        settings = config.get("settings", {})
        if not isinstance(settings, dict):
            fail(f"Invalid OpenCode providers.{provider}.settings in {path}")
        if "authToken" in settings:
            fail(f"Conflicting OpenCode {provider} authToken in {path}; "
                 "native V2 cannot combine authToken with apiKey — remove it before using --aperture")
        check_opencode_body_overlay(settings, "body", f"providers.{provider}.settings", path)
        check_opencode_body_overlay(settings, "extraBody", f"providers.{provider}.settings", path)
        check_opencode_settings_headers(settings, f"providers.{provider}.settings", path)
        check_opencode_cache_warming(settings, f"providers.{provider}.settings", path)
        models = config.get("models", {})
        if not isinstance(models, dict):
            fail(f"Invalid OpenCode providers.{provider}.models in {path}")
        for model, value in models.items():
            if not isinstance(value, dict):
                fail(f"Invalid OpenCode model configuration for {provider}/{model} in {path}")
            if "modelID" in value and not isinstance(value["modelID"], str):
                fail(f"Invalid OpenCode modelID for {provider}/{model} in {path}")
            if "name" in value and not isinstance(value["name"], str):
                fail(f"Invalid OpenCode model name for {provider}/{model} in {path}")
            if "capabilities" in value:
                check_opencode_capabilities(value["capabilities"], provider, model, path)
            if "headers" in value and (
                    not isinstance(value["headers"], dict)
                    or any(not isinstance(item, str) for item in value["headers"].values())):
                fail(f"Invalid OpenCode model headers for {provider}/{model} in {path}")
            if "limit" in value:
                check_opencode_limit(value["limit"], provider, model, path)
            if "disabled" in value:
                if type(value["disabled"]) is not bool:
                    fail(f"Invalid OpenCode model disabled setting for {provider}/{model} in {path}")
                if model in required and value["disabled"] is not False:
                    fail(f"OpenCode model {provider}/{model} is disabled in {path}")
            if "type" in value and value["type"] != "chat":
                fail(f"Unsupported OpenCode model type for {provider}/{model} in {path}; "
                     "only chat models are supported — preserving existing config for manual migration")
            if "package" in value and value["package"] != package:
                fail(f"Conflicting OpenCode model package for {provider}/{model} in {path}")
            if "variants" in value:
                variants = value["variants"]
                if not isinstance(variants, list):
                    fail(f"Invalid OpenCode model variants for {provider}/{model} in {path}; "
                         "preserving existing config for manual migration")
                if variants:
                    fail(f"Unsupported OpenCode model variants for {provider}/{model} in {path}; "
                         "generated Aperture catalog defines no variants — preserving existing config for manual migration")
            check_opencode_body_overlay(value, "body", f"providers.{provider}.models.{model}", path)
            model_settings = value.get("settings", {})
            if not isinstance(model_settings, dict):
                fail(f"Invalid OpenCode model settings for {provider}/{model} in {path}")
            if "authToken" in model_settings:
                fail(f"Conflicting OpenCode {provider} model authToken for {provider}/{model} in {path}; "
                     "native V2 cannot combine authToken with apiKey — remove it before using --aperture")
            check_opencode_body_overlay(model_settings, "body", f"providers.{provider}.models.{model}.settings", path)
            check_opencode_body_overlay(model_settings, "extraBody", f"providers.{provider}.models.{model}.settings", path)
            check_opencode_settings_headers(model_settings, f"providers.{provider}.models.{model}.settings", path)
            check_opencode_cache_warming(model_settings, f"providers.{provider}.models.{model}.settings", path)
            for key, expected in (("baseURL", "https://ai.corp.ts.net/v1"), ("apiKey", "not-required")):
                if key in model_settings and model_settings[key] != expected:
                    fail(f"Conflicting OpenCode model setting {key} for {provider}/{model} in {path}")


def check_opencode_experimental_policies(data, desired, path):
    if "experimental" not in data:
        return
    experimental = data["experimental"]
    if not isinstance(experimental, dict):
        fail(f"Invalid OpenCode experimental configuration in {path}")
    if "policies" not in experimental:
        return
    policies = experimental["policies"]
    if not isinstance(policies, list):
        fail(f"Invalid OpenCode experimental.policies in {path}")
    if policies and not opencode_equal(policies, desired["policies"]):
        fail(f"Conflicting or unsupported OpenCode experimental.policies in {path}; "
             "preserving existing config for manual migration")


def check_opencode_layer(data, desired, path):
    check_opencode_substitutions(data, path)
    data = normalize_opencode_model(data, desired, path)
    check_opencode_values(data, desired, str(path))
    has_v1_managed = check_opencode_v1_managed(data, path)
    check_opencode_provider_selection(data, path)
    check_opencode_experimental_policies(data, desired, path)
    if "default_agent" in data and not isinstance(data["default_agent"], str):
        fail(f"Invalid OpenCode default_agent in {path}")
    if "small_model" in data and not isinstance(data["small_model"], str):
        fail(f"Invalid OpenCode small_model in {path}")
    for section in ("agent", "mode"):
        entries = data.get(section, {})
        if not isinstance(entries, dict):
            fail(f"Invalid OpenCode {section} configuration in {path}")
        for name, value in entries.items():
            if not isinstance(value, dict):
                fail(f"Invalid OpenCode {section}.{name} configuration in {path}")
            if "model" in value and not isinstance(value["model"], str):
                fail(f"Invalid OpenCode {section}.{name}.model in {path}")
            if "variant" in value:
                if not isinstance(value["variant"], str):
                    fail(f"Invalid OpenCode {section}.{name}.variant in {path}")
                if value["variant"] and value.get("disable") is not True:
                    fail(f"Unsupported OpenCode {section}.{name}.variant in {path}; "
                         "generated Aperture catalog defines no variants — remove variant before using --aperture")
    aliases = data.get("agents", {})
    if not isinstance(aliases, dict):
        fail(f"Invalid OpenCode agents configuration in {path}")
    for name, value in aliases.items():
        if not isinstance(value, dict):
            fail(f"Invalid OpenCode agents.{name} configuration in {path}")
    check_opencode_model_overrides(data, path)
    mcp_config = data.get("mcp", {})
    if not isinstance(mcp_config, dict):
        fail(f"Invalid OpenCode mcp configuration in {path}")
    servers = mcp_config.get("servers", {})
    if not isinstance(servers, dict):
        fail(f"Invalid OpenCode mcp.servers configuration in {path}")
    mcp = servers.get("aperture", {})
    if not isinstance(mcp, dict):
        fail(f"Invalid OpenCode mcp.servers.aperture configuration in {path}")
    if "enabled" in mcp:
        fail(f"Unsupported OpenCode V2 mcp.servers.aperture.enabled in {path}; use disabled: false or omit it")
    if "disabled" in mcp and mcp["disabled"] is not False:
        fail(f"OpenCode aperture MCP is disabled in {path}")
    if (any(key in mcp for key in ("command", "cwd", "environment", "headers"))
            or ("oauth" in mcp and mcp["oauth"] is not False)):
        fail(f"Conflicting OpenCode aperture MCP transport or authentication in {path}")
    return data, has_v1_managed


def opencode_wildcard_match(value, pattern):
    normalized = value.replace("\\", "/")
    escaped = re.sub(r"[.+^${}()|\[\]\\]", r"\\\g<0>", pattern.replace("\\", "/"))
    escaped = escaped.replace("*", ".*").replace("?", ".")
    if escaped.endswith(" .*"):
        escaped = escaped[:-3] + "( .*)?"
    escaped = re.sub(r"(?:\.\*){2,}", ".*", escaped)
    return re.fullmatch(escaped, normalized, flags=re.DOTALL) is not None


def check_opencode_provider_selection(effective, path=None):
    suffix = f" in {path}" if path is not None else ""
    for field in ("enabled_providers", "disabled_providers"):
        if field in effective and (not isinstance(effective[field], list)
                                   or any(not isinstance(item, str) for item in effective[field])):
            fail(f"Invalid OpenCode {field}{suffix}")
    if "enabled_providers" in effective:
        enabled = set(effective["enabled_providers"])
        if not set(OPENCODE_V2_PROVIDERS).issubset(enabled):
            fail(f"OpenCode enabled_providers excludes an Aperture provider{suffix}; extend it explicitly")
        if enabled - set(OPENCODE_V2_PROVIDERS):
            fail(f"OpenCode enabled_providers includes non-Aperture providers{suffix} that conflict with "
                 "Aperture-only sandbox policies; preserving existing config for manual migration")
    if any(opencode_wildcard_match(provider, pattern)
           for pattern in effective.get("disabled_providers", [])
           for provider in OPENCODE_V2_PROVIDERS):
        fail(f"OpenCode disabled_providers disables an Aperture provider{suffix}")


def check_opencode_anthropic_auth(effective):
    v2_providers = effective.get("providers", {})
    if isinstance(v2_providers, dict):
        for provider in OPENCODE_V2_PROVIDERS:
            config = v2_providers.get(provider, {})
            if not isinstance(config, dict):
                continue
            settings = config.get("settings", {})
            if isinstance(settings, dict) and "authToken" in settings:
                fail(f"Conflicting OpenCode {provider} authToken; "
                     "native V2 cannot combine authToken with apiKey — remove it before using --aperture")
            models = config.get("models", {})
            if isinstance(models, dict):
                for model, value in models.items():
                    model_settings = value.get("settings", {}) if isinstance(value, dict) else {}
                    if isinstance(model_settings, dict) and "authToken" in model_settings:
                        fail(f"Conflicting OpenCode {provider} model authToken for {provider}/{model}; "
                             "native V2 cannot combine authToken with apiKey — remove it before using --aperture")
    v1_providers = effective.get("provider", {})
    if isinstance(v1_providers, dict):
        for provider in OPENCODE_PROVIDERS:
            config = v1_providers.get(provider, {})
            if not isinstance(config, dict):
                continue
            options = config.get("options", {})
            if isinstance(options, dict) and "authToken" in options:
                fail(f"Conflicting OpenCode V1 {provider} authToken; "
                     "migrate manually before using --aperture")


def valid_opencode_header(name, value):
    return (isinstance(value, str)
            and re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
            and not any(ord(char) > 255 for char in value)
            and not any(char in "\0\r\n" for char in value.strip(" \t\r\n")))


def check_opencode_auth_headers(effective):
    for provider in OPENCODE_V2_PROVIDERS:
        config = effective.get("providers", {}).get(provider, {})
        headers = config.get("headers", {})
        if not isinstance(headers, dict):
            fail(f"Invalid OpenCode provider headers for {provider}; expected an object with string values")
        for key, value in headers.items():
            if not valid_opencode_header(key, value):
                fail(f"Invalid OpenCode provider headers for {provider}; "
                     "expected valid HTTP names and string values")
        native = "x-api-key" if provider == "aperture-anthropic" else "Authorization"
        expected = "not-required" if provider == "aperture-anthropic" else "Bearer not-required"

        def normalize(values):
            return {key.lower(): value.strip(" \t\r\n") for key, value in values.items()}

        models = config.get("models", {})
        if not isinstance(models, dict):
            fail(f"Invalid OpenCode providers.{provider}.models")
        for model in dict.fromkeys((*OPENCODE_MODELS, *models)):
            model_config = models.get(model, {})
            if not isinstance(model_config, dict):
                fail(f"Invalid OpenCode model configuration for {provider}/{model}")
            model_headers = model_config.get("headers", {})
            if not isinstance(model_headers, dict) or any(
                    not valid_opencode_header(key, value) for key, value in model_headers.items()):
                fail(f"Invalid OpenCode model headers for {provider}/{model}")
            request_headers = normalize(
                merge_opencode_headers(
                    merge_opencode_headers({native: expected}, headers),
                    model_headers,
                )
            )
            native_key = native.lower()
            other_key = "authorization" if native_key == "x-api-key" else "x-api-key"
            if request_headers.get(native_key) != expected or other_key in request_headers:
                fail(f"Conflicting OpenCode authentication headers for {provider}/{model}; "
                     "remove them before using --aperture")


def opencode_v2_selection(selection):
    if isinstance(selection, str):
        if re.fullmatch(r"[^/#]+/[^#]+(?:#[^#]+)?", selection):
            return selection
    elif isinstance(selection, dict):
        provider = selection.get("providerID")
        model = selection.get("model")
        variant = selection.get("variant")
        if (isinstance(provider, str) and re.fullmatch(r"[^/#]+", provider)
                and isinstance(model, str) and re.fullmatch(r"[^#]+", model)):
            if "variant" not in selection:
                return provider + "/" + model
            if isinstance(variant, str) and re.fullmatch(r"[^#]+", variant):
                return provider + "/" + model + "#" + variant
    return None


def check_opencode_v2_agent(value, name):
    def valid_json(item):
        if item is None or isinstance(item, (str, bool)):
            return True
        if type(item) is int:
            return abs(item) <= sys.float_info.max
        if type(item) is float:
            return math.isfinite(item)
        if isinstance(item, list):
            return all(valid_json(entry) for entry in item)
        return isinstance(item, dict) and all(valid_json(entry) for entry in item.values())

    def invalid(field):
        fail(f"Invalid OpenCode V2 agent {name}.{field}; resolve it before using --aperture")

    for field in ("system", "description"):
        if field in value and not isinstance(value[field], str):
            invalid(field)
    if "mode" in value and value["mode"] not in ("primary", "subagent", "all"):
        invalid("mode")
    for field in ("hidden", "disabled"):
        if field in value and type(value[field]) is not bool:
            invalid(field)
    if "color" in value and (not isinstance(value["color"], str)
                             or not re.fullmatch(r"#[0-9a-fA-F]{6}", value["color"])):
        invalid("color")
    if "steps" in value:
        steps = value["steps"]
        if (type(steps) not in (int, float) or steps <= 0 or steps > sys.float_info.max
                or (type(steps) is float and (not math.isfinite(steps) or not steps.is_integer()))):
            invalid("steps")
    if "request" in value:
        request = value["request"]
        if not isinstance(request, dict):
            invalid("request")
        if "headers" in request and (
                not isinstance(request["headers"], dict)
                or any(not isinstance(item, str) for item in request["headers"].values())):
            invalid("request.headers")
        if "body" in request and (not isinstance(request["body"], dict)
                                  or not valid_json(request["body"])):
            invalid("request.body")


def opencode_js_key_order(names):
    indexes = {name for name in names
               if re.fullmatch(r"0|[1-9][0-9]{0,9}", name) and int(name) < 4294967295}
    return [*sorted(indexes, key=int), *(name for name in names if name not in indexes)]


def opencode_agents(layers):
    agents = {}
    disabled = set()
    for data in layers:
        legacy = data.get("agent", {})
        aliases = data.get("agents", {})
        mode = data.get("mode", {})
        if not all(isinstance(item, dict) for item in (legacy, aliases, mode)):
            fail("Invalid OpenCode agent configuration")
        # Match V2 ConfigNormalize within each document: agent -> mode (primary) -> native agents.
        layer = dict(legacy)
        for name, value in mode.items():
            if not isinstance(value, dict):
                fail("Invalid OpenCode mode configuration")
            layer[name] = {**value, "mode": "primary"}
        for name, value in aliases.items():
            if not isinstance(value, dict):
                fail("Invalid OpenCode agent configuration")
            selection = None
            if "model" in value:
                selection = opencode_v2_selection(value["model"])
                # V2 ConfigNormalize drops the entire entry on an invalid selection.
                if selection is None:
                    continue
            check_opencode_v2_agent(value, name)
            # V2 ConfigAgent.Info omits "name"; a legacy name from an earlier document remains.
            item = {key: value[key] for key in ("model", "hidden", "mode") if key in value}
            if "disabled" in value:
                item["disable"] = value["disabled"]
            if selection is not None:
                item["model"] = selection
            layer[name] = item
        layer = {name: layer[name] for name in opencode_js_key_order(layer)}
        for name in layer:
            if name in disabled:
                fail(f"Conflicting OpenCode agent {name!r}: disabled in an earlier config file and "
                     "redefined in a later file; migrate manually before using --aperture")
        for name, value in layer.items():
            if isinstance(value, dict) and value.get("disable") is True:
                disabled.add(name)
        agents = merge_opencode_layers(agents, layer)
    return agents


def opencode_default_agent(agents, effective):
    # Match V2 AgentPlugin + PlanPlugin registration order before ConfigAgentPlugin entries.
    defaults = {
        "build": ("primary", False),
        "general": ("subagent", False), "explore": ("subagent", False),
        "compaction": ("primary", True), "title": ("primary", True), "summary": ("primary", True),
        "plan": ("primary", False),
    }
    candidates = {}
    for name in dict.fromkeys((*defaults, *agents)):
        value = agents.get(name, {})
        if not isinstance(value, dict):
            fail("Invalid OpenCode agent configuration")
        mode, hidden = defaults.get(name, ("all", False))
        for field in ("disable", "hidden"):
            if field in value and type(value[field]) is not bool:
                fail("Invalid OpenCode default agent visibility or disable setting")
        mode = value.get("mode", mode)
        hidden = value.get("hidden", hidden)
        if mode not in ("primary", "subagent", "all"):
            fail("Invalid OpenCode default agent mode")
        if not value.get("disable", False):
            candidates[name] = (mode, hidden, value.get("model"), value.get("name"))

    def is_selectable(name):
        return name in candidates and candidates[name][0] != "subagent" and not candidates[name][1]

    selected = effective.get("default_agent")
    if selected is not None and not isinstance(selected, str):
        fail("Invalid OpenCode default_agent")
    if not selected:
        if is_selectable("build"):
            selected = "build"
        else:
            selected = next((name for name in candidates if is_selectable(name)), None)
    if not is_selectable(selected):
        fail("Cannot verify OpenCode default agent; resolve its global configuration before using --aperture")
    agent_name = candidates[selected][3]
    if agent_name is not None and agent_name != selected:
        fail("Conflicting OpenCode default agent name; remove its rename before using --aperture")
    model = candidates[selected][2]
    if model is not None and not isinstance(model, str):
        fail("Invalid OpenCode default agent model")
    if model and "#" in model:
        fail(f"Unsupported OpenCode default agent model variant {model!r}; "
             "generated Aperture catalog defines no variants — remove the variant before using --aperture")
    if model and model != "aperture-anthropic/alibaba/qwen3.8-max":
        fail("Conflicting OpenCode default agent model; resolve it before using --aperture")
    return selected, model


def check_opencode_background_models(agents, effective):
    def check(selection, label):
        if not selection:
            return
        if "#" in selection:
            fail(f"Unsupported OpenCode {label} variant {selection!r}; "
                 "generated Aperture catalog defines no variants — remove the variant before using --aperture")
        provider, _, model = selection.partition("/")
        if provider not in OPENCODE_V2_PROVIDERS or model not in OPENCODE_MODELS:
            fail(f"Conflicting OpenCode {label}; use a supplied Aperture provider and model before using --aperture")

    small_model = effective.get("small_model")
    check(small_model, "small_model")
    background = []
    for name in ("title", "compaction"):
        config = agents.get(name, {})
        model = None if config.get("disable", False) else config.get("model")
        check(model, f"{name} agent model")
        background.append(model)
    for name, config in agents.items():
        if not isinstance(config, dict) or config.get("disable", False):
            continue
        selection = config.get("model")
        if isinstance(selection, str) and "#" in selection:
            provider = selection.partition("/")[0]
            if provider in OPENCODE_V2_PROVIDERS:
                fail(f"Unsupported OpenCode agent {name} model variant {selection!r}; "
                     "generated Aperture catalog defines no variants — remove the variant before using --aperture")
    return small_model, tuple(background)


def check_opencode_agent_files(config, home):
    global_root, home_root = config / "opencode", home / ".opencode"
    try:
        if global_root.resolve() == home_root.resolve():
            fail("OpenCode home and global config directories overlap; resolve their precedence before using --aperture")
    except (OSError, RuntimeError):
        fail("Cannot resolve OpenCode home and global config directories")
    roots = (global_root, home_root)
    for root in roots:
        if root == home_root:
            try:
                root_info = root.stat()
            except FileNotFoundError:
                continue
            except OSError:
                fail(f"Cannot inspect OpenCode home configuration directory {root}")
            if not stat.S_ISDIR(root_info.st_mode):
                fail(f"Expected an OpenCode home configuration directory: {root}")
            for name in ("opencode.json", "opencode.jsonc"):
                try:
                    (root / name).lstat()
                except FileNotFoundError:
                    continue
                except OSError:
                    fail(f"Cannot inspect OpenCode home config {root / name}")
                fail(f"Cannot verify OpenCode home config {root / name}; "
                     "resolve its precedence before using --aperture")
        for folder in ("plugin", "plugins"):
            directory = root / folder
            visited = set()
            stack = [directory]
            while stack:
                current = stack.pop()
                try:
                    info = current.stat()
                except FileNotFoundError:
                    continue
                except OSError:
                    fail(f"Cannot inspect OpenCode plugin directory {directory}")
                if not stat.S_ISDIR(info.st_mode):
                    continue
                identity = (info.st_dev, info.st_ino)
                if identity in visited:
                    continue
                visited.add(identity)
                try:
                    with os.scandir(current) as entries:
                        for entry in entries:
                            if entry.is_dir(follow_symlinks=True):
                                stack.append(Path(entry.path))
                            elif entry.name.lower().endswith((".js", ".ts", ".mjs", ".cjs", ".mts", ".cts")):
                                fail(f"Existing OpenCode plugin files in {directory} require manual "
                                     "review/migration before using --aperture; preserving existing files untouched")
                except OSError:
                    fail(f"Cannot inspect OpenCode plugin directory {directory}")
        for folder in ("agent", "agents", "mode", "modes"):
            directory = root / folder
            visited = set()
            stack = [directory]
            while stack:
                current = stack.pop()
                try:
                    info = current.stat()
                except FileNotFoundError:
                    continue
                except OSError:
                    fail(f"Cannot inspect OpenCode agent directory {directory}")
                if not stat.S_ISDIR(info.st_mode):
                    continue
                identity = (info.st_dev, info.st_ino)
                if identity in visited:
                    continue
                visited.add(identity)
                try:
                    with os.scandir(current) as entries:
                        for entry in entries:
                            if entry.is_dir(follow_symlinks=True):
                                if folder in ("agent", "agents"):
                                    stack.append(Path(entry.path))
                            elif entry.name.endswith(".md"):
                                fail(f"Cannot verify OpenCode global agent files in {directory}; "
                                     "resolve them before using --aperture")
                except OSError:
                    fail(f"Cannot inspect OpenCode agent directory {directory}")


def check_opencode_updater_config(source, path):
    if source is None:
        return
    if source.startswith("\ufeff"):
        source = source[1:]
    data = parse_jsonc(source, path)
    extra = set(data) - {"$schema", "update", "autoupdate"}
    if extra:
        fail(f"Legacy OpenCode config in {path} is not loaded by OpenCode V2 core "
             "(only CLI updater update/autoupdate preferences are read there); "
             "migrate settings manually to opencode.json or opencode.jsonc before using --aperture")
    if "$schema" in data and data["$schema"] != "https://opencode.ai/config.json":
        fail(f"Conflicting OpenCode setting {path}.$schema")
    if "update" in data and data["update"] not in ("disable", "notify", "auto"):
        fail(f"Invalid OpenCode updater policy update in {path}")
    if "autoupdate" in data and not (type(data["autoupdate"]) is bool or data["autoupdate"] == "notify"):
        fail(f"Invalid OpenCode updater policy autoupdate in {path}")


def plan_opencode(config):
    for name in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT"):
        if os.environ.get(name):
            fail(f"{name} is set; resolve the OpenCode config precedence before using --aperture")
    if "OPENCODE_TEST_HOME" in os.environ:
        fail("OPENCODE_TEST_HOME is set; resolve the OpenCode home precedence before using --aperture")
    root = safe_path(config / "opencode")
    for path in reversed((root, *root.parents)):
        if path.exists() and not path.is_dir():
            fail(f"Expected a directory: {path}")
    check_opencode_agent_files(config, Path(os.environ["HOME"]))
    legacy = safe_path(root / "config")
    if legacy.exists():
        fail(f"Legacy OpenCode config requires manual migration before setup: {legacy}")
    # OpenCode V2 core loads only opencode.json then opencode.jsonc (earlier files win on policies;
    # system /etc/opencode, MDM and Group Policy outrank global user policies). config.json is read
    # only by the CLI updater for update/autoupdate preferences and is never written or counted here.
    updater_path = safe_path(root / "config.json")
    updater_content = read_file(updater_path, preserve_newlines=True)
    check_opencode_updater_config(updater_content, updater_path)
    paths = [safe_path(root / name) for name in ("opencode.json", "opencode.jsonc")]
    desired = opencode_desired()
    snapshots = [(legacy, None), (updater_path, updater_content)]
    native_contents = []
    effective = {}
    expanded_effective = {}
    layers = []
    expanded_layers = []
    highest_v1_managed = -1
    highest_v2_managed = -1
    for layer_index, path in enumerate(paths):
        content = read_file(path, preserve_newlines=True)
        source = content
        if source is not None and source.startswith("\ufeff"):
            source = source[1:]
        data = {} if source is None else parse_jsonc(source, path)
        data, has_v1 = check_opencode_layer(data, desired, path)
        expanded = data
        expanded_v1 = has_v1
        if source is not None:
            # OpenCode inserts environment values into raw JSONC before parsing.
            text = re.sub(r"\{env:([^}]+)\}", lambda match: os.environ.get(match.group(1), ""), source)
            check_opencode_file_references(text, path)
            if text != source:
                try:
                    expanded = parse_jsonc(text, path)
                except ValueError:
                    fail(f"OpenCode environment substitution produces invalid or ambiguous JSONC in {path}")
                expanded, expanded_v1 = check_opencode_layer(expanded, desired, path)
        if has_v1 or expanded_v1:
            highest_v1_managed = layer_index
        if (any(key in data.get("providers", {}) for key in OPENCODE_V2_PROVIDERS)
                or "aperture" in data.get("mcp", {}).get("servers", {})):
            highest_v2_managed = layer_index
        snapshots.append((path, content))
        native_contents.append(content)
        layers.append(data)
        expanded_layers.append(expanded)
        effective = merge_opencode_layers(effective, data)
        expanded_effective = merge_opencode_layers(expanded_effective, expanded)
    v2_models = effective.get("providers", {}).get("aperture-anthropic", {}).get("models", {})
    v1_models = effective.get("provider", {}).get("aperture-anthropic", {}).get("models", {})
    for model in OPENCODE_OUTPUT_LIMIT_MODELS:
        limit = v2_models.get(model, {}).get("limit") or v1_models.get(model, {}).get("limit") or {}
        if "context" in limit:
            desired["providers"]["aperture-anthropic"]["models"][model]["limit"]["context"] = limit["context"]
    for model, output in OPENCODE_ADAPTIVE_OUTPUT_LIMIT_MODELS.items():
        limit = v2_models.get(model, {}).get("limit") or v1_models.get(model, {}).get("limit") or {}
        desired_limit = {"output": limit.get("output", output)}
        if "context" in limit:
            desired_limit["context"] = limit["context"]
        desired["providers"]["aperture-anthropic"]["models"][model]["limit"] = desired_limit
    check_opencode_provider_selection(effective)
    check_opencode_provider_selection(expanded_effective)
    check_opencode_anthropic_auth(effective)
    check_opencode_anthropic_auth(expanded_effective)
    agents = opencode_agents(layers)
    expanded_agents = opencode_agents(expanded_layers)
    if opencode_default_agent(agents, effective) != opencode_default_agent(expanded_agents, expanded_effective):
        fail("OpenCode environment substitution changes the default agent; resolve it before using --aperture")
    if (check_opencode_background_models(agents, effective)
            != check_opencode_background_models(expanded_agents, expanded_effective)):
        fail("OpenCode environment substitution changes background models; resolve it before using --aperture")
    if (not preserves_opencode_values(effective, expanded_effective, desired)
            or not preserves_opencode_values(expanded_effective, effective, desired)):
        fail("OpenCode environment substitution changes managed settings; resolve it before using --aperture")
    check_opencode_auth_headers(effective)
    check_opencode_auth_headers(expanded_effective)
    if contains_opencode_values(effective, desired) and highest_v1_managed < highest_v2_managed:
        if not contains_opencode_values(expanded_effective, desired):
            fail("OpenCode environment substitution changes managed settings; resolve it before using --aperture")
        return snapshots, None
    for index in reversed(range(len(paths))):
        path = paths[index]
        content = native_contents[index]
        if content is None:
            if highest_v1_managed > index:
                fail(f"Existing OpenCode V1 Aperture config in {paths[highest_v1_managed]} has higher "
                     f"precedence than {path}; back up and migrate it manually to V2 before using --aperture")
            raw_prospective = {}
            prospective = {}
            for layer_index, (raw_layer, layer) in enumerate(zip(layers, expanded_layers)):
                raw_prospective = merge_opencode_layers(raw_prospective, desired if layer_index == index else raw_layer)
                prospective = merge_opencode_layers(prospective, desired if layer_index == index else layer)
            check_opencode_anthropic_auth(prospective)
            check_opencode_auth_headers(raw_prospective)
            check_opencode_auth_headers(prospective)
            if not contains_opencode_values(prospective, desired):
                fail("OpenCode environment substitution changes managed settings; resolve it before using --aperture")
            return snapshots, (path, json.dumps(desired, indent=2, ensure_ascii=False) + "\n", None)
    fail("Both OpenCode V2 global config files (opencode.json and opencode.jsonc) exist; "
         "merge the Aperture settings explicitly")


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
    preserve_newlines = bool(expected and "\r" in expected)
    current = read_file(path, preserve_newlines=preserve_newlines)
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
        if (file_identity() != identity or read_file(path, preserve_newlines=preserve_newlines) != expected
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
    parser.add_argument("--fish-profile-dir", metavar="DIRECTORY", help=argparse.SUPPRESS)
    parser.add_argument("--defer-codex-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--defer-hermes-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--defer-hermes-dependencies", action="store_true", help=argparse.SUPPRESS)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--apply", action="store_true")
    action.add_argument("--check-codex-install", action="store_true")
    action.add_argument("--reserve-codex-install", action="store_true")
    action.add_argument("--publish-codex-install", action="store_true")
    action.add_argument("--check-opencode-install", action="store_true")
    action.add_argument("--install-opencode", action="store_true")
    action.add_argument("--probe-opencode", metavar="EXECUTABLE")
    action.add_argument("--check-pi-install", action="store_true")
    action.add_argument("--install-pi", action="store_true")
    action.add_argument("--probe-pi", metavar="EXECUTABLE")
    action.add_argument("--check-claude-install", action="store_true")
    action.add_argument("--install-claude", action="store_true")
    action.add_argument("--probe-claude", metavar="EXECUTABLE")
    action.add_argument("--check-kilo-install", action="store_true")
    action.add_argument("--install-kilo", action="store_true")
    action.add_argument("--probe-kilo", metavar="EXECUTABLE")
    action.add_argument("--check-hermes-install", action="store_true")
    action.add_argument("--install-hermes", action="store_true")
    action.add_argument("--check-hermes-home", action="store_true")
    action.add_argument("--probe-hermes", metavar="EXECUTABLE")
    args = parser.parse_args()
    if args.fish_profile_dir is not None and not (args.check or args.apply):
        parser.error("--fish-profile-dir requires --check or --apply")
    if args.defer_codex_check and (not args.check or not args.aperture):
        parser.error("--defer-codex-check requires --check --aperture")
    if args.defer_hermes_check and (not args.check or not args.aperture):
        parser.error("--defer-hermes-check requires --check --aperture")
    if args.defer_hermes_dependencies and not args.check_hermes_install:
        parser.error("--defer-hermes-dependencies requires --check-hermes-install")

    home = safe_path(Path(os.environ["HOME"]))
    if args.check_hermes_install or args.install_hermes or args.check_hermes_home or args.probe_hermes:
        if args.aperture:
            parser.error("Hermes installation/probe actions cannot be combined with --aperture")
        if args.check_hermes_install:
            check_hermes_install(home, defer_dependencies=args.defer_hermes_dependencies)
        elif args.install_hermes:
            install_hermes(home)
        elif args.check_hermes_home:
            hermes_install_paths(home)
        else:
            _, _, checkout, target, _ = hermes_install_paths(home)
            _, launcher_snapshot = selected_hermes_home(home)
            plan = hermes_probe_checkout(args.probe_hermes, target, checkout,
                                         managed=launcher_snapshot)
            with private_creation_umask(), tempfile.TemporaryDirectory(prefix=".hermes-probe-") as directory:
                root = Path(directory)
                env = hermes_probe_environment(home, root, root / "runtime", probe_plan=plan)
                env["PATH"] = os.environ.get("PATH", os.defpath)
                launcher = root / "hermes"
                tokens = shlex.split(plan[1].decode("utf-8"), comments=True)
                # The launcher's -I ignores PYTHONDONTWRITEBYTECODE.
                launcher.write_text("#!/bin/sh\nexec " +
                                    shlex.join([tokens[1], "-B", *tokens[2:5]]) + ' "$@"\n',
                                    encoding="utf-8")
                launcher.chmod(0o700)
                for path, content in plan[2]:
                    if (not os.access(safe_path(path), os.X_OK, effective_ids=True)
                            or path.read_bytes() != content):
                        fail("Hermes launcher changed during the probe; retry setup")
                version = probe_hermes(launcher, env=env, cwd=root)
                for path, content in plan[2]:
                    if (not os.access(safe_path(path), os.X_OK, effective_ids=True)
                            or path.read_bytes() != content):
                        fail("Hermes launcher changed during the probe; retry setup")
                print(version)
        return
    if args.check_claude_install or args.install_claude or args.probe_claude:
        if args.aperture:
            parser.error("Claude Code installation/probe actions cannot be combined with --aperture")
        if args.check_claude_install:
            check_claude_install(home)
        elif args.probe_claude:
            print(probe_claude(args.probe_claude))
        else:
            install_claude(home)
        return
    if args.check_kilo_install or args.install_kilo or args.probe_kilo:
        if args.aperture:
            parser.error("Kilo installation/probe actions cannot be combined with --aperture")
        if args.check_kilo_install:
            check_kilo_install(home)
        elif args.probe_kilo:
            print(probe_kilo(args.probe_kilo))
        else:
            install_kilo(home)
        return
    if args.probe_pi:
        if args.aperture:
            parser.error("Pi version probe cannot be combined with --aperture")
        probe_pi(args.probe_pi)
        return
    if args.check_pi_install or args.install_pi:
        if args.aperture:
            parser.error("Pi installation actions cannot be combined with --aperture")
        if args.check_pi_install:
            check_pi_install(home)
        else:
            install_pi(home)
        return
    if args.check_opencode_install or args.install_opencode or args.probe_opencode:
        if args.aperture:
            parser.error("OpenCode installation/probe actions cannot be combined with --aperture")
        if args.check_opencode_install:
            check_opencode_install(home)
        elif args.probe_opencode:
            print(probe_opencode(args.probe_opencode))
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
    profile_dir = (fish_profile_directory(Path(args.fish_profile_dir))
                   if args.fish_profile_dir is not None else config / "fish/conf.d")
    profiles = [(safe_path(profile_dir / "dotfiles-ai-sandbox.fish"), PATH_PROFILE)]
    if args.aperture:
        selected_hermes_home(home)
        copilot = safe_path(Path(os.environ.get("COPILOT_HOME") or home / ".copilot"))
        codex = safe_path(Path(os.environ.get("CODEX_HOME") or home / ".codex"))
        profiles.append((safe_path(profile_dir / "dotfiles-aperture.fish"), APERTURE_PROFILE))
        check_kilo_active_org(home)
    lock = configuration_lock(home) if args.apply else nullcontext()
    with lock:
        pending = []
        opencode_snapshots = []
        pi_snapshots = []
        claude_snapshots = []
        kilo_snapshots = []
        hermes_snapshots = []
        for path, content in profiles:
            existing = read_file(path)
            if existing is not None and existing != content and not (
                content == PATH_PROFILE and existing == OLD_PATH_PROFILE
            ):
                fail(f"Conflicting Fish profile: {path}")
            if existing != content:
                pending.append((path, content, existing))

        if args.aperture:
            claude_snapshots, claude_pending = plan_claude(home)
            pending[0:0] = claude_pending
            kilo_snapshots, kilo_pending = plan_kilo(home, config)
            pending[0:0] = kilo_pending
            pi_snapshots, pi_pending = plan_pi(home)
            pending[0:0] = pi_pending
            opencode_snapshots, opencode_pending = plan_opencode(config)
            if opencode_pending is not None:
                pending.insert(0, opencode_pending)
            if args.defer_hermes_check:
                hermes_snapshots, hermes_pending = plan_hermes(home, defer_yaml=True)
            else:
                hermes_snapshots, hermes_pending = plan_hermes(home)
            if hermes_pending is not None:
                pending.insert(0, hermes_pending)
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
            if args.aperture:
                check_kilo_active_org(home)
            for path, expected in claude_snapshots:
                safe_path(path)
                if read_file(path, preserve_newlines=True) != expected:
                    fail(f"Claude Code configuration changed during setup; refusing to write: {path}")
            for path, expected in kilo_snapshots:
                safe_path(path)
                if read_file(path, preserve_newlines=True) != expected:
                    fail(f"Kilo configuration changed during setup; refusing to write: {path}")
            if args.aperture:
                check_opencode_agent_files(config, home)
            for path, expected in opencode_snapshots:
                safe_path(path)
                if read_file(path, preserve_newlines=True) != expected:
                    fail(f"OpenCode configuration changed during setup; refusing to write: {path}")
            for path, expected in hermes_snapshots:
                safe_path(path)
                if read_file(path, preserve_newlines=True) != expected:
                    fail(f"Hermes configuration changed during setup; refusing to write: {path}")
            if args.aperture and selected_hermes_home(home)[0] != hermes_snapshots[-1][0].parent:
                fail("Hermes home changed during setup; refusing to write configuration")
            for path, expected in pi_snapshots:
                try:
                    if isinstance(expected, PiPathSnapshot):
                        changed = pi_resource_state(path) != expected.state
                    else:
                        safe_path(path)
                        changed = read_file(path, preserve_newlines=True) != expected
                except (OSError, RuntimeError, ValueError):
                    fail("Cannot safely recheck Pi configuration; resolve it manually.")
                if changed:
                    fail("Pi configuration changed during setup; refusing to write.")
            for path, content, expected in pending:
                if args.fish_profile_dir is not None and path.parent == profile_dir:
                    fish_profile_directory(profile_dir)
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
