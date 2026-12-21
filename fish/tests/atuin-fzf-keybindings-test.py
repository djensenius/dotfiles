#!/usr/bin/env python3
"""Isolated Fish + Atuin + fzf keybinding tests using inert stubs and a PTY."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
import pty
import re
import select
import shutil
import stat
import subprocess
import tempfile
import termios
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
PROMPT_SENTINEL = "__FISH_ATUIN_TEST_PROMPT__> "
FISH_VERSION_RE = re.compile(r"^fish,\s+version\s+(\d+)\.")


def make_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def require_fish4_executable(
    fish_bin: str | None = None,
    *,
    search_path: str | None = None,
) -> str:
    """Require an executable Fish binary reporting major version 4."""
    candidate = shutil.which("fish", path=search_path) if fish_bin is None else fish_bin
    if not candidate:
        raise RuntimeError(
            "Fish 4.x executable is required, but 'fish' was not found on PATH"
        )
    try:
        proc = subprocess.run(
            [candidate, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except OSError as exc:
        raise RuntimeError(f"Failed to execute Fish binary {candidate!r}: {exc}") from exc
    output = (proc.stdout or "").strip()
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(
            f"Fish binary {candidate!r} exited {proc.returncode} for --version "
            f"(stdout={output!r}, stderr={stderr!r})"
        )
    match = FISH_VERSION_RE.match(output)
    if not match:
        raise RuntimeError(f"Unable to parse Fish version from {candidate!r}: {output!r}")
    major = int(match.group(1))
    if major != 4:
        raise RuntimeError(
            f"Fish major version 4 is required, but {candidate!r} reported {output!r}"
        )
    return candidate


def parse_user_bindings(text: str) -> dict[tuple[str, str], str]:
    """Parse Fish 4.x `bind --user` output into (mode, key) -> target."""
    bindings: dict[tuple[str, str], str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("bind "):
            continue
        tokens = line.split()[1:]
        mode = "default"
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if tok == "-M" and idx + 1 < len(tokens):
                mode = tokens[idx + 1]
                idx += 2
            elif tok == "--":
                idx += 1
            else:
                break
        if idx + 1 >= len(tokens):
            continue
        key = tokens[idx].strip("'")
        target = " ".join(tokens[idx + 1 :])
        if key in ("ctrl-r", "ctrl-t", "alt-c", "up"):
            bindings[(mode, key)] = target
    return bindings


def sh_print_lines(text: str) -> str:
    """Emit POSIX sh builtin printf that prints text without relying on PATH/cat."""
    escaped = text.replace("'", "'\"'\"'")
    return f"printf '%s\\n' '{escaped}'"


def modern_fzf_stub_script(log_path: Path) -> str:
    body = """set -g __test_modern_fzf_loaded 1
function fzf_key_bindings
    function fzf-file-widget
        true
    end
    function fzf-history-widget
        true
    end
    function fzf-cd-widget
        true
    end
    if not set -q FZF_CTRL_R_COMMAND; or test -n "$FZF_CTRL_R_COMMAND"
        bind \\cr fzf-history-widget
        bind -M insert \\cr fzf-history-widget
    end
    if not set -q FZF_CTRL_T_COMMAND; or test -n "$FZF_CTRL_T_COMMAND"
        bind \\ct fzf-file-widget
        bind -M insert \\ct fzf-file-widget
    end
    if not set -q FZF_ALT_C_COMMAND; or test -n "$FZF_ALT_C_COMMAND"
        bind \\ec fzf-cd-widget
        bind -M insert \\ec fzf-cd-widget
    end
end
fzf_key_bindings"""
    return f"""#!/bin/sh
printf 'fzf %s\\n' "$*" >> '{log_path}'
if [ "$1" = "--fish" ]; then
{sh_print_lines(body)}
    exit 0
fi
exit 0
"""


def vendored_fzf_stub_script(log_path: Path) -> str:
    return f"""#!/bin/sh
printf 'fzf %s\\n' "$*" >> '{log_path}'
if [ "$1" = "--fish" ]; then
    printf 'unknown option: --fish\\n' >&2
    exit 1
fi
exit 0
"""


def atuin_stub_script(
    log_path: Path,
    *,
    bind_ctrl_r: bool = True,
    bind_up: bool = True,
    noop_output: bool = False,
    fail_first_n: int = 0,
    syntax_error_first_n: int = 0,
    empty_output_first_n: int = 0,
    runtime_fail_first_n: int = 0,
    state_file: Path | None = None,
) -> str:
    ctrl_r_fish4 = (
        "    bind ctrl-r _atuin_search\n    bind -M insert ctrl-r _atuin_search\n"
        if bind_ctrl_r
        else ""
    )
    up_fish4 = (
        "    bind up _atuin_bind_up\n    bind -M insert up _atuin_bind_up\n"
        if bind_up
        else ""
    )

    attempt_checks: list[str] = []
    if fail_first_n > 0:
        attempt_checks.append(
            f"""if [ "$count" -le {fail_first_n} ]; then
    printf 'set -g __atuin_partial_output 1\\n'
    exit 1
