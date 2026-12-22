#!/usr/bin/env python3
"""Isolated Fish 4 tests for keeping Homebrew bin ahead of mise shims."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
FISH_VERSION_RE = re.compile(r"^fish,\s+version\s+(\d+)\.")


def make_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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
    proc = subprocess.run(
        [candidate, "--version"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    output = (proc.stdout or "").strip()
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(
            f"Fish binary {candidate!r} exited {proc.returncode} for --version "
            f"(stdout={output!r}, stderr={stderr!r})"
        )
    match = FISH_VERSION_RE.match(output)
    if not match or int(match.group(1)) != 4:
        raise RuntimeError(
            f"Fish major version 4 is required, but {candidate!r} reported {output!r}"
        )
    return candidate


def fish_quote(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class FishBrewBeforeMiseShimsTest(unittest.TestCase):
    fish_bin: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.fish_bin = require_fish4_executable()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="fish-brew-shims-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.fish_cfg = self.home / ".config" / "fish"
        (self.fish_cfg / "conf.d").mkdir(parents=True)
        (self.home / ".local" / "share" / "fish" / "vendor_conf.d").mkdir(parents=True)
        # Mask any host vendor mise auto-activation hook.
        (
            self.home
            / ".local"
            / "share"
            / "fish"
            / "vendor_conf.d"
            / "mise-activate.fish"
        ).write_text("", encoding="utf-8")
        (self.fish_cfg / "config.fish").symlink_to(ROOT / "fish" / "config.fish")
        (self.fish_cfg / "functions").symlink_to(ROOT / "fish" / "functions")

        self.log_path = self.root / "calls.log"
        self.sys_bin = self.root / "sys-bin"
        self.sys_bin.mkdir()
        self.project_bin = self.root / "project" / "bin"
        self.user_bin = self.home / ".local" / "bin"
        self.go_bin = self.root / "mise-installs" / "go" / "bin"
        self.ruby_bin = self.root / "mise-installs" / "ruby" / "bin"
        self.other_bin = self.root / "other-bin"
        for d in (
            self.project_bin,
            self.user_bin,
            self.go_bin,
            self.ruby_bin,
            self.other_bin,
        ):
            d.mkdir(parents=True)

        self.brew_prefix = self.root / "homebrew"
        self.brew_bin = self.brew_prefix / "bin"
        self.brew_bin.mkdir(parents=True)
        self.shims_dir = self.home / ".local" / "share" / "mise" / "shims"
        self.shims_dir.mkdir(parents=True)

        # Inert brew executable that logs if anything invokes it as a subprocess.
        make_executable(
            self.brew_bin / "brew",
            f"#!/bin/sh\nprintf 'brew %s\\n' \"$*\" >> '{self.log_path}'\nexit 0\n",
        )

    def base_env(
        self,
        *,
        path_entries: list[str] | None = None,
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        env = {
            "HOME": str(self.home),
            "USER": "fixture",
            "TERM": "xterm-256color",
            "LC_ALL": "C",
            "PATH": os.pathsep.join(
                path_entries if path_entries is not None else [str(self.sys_bin)]
            ),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "MISE_FISH_AUTO_ACTIVATE": "0",
            "FISH_UNIT_TESTS_RUNNING": "1",
        }
        if extra:
            env.update(extra)
        return env

    def run_fish(
        self,
        script: str,
        *,
        interactive: bool = False,
        env: dict[str, str],
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [self.fish_bin]
        if interactive:
            cmd.append("-i")
        cmd.extend(["-c", script])
        return subprocess.run(
            cmd,
            cwd=str(cwd or self.home),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def read_calls(self) -> list[str]:
        if not self.log_path.exists():
            return []
        return [
            line.strip()
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def run_helper_with_path(
        self,
        path_entries: list[str],
        *,
        extra_env: dict[str, str] | None = None,
        unset_vars: list[str] | None = None,
        calls: int = 1,
    ) -> list[str]:
        unset_lines = [f"set -e {var}" for var in (unset_vars or [])]
        set_path = "set -gx PATH " + " ".join(fish_quote(p) for p in path_entries)
        invoke_lines = ["__dotfiles_brew_before_mise_shims"] * calls
        script = "\n".join(
            [
                *unset_lines,
                set_path,
                *invoke_lines,
                "for p in $PATH; printf '%s\\n' \"$p\"; end",
            ]
        )
        proc = self.run_fish(
            script,
            env=self.base_env(path_entries=[str(self.sys_bin)], extra=extra_env),
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr!r}")
        return proc.stdout.splitlines()

    def install_fake_mise_and_tools(
        self,
        *,
        hook_path_entries: list[str],
        mise_dir: Path,
        shims_dir: Path,
        brew_bin: Path | None,
    ) -> None:
        fish_path_args = " ".join(fish_quote(p) for p in hook_path_entries)
        mise_script = f"""#!/bin/sh