fi"""
        )
    if syntax_error_first_n > 0:
        attempt_checks.append(
            f"""if [ "$count" -le {syntax_error_first_n} ]; then
    printf 'function broken ((((\\n'
    exit 0
fi"""
        )
    if empty_output_first_n > 0:
        attempt_checks.append(
            f"""if [ "$count" -le {empty_output_first_n} ]; then
    exit 0
fi"""
        )
    if runtime_fail_first_n > 0:
        attempt_checks.append(
            f"""if [ "$count" -le {runtime_fail_first_n} ]; then
    printf 'begin\\n    false\\nend\\n'
    exit 0
fi"""
        )

    fail_block = ""
    if attempt_checks and state_file is not None:
        checks_text = "\n".join(attempt_checks)
        fail_block = f"""
count=0
if [ -f '{state_file}' ]; then
    read -r count < '{state_file}'
fi
count=$((count + 1))
printf '%s\\n' "$count" > '{state_file}'
{checks_text}
"""

    if noop_output:
        init_payload = sh_print_lines("begin\nend")
    else:
        fn_body = """function _atuin_search
    true
end
function _atuin_bind_up
    true
end"""
        # Match real Atuin 18.29 output shape: emit the Fish 4 conditional
        # wrapper whenever ATUIN_NOBIND is unset, even if both bindings are off.
        bind_body = (
            "if string match -q '4.*' $version\n"
            f"{ctrl_r_fish4}{up_fish4}else\n"
            "end"
        )
        bind_section = (
            'if [ -z "${ATUIN_NOBIND+x}" ]; then\n'
            f"{sh_print_lines(bind_body)}\n"
            "fi"
        )
        init_payload = f"{sh_print_lines(fn_body)}\n{bind_section}"

    return f"""#!/bin/sh
printf 'atuin %s\\n' "$*" >> '{log_path}'
if [ "$1" = "init" ] && [ "$2" = "fish" ]; then
{fail_block}
{init_payload}
exit 0
fi
exit 0
"""


def inert_tool_stub(name: str, log_path: Path) -> str:
    return f"""#!/bin/sh
printf '{name} %s\\n' "$*" >> '{log_path}'
exit 0
"""


class FishAtuinKeybindingsTest(unittest.TestCase):
    fish_bin: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.fish_bin = require_fish4_executable()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="fish-atuin-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.bin_dir = self.root / "bin"
        self.log_path = self.root / "calls.log"
        self.out_dir = self.root / "out"
        self.fish_cfg = self.home / ".config" / "fish"
        (self.fish_cfg / "conf.d").mkdir(parents=True)
        (self.home / ".local" / "share" / "fish" / "vendor_conf.d").mkdir(parents=True)
        self.bin_dir.mkdir()
        self.out_dir.mkdir()

        # Mask any host vendor mise auto-activation hook.
        (self.home / ".local" / "share" / "fish" / "vendor_conf.d" / "mise-activate.fish").write_text(
            "", encoding="utf-8"
        )
        # Deterministic prompt sentinel and empty greeting for PTY readiness checks.
        (self.fish_cfg / "conf.d" / "00-test-prompt.fish").write_text(
            f"set -g fish_greeting ''\n"
            f"function fish_prompt\n"
            f"    printf '%s' '{PROMPT_SENTINEL}'\n"
            f"end\n",
            encoding="utf-8",
        )
        (self.fish_cfg / "config.fish").symlink_to(ROOT / "fish" / "config.fish")
        (self.fish_cfg / "functions").symlink_to(ROOT / "fish" / "functions")

    def base_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = {
            "HOME": str(self.home),
            "USER": "fixture",
            "TERM": "xterm-256color",
            "LC_ALL": "C",
            "PATH": str(self.bin_dir),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "MISE_FISH_AUTO_ACTIVATE": "0",
            "FISH_UNIT_TESTS_RUNNING": "1",
            "fish_features": "no-query-term",
        }
        if extra:
            env.update(extra)
        return env

    def install_fzf(self, *, vendored: bool = False) -> None:
        script = (
            vendored_fzf_stub_script(self.log_path)
            if vendored
            else modern_fzf_stub_script(self.log_path)
        )
        make_executable(self.bin_dir / "fzf", script)

    def install_atuin(
        self,
        *,
        bind_ctrl_r: bool = True,
        bind_up: bool = True,
        noop_output: bool = False,
        fail_first_n: int = 0,
        syntax_error_first_n: int = 0,
        empty_output_first_n: int = 0,
        runtime_fail_first_n: int = 0,
    ) -> None:
        state_file = self.root / "atuin-attempts"
        script = atuin_stub_script(
            self.log_path,
            bind_ctrl_r=bind_ctrl_r,
            bind_up=bind_up,
            noop_output=noop_output,
            fail_first_n=fail_first_n,
            syntax_error_first_n=syntax_error_first_n,
            empty_output_first_n=empty_output_first_n,
            runtime_fail_first_n=runtime_fail_first_n,
            state_file=state_file,
        )
        make_executable(self.bin_dir / "atuin", script)

    def read_calls(self) -> list[str]:
        if not self.log_path.exists():
            return []
        return [
            line.strip()
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def atuin_init_count(self) -> int:
        return sum(1 for c in self.read_calls() if c == "atuin init fish")

    def run_pty_session(
        self,
        commands: list[str],
        *,
        extra_env: dict[str, str] | None = None,
        timeout: float = 10.0,
    ) -> str:
        """Start an interactive Fish shell on a real PTY, wait for prompt, run commands, exit."""
        env = self.base_env(extra_env)
        master_fd, slave_fd = pty.openpty()

        def preexec() -> None:
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(
            [self.fish_bin, "-i"],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=str(self.home),
            env=env,
            preexec_fn=preexec,
            close_fds=True,
        )
        os.close(slave_fd)

        buf = bytearray()
        sentinel_bytes = PROMPT_SENTINEL.encode("utf-8")
        deadline = time.monotonic() + timeout

        def read_until_prompts(expected_count: int) -> None:
            while buf.count(sentinel_bytes) < expected_count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"Timed out waiting for prompt #{expected_count}; output={buf.decode('utf-8', 'replace')!r}"
                    )
                rlist, _, _ = select.select([master_fd], [], [], min(0.2, remaining))
                if rlist:
                    try:
                        chunk = os.read(master_fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                elif proc.poll() is not None:
                    break

        try:
            # Wait for initial interactive startup (conf.d + config.fish + fish_user_key_bindings).
            read_until_prompts(1)
            prompt_num = 1
            for cmd in commands:
                os.write(master_fd, (cmd + "\n").encode("utf-8"))
                prompt_num += 1
                read_until_prompts(prompt_num)
            os.write(master_fd, b"exit\n")
            while time.monotonic() < deadline:
                rlist, _, _ = select.select([master_fd], [], [], 0.2)
                if rlist:
                    try:
                        chunk = os.read(master_fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                if proc.poll() is not None and not rlist:
                    break
            proc.wait(timeout=5)
        finally:
            os.close(master_fd)
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

        output = buf.decode("utf-8", "replace")
        self.assertEqual(proc.returncode, 0, f"Fish PTY exited non-zero ({proc.returncode}): {output}")
        return output

    def dump_cmd(self, name: str) -> str:
        return f"bind --user > '{self.out_dir / name}'"

    def load_bindings(self, name: str) -> dict[tuple[str, str], str]:
        return parse_user_bindings((self.out_dir / name).read_text(encoding="utf-8"))

    def assert_bindings(
        self,
        bindings: dict[tuple[str, str], str],
        *,
        ctrl_r: str | None,
        up: str | None,
        ctrl_t: str | None,
        alt_c: str | None,
        context: str = "",
    ) -> None:
        for mode in ("default", "insert"):
            for key, expected in (
                ("ctrl-r", ctrl_r),
                ("up", up),
                ("ctrl-t", ctrl_t),
                ("alt-c", alt_c),
            ):
                actual = bindings.get((mode, key))
                if expected is None:
                    self.assertNotIn(
                        actual,
                        ("_atuin_search", "_atuin_bind_up", "fzf-history-widget", "fzf-file-widget", "fzf-cd-widget"),
                        f"{context} ({mode}, {key}) unexpectedly bound to {actual!r}; all={bindings}",
                    )
                else:
                    self.assertEqual(
                        actual,
                        expected,
                        f"{context} ({mode}, {key}): expected {expected!r}, got {actual!r}; all={bindings}",
                    )

    def test_modern_fzf_and_atuin_default_startup_and_callbacks(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        var_file = self.out_dir / "var_state"
        modern_file = self.out_dir / "modern_loaded"
        self.run_pty_session(
            [
                self.dump_cmd("startup"),
                f"set -q FZF_CTRL_R_COMMAND; echo $status > '{var_file}'",
                f"set -q __test_modern_fzf_loaded; echo $status > '{modern_file}'",
                "fish_user_key_bindings",
                "fish_user_key_bindings",
                self.dump_cmd("after_callbacks"),
            ]
        )
        self.assertEqual(modern_file.read_text(encoding="utf-8").strip(), "0", "modern fzf --fish stub should load")
        self.assert_bindings(
            self.load_bindings("startup"),
            ctrl_r="_atuin_search",
            up="_atuin_bind_up",
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="startup",
        )
        self.assert_bindings(
            self.load_bindings("after_callbacks"),
            ctrl_r="_atuin_search",
            up="_atuin_bind_up",
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after repeated callbacks",
        )
        self.assertEqual(var_file.read_text(encoding="utf-8").strip(), "1", "FZF_CTRL_R_COMMAND should stay unset")
        self.assertEqual(self.atuin_init_count(), 1)

    def test_keymap_switches_vi_and_emacs(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        self.run_pty_session(
            [
                "fish_vi_key_bindings",
                self.dump_cmd("vi_mode"),
                "fish_default_key_bindings",
                self.dump_cmd("emacs_mode"),
            ]
        )
        for label in ("vi_mode", "emacs_mode"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="_atuin_search",
                up="_atuin_bind_up",
                ctrl_t="fzf-file-widget",
                alt_c="fzf-cd-widget",
                context=label,
            )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_multiple_config_reloads_preserve_bindings_and_single_init(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        self.run_pty_session(
            [
                "source ~/.config/fish/config.fish",
                self.dump_cmd("reload_1"),
                "bind --erase --all --user",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("reload_2"),
            ]
        )
        for label in ("reload_1", "reload_2"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="_atuin_search",
                up="_atuin_bind_up",
                ctrl_t="fzf-file-widget",
                alt_c="fzf-cd-widget",
                context=label,
            )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_vendored_fzf_fallback_with_atuin(self) -> None:
        self.install_fzf(vendored=True)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        details_file = self.out_dir / "vendored_details"
        modern_file = self.out_dir / "vendored_modern_flag"
        self.run_pty_session(
            [
                self.dump_cmd("startup"),
                f"functions --details fzf_key_bindings > '{details_file}'",
                f"set -q __test_modern_fzf_loaded; echo $status > '{modern_file}'",
                "fish_user_key_bindings",
                self.dump_cmd("after_callback"),
                "fish_vi_key_bindings",
                self.dump_cmd("vi_mode"),
                "fish_default_key_bindings",
                "bind --erase --all --user",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("after_reload"),
            ]
        )
        self.assertEqual(modern_file.read_text(encoding="utf-8").strip(), "1")
        self.assertTrue(
            details_file.read_text(encoding="utf-8").strip().endswith("fzf_key_bindings.fish"),
            f"Expected vendored fzf_key_bindings.fish, got {details_file.read_text(encoding='utf-8')!r}",
        )
        for label in ("startup", "after_callback", "vi_mode", "after_reload"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="_atuin_search",
                up="_atuin_bind_up",
                ctrl_t="fzf-file-widget",
                alt_c="fzf-cd-widget",
                context=f"vendored {label}",
            )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_vi_mode_startup_preserves_atuin_and_fzf_bindings(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        (self.fish_cfg / "conf.d" / "01-vi-mode.fish").write_text(
            "set -g fish_key_bindings fish_vi_key_bindings\n",
            encoding="utf-8",
        )
        self.run_pty_session([self.dump_cmd("vi_startup")])
        self.assert_bindings(
            self.load_bindings("vi_startup"),
            ctrl_r="_atuin_search",
            up="_atuin_bind_up",
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="vi mode startup",
        )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_user_fzf_ctrl_r_command_not_clobbered(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        state_file = self.out_dir / "fzf_var"
        self.run_pty_session(
            [
                "fish_user_key_bindings",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("final"),
                f"printf '%s|%s\\n' \"$FZF_CTRL_R_COMMAND\" (set -q -x FZF_CTRL_R_COMMAND; and echo exp; or echo noexp) > '{state_file}'",
            ],
            extra_env={"FZF_CTRL_R_COMMAND": "user-sentinel"},
        )
        self.assertEqual(state_file.read_text(encoding="utf-8").strip(), "user-sentinel|exp")
        self.assert_bindings(
            self.load_bindings("final"),
            ctrl_r="_atuin_search",
            up="_atuin_bind_up",
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="user FZF_CTRL_R_COMMAND preserved",
        )
        self.assertEqual(self.atuin_init_count(), 1)

        # User's own empty FZF_CTRL_R_COMMAND remains respected when Atuin opts out.
        self.log_path.unlink(missing_ok=True)
        self.run_pty_session(
            [self.dump_cmd("empty_opt_out")],
            extra_env={"FZF_CTRL_R_COMMAND": "", "ATUIN_NOBIND": "true"},
        )
        self.assert_bindings(
            self.load_bindings("empty_opt_out"),
            ctrl_r=None,
            up=None,
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="user empty FZF_CTRL_R_COMMAND with ATUIN_NOBIND",
        )
        self.assertEqual(self.atuin_init_count(), 1)

    def assert_atuin_nobind_opt_out(self, *, nobind_value: str, label_prefix: str) -> None:
        for vendored in (False, True):
            with self.subTest(vendored=vendored, nobind_value=nobind_value):
                self.log_path.unlink(missing_ok=True)
                self.install_fzf(vendored=vendored)
                self.install_atuin(bind_ctrl_r=True, bind_up=True)
                env_check = self.out_dir / f"{label_prefix}_env_{vendored}"
                fn_check = self.out_dir / f"{label_prefix}_fns_{vendored}"
                init_startup = self.out_dir / f"{label_prefix}_init_startup_{vendored}"
                init_after = self.out_dir / f"{label_prefix}_init_after_{vendored}"
                self.run_pty_session(
                    [
                        f"printf '%s|%s\\n' (set -q -x ATUIN_NOBIND; echo $status) \"$ATUIN_NOBIND\" > '{env_check}'",
                        f"functions -q _atuin_search; and functions -q _atuin_bind_up; echo $status > '{fn_check}'",
                        f"set -q __dotfiles_atuin_initialized; echo $status > '{init_startup}'",
                        self.dump_cmd(f"{label_prefix}_startup_{vendored}"),
                        "fish_user_key_bindings",
                        "fish_vi_key_bindings",
                        "fish_default_key_bindings",
                        "source ~/.config/fish/config.fish",
                        f"set -q __dotfiles_atuin_initialized; echo $status > '{init_after}'",
                        self.dump_cmd(f"{label_prefix}_after_{vendored}"),
                    ],
                    extra_env={"ATUIN_NOBIND": nobind_value},
                )
                self.assertEqual(env_check.read_text(encoding="utf-8").strip(), f"0|{nobind_value}")
                self.assertEqual(fn_check.read_text(encoding="utf-8").strip(), "0")
                self.assertEqual(init_startup.read_text(encoding="utf-8").strip(), "0")
                self.assertEqual(init_after.read_text(encoding="utf-8").strip(), "0")
                for label in (f"{label_prefix}_startup_{vendored}", f"{label_prefix}_after_{vendored}"):
                    self.assert_bindings(
                        self.load_bindings(label),
                        ctrl_r="fzf-history-widget",
                        up=None,
                        ctrl_t="fzf-file-widget",
                        alt_c="fzf-cd-widget",
                        context=label,
                    )
                self.assertEqual(self.atuin_init_count(), 1)

    def test_atuin_nobind_modern_and_vendored_fzf(self) -> None:
        self.assert_atuin_nobind_opt_out(nobind_value="true", label_prefix="nobind")

    def test_atuin_nobind_empty_value_modern_and_vendored_fzf(self) -> None:
        self.assert_atuin_nobind_opt_out(nobind_value="", label_prefix="nobind_empty")

    def test_atuin_bind_ctrl_r_disabled_only(self) -> None:
        for vendored in (False, True):
            with self.subTest(vendored=vendored):
                self.log_path.unlink(missing_ok=True)
                self.install_fzf(vendored=vendored)
                self.install_atuin(bind_ctrl_r=False, bind_up=True)
                self.run_pty_session(
                    [
                        self.dump_cmd(f"ctrl_r_off_startup_{vendored}"),
                        "fish_user_key_bindings",
                        "fish_vi_key_bindings",
                        "fish_default_key_bindings",
                        "source ~/.config/fish/config.fish",
                        self.dump_cmd(f"ctrl_r_off_after_{vendored}"),
                    ]
                )
                for label in (f"ctrl_r_off_startup_{vendored}", f"ctrl_r_off_after_{vendored}"):
                    self.assert_bindings(
                        self.load_bindings(label),
                        ctrl_r="fzf-history-widget",
                        up="_atuin_bind_up",
                        ctrl_t="fzf-file-widget",
                        alt_c="fzf-cd-widget",
                        context=f"bind_ctrl_r=false {label}",
                    )
                self.assertEqual(self.atuin_init_count(), 1)

    def test_atuin_bind_up_arrow_disabled_only(self) -> None:
        for vendored in (False, True):
            with self.subTest(vendored=vendored):
                self.log_path.unlink(missing_ok=True)
                self.install_fzf(vendored=vendored)
                self.install_atuin(bind_ctrl_r=True, bind_up=False)
                self.run_pty_session(
                    [
                        self.dump_cmd(f"up_off_startup_{vendored}"),
                        "fish_user_key_bindings",
                        "fish_vi_key_bindings",
                        "fish_default_key_bindings",
                        "source ~/.config/fish/config.fish",
                        self.dump_cmd(f"up_off_after_{vendored}"),
                    ]
                )
                for label in (f"up_off_startup_{vendored}", f"up_off_after_{vendored}"):
                    self.assert_bindings(
                        self.load_bindings(label),
                        ctrl_r="_atuin_search",
                        up=None,
                        ctrl_t="fzf-file-widget",
                        alt_c="fzf-cd-widget",
                        context=f"bind_up_arrow=false {label}",
                    )
                self.assertEqual(self.atuin_init_count(), 1)

    def test_atuin_both_bindings_disabled(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=False, bind_up=False)
        marker_startup = self.out_dir / "both_disabled_marker_startup"
        marker_reload = self.out_dir / "both_disabled_marker_reload"
        self.run_pty_session(
            [
                self.dump_cmd("startup"),
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_startup}'",
                "fish_user_key_bindings",
                "source ~/.config/fish/config.fish",
                "source ~/.config/fish/config.fish",
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_reload}'",
                self.dump_cmd("after"),
            ]
        )
        self.assertEqual(marker_startup.read_text(encoding="utf-8").strip(), "0")
        self.assertEqual(marker_reload.read_text(encoding="utf-8").strip(), "0")
        for label in ("startup", "after"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="fzf-history-widget",
                up=None,
                ctrl_t="fzf-file-widget",
                alt_c="fzf-cd-widget",
                context=f"both disabled {label}",
            )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_atuin_noop_begin_end_marks_initialized_once_across_reloads(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(noop_output=True)
        marker_startup = self.out_dir / "noop_marker_startup"
        marker_reload = self.out_dir / "noop_marker_reload"
        self.run_pty_session(
            [
                self.dump_cmd("startup"),
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_startup}'",
                "fish_user_key_bindings",
                "source ~/.config/fish/config.fish",
                "source ~/.config/fish/config.fish",
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_reload}'",
                self.dump_cmd("after"),
            ]
        )
        self.assertEqual(marker_startup.read_text(encoding="utf-8").strip(), "0")
        self.assertEqual(marker_reload.read_text(encoding="utf-8").strip(), "0")
        for label in ("startup", "after"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="fzf-history-widget",
                up=None,
                ctrl_t="fzf-file-widget",
                alt_c="fzf-cd-widget",
                context=f"noop begin/end {label}",
            )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_missing_fzf_with_atuin(self) -> None:
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        self.run_pty_session(
            [
                self.dump_cmd("startup"),
                "fish_user_key_bindings",
                "fish_vi_key_bindings",
                "fish_default_key_bindings",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("after"),
            ]
        )
        for label in ("startup", "after"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="_atuin_search",
                up="_atuin_bind_up",
                ctrl_t=None,
                alt_c=None,
                context=f"missing fzf {label}",
            )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_missing_atuin_with_modern_and_vendored_fzf(self) -> None:
        for vendored in (False, True):
            with self.subTest(vendored=vendored):
                self.log_path.unlink(missing_ok=True)
                self.install_fzf(vendored=vendored)
                self.run_pty_session(
                    [
                        self.dump_cmd(f"startup_{vendored}"),
                        "fish_user_key_bindings",
                        "fish_vi_key_bindings",
                        "fish_default_key_bindings",
                        "source ~/.config/fish/config.fish",
                        self.dump_cmd(f"after_{vendored}"),
                    ]
                )
                for label in (f"startup_{vendored}", f"after_{vendored}"):
                    self.assert_bindings(
                        self.load_bindings(label),
                        ctrl_r="fzf-history-widget",
                        up=None,
                        ctrl_t="fzf-file-widget",
                        alt_c="fzf-cd-widget",
                        context=f"missing atuin {label}",
                    )

    def test_missing_both_fzf_and_atuin(self) -> None:
        self.run_pty_session(
            [
                self.dump_cmd("startup"),
                "fish_user_key_bindings",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("after"),
            ]
        )
        for label in ("startup", "after"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r=None,
                up=None,
                ctrl_t=None,
                alt_c=None,
                context=f"missing both {label}",
            )

    def test_atuin_init_failure_retries_until_success(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True, fail_first_n=1)
        marker_after_fail = self.out_dir / "init_marker_fail"
        partial_after_fail = self.out_dir / "partial_after_fail"
        marker_after_retry = self.out_dir / "init_marker_retry"
        self.run_pty_session(
            [
                self.dump_cmd("after_fail"),
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_after_fail}'",
                f"set -q __atuin_partial_output; echo $status > '{partial_after_fail}'",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("after_retry"),
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_after_retry}'",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("after_second_reload"),
            ]
        )
        self.assertEqual(marker_after_fail.read_text(encoding="utf-8").strip(), "1")
        self.assertEqual(partial_after_fail.read_text(encoding="utf-8").strip(), "1")
        self.assertEqual(marker_after_retry.read_text(encoding="utf-8").strip(), "0")
        self.assert_bindings(
            self.load_bindings("after_fail"),
            ctrl_r="fzf-history-widget",
            up=None,
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after initial failure",
        )
        for label in ("after_retry", "after_second_reload"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="_atuin_search",
                up="_atuin_bind_up",
                ctrl_t="fzf-file-widget",
                alt_c="fzf-cd-widget",
                context=label,
            )
        self.assertEqual(self.atuin_init_count(), 2)

    def test_atuin_init_syntax_error_does_not_mark_initialized(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True, syntax_error_first_n=1)
        marker_after_fail = self.out_dir / "syntax_marker_fail"
        self.run_pty_session(
            [
                self.dump_cmd("after_syntax_fail"),
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_after_fail}'",
                "source ~/.config/fish/config.fish",
                self.dump_cmd("after_syntax_retry"),
            ]
        )
        self.assertEqual(marker_after_fail.read_text(encoding="utf-8").strip(), "1")
        self.assert_bindings(
            self.load_bindings("after_syntax_fail"),
            ctrl_r="fzf-history-widget",
            up=None,
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after syntax error",
        )
        self.assert_bindings(
            self.load_bindings("after_syntax_retry"),
            ctrl_r="_atuin_search",
            up="_atuin_bind_up",
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after syntax retry",
        )
        self.assertEqual(self.atuin_init_count(), 2)

    def test_atuin_init_empty_output_does_not_mark_initialized(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True, empty_output_first_n=1)
        marker_after_empty = self.out_dir / "empty_marker_fail"
        marker_after_retry = self.out_dir / "empty_marker_retry"
        self.run_pty_session(
            [
                self.dump_cmd("after_empty"),
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_after_empty}'",
                "source ~/.config/fish/config.fish",
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_after_retry}'",
                self.dump_cmd("after_empty_retry"),
            ]
        )
        self.assertEqual(marker_after_empty.read_text(encoding="utf-8").strip(), "1")
        self.assertEqual(marker_after_retry.read_text(encoding="utf-8").strip(), "0")
        self.assert_bindings(
            self.load_bindings("after_empty"),
            ctrl_r="fzf-history-widget",
            up=None,
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after empty output",
        )
        self.assert_bindings(
            self.load_bindings("after_empty_retry"),
            ctrl_r="_atuin_search",
            up="_atuin_bind_up",
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after empty output retry",
        )
        self.assertEqual(self.atuin_init_count(), 2)

    def test_atuin_init_runtime_false_does_not_mark_initialized(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True, runtime_fail_first_n=1)
        marker_after_fail = self.out_dir / "runtime_marker_fail"
        marker_after_retry = self.out_dir / "runtime_marker_retry"
        self.run_pty_session(
            [
                self.dump_cmd("after_runtime_fail"),
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_after_fail}'",
                "source ~/.config/fish/config.fish",
                f"set -q __dotfiles_atuin_initialized; echo $status > '{marker_after_retry}'",
                self.dump_cmd("after_runtime_retry"),
            ]
        )
        self.assertEqual(marker_after_fail.read_text(encoding="utf-8").strip(), "1")
        self.assertEqual(marker_after_retry.read_text(encoding="utf-8").strip(), "0")
        self.assert_bindings(
            self.load_bindings("after_runtime_fail"),
            ctrl_r="fzf-history-widget",
            up=None,
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after runtime false failure",
        )
        self.assert_bindings(
            self.load_bindings("after_runtime_retry"),
            ctrl_r="_atuin_search",
            up="_atuin_bind_up",
            ctrl_t="fzf-file-widget",
            alt_c="fzf-cd-widget",
            context="after runtime false retry",
        )
        self.assertEqual(self.atuin_init_count(), 2)

    def test_parse_user_bindings_fish4_forms(self) -> None:
        fish4_output = "\n".join(
            [
                "bind ctrl-r _atuin_search",
                "bind -M insert ctrl-r _atuin_search",
                "bind up _atuin_bind_up",
                "bind -M insert up _atuin_bind_up",
                "bind ctrl-t fzf-file-widget",
                "bind -M insert alt-c fzf-cd-widget",
            ]
        )
        parsed = parse_user_bindings(fish4_output)
        self.assertEqual(parsed[("default", "ctrl-r")], "_atuin_search")
        self.assertEqual(parsed[("insert", "ctrl-r")], "_atuin_search")
        self.assertEqual(parsed[("default", "up")], "_atuin_bind_up")
        self.assertEqual(parsed[("insert", "up")], "_atuin_bind_up")
        self.assertEqual(parsed[("default", "ctrl-t")], "fzf-file-widget")
        self.assertEqual(parsed[("insert", "alt-c")], "fzf-cd-widget")
        self.assertEqual(
            parse_user_bindings("bind -- ctrl-r _atuin_search")[("default", "ctrl-r")],
            "_atuin_search",
        )

        legacy_fish3_output = "\n".join(
            [
                r"bind \cr _atuin_search",
                r"bind -k up _atuin_bind_up",
                r"bind \eOA _atuin_bind_up",
                r"bind -M insert \e\[A _atuin_bind_up",
            ]
        )
        self.assertEqual(parse_user_bindings(legacy_fish3_output), {})

    def test_require_fish4_executable_rejects_missing_and_wrong_major(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "not found on PATH"):
            require_fish4_executable(search_path="")

        for label, script_body in (
            ("fish3", "printf '%s\\n' 'fish, version 3.7.1'\n"),
            ("fish5", "printf '%s\\n' 'fish, version 5.0.0'\n"),
            ("bad_output", "printf '%s\\n' 'not a fish version'\n"),
            ("nonzero", "exit 1\n"),
        ):
            with self.subTest(case=label):
                stub_dir = self.root / f"stub-{label}"
                stub_dir.mkdir()
                stub_fish = stub_dir / "fish"
                make_executable(stub_fish, f"#!/bin/sh\n{script_body}")
                with self.assertRaises(RuntimeError):
                    require_fish4_executable(str(stub_fish))

    def test_dumb_terminal_up_binding_and_no_apply_stderr(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        cb_err = self.out_dir / "dumb_cb_stderr"
        apply_err = self.out_dir / "dumb_apply_stderr"
        reload_err = self.out_dir / "dumb_reload_stderr"
        self.run_pty_session(
            [
                self.dump_cmd("dumb_startup"),
                f"fish_user_key_bindings 2> '{cb_err}'",
                self.dump_cmd("dumb_after_cb"),
                f"__dotfiles_atuin_key_bindings apply 2> '{apply_err}'",
                "bind --erase --all --user",
                f"source ~/.config/fish/config.fish 2> '{reload_err}'",
                self.dump_cmd("dumb_after_reload"),
            ],
            extra_env={"TERM": "dumb"},
        )
        for label in ("dumb_startup", "dumb_after_cb", "dumb_after_reload"):
            self.assert_bindings(
                self.load_bindings(label),
                ctrl_r="_atuin_search",
                up="_atuin_bind_up",
                ctrl_t="fzf-file-widget",
                alt_c="fzf-cd-widget",
                context=f"TERM=dumb {label}",
            )
        for label, err_file in (
            ("callback", cb_err),
            ("apply", apply_err),
            ("reload", reload_err),
        ):
            self.assertEqual(
                err_file.read_text(encoding="utf-8").strip(),
                "",
                f"Unexpected stderr on TERM=dumb during {label}",
            )
        self.assertEqual(self.atuin_init_count(), 1)

    def test_noninteractive_zero_external_init(self) -> None:
        self.install_fzf(vendored=False)
        self.install_atuin(bind_ctrl_r=True, bind_up=True)
        for tool in ("starship", "zoxide", "pay-respects"):
            make_executable(self.bin_dir / tool, inert_tool_stub(tool, self.log_path))

        proc = subprocess.run(
            [self.fish_bin, "-c", "echo NONINTERACTIVE_OK"],
            cwd=str(self.home),
            env=self.base_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr!r}")
        self.assertEqual(proc.stdout.strip(), "NONINTERACTIVE_OK")
        self.assertEqual(self.read_calls(), [], f"Unexpected external calls: {self.read_calls()}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