printf 'mise %s\\n' "$*" >> '{self.log_path}'
if [ "$1" = "activate" ]; then
    printf 'functions --erase __mise_cd_hook\\n'
    printf 'set -gx MISE_SHELL fish\\n'
    exit 0
fi
if [ "$1" = "hook-env" ]; then
    printf 'set -gx PATH %s\\n' "{fish_path_args}"
    exit 0
fi
exit 0
"""
        make_executable(mise_dir / "mise", mise_script)

        # Fake shim binaries (should NOT be chosen when Homebrew is ahead of shims).
        make_executable(
            shims_dir / "starship",
            f"""#!/bin/sh
printf 'shim-starship %s\\n' "$*" >> '{self.log_path}'
if [ "$1" = "init" ] && [ "$2" = "fish" ]; then
    printf 'set -g __test_starship_origin shim\\n'
    printf 'function fish_prompt; echo shim-prompt; end\\n'
fi
exit 0
""",
        )
        make_executable(
            shims_dir / "zoxide",
            f"""#!/bin/sh
printf 'shim-zoxide %s\\n' "$*" >> '{self.log_path}'
if [ "$1" = "init" ] && [ "$2" = "fish" ]; then
    printf 'set -g __test_zoxide_origin shim\\n'
    printf 'function __zoxide_hook --on-variable PWD; command zoxide add -- "$PWD"; end\\n'
fi
exit 0
""",
        )
        make_executable(
            shims_dir / "nvim",
            f"#!/bin/sh\nprintf 'shim-nvim %s\\n' \"$*\" >> '{self.log_path}'\nexit 0\n",
        )

        if brew_bin is not None:
            make_executable(
                brew_bin / "starship",
                f"""#!/bin/sh
printf 'brew-starship %s\\n' "$*" >> '{self.log_path}'
if [ "$1" = "init" ] && [ "$2" = "fish" ]; then
    printf 'set -g __test_starship_origin brew\\n'
    printf 'function fish_prompt; echo brew-prompt; end\\n'
fi
exit 0
""",
            )
            make_executable(
                brew_bin / "zoxide",
                f"""#!/bin/sh
printf 'brew-zoxide %s\\n' "$*" >> '{self.log_path}'
if [ "$1" = "init" ] && [ "$2" = "fish" ]; then
    printf 'set -g __test_zoxide_origin brew\\n'
    printf 'function __zoxide_hook --on-variable PWD; command zoxide add -- "$PWD"; end\\n'
fi
exit 0
""",
            )
            make_executable(
                brew_bin / "nvim",
                f"#!/bin/sh\nprintf 'brew-nvim %s\\n' \"$*\" >> '{self.log_path}'\nexit 0\n",
            )

    def test_moves_brew_immediately_before_shims_preserving_runtimes_and_order(self) -> None:
        nonexistent = str(self.root / "missing-project-bin")
        initial = [
            str(self.project_bin),
            str(self.user_bin),
            str(self.go_bin),
            str(self.ruby_bin),
            nonexistent,
            str(self.shims_dir),
            str(self.other_bin),
            str(self.brew_bin),
            str(self.sys_bin),
            str(self.other_bin),
        ]
        result = self.run_helper_with_path(
            initial,
            extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
        )
        expected = [
            str(self.project_bin),
            str(self.user_bin),
            str(self.go_bin),
            str(self.ruby_bin),
            nonexistent,
            str(self.brew_bin),
            str(self.shims_dir),
            str(self.other_bin),
            str(self.sys_bin),
            str(self.other_bin),
        ]
        self.assertEqual(result, expected)
        self.assertEqual(self.read_calls(), [])

    def test_idempotent_across_repeated_calls_and_already_correct_noop(self) -> None:
        initial = [
            str(self.go_bin),
            str(self.shims_dir),
            str(self.other_bin),
            str(self.brew_bin),
            str(self.sys_bin),
        ]
        result = self.run_helper_with_path(
            initial,
            extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            calls=3,
        )
        expected = [
            str(self.go_bin),
            str(self.brew_bin),
            str(self.shims_dir),
            str(self.other_bin),
            str(self.sys_bin),
        ]
        self.assertEqual(result, expected)

        # Already-correct ordering (with intervening entry) must remain untouched.
        already_ordered = [
            str(self.go_bin),
            str(self.brew_bin),
            str(self.other_bin),
            str(self.shims_dir),
            str(self.sys_bin),
        ]
        self.assertEqual(
            self.run_helper_with_path(
                already_ordered,
                extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
            already_ordered,
        )

    def test_custom_mise_data_dir_and_xdg_and_home_fallback(self) -> None:
        custom_data = self.root / "custom-mise-data"
        custom_shims = custom_data / "shims"
        custom_shims.mkdir(parents=True)
        xdg_data = self.root / "xdg-data"
        xdg_shims = xdg_data / "mise" / "shims"
        xdg_shims.mkdir(parents=True)

        # 1. MISE_DATA_DIR takes priority over XDG_DATA_HOME and HOME.
        initial = [
            str(self.go_bin),
            str(xdg_shims),
            str(custom_shims),
            str(self.brew_bin),
            str(self.sys_bin),
        ]
        result = self.run_helper_with_path(
            initial,
            extra_env={
                "HOMEBREW_PREFIX": str(self.brew_prefix),
                "MISE_DATA_DIR": str(custom_data),
                "XDG_DATA_HOME": str(xdg_data),
            },
        )
        self.assertEqual(
            result,
            [
                str(self.go_bin),
                str(xdg_shims),
                str(self.brew_bin),
                str(custom_shims),
                str(self.sys_bin),
            ],
        )

        # 2. Empty MISE_DATA_DIR falls back to XDG_DATA_HOME/mise/shims.
        result_xdg = self.run_helper_with_path(
            [str(xdg_shims), str(self.brew_bin), str(self.sys_bin)],
            extra_env={
                "HOMEBREW_PREFIX": str(self.brew_prefix),
                "MISE_DATA_DIR": "",
                "XDG_DATA_HOME": str(xdg_data),
            },
        )
        self.assertEqual(
            result_xdg,
            [str(self.brew_bin), str(xdg_shims), str(self.sys_bin)],
        )

        # 3. Unset MISE_DATA_DIR and XDG_DATA_HOME fall back to HOME/.local/share/mise/shims.
        result_home = self.run_helper_with_path(
            [str(self.shims_dir), str(self.brew_bin), str(self.sys_bin)],
            extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            unset_vars=["MISE_DATA_DIR", "XDG_DATA_HOME"],
        )
        self.assertEqual(
            result_home,
            [str(self.brew_bin), str(self.shims_dir), str(self.sys_bin)],
        )

    def test_custom_homebrew_prefix_and_path_normalization(self) -> None:
        custom_prefix = self.root / "custom-brew"
        custom_bin = custom_prefix / "bin"
        make_executable(custom_bin / "brew", "#!/bin/sh\nexit 0\n")

        initial = [
            str(self.go_bin),
            f"{self.shims_dir}/",
            str(self.other_bin),
            f"{custom_bin}/",
            str(self.sys_bin),
        ]
        result = self.run_helper_with_path(
            initial,
            extra_env={
                "HOMEBREW_PREFIX": f"{custom_prefix}//",
                "MISE_DATA_DIR": f"{self.home / '.local' / 'share' / 'mise'}//",
            },
        )
        self.assertEqual(
            result,
            [
                str(self.go_bin),
                f"{custom_bin}/",
                f"{self.shims_dir}/",
                str(self.other_bin),
                str(self.sys_bin),
            ],
        )

    def test_noop_cases_missing_brew_missing_shims_or_missing_dirs(self) -> None:
        # 1. No HOMEBREW_PREFIX (standard Linux/no-Brew).
        linux_path = [str(self.shims_dir), str(self.brew_bin), str(self.sys_bin)]
        self.assertEqual(
            self.run_helper_with_path(linux_path, unset_vars=["HOMEBREW_PREFIX"]),
            linux_path,
        )

        # 2. HOMEBREW_PREFIX points to nonexistent directory.
        missing_prefix = self.root / "no-such-brew"
        self.assertEqual(
            self.run_helper_with_path(
                linux_path,
                extra_env={"HOMEBREW_PREFIX": str(missing_prefix)},
            ),
            linux_path,
        )

        # 3. HOMEBREW_PREFIX/bin exists, but brew executable is absent or not executable.
        no_exe_prefix = self.root / "brew-no-exe"
        no_exe_bin = no_exe_prefix / "bin"
        no_exe_bin.mkdir(parents=True)
        (no_exe_bin / "brew").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (no_exe_bin / "brew").chmod(0o644)
        no_exe_path = [str(self.shims_dir), str(no_exe_bin), str(self.sys_bin)]
        self.assertEqual(
            self.run_helper_with_path(
                no_exe_path,
                extra_env={"HOMEBREW_PREFIX": str(no_exe_prefix)},
            ),
            no_exe_path,
        )

        # 4. Shims directory absent from PATH.
        no_shims_path = [str(self.go_bin), str(self.brew_bin), str(self.sys_bin)]
        self.assertEqual(
            self.run_helper_with_path(
                no_shims_path,
                extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
            no_shims_path,
        )

        # 5. Brew bin absent from PATH (must NOT insert brew_bin).
        no_brew_in_path = [str(self.go_bin), str(self.shims_dir), str(self.sys_bin)]
        self.assertEqual(
            self.run_helper_with_path(
                no_brew_in_path,
                extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
            no_brew_in_path,
        )

    def test_boundary_indices_and_existing_duplicates(self) -> None:
        # 1. Shims at index 1, brew_bin at final index.
        self.assertEqual(
            self.run_helper_with_path(
                [str(self.shims_dir), str(self.brew_bin)],
                extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
            [str(self.brew_bin), str(self.shims_dir)],
        )

        # 2. Duplicate brew_bin entries after shims: move only first brew_bin, no added duplicates.
        dup_after = [
            str(self.go_bin),
            str(self.shims_dir),
            str(self.other_bin),
            str(self.brew_bin),
            str(self.sys_bin),
            str(self.brew_bin),
        ]
        self.assertEqual(
            self.run_helper_with_path(
                dup_after,
                extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
            [
                str(self.go_bin),
                str(self.brew_bin),
                str(self.shims_dir),
                str(self.other_bin),
                str(self.sys_bin),
                str(self.brew_bin),
            ],
        )

        # 3. Brew already before shims even with later duplicate: strict no-op.
        dup_already_ok = [
            str(self.brew_bin),
            str(self.go_bin),
            str(self.shims_dir),
            str(self.brew_bin),
        ]
        self.assertEqual(
            self.run_helper_with_path(
                dup_already_ok,
                extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
            dup_already_ok,
        )

        # 4. Multiple shims entries: brew_bin moves ahead of the first shims entry.
        dup_shims = [
            str(self.go_bin),
            str(self.shims_dir),
            str(self.other_bin),
            str(self.brew_bin),
            str(self.shims_dir),
            str(self.sys_bin),
        ]
        self.assertEqual(
            self.run_helper_with_path(
                dup_shims,
                extra_env={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
            [
                str(self.go_bin),
                str(self.brew_bin),
                str(self.shims_dir),
                str(self.other_bin),
                str(self.shims_dir),
                str(self.sys_bin),
            ],
        )

    def test_interactive_startup_and_repeated_cd_hooks_select_brew_binaries(self) -> None:
        dir_a = self.root / "work-a"
        dir_b = self.root / "work-b"
        dir_a.mkdir()
        dir_b.mkdir()

        hook_path = [
            str(self.project_bin),
            str(self.go_bin),
            str(self.ruby_bin),
            str(self.shims_dir),
            str(self.other_bin),
            str(self.brew_bin),
            str(self.sys_bin),
        ]
        self.install_fake_mise_and_tools(
            hook_path_entries=hook_path,
            mise_dir=self.sys_bin,
            shims_dir=self.shims_dir,
            brew_bin=self.brew_bin,
        )
        # Active mise Go/Ruby runtimes must still win over Homebrew Go/Ruby.
        make_executable(self.go_bin / "go", "#!/bin/sh\nexit 0\n")
        make_executable(self.ruby_bin / "ruby", "#!/bin/sh\nexit 0\n")
        make_executable(self.brew_bin / "go", "#!/bin/sh\nexit 0\n")
        make_executable(self.brew_bin / "ruby", "#!/bin/sh\nexit 0\n")

        expected_path = [
            str(self.project_bin),
            str(self.go_bin),
            str(self.ruby_bin),
            str(self.brew_bin),
            str(self.shims_dir),
            str(self.other_bin),
            str(self.sys_bin),
        ]

        script = "\n".join(
            [
                "printf 'START_PATH=%s\\n' (string join ':' -- $PATH)",
                "printf 'START_GO=%s\\n' (command -s go)",
                "printf 'START_RUBY=%s\\n' (command -s ruby)",
                "printf 'START_STARSHIP=%s\\n' (command -s starship)",
                "printf 'START_ZOXIDE=%s\\n' (command -s zoxide)",
                "printf 'START_SUDO_EDITOR=%s\\n' \"$SUDO_EDITOR\"",
                "printf 'STARSHIP_ORIGIN=%s\\n' \"$__test_starship_origin\"",
                "printf 'ZOXIDE_ORIGIN=%s\\n' \"$__test_zoxide_origin\"",
                f"cd {fish_quote(str(dir_a))}",
                "printf 'CDA_PATH=%s\\n' (string join ':' -- $PATH)",
                f"cd {fish_quote(str(dir_b))}",
                "printf 'CDB_PATH=%s\\n' (string join ':' -- $PATH)",
                f"cd {fish_quote(str(dir_a))}",
                "printf 'CDA2_PATH=%s\\n' (string join ':' -- $PATH)",
            ]
        )

        proc = self.run_fish(
            script,
            interactive=True,
            env=self.base_env(
                path_entries=[str(self.sys_bin)],
                extra={"HOMEBREW_PREFIX": str(self.brew_prefix)},
            ),
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr!r}")

        kv = dict(
            line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line
        )
        expected_joined = ":".join(expected_path)
        self.assertEqual(kv["START_PATH"], expected_joined)
        self.assertEqual(kv["CDA_PATH"], expected_joined)
        self.assertEqual(kv["CDB_PATH"], expected_joined)
        self.assertEqual(kv["CDA2_PATH"], expected_joined)
        self.assertEqual(kv["START_GO"], str(self.go_bin / "go"))
        self.assertEqual(kv["START_RUBY"], str(self.ruby_bin / "ruby"))
        self.assertEqual(kv["START_STARSHIP"], str(self.brew_bin / "starship"))
        self.assertEqual(kv["START_ZOXIDE"], str(self.brew_bin / "zoxide"))
        self.assertEqual(kv["START_SUDO_EDITOR"], str(self.brew_bin / "nvim"))
        self.assertEqual(kv["STARSHIP_ORIGIN"], "brew")
        self.assertEqual(kv["ZOXIDE_ORIGIN"], "brew")

        calls = self.read_calls()
        # No brew subprocess invoked; no shim starship/zoxide invoked.
        self.assertFalse(any(c.startswith("brew ") for c in calls), msg=calls)
        self.assertFalse(any(c.startswith("shim-") for c in calls), msg=calls)

        # mise activate once + mise hook-env once at startup + once per cd (3 cds = 4 total).
        self.assertEqual(calls.count("mise activate fish --no-hook-env"), 1, msg=calls)
        self.assertEqual(calls.count("mise hook-env -s fish"), 4, msg=calls)

        # Starship & zoxide initialized once via brew, and each cd invoked brew-zoxide add.
        self.assertEqual(calls.count("brew-starship init fish"), 1, msg=calls)
        self.assertEqual(calls.count("brew-zoxide init fish"), 1, msg=calls)
        self.assertEqual(
            [c for c in calls if c.startswith("brew-zoxide add")],
            [
                f"brew-zoxide add -- {dir_a}",
                f"brew-zoxide add -- {dir_b}",
                f"brew-zoxide add -- {dir_a}",
            ],
        )

    def test_linux_no_brew_interactive_startup_unchanged(self) -> None:
        dir_a = self.root / "linux-work"
        dir_a.mkdir()

        hook_path = [
            str(self.project_bin),
            str(self.go_bin),
            str(self.shims_dir),
            str(self.sys_bin),
        ]
        self.install_fake_mise_and_tools(
            hook_path_entries=hook_path,
            mise_dir=self.sys_bin,
            shims_dir=self.shims_dir,
            brew_bin=None,
        )

        script = "\n".join(
            [
                "printf 'START_PATH=%s\\n' (string join ':' -- $PATH)",
                "printf 'START_STARSHIP=%s\\n' (command -s starship)",
                "printf 'START_ZOXIDE=%s\\n' (command -s zoxide)",
                f"cd {fish_quote(str(dir_a))}",
                "printf 'CDA_PATH=%s\\n' (string join ':' -- $PATH)",
            ]
        )

        proc = self.run_fish(
            script,
            interactive=True,
            env=self.base_env(path_entries=[str(self.sys_bin)]),
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr!r}")

        kv = dict(
            line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line
        )
        expected_joined = ":".join(hook_path)
        self.assertEqual(kv["START_PATH"], expected_joined)
        self.assertEqual(kv["CDA_PATH"], expected_joined)
        self.assertEqual(kv["START_STARSHIP"], str(self.shims_dir / "starship"))
        self.assertEqual(kv["START_ZOXIDE"], str(self.shims_dir / "zoxide"))

        calls = self.read_calls()
        self.assertIn("shim-starship init fish", calls)
        self.assertIn("shim-zoxide init fish", calls)
        self.assertIn(f"shim-zoxide add -- {dir_a}", calls)


if __name__ == "__main__":
    unittest.main()
