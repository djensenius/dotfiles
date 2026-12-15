#!/usr/bin/env python3
"""Private-fixture tests for `xbuild run` and the lock identity checks.

Every lock lives in a per-test TemporaryDirectory selected through TMPDIR. Only
the real /usr/bin/lockf is native; xcodebuild/xcrun are stubs and no simulator,
Xcode or shared xbuild lock is ever touched. The attacker steps only rename,
unlink or symlink the fixture's own lock path.
"""

import contextlib
import importlib.util
import io
import json
import os
import uuid
from pathlib import Path
import plistlib
import pty
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


sys.dont_write_bytecode = True
BIN = Path(__file__).resolve().parents[1] / "bin"
LOCKF = "/usr/bin/lockf"
spec = importlib.util.spec_from_file_location("xbuild_guarded_run", BIN / "xbuild-guarded-run.py")
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)

JOB = f"""#!{sys.executable}
import json, os, pathlib, signal, subprocess, sys, time
base = pathlib.Path(os.environ["JOB_DIR"])
name = os.environ["JOB_NAME"]
mode = os.environ.get("JOB_MODE", "gate")
cookie = os.environ["JOB_COOKIE"]
(base / f"{{name}}.argv").write_text(json.dumps(sys.argv[1:]))
(base / f"{{name}}.pid").write_text(str(os.getpid()))
(base / f"{{name}}.env-run-active").write_text(os.environ.get("XBUILD_RUN_ACTIVE", ""))
lock = os.environ["JOB_LOCK"]
if mode == "ignore-term":
    def note_term(*_):
        (base / f"{{name}}.termed").touch()
    signal.signal(signal.SIGTERM, note_term)


def sleeper(**options):
    # The private cookie in argv lets teardown prove ownership before any kill.
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", cookie],
        close_fds=False, **options).pid


tree = []
if mode in ("tree", "ignore-term"):
    # close_fds=False: descendants inherit the supervisor's lifeline descriptor.
    tree.append(sleeper())
    tree.append(int(subprocess.check_output(
        ["/bin/bash", "-c", f'"{{sys.executable}}" -c "import time; time.sleep(60)" {{cookie}} '
         '>/dev/null 2>&1 & echo $!'], text=True, close_fds=False)))
if mode in ("detach", "leftover"):
    tree.append(sleeper(start_new_session=(mode == "detach"),
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
(base / f"{{name}}.tree").write_text(json.dumps(tree))
if mode == "replace-then-exit":
    os.rename(base / "attacker-file", lock)
    sys.exit(0)
if mode == "away-and-back":
    os.rename(lock, str(lock) + ".away")
    os.rename(str(lock) + ".away", lock)
    sys.exit(0)
if mode == "leftover":
    sys.exit(0)
if mode == "nested":
    result = subprocess.run([os.environ["JOB_XBUILD"], "build"], capture_output=True, text=True)
    (base / f"{{name}}.nested").write_text(json.dumps([result.returncode, result.stderr]))
    sys.exit(0)
critical = base / "critical-section"
if os.environ.get("JOB_CRITICAL"):
    try:
        os.close(os.open(critical, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        sys.exit(97)
(base / f"{{name}}.ready").touch()
deadline = time.monotonic() + 60
if mode in ("tree", "detach", "ignore-term"):
    release = None
else:
    release = [base / f"release-{{name}}", base / "release-all"]
while True:
    if release and any(path.exists() for path in release):
        break
    if time.monotonic() > deadline:
        sys.exit(94)
    time.sleep(0.01)
if os.environ.get("JOB_CRITICAL"):
    os.unlink(critical)
(base / f"{{name}}.ino").write_text(json.dumps(
    [os.stat(lock).st_dev, os.stat(lock).st_ino]))
(base / f"{{name}}.done").touch()
sys.exit(int(os.environ.get("JOB_EXIT", "0")))
"""

XCODEBUILD = f"""#!{sys.executable}
import json, os, pathlib, signal, sys, time
base = pathlib.Path(os.environ["JOB_DIR"])
(base / "xcodebuild.argv").write_text(json.dumps(sys.argv[1:]))
(base / "xcodebuild.pid").write_text(str(os.getpid()))
caught = []
if os.environ.get("STUB_CATCH"):
    # Handles INT/TERM/HUP and then exits NORMALLY, like a tool with its own handler.
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda n, frame: caught.append(signal.Signals(n).name[3:]))
if os.environ.get("STUB_IGNORE_TERM"):
    # Survives forwarded INT/TERM/HUP (only recording them), like a stubborn tool.
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda n, frame: (base / f"xcodebuild.seen-{{signal.Signals(n).name}}").touch())
if os.environ.get("STUB_BACKGROUND"):
    import subprocess
    leftover = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", os.environ["JOB_COOKIE"]],
        close_fds=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (base / "xcodebuild.leftover").write_text(str(leftover.pid))
if os.environ.get("STUB_STDIN_OUT"):
    (base / "xcodebuild.stdin").write_text(sys.stdin.readline())
action = os.environ.get("STUB_LOCK_ACTION")
lock = os.environ["JOB_LOCK"]
if action == "replace":
    os.rename(base / "attacker-file", lock)
elif action == "delete":
    os.unlink(lock)
elif action == "symlink":
    os.unlink(lock)
    os.symlink(base / "attacker-file", lock)
critical = base / "critical-section"
if os.environ.get("STUB_CRITICAL"):
    try:
        os.close(os.open(critical, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        sys.exit(97)
if os.environ.get("BUILD_READY"):
    pathlib.Path(os.environ["BUILD_READY"]).touch()
    deadline = time.monotonic() + 30
    while not pathlib.Path(os.environ["BUILD_RELEASE"]).exists() and not caught:
        if time.monotonic() > deadline:
            sys.exit(94)
        time.sleep(0.01)
if os.environ.get("STUB_CATCH"):
    (base / "xcodebuild.signals").write_text(json.dumps(caught))
if os.environ.get("STUB_CRITICAL"):
    os.unlink(critical)
sys.exit(int(os.environ.get("BUILD_EXIT", "0")))
"""

XCRUN = f"""#!{sys.executable}
import json, os, pathlib, sys, time
pathlib.Path(os.environ["JOB_DIR"], "xcrun.argv").write_text(json.dumps(sys.argv[1:]))
if os.environ.get("XCRUN_READY"):
    pathlib.Path(os.environ["XCRUN_READY"]).touch()
    deadline = time.monotonic() + 30
    while not pathlib.Path(os.environ["XCRUN_RELEASE"]).exists() and time.monotonic() < deadline:
        time.sleep(0.01)
"""


def default_interrupt_signals():
    """Children must not inherit SIG_IGN for INT/QUIT from a backgrounded test run.

    bash cannot trap a signal that was ignored when it started, which would make
    the deliberate INT tests depend on how the suite itself was launched.
    """
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGQUIT, signal.SIG_DFL)


def process_gone(pid):
    """True when the pid no longer exists or is only an unreaped zombie."""
    state = subprocess.run(
        ["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True,
    ).stdout.strip()
    return state == "" or state.startswith("Z")


@unittest.skipUnless(sys.platform == "darwin", "native lockf and kqueue tests require macOS")
class GuardedRunTests(unittest.TestCase):
    BASH = "/bin/bash"  # the system bash 3.2; see GuardedRunBash5Tests

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="xbuild-run-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.jobs = self.base / "jobs"
        self.bin = self.base / "bin"
        locks = self.base / "locks"
        for path in (self.jobs, self.bin, locks):
            path.mkdir()
        self.lock = locks / "xbuild-run-fixture.lock"
        for name, source in (("xcodebuild", XCODEBUILD), ("xcrun", XCRUN)):
            (self.bin / name).write_text(source)
            (self.bin / name).chmod(0o755)
        for name, target in (
            ("python3", sys.executable), ("bash", self.BASH), ("lockf", LOCKF),
        ):
            (self.bin / name).symlink_to(target)
        self.job = self.jobs / "job.py"
        self.job.write_text(JOB)
        self.job.chmod(0o755)
        (self.jobs / "attacker-file").write_text("replacement")
        installed = self.base / "installed bin"
        installed.mkdir()
        self.wrapper = installed / "xbuild"
        (self.base / "tracked-link").symlink_to(BIN / "xbuild")
        self.wrapper.symlink_to("../tracked-link")
        self.env = {
            "HOME": str(self.base), "PATH": f"{self.bin}:/usr/bin:/bin",
            "USER": "run-fixture", "TMPDIR": str(locks), "JOB_DIR": str(self.jobs),
            "JOB_LOCK": str(self.lock), "JOB_XBUILD": str(self.wrapper),
            "JOB_COOKIE": f"xbuild-fixture-{uuid.uuid4().hex}",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if "PYTHONPATH" in os.environ:
            # Lets a run emulate an older interpreter (sitecustomize) end to end.
            self.env["PYTHONPATH"] = os.environ["PYTHONPATH"]
        self.started = []
        self.addCleanup(self.stop_everything)
        # A bystander that no guarded run owns; it must survive every abort.
        self.sentinel = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(self.reap, self.sentinel)

    def reap(self, process):
        if process.poll() is None:
            process.kill()
        process.wait()

    def stop_everything(self):
        (self.jobs / "release-all").touch()
        for process in self.started:
            try:
                process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
        self.kill_owned_leftovers()

    def kill_owned_leftovers(self):
        """Kill only processes carrying this test's private markers.

        Ownership is the per-test cookie in argv (stub tools, sleepers) or the
        watchdog marker together with this test's private directory; recorded
        pids alone are never trusted because they could be reused.
        """
        cookie, private = self.env["JOB_COOKIE"], str(self.base)
        for pid, _, command in self.process_table():
            ours = cookie in command or ("xbuild-watchdog" in command and private in command)
            if ours and pid != os.getpid():
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    @staticmethod
    def process_table():
        output = subprocess.run(["/bin/ps", "-A", "-o", "pid=,pgid=,command="],
                                capture_output=True, text=True).stdout
        rows = []
        for line in output.splitlines():
            fields = line.split(None, 2)
            if len(fields) == 3 and fields[0].isdigit() and fields[1].isdigit():
                rows.append((int(fields[0]), int(fields[1]), fields[2]))
        return rows

    # --- process helpers -------------------------------------------------
    def popen(self, argv, env=None, **options):
        # Never inherit a terminal: tty stdin selects the legacy foreground path.
        options.setdefault("stdin", subprocess.DEVNULL)
        options.setdefault("preexec_fn", default_interrupt_signals)
        process = subprocess.Popen(
            argv, cwd=self.base, env=env or self.env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options,
        )
        self.started.append(process)
        return process

    def run_args(self, wait=20, run=30, grace=2):
        return ["--max-wait", str(wait), "--max-run", str(run), "--grace", str(grace)]

    def job_env(self, name, mode="gate", **extra):
        return {**self.env, "JOB_NAME": name, "JOB_MODE": mode, **extra}

    def start_run(self, name, *job_args, mode="gate", options=None, **extra):
        argv = [str(self.wrapper), "run", *(options or self.run_args()), "--",
                str(self.job), *job_args]
        return self.popen(argv, self.job_env(name, mode, **extra))

    def run_to_end(self, argv, env=None):
        return subprocess.run(
            argv, cwd=self.base, env=env or self.env, text=True, capture_output=True,
            timeout=30, stdin=subprocess.DEVNULL)

    def wait_for(self, path, process=None):
        deadline = time.monotonic() + 10
        while not path.exists():
            if process is not None and process.poll() is not None:
                output, error = process.communicate()
                self.fail(f"exited ({process.returncode}) before {path.name}: {output}{error}")
            if time.monotonic() > deadline:
                self.fail(f"fixture did not reach {path.name}")
            time.sleep(0.005)

    def assert_waiting(self, process):
        ready, _, _ = select.select([process.stderr], [], [], 10)
        self.assertTrue(ready, "contender never reported lock contention")
        self.assertIn("waiting for the lock", process.stderr.readline())
        self.assertIsNone(process.poll())

    def finish(self, process):
        output, error = process.communicate(timeout=20)
        return process.returncode, output, error

    def release(self, name):
        (self.jobs / f"release-{name}").touch()

    def job_pid(self, name):
        return int(self.jobs.joinpath(f"{name}.pid").read_text())

    def tree(self, name):
        return json.loads(self.jobs.joinpath(f"{name}.tree").read_text())

    def lock_identity(self):
        info = os.stat(self.lock)
        return info.st_dev, info.st_ino

    def lock_is_free_by_file_mode(self):
        return subprocess.run([LOCKF, "-k", "-s", "-t", "0", str(self.lock), "/usr/bin/true"],
                              timeout=15).returncode == 0

    def lock_free_within(self, seconds):
        """Event-driven wait (lockf -t) for every holder of the lock to be gone."""
        return subprocess.run(
            [LOCKF, "-k", "-s", "-t", str(seconds), str(self.lock), "/usr/bin/true"],
            timeout=seconds + 10).returncode == 0

    def replace_lock(self):
        # Fixture-only attacker; refuse to ever touch a path outside this test.
        self.assertTrue(str(self.lock).startswith(str(self.base) + os.sep))
        os.rename(self.jobs / "attacker-file", self.lock)

    def start_holder(self, name="holder", mode="gate"):
        holder = self.start_run(name, mode=mode)
        self.wait_for(self.jobs / f"{name}.ready", holder)
        return holder

    def assert_aborted(self, process, name, code, result):
        status, _, error = self.finish(process)
        self.assertEqual(status, code, error)
        self.assertIn(f"result={result} exit={code}", error)
        self.assertFalse((self.jobs / f"{name}.done").exists())
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        return error

    # --- interoperability and contention -----------------------------------
    def test_run_holds_native_lock_against_file_mode_k_and_keeps_inode(self):
        holder = self.start_holder()
        before = self.lock_identity()
        contender = subprocess.run(
            [LOCKF, "-k", "-s", "-t", "0", str(self.lock), "/usr/bin/true"], timeout=15)
        self.assertEqual(contender.returncode, 75)
        self.assertEqual(self.lock_identity(), before)
        self.release("holder")
        status, _, error = self.finish(holder)
        self.assertEqual(status, 0, error)
        self.assertIn("result=command-exit exit=0", error)
        self.assertEqual(json.loads((self.jobs / "holder.ino").read_text()), list(before))
        # The lock was released and the pathname/inode persisted.
        self.assertTrue(self.lock_is_free_by_file_mode())
        self.assertEqual(self.lock_identity(), before)

    def test_file_mode_k_holder_blocks_run_and_ordinary_build(self):
        gate = self.base / "gate"
        ready = self.base / "file-ready"
        holder = self.popen([
            LOCKF, "-k", str(self.lock), sys.executable, "-c",
            "import pathlib, sys, time\n"
            f"pathlib.Path({str(ready)!r}).touch()\n"
            f"deadline = time.monotonic() + 30\n"
            f"while not pathlib.Path({str(gate)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n",
        ])
        self.wait_for(ready, holder)
        before = self.lock_identity()
        denied = self.start_run("denied", options=self.run_args(wait=0))
        self.assertEqual(self.finish(denied)[0], 75)
        self.assertFalse((self.jobs / "denied.pid").exists())
        queued = self.start_run("queued", JOB_CRITICAL="1")
        self.assert_waiting(queued)
        build_ready, build_release = self.base / "build-ready", self.base / "build-release"
        build = self.popen([str(self.wrapper), "build"], {
            **self.env, "STUB_CRITICAL": "1", "BUILD_READY": str(build_ready),
            "BUILD_RELEASE": str(build_release)})
        self.assert_waiting(build)
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        gate.touch()
        self.assertEqual(self.finish(holder)[0], 0)
        # Either waiter may win the released lock. The winner holds the shared
        # critical-section sentinel; the loser must stay blocked until release.
        deadline = time.monotonic() + 10
        queued_ready = self.jobs / "queued.ready"
        while not (queued_ready.exists() or build_ready.exists()):
            self.assertLess(time.monotonic(), deadline, "neither waiter entered")
            time.sleep(0.005)
        if queued_ready.exists():
            self.assertFalse(build_ready.exists())
            self.assertIsNone(build.poll())
            self.release("queued")
            self.assertEqual(self.finish(queued)[0], 0)
            self.wait_for(build_ready, build)
            build_release.touch()
            self.assertEqual(self.finish(build)[0], 0)
        else:
            self.assertFalse(queued_ready.exists())
            self.assertIsNone(queued.poll())
            build_release.touch()
            self.assertEqual(self.finish(build)[0], 0)
            self.wait_for(queued_ready, queued)
            self.release("queued")
            self.assertEqual(self.finish(queued)[0], 0)
        self.assertEqual(self.lock_identity(), before)
    def test_ordinary_fd_mode_holder_blocks_run_and_stays_compatible(self):
        ready, release = self.base / "build-ready", self.base / "build-release"
        build = self.popen([str(self.wrapper), "build"], {
            **self.env, "BUILD_READY": str(ready), "BUILD_RELEASE": str(release)})
        self.wait_for(ready, build)
        before = self.lock_identity()
        queued = self.start_run("after-build", options=self.run_args(wait=60))
        self.assert_waiting(queued)
        self.assertFalse((self.jobs / "after-build.pid").exists())
        denied = self.start_run("denied", options=self.run_args(wait=0))
        self.assertEqual(self.finish(denied)[0], 75)
        release.touch()
        self.assertEqual(self.finish(build)[0], 0)
        self.wait_for(self.jobs / "after-build.ready", queued)
        # Ordinary builds queued behind a run wait too (the other direction).
        behind = self.popen([str(self.wrapper), "build"], self.env)
        self.assert_waiting(behind)
        self.release("after-build")
        self.assertEqual(self.finish(queued)[0], 0)
        self.assertEqual(self.finish(behind)[0], 0)
        self.assertEqual(self.lock_identity(), before)

    def test_queued_runs_serialize_on_one_stable_inode(self):
        names = ("first", "second", "third")
        runs = {"first": self.start_run("first", JOB_CRITICAL="1")}
        self.wait_for(self.jobs / "first.ready", runs["first"])
        identity = self.lock_identity()
        for name in names[1:]:
            runs[name] = self.start_run(name, JOB_CRITICAL="1")
            self.assert_waiting(runs[name])
        remaining, current, order = set(names), "first", []
        while True:
            # The holder is inside the shared critical section; nobody else is.
            self.assertTrue((self.jobs / "critical-section").exists())
            for other in remaining - {current}:
                self.assertFalse((self.jobs / f"{other}.ready").exists(), other)
                self.assertIsNone(runs[other].poll(), other)
            order.append(current)
            self.release(current)
            self.assertEqual(self.finish(runs[current])[0], 0, current)
            remaining.discard(current)
            if not remaining:
                break
            deadline = time.monotonic() + 10
            while True:
                entered = [n for n in remaining if (self.jobs / f"{n}.ready").exists()]
                if entered:
                    break
                self.assertLess(time.monotonic(), deadline, "no waiter entered")
                time.sleep(0.005)
            self.assertEqual(len(entered), 1, entered)
            current = entered[0]
        self.assertEqual(sorted(order), sorted(names))
        for name in order:
            self.assertEqual(json.loads((self.jobs / f"{name}.ino").read_text()), list(identity))
        self.assertEqual(self.lock_identity(), identity)
        self.assertFalse((self.jobs / "critical-section").exists())
    # --- ordinary xbuild: recorded signals (non-tty stdin, owned process group) ---
    def start_gated_build(self, action="test", own_session=True, **extra):
        ready, release = self.base / "build-ready", self.base / "build-release"
        env = {**self.env, "STUB_CATCH": "1", "BUILD_READY": str(ready),
               "BUILD_RELEASE": str(release), **extra}
        # A new process group always; a new session too unless a sibling must join.
        group = {"start_new_session": True} if own_session else {"process_group": 0}
        build = self.popen([str(self.wrapper), action], env, **group)
        self.wait_for(ready, build)
        return build

    def stub_signals(self):
        return json.loads((self.jobs / "xcodebuild.signals").read_text())

    def assert_signal_abort(self, build, status, signals):
        code, _, error = self.finish(build)
        self.assertEqual(code, status, error)
        self.assertIn("simulators were not shut down", error)
        self.assertEqual(self.stub_signals(), signals)
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        self.assertTrue(process_gone(int((self.jobs / "xcodebuild.pid").read_text())))
        self.assertTrue(self.lock_is_free_by_file_mode())
        self.assertIsNone(self.sentinel.poll())

    def test_ordinary_term_to_wrapper_pid_forwards_to_owned_work_and_skips_simulators(self):
        build = self.start_gated_build(own_session=False)
        # Same process group as the wrapper, but not owned by it.
        sibling = subprocess.Popen(["/bin/sleep", "60"], process_group=build.pid)
        self.addCleanup(self.reap, sibling)
        build.send_signal(signal.SIGTERM)
        # The tool handled TERM and exited normally with status 0: still 128+15.
        self.assert_signal_abort(build, 143, ["TERM"])
        self.assertIsNone(sibling.poll())

    def test_ordinary_group_int_with_catching_tool_skips_simulators(self):
        build = self.start_gated_build(BUILD_EXIT="9")
        os.killpg(build.pid, signal.SIGINT)
        # The tool sits in its own group, so it gets exactly the one forwarded INT.
        self.assert_signal_abort(build, 130, ["INT"])

    def test_ordinary_hup_is_forwarded_and_recorded(self):
        build = self.start_gated_build()
        build.send_signal(signal.SIGHUP)
        self.assert_signal_abort(build, 129, ["HUP"])

    def test_ordinary_signal_while_waiting_for_the_lock_starts_no_work(self):
        holder = self.start_holder()
        queued = self.popen([str(self.wrapper), "test"], start_new_session=True)
        self.assert_waiting(queued)
        queued.send_signal(signal.SIGTERM)
        status, _, error = self.finish(queued)
        self.assertEqual(status, 143, error)
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        self.assertIsNone(holder.poll())
        self.release("holder")
        self.assertEqual(self.finish(holder)[0], 0)

    def test_ordinary_cleanup_work_also_records_signals(self):
        # Cleanup runs under the same supervision as builds.
        entry = self.base / "DerivedData"
        entry.mkdir()
        helper_dir = self.base / "tracked"
        helper_dir.mkdir()
        (helper_dir / "xbuild").write_text((BIN / "xbuild").read_text())
        (helper_dir / "xbuild").chmod(0o755)
        ready = self.base / "cleanup-ready"
        (helper_dir / "xbuild-cleanup-derived-data.py").write_text(
            f"import pathlib, signal, sys, time\n"
            f"signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
            f"pathlib.Path({str(ready)!r}).touch()\n"
            f"time.sleep(30)\n")
        cleaner = self.popen([str(helper_dir / "xbuild"), "cleanup-derived-data"],
                             {**self.env, "XBUILD_DERIVED_DATA_ROOT": str(entry)},
                             start_new_session=True)
        self.wait_for(ready, cleaner)
        cleaner.send_signal(signal.SIGTERM)
        status, _, error = self.finish(cleaner)
        self.assertEqual(status, 143, error)
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_ordinary_non_tty_stdin_and_exit_status_are_preserved(self):
        ready, release = self.base / "build-ready", self.base / "build-release"
        release.touch()
        build = self.popen([str(self.wrapper), "build"], {
            **self.env, "STUB_STDIN_OUT": "1", "BUILD_EXIT": "37",
            "BUILD_READY": str(ready), "BUILD_RELEASE": str(release)}, stdin=subprocess.PIPE)
        output, error = build.communicate("typed input\n", timeout=20)
        self.assertEqual(build.returncode, 37, error)
        self.assertEqual((self.jobs / "xcodebuild.stdin").read_text(), "typed input\n")

    # --- ordinary xbuild: wrapper-death watchdog in the owned work group ---------
    def cookie_args(self):
        return ["-xbuildFixtureCookie", self.env["JOB_COOKIE"]]

    def watchdogs(self):
        private = str(self.base)
        return [(pid, pgid) for pid, pgid, command in self.process_table()
                if "xbuild-watchdog" in command and private in command]

    def group_members(self, pgid):
        return [pid for pid, group, _ in self.process_table() if group == pgid]

    def wait_group_empty(self, pgid):
        # Verification only: the runner under test already settled before this.
        deadline = time.monotonic() + 10
        while self.group_members(pgid):
            self.assertLess(time.monotonic(), deadline, f"group {pgid} still has members")
            time.sleep(0.01)

    def start_stubborn_build(self, **extra):
        ready, release = self.base / "build-ready", self.base / "build-release"
        env = {**self.env, "STUB_IGNORE_TERM": "1", "BUILD_READY": str(ready),
               "BUILD_RELEASE": str(release), **extra}
        build = self.popen([str(self.wrapper), "test", *self.cookie_args()], env,
                           start_new_session=True)
        self.wait_for(ready, build)
        stub = int((self.jobs / "xcodebuild.pid").read_text())
        return build, stub, os.getpgid(stub)

    def assert_work_cancelled_after_wrapper_death(self, build, stub, group):
        # Both stdout and stderr reach EOF: nothing still holds the caller's pipes.
        build.communicate(timeout=20)
        self.assertEqual(build.returncode, -signal.SIGKILL)
        self.wait_group_empty(group)
        self.assertTrue(process_gone(stub))
        self.assertEqual(self.watchdogs(), [])
        self.assertTrue(self.lock_free_within(10))
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        self.assertIsNone(self.sentinel.poll())

    def test_watchdog_lives_in_the_work_group_never_the_callers(self):
        build, stub, group = self.start_stubborn_build()
        watchdogs = self.watchdogs()
        self.assertEqual(len(watchdogs), 1)
        self.assertEqual(watchdogs[0][1], group)
        self.assertNotEqual(group, build.pid)
        self.assertNotEqual(group, os.getpgrp())
        self.assertEqual(os.getpgid(build.pid), build.pid)
        # Normal completion: the watchdog cancels itself with the group.
        (self.base / "build-release").touch()
        self.assertEqual(self.finish(build)[0], 0)
        self.wait_group_empty(group)

    def test_group_sigkill_of_the_wrapper_cancels_only_the_work_group(self):
        build, stub, group = self.start_stubborn_build()
        # A forwarded TERM is ignored by the command and must not disarm the watchdog.
        build.send_signal(signal.SIGTERM)
        self.wait_for(self.jobs / "xcodebuild.seen-SIGTERM", build)
        self.assertEqual(len(self.watchdogs()), 1)
        self.assertIsNone(build.poll())
        os.killpg(build.pid, signal.SIGKILL)  # the caller's group; the work is in another
        self.assert_work_cancelled_after_wrapper_death(build, stub, group)

    def test_sigkill_of_the_wrapper_pid_cancels_the_work_group(self):
        build, stub, group = self.start_stubborn_build()
        os.kill(build.pid, signal.SIGKILL)
        self.assert_work_cancelled_after_wrapper_death(build, stub, group)

    def test_group_sigkill_of_a_queued_wrapper_cancels_its_lock_wait(self):
        holder = self.start_holder()
        queued = self.popen([str(self.wrapper), "test", *self.cookie_args()],
                            start_new_session=True)
        self.assert_waiting(queued)
        # The message precedes the guarded lock wait; wait until it is armed.
        deadline = time.monotonic() + 10
        while not self.watchdogs():
            self.assertLess(time.monotonic(), deadline, "no watchdog for the lock wait")
            time.sleep(0.005)
        watchdogs = self.watchdogs()
        self.assertEqual(len(watchdogs), 1)
        group = watchdogs[0][1]
        os.killpg(queued.pid, signal.SIGKILL)
        # Before the watchdog this blocked until the holder finished.
        queued.communicate(timeout=20)
        self.assertEqual(queued.returncode, -signal.SIGKILL)
        self.wait_group_empty(group)
        self.assertEqual(self.watchdogs(), [])
        self.assertIsNone(holder.poll())
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        self.release("holder")
        self.assertEqual(self.finish(holder)[0], 0)

    def test_normal_completion_cancels_background_children_of_the_work_group(self):
        result = self.run_to_end([str(self.wrapper), "test", *self.cookie_args()],
                                 {**self.env, "STUB_BACKGROUND": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        leftover = int((self.jobs / "xcodebuild.leftover").read_text())
        # The leftover inherited the lock descriptor; its cancellation frees the lock.
        self.assertTrue(self.lock_free_within(10))
        self.assertTrue(process_gone(leftover))
        self.assertEqual(self.watchdogs(), [])
        self.assertEqual(json.loads((self.jobs / "xcrun.argv").read_text()),
                         ["simctl", "shutdown", "all"])
        self.assertIsNone(self.sentinel.poll())

    def test_guard_setup_failure_starts_no_work_and_skips_simulators(self):
        self.assertEqual(self.run_to_end([str(self.wrapper), "build"]).returncode, 0)
        (self.jobs / "xcodebuild.argv").unlink()
        os.chmod(self.lock.parent, 0o500)  # the lock exists, but no guard files can be made
        try:
            result = self.run_to_end([str(self.wrapper), "test"])
        finally:
            os.chmod(self.lock.parent, 0o700)
        self.assertEqual(result.returncode, 125, result.stderr)
        self.assertIn("cannot create the work guard", result.stderr)
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_stopped_work_never_spins_and_settles_after_a_signal(self):
        build = self.start_gated_build()
        stub = int((self.jobs / "xcodebuild.pid").read_text())
        os.kill(stub, signal.SIGSTOP)  # only the leader; the watchdog keeps running
        build.send_signal(signal.SIGTERM)
        # Bash 3.2 cannot see the stop: the signal is forwarded (with SIGCONT).
        # Bash >= 5 notices the stop and cancels the work; both settle at once.
        status, _, error = self.finish(build)
        self.assertIn(status, (143, 125), error)
        if status == 125:
            self.assertIn("was stopped", error)
        self.assertTrue(process_gone(stub))
        self.assertEqual(self.watchdogs(), [])
        self.assertTrue(self.lock_free_within(10))
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_signal_during_simulator_shutdown_is_not_reported_as_success(self):
        ready, release = self.base / "xcrun-ready", self.base / "xcrun-release"
        build = self.popen([str(self.wrapper), "test"], {
            **self.env, "XCRUN_READY": str(ready), "XCRUN_RELEASE": str(release)},
            start_new_session=True)
        self.wait_for(ready, build)
        build.send_signal(signal.SIGTERM)
        release.touch()
        status, _, error = self.finish(build)
        self.assertEqual(status, 143, error)
        self.assertIn("during simulator shutdown", error)

    # --- ordinary xbuild on a terminal: legacy foreground path ----------------
    def start_pty(self, extra):
        ready = self.base / "build-ready"
        env = {**self.env, "STUB_CATCH": "1", "BUILD_READY": str(ready),
               "BUILD_RELEASE": str(self.base / "build-release"), **extra}
        pid, master = pty.fork()
        if pid == 0:
            default_interrupt_signals()
            os.chdir(self.base)
            os.execve(str(self.wrapper), [str(self.wrapper), "test"], env)
        self.pty_pid, self.pty_master = pid, master
        self.pty_reaped = False

        def cleanup():
            if not self.pty_reaped:
                try:
                    os.killpg(pid, signal.SIGKILL)  # the pty child leads its own session
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
            os.close(master)

        self.addCleanup(cleanup)
        return ready

    def pty_finish(self):
        # Drain the terminal so the child can never block on output, then reap.
        deadline = time.monotonic() + 20
        while True:
            ready, _, _ = select.select([self.pty_master], [], [], 0.5)
            if ready:
                try:
                    if not os.read(self.pty_master, 4096):
                        break
                except OSError:
                    break
            done, status = os.waitpid(self.pty_pid, os.WNOHANG)
            if done:
                self.pty_reaped = True
                return os.waitstatus_to_exitcode(status)
            self.assertLess(time.monotonic(), deadline, "pty wrapper did not finish")
        _, status = os.waitpid(self.pty_pid, 0)
        self.pty_reaped = True
        return os.waitstatus_to_exitcode(status)

    def test_tty_stdin_reaches_the_foreground_tool(self):
        ready = self.start_pty({"STUB_STDIN_OUT": "1", "BUILD_EXIT": "0"})
        os.write(self.pty_master, b"typed on a terminal\n")
        self.wait_for(ready)
        (self.base / "build-release").touch()
        self.assertEqual(self.pty_finish(), 0)
        self.assertEqual((self.jobs / "xcodebuild.stdin").read_text(), "typed on a terminal\n")
        self.assertEqual(self.stub_signals(), [])
        # No signal was recorded, so the normal successful-test policy still runs.
        self.assertEqual(json.loads((self.jobs / "xcrun.argv").read_text()),
                         ["simctl", "shutdown", "all"])

    def test_tty_ctrl_c_reaches_foreground_tool_and_skips_simulators(self):
        ready = self.start_pty({"STUB_STDIN_OUT": "1", "BUILD_EXIT": "0"})
        os.write(self.pty_master, b"x\n")
        self.wait_for(ready)
        os.write(self.pty_master, b"\x03")  # the terminal sends INT to the foreground group
        self.assertEqual(self.pty_finish(), 130)
        self.assertEqual(self.stub_signals(), ["INT"])
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_tty_wrapper_only_term_is_deferred_until_the_tool_finishes(self):
        ready = self.start_pty({"STUB_STDIN_OUT": "1", "BUILD_EXIT": "0"})
        os.write(self.pty_master, b"x\n")
        self.wait_for(ready)
        os.kill(self.pty_pid, signal.SIGTERM)
        # Documented limit: not forwarded, so the tool is still running; once it
        # finishes on its own, the recorded signal wins.
        (self.base / "build-release").touch()
        self.assertEqual(self.pty_finish(), 143)
        self.assertEqual(self.stub_signals(), [])
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    # --- lock identity ---------------------------------------------------
    def test_replacement_while_held_and_queued_aborts_both_without_success(self):
        holder = self.start_holder()
        queued = self.start_run("queued")
        self.assert_waiting(queued)
        self.replace_lock()
        self.assert_aborted(holder, "holder", 70, "integrity-abort")
        self.assertTrue(process_gone(self.job_pid("holder")))
        self.assert_aborted(queued, "queued", 70, "integrity-abort")
        self.assertFalse((self.jobs / "queued.pid").exists())
        self.assertEqual(self.lock.read_text(), "replacement")
        self.assertEqual(self.sentinel.poll(), None)

    def test_delete_while_held_aborts_and_is_never_recreated(self):
        holder = self.start_holder()
        os.unlink(self.lock)
        error = self.assert_aborted(holder, "holder", 70, "integrity-abort")
        self.assertIn("lock", error)
        self.assertTrue(process_gone(self.job_pid("holder")))
        self.assertFalse(self.lock.exists())

    def test_symlink_replacement_while_held_aborts(self):
        holder = self.start_holder()
        os.unlink(self.lock)
        os.symlink(self.jobs / "attacker-file", self.lock)
        self.assert_aborted(holder, "holder", 70, "integrity-abort")
        self.assertTrue(process_gone(self.job_pid("holder")))
        self.assertEqual((self.jobs / "attacker-file").read_text(), "replacement")

    def test_command_that_replaces_lock_then_succeeds_is_never_success(self):
        run = self.start_run("rogue", mode="replace-then-exit")
        status, _, error = self.finish(run)
        self.assertEqual(status, 70, error)
        self.assertIn("result=integrity-abort", error)

    def test_symlinked_or_foreign_lock_path_fails_before_work_without_truncating(self):
        target = self.base / "important"
        target.write_text("keep me")
        self.lock.symlink_to(target)
        run = self.start_run("link")
        status, _, error = self.finish(run)
        self.assertNotEqual(status, 0, error)
        self.assertFalse((self.jobs / "link.pid").exists())
        self.assertEqual(target.read_text(), "keep me")
        build = self.run_to_end([str(self.wrapper), "test"])
        self.assertEqual(build.returncode, 1, build.stderr)
        self.assertIn("symlinked build lock", build.stderr)
        self.assertEqual(target.read_text(), "keep me")
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_ordinary_build_fails_closed_when_lock_changes_during_build(self):
        for action in ("replace", "delete", "symlink"):
            with self.subTest(action=action):
                (self.jobs / "xcrun.argv").unlink(missing_ok=True)
                if self.lock.is_symlink() or self.lock.exists():
                    self.lock.unlink()
                if not (self.jobs / "attacker-file").exists():
                    (self.jobs / "attacker-file").write_text("replacement")
                result = self.run_to_end(
                    [str(self.wrapper), "test"], {**self.env, "STUB_LOCK_ACTION": action})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("not trustworthy", result.stderr)
                # A test run on the default policy would shut simulators down.
                self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_ordinary_failure_status_is_kept_when_lock_also_changed(self):
        result = self.run_to_end(
            [str(self.wrapper), "test"],
            {**self.env, "STUB_LOCK_ACTION": "delete", "BUILD_EXIT": "37"})
        self.assertEqual(result.returncode, 37, result.stderr)
        self.assertIn("not trustworthy", result.stderr)

    def test_ordinary_build_queued_on_replaced_inode_never_builds_or_cleans(self):
        entry = self.base / "DerivedData" / "App-hash"
        (entry / "Build").mkdir(parents=True)
        (entry / "info.plist").write_bytes(plistlib.dumps(
            {"WorkspacePath": str(self.base / "Gone.xcworkspace")}))
        old = time.time() - 30 * 24 * 3600
        for path in (entry / "Build", entry / "info.plist", entry, entry.parent):
            os.utime(path, (old, old))
        holder = self.start_holder()
        env = {**self.env, "XBUILD_DERIVED_DATA_ROOT": str(entry.parent)}
        builder = self.popen([str(self.wrapper), "test"], env)
        cleaner = self.popen([str(self.wrapper), "cleanup-derived-data", "--delete"], env)
        self.assert_waiting(builder)
        self.assert_waiting(cleaner)
        self.replace_lock()
        self.assert_aborted(holder, "holder", 70, "integrity-abort")
        for waiter in (builder, cleaner):
            status, _, error = self.finish(waiter)
            self.assertEqual(status, 1, error)
            self.assertIn("missing, replaced", error)
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        self.assertTrue(entry.exists())

    def test_cleanup_remains_serialized_behind_run(self):
        holder = self.start_holder()
        entry = self.base / "DerivedData" / "App-hash"
        (entry / "Build").mkdir(parents=True)
        (entry / "info.plist").write_bytes(plistlib.dumps(
            {"WorkspacePath": str(self.base / "Gone.xcworkspace")}))
        cleaner = self.popen([str(self.wrapper), "cleanup-derived-data"],
                             {**self.env, "XBUILD_DERIVED_DATA_ROOT": str(entry.parent)})
        self.assert_waiting(cleaner)
        self.release("holder")
        self.assertEqual(self.finish(holder)[0], 0)
        status, output, error = self.finish(cleaner)
        self.assertEqual(status, 0, error)
        self.assertIn("KEEP", output)
        self.assertTrue(entry.exists())

    # --- budgets, arguments, exit status -------------------------------------
    def test_queue_budget_exhaustion_does_not_start_command_or_disturb_holder(self):
        holder = self.start_holder()
        waiting = self.start_run("waiting", options=self.run_args(wait=0.3))
        status, _, error = self.finish(waiting)
        self.assertEqual(status, 75, error)
        self.assertIn("result=queue-timeout exit=75", error)
        self.assertFalse((self.jobs / "waiting.pid").exists())
        self.assertIsNone(holder.poll())
        self.release("holder")
        self.assertEqual(self.finish(holder)[0], 0)

    def test_run_budget_expiry_terminates_owned_tree_and_releases_lock(self):
        run = self.start_run("long", mode="tree", options=self.run_args(run=0.5))
        self.wait_for(self.jobs / "long.ready", run)
        self.assertGreaterEqual(len(self.tree("long")), 2)
        error = self.assert_aborted(run, "long", 124, "run-timeout")
        self.assertNotIn("descendants may remain", error)
        self.assertTrue(process_gone(self.job_pid("long")))
        for pid in self.tree("long"):
            self.assertTrue(process_gone(pid), pid)
        self.assertTrue(self.lock_is_free_by_file_mode())
        self.assertIsNone(self.sentinel.poll())

    def test_signals_stop_only_the_owned_tree_and_forward_status(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number.name):
                name = f"signal{number.value}"
                run = self.start_run(name, mode="tree")
                self.wait_for(self.jobs / f"{name}.ready", run)
                run.send_signal(number)
                self.assert_aborted(run, name, 128 + number.value, "signal")
                self.assertTrue(process_gone(self.job_pid(name)))
                for pid in self.tree(name):
                    self.assertTrue(process_gone(pid), pid)
                self.assertIsNone(self.sentinel.poll())
                self.assertTrue(self.lock_is_free_by_file_mode())

    def test_signal_while_queued_leaves_the_holder_and_never_runs(self):
        holder = self.start_holder()
        queued = self.start_run("queued")
        self.assert_waiting(queued)
        queued.send_signal(signal.SIGTERM)
        status, _, error = self.finish(queued)
        self.assertEqual(status, 143, error)
        self.assertIn("result=signal exit=143", error)
        self.assertFalse((self.jobs / "queued.pid").exists())
        self.assertIsNone(holder.poll())
        self.assertFalse(self.lock_is_free_by_file_mode())
        self.release("holder")
        self.assertEqual(self.finish(holder)[0], 0)

    def test_command_ignoring_term_is_killed_after_the_grace_period(self):
        for attempt in range(4):
            with self.subTest(attempt=attempt):
                name = f"stubborn{attempt}"
                run = self.start_run(name, mode="ignore-term",
                                     options=self.run_args(grace=0.2))
                self.wait_for(self.jobs / f"{name}.ready", run)
                run.send_signal(signal.SIGTERM)
                error = self.assert_aborted(run, name, 143, "signal")
                # The leader closes its lifeline last: no false leftover warning.
                self.assertNotIn("may remain", error)
                self.assertNotIn("did not exit", error)
                self.assertTrue(process_gone(self.job_pid(name)))
                for pid in self.tree(name):
                    self.assertTrue(process_gone(pid), pid)
                self.assertIsNone(self.sentinel.poll())

    def test_second_signal_skips_the_remaining_grace_period(self):
        run = self.start_run("stubborn", mode="ignore-term", options=self.run_args(grace=30))
        self.wait_for(self.jobs / "stubborn.ready", run)
        started = time.monotonic()
        run.send_signal(signal.SIGTERM)
        # The command saw the forwarded TERM, so the runner is in its grace wait.
        self.wait_for(self.jobs / "stubborn.termed", run)
        run.send_signal(signal.SIGTERM)
        self.assert_aborted(run, "stubborn", 143, "signal")
        self.assertLess(time.monotonic() - started, 15)
        self.assertTrue(process_gone(self.job_pid("stubborn")))

    def test_session_detached_descendants_are_reported_and_may_hold_the_lock(self):
        run = self.start_run("detached", mode="detach", options=self.run_args(grace=0.3))
        self.wait_for(self.jobs / "detached.ready", run)
        run.send_signal(signal.SIGTERM)
        error = self.assert_aborted(run, "detached", 143, "signal")
        self.assertIn("outside the command's session may remain", error)
        self.assertIn("keep the build lock held", error)
        self.assertTrue(process_gone(self.job_pid("detached")))
        # It was not signalled by the runner, and it still holds the inherited lock.
        self.assertFalse(self.lock_is_free_by_file_mode())
        self.kill_owned_leftovers()
        self.assertTrue(self.lock_free_within(10))

    def test_normal_exit_leftover_processes_are_warned_about_not_killed(self):
        run = self.start_run("left", mode="leftover")
        status, _, error = self.finish(run)
        self.assertEqual(status, 0, error)
        self.assertIn("result=command-exit exit=0", error)
        self.assertIn("may keep the build lock held until they exit", error)
        leftover = self.tree("left")[0]
        self.assertFalse(process_gone(leftover))
        self.assertFalse(self.lock_is_free_by_file_mode())
        self.kill_owned_leftovers()
        self.assertTrue(self.lock_free_within(10))

    def test_clean_normal_exit_has_no_leftover_warning(self):
        run = self.start_run("clean", mode="tree", options=self.run_args(run=0.3))
        self.wait_for(self.jobs / "clean.ready", run)
        self.assert_aborted(run, "clean", 124, "run-timeout")
        ok = self.start_run("ok")
        self.release("ok")
        status, _, error = self.finish(ok)
        self.assertEqual(status, 0, error)
        self.assertNotIn("warning", error)

    def test_lock_removed_and_restored_by_the_command_is_never_success(self):
        run = self.start_run("away", mode="away-and-back")
        status, _, error = self.finish(run)
        self.assertEqual(status, 70, error)
        self.assertIn("result=integrity-abort", error)

    def test_lock_directory_rename_while_held_aborts(self):
        holder = self.start_holder()
        moved = self.base / "locks-moved"
        os.rename(self.lock.parent, moved)
        try:
            error = self.assert_aborted(holder, "holder", 70, "integrity-abort")
            self.assertIn("lock directory", error)
            self.assertTrue(process_gone(self.job_pid("holder")))
        finally:
            os.rename(moved, self.lock.parent)

    def test_lock_owned_by_another_user_fails_closed_without_chown(self):
        self.lock.write_text("")
        run = helper.GuardedRun(str(self.lock), 1, 1, 1)
        try:
            with mock.patch.object(helper.os, "geteuid", return_value=os.geteuid() + 1):
                with self.assertRaises(helper.Finish) as caught:
                    run.open_lock()
        finally:
            run.close()
        self.assertEqual(caught.exception.code, 70)

    def test_teardown_ownership_check_spares_unowned_processes(self):
        (self.jobs / "forged.tree").write_text(json.dumps([self.sentinel.pid]))
        self.kill_owned_leftovers()
        self.assertIsNone(self.sentinel.poll())
        self.assertFalse(process_gone(self.sentinel.pid))

    def test_exact_argument_forwarding_exit_status_and_no_simulator_calls(self):
        arguments = ["a b", "--", "-x", "$HOME", "", "*", "it's \"q\"", "--max-run"]
        run = self.start_run("args", *arguments, JOB_EXIT="37")
        self.wait_for(self.jobs / "args.ready", run)
        self.release("args")
        status, _, error = self.finish(run)
        self.assertEqual(status, 37, error)
        self.assertIn("result=command-exit exit=37", error)
        self.assertEqual(json.loads((self.jobs / "args.argv").read_text()), arguments)
        self.assertEqual((self.jobs / "args.env-run-active").read_text(), "1")
        self.assertNotIn("warning", error)
        # A generic job named like a test action still never shuts simulators down.
        test = self.popen([str(self.wrapper), "run", *self.run_args(), "--",
                           str(self.bin / "xcodebuild"), "test"], self.env)
        self.assertEqual(self.finish(test)[0], 0)
        self.assertEqual(json.loads((self.jobs / "xcodebuild.argv").read_text()), ["test"])
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        self.assertNotIn("a b", error)

    def test_command_killed_by_a_signal_reports_it(self):
        run = self.popen([str(self.wrapper), "run", *self.run_args(), "--", "/bin/bash", "-c",
                          "kill -KILL $$"], self.env)
        status, _, error = self.finish(run)
        self.assertEqual(status, 137, error)
        self.assertIn("result=command-signal exit=137", error)

    def test_invalid_options_commands_and_prerequisites_fail_before_work(self):
        good = self.run_args()
        cases = {
            "no separator": [*good],
            "no command": [*good, "--"],
            "empty command": [*good, "--", ""],
            "missing wait": ["--max-run", "5", "--", str(self.job)],
            "missing run": ["--max-wait", "5", "--", str(self.job)],
            "negative wait": ["--max-wait", "-1", "--max-run", "5", "--", str(self.job)],
            "zero run": ["--max-wait", "1", "--max-run", "0", "--", str(self.job)],
            "nan": ["--max-wait", "nan", "--max-run", "5", "--", str(self.job)],
            "inf": ["--max-wait", "1", "--max-run", "inf", "--", str(self.job)],
            "too large": ["--max-wait", "1", "--max-run", "99999999", "--", str(self.job)],
            "text": ["--max-wait", "soon", "--max-run", "5", "--", str(self.job)],
            "zero grace": ["--max-wait", "1", "--max-run", "5", "--grace", "0", "--", str(self.job)],
            "unknown option": [*good, "--force", "--", str(self.job)],
            "abbreviation": ["--max-w", "1", "--max-run", "5", "--", str(self.job)],
            "wrapper-owned lock": [*good, "--lock", "/x", "--", str(self.job)],
        }
        for label, arguments in cases.items():
            with self.subTest(label):
                result = self.run_to_end(
                    [str(self.wrapper), "run", *arguments], self.job_env("invalid"))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stderr.strip().splitlines()[-1],
                                 "xbuild-run: result=usage exit=2")
                self.assertFalse(self.lock.exists())
                self.assertFalse((self.jobs / "invalid.pid").exists())
        missing = self.run_to_end(
            [str(self.wrapper), "run", *good, "--", str(self.base / "absent")])
        self.assertEqual(missing.returncode, 127, missing.stderr)
        self.assertEqual(missing.stderr.strip().splitlines()[-1],
                         "xbuild-run: result=spawn-failed exit=127")
        self.assertNotIn(str(self.base / "absent"), missing.stderr)
        plain = self.base / "plain"
        plain.write_text("not executable")
        not_executable = self.run_to_end([str(self.wrapper), "run", *good, "--", str(plain)])
        self.assertEqual(not_executable.returncode, 126)
        self.assertEqual(not_executable.stderr.strip().splitlines()[-1],
                         "xbuild-run: result=spawn-failed exit=126")
        self.assertFalse(self.lock.exists())
        # Direct helper use needs an absolute, explicit lock path.
        helper = BIN / "xbuild-guarded-run.py"
        relative = self.run_to_end([sys.executable, str(helper), "--lock", "relative.lock",
                                    *good, "--", str(self.job)])
        self.assertEqual(relative.returncode, 2, relative.stderr)
        self.assertFalse((self.base / "relative.lock").exists())

    def test_command_precheck_classifies_existing_unusable_objects_as_126(self):
        directory = self.base / "tools"
        directory.mkdir()
        plain = self.base / "plain-file"
        plain.write_text("not executable")
        good = self.base / "good-tool"
        good.write_text("#!/bin/sh\n")
        good.chmod(0o755)
        link = self.base / "link-to-good"
        link.symlink_to(good)
        dangling = self.base / "dangling"
        dangling.symlink_to(self.base / "nowhere")
        fifo = self.base / "fifo"
        os.mkfifo(fifo)  # only stat'ed, never opened
        locked = self.base / "locked"
        locked.mkdir()
        (locked / "tool").write_text("x")
        first, second = self.base / "path-one", self.base / "path-two"
        for folder in (first, second):
            folder.mkdir()
        (first / "same-name").mkdir()  # a directory earlier on PATH
        (second / "same-name").write_text("#!/bin/sh\n")
        (second / "same-name").chmod(0o755)
        (first / "only-dir").mkdir()
        cases = (
            ([str(directory)], 126), ([str(plain)], 126), ([str(fifo)], 126),
            ([str(good)], None), ([str(link)], None),
            ([str(self.base / "missing")], 127), ([str(dangling)], 127),
            ([str(plain / "child")], 127),  # a path component that is not a directory
        )
        for command, expected in cases:
            with self.subTest(command=command[0]):
                self.assertEqual(helper.command_available(command), expected)
        with mock.patch.dict(os.environ, {"PATH": f"{first}:{second}"}):
            self.assertIsNone(helper.command_available(["same-name"]))  # later valid exec wins
            self.assertEqual(helper.command_available(["only-dir"]), 126)
            self.assertEqual(helper.command_available(["absent-everywhere"]), 127)
        if os.geteuid() != 0:  # root ignores directory permissions
            os.chmod(locked, 0)  # no search permission: cannot be inspected, but it exists
            try:
                self.assertEqual(helper.command_available([str(locked / "tool")]), 126)
            finally:
                os.chmod(locked, 0o700)

    def test_directory_command_fails_before_the_queue_with_126(self):
        result = self.run_to_end(
            [str(self.wrapper), "run", *self.run_args(), "--", str(self.jobs)])
        self.assertEqual(result.returncode, 126, result.stderr)
        self.assertEqual(result.stderr.strip().splitlines()[-1],
                         "xbuild-run: result=spawn-failed exit=126")
        self.assertFalse(self.lock.exists())

    def test_run_needs_python_but_ordinary_builds_do_not(self):
        (self.bin / "python3").unlink()
        env = {**self.env, "PATH": str(self.bin)}
        result = self.run_to_end([str(self.wrapper), "run", *self.run_args(), "--",
                                  "/usr/bin/true"], env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("requires Python 3.11+", result.stderr)
        self.assertFalse(self.lock.exists())
        self.assertEqual(self.run_to_end([str(self.wrapper), "build"], env).returncode, 0)
        self.assertEqual(json.loads((self.jobs / "xcodebuild.argv").read_text()), ["build"])
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_nested_xbuild_inside_a_guarded_run_fails_fast_instead_of_deadlocking(self):
        run = self.start_run("nest", mode="nested")
        status, _, error = self.finish(run)
        self.assertEqual(status, 0, error)
        code, message = json.loads((self.jobs / "nest.nested").read_text())
        self.assertEqual(code, 1)
        self.assertIn("nested use inside 'xbuild run'", message)
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())

    def test_existing_lock_contents_are_not_truncated_by_builds_or_runs(self):
        self.lock.write_text("existing contents")
        before = self.lock.stat()
        result = self.run_to_end([str(self.wrapper), "build"])
        self.assertEqual(result.returncode, 0, result.stderr)
        run = self.start_run("keep")
        self.release("keep")
        self.assertEqual(self.finish(run)[0], 0)
        self.assertEqual(self.lock.read_text(), "existing contents")
        self.assertEqual(self.lock.stat().st_ino, before.st_ino)
        self.assertTrue(stat.S_ISREG(self.lock.stat().st_mode))


# Darwin CPython 3.11 (the documented minimum) has no os.waitid; the helper must
# not touch it or its constants. The driver removes them before the helper is
# even loaded, then runs the real CLI exactly as `xbuild run` does.
NO_WAITID_DRIVER = """
import os, runpy, sys
for name in ("waitid", "waitid_result", "P_PID", "P_PGID", "P_ALL",
             "WEXITED", "WNOWAIT", "WSTOPPED"):
    if hasattr(os, name):
        delattr(os, name)
assert not hasattr(os, "waitid") and not hasattr(os, "WNOWAIT")
helper = sys.argv[1]
sys.argv = [helper] + sys.argv[2:]
runpy.run_path(helper, run_name="__main__")
"""


@unittest.skipUnless(sys.platform == "darwin", "native lockf and kqueue tests require macOS")
class GuardedRunWithoutWaitidTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="xbuild-nowaitid-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.lock = self.base / "no-waitid.lock"
        self.cookie = f"xbuild-nowaitid-{uuid.uuid4().hex}"
        self.started = []
        self.addCleanup(self.cleanup_owned)
        self.sentinel = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(lambda: (self.sentinel.kill(), self.sentinel.wait()))

    def cleanup_owned(self):
        for process in self.started:
            if process.poll() is None:
                process.kill()
            process.communicate()
        for pid, _, command in GuardedRunTests.process_table():
            if self.cookie in command:  # private per-test marker, never a bare pid
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def argv(self, command, wait="5", run="10", grace="2"):
        return [sys.executable, "-B", "-c", NO_WAITID_DRIVER, str(BIN / "xbuild-guarded-run.py"),
                "--lock", str(self.lock), "--max-wait", wait, "--max-run", run,
                "--grace", grace, "--", *command]

    def start(self, command, **options):
        process = subprocess.Popen(
            self.argv(command, **options), cwd=self.base, text=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=default_interrupt_signals,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.base)})
        self.started.append(process)
        return process

    def run_helper(self, command, **options):
        process = self.start(command, **options)
        _, error = process.communicate(timeout=30)
        return process.returncode, error

    def test_immediate_success_and_exit_status_without_waitid(self):
        for _ in range(25):  # includes children that exit before kqueue registration
            status, error = self.run_helper(["/usr/bin/true"])
            self.assertEqual(status, 0, error)
            self.assertIn("result=command-exit exit=0", error)
        status, error = self.run_helper(["/bin/bash", "-c", "exit 7"])
        self.assertEqual(status, 7, error)
        status, error = self.run_helper(["/bin/bash", "-c", "kill -KILL $$"])
        self.assertEqual(status, 137, error)
        self.assertIn("result=command-signal", error)

    def test_run_timeout_cancels_the_owned_group_without_waitid(self):
        pidfile = self.base / "sleeper.pid"
        script = (f"{sys.executable} -c 'import time; time.sleep(60)' {self.cookie} & "
                  f"echo $! > {pidfile}; wait")
        status, error = self.run_helper(["/bin/bash", "-c", script], run="0.5", grace="2")
        self.assertEqual(status, 124, error)
        self.assertIn("result=run-timeout exit=124", error)
        self.assertNotIn("may remain", error)
        sleeper = int(pidfile.read_text())
        self.assertTrue(process_gone(sleeper))
        self.assertEqual(subprocess.run(
            [LOCKF, "-k", "-s", "-t", "10", str(self.lock), "/usr/bin/true"]).returncode, 0)
        self.assertIsNone(self.sentinel.poll())

    def test_queue_timeout_and_signal_cancel_without_waitid(self):
        gate, ready = self.base / "gate", self.base / "ready"
        holder = self.start(["/bin/bash", "-c", f"touch {ready}; while [ ! -e {gate} ]; do "
                             f"/bin/sleep 0.05; done; : {self.cookie}"], wait="5", run="30")
        deadline = time.monotonic() + 10
        while not ready.exists():
            if holder.poll() is not None:
                self.fail(f"holder exited early ({holder.returncode}): {holder.communicate()}")
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        status, error = self.run_helper(["/usr/bin/true"], wait="0.3")
        self.assertEqual(status, 75, error)
        self.assertIn("result=queue-timeout", error)
        queued = self.start(["/usr/bin/true"], wait="30")
        self.assertIn("waiting for the lock", queued.stderr.readline())
        queued.send_signal(signal.SIGTERM)
        _, error = queued.communicate(timeout=20)
        self.assertEqual(queued.returncode, 143, error)
        self.assertIn("result=signal exit=143", error)
        # Cancelling a running command: SIGTERM stops the owned group.
        gate.touch()
        _, error = holder.communicate(timeout=20)
        self.assertEqual(holder.returncode, 0, error)
        running_ready = self.base / "running-ready"
        running = self.start(["/bin/bash", "-c", f"touch {running_ready}; /bin/sleep 60 "
                              f"{''} & wait; : {self.cookie}"], run="30")
        deadline = time.monotonic() + 10
        while not running_ready.exists():
            if running.poll() is not None:
                self.fail(f"running exited early ({running.returncode}): {running.communicate()}")
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        running.send_signal(signal.SIGTERM)
        _, error = running.communicate(timeout=20)
        self.assertEqual(running.returncode, 143, error)
        self.assertIn("result=signal exit=143", error)
        self.assertNotIn("may remain", error)
        self.assertIsNone(self.sentinel.poll())


# Private child driver for an inherited signal mask: the process starts with one
# owner signal blocked (and, for "pending", already queued) BEFORE the CLI is
# loaded, as an exec'ed parent could leave it. The mask-error / mask-stuck modes
# make the runner's own unblocking fail or have no effect.
MASKED_SIGNAL_DRIVER = """
import errno, importlib.util, signal, sys
helper, name, mode = sys.argv[1:4]
number = getattr(signal, name)
signal.pthread_sigmask(signal.SIG_BLOCK, {number})
if mode == "pending":
    signal.raise_signal(number)
    assert number in signal.sigpending()
if mode == "mask-error":
    def refuse(how, mask):
        raise OSError(errno.EPERM, "secret-argument")
    signal.pthread_sigmask = refuse
if mode == "mask-stuck":
    real = signal.pthread_sigmask
    signal.pthread_sigmask = lambda how, mask: real(
        signal.SIG_BLOCK if how == signal.SIG_UNBLOCK else how, set() if how == signal.SIG_UNBLOCK else mask)
spec = importlib.util.spec_from_file_location("xbuild_guarded_run", helper)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
sys.exit(module.main(sys.argv[4:]))
"""


# Test-only hooks around the normal-exit boundary. The driver wraps the helper's
# has_exited(): the first time the command's exit becomes visible (the leader is
# still unreaped) it queues the requested events, exactly in the window between
# the exit being noticed and the final decision.
BOUNDARY_DRIVER = """
import errno, importlib.util, os, select, signal, subprocess, sys
helper, hooks = sys.argv[1], [h for h in os.environ["BOUNDARY_HOOKS"].split(",") if h]
spec = importlib.util.spec_from_file_location("xbuild_guarded_run", helper)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
state = {"in_command": False, "fired": False, "late_fired": False, "watches": 0}
original_has_exited = module.GuardedRun.has_exited
original_run_command = module.GuardedRun.run_command
original_reap = module.GuardedRun.reap
original_watch_exit = module.GuardedRun.watch_exit


def fire(run, names):
    lock = os.environ["BOUNDARY_LOCK"]
    if "signal" in names:
        os.kill(os.getpid(), signal.SIGTERM)
        # Wait until the C-level handler has queued the signal for the loop.
        select.select([run.wake_read], [], [], 5)
    if "replace" in names:
        os.rename(os.environ["BOUNDARY_REPLACEMENT"], lock)
    if "delete" in names:
        os.unlink(lock)


def run_command(self, command):
    state["in_command"] = True
    return original_run_command(self, command)


def has_exited(self, pid):
    result = original_has_exited(self, pid)
    early = [h for h in hooks if h in ("signal", "replace", "delete")]
    if early and result and state["in_command"] and not state["fired"]:
        state["fired"] = True
        fire(self, early)  # leader exited, still unreaped: before the commit point
    return result


def reap(self, child, *args, **kwargs):
    status = original_reap(self, child, *args, **kwargs)
    state["reaped"] = state["in_command"]
    late = [h[5:] for h in hooks if h.startswith("late-")]
    if late and state["in_command"] and not state["late_fired"]:
        state["late_fired"] = True
        fire(self, late)  # after the leader was reaped: after the commit point
    return status


def watch_exit(self, pid):
    state["watches"] += 1
    for hook in hooks:
        if hook.startswith("raise-watch-") and state["watches"] == int(hook.rsplit("-", 1)[1]):
            raise RuntimeError("secret-argument")
    return original_watch_exit(self, pid)


class RecordingPopen(subprocess.Popen):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        with open(os.environ["BOUNDARY_PIDS"], "a") as record:
            record.write(f"{self.pid}\\n")


if "kqueue-error" in hooks:
    def broken_kqueue():
        raise OSError(errno.EMFILE, "secret-argument")
    select.kqueue = broken_kqueue
if "lockf-missing" in hooks:
    module.LOCKF = "/nonexistent/lockf"
original_abort = module.GuardedRun.abort


def abort(self, child, life_read, outcome):
    state["aborting"] = True
    if "pending-second" in hooks and not state.get("second_sent"):
        state["second_sent"] = True
        # Delivered (the wake pipe is readable) but deliberately NOT drained.
        os.kill(os.getpid(), signal.SIGINT)
        select.select([self.wake_read], [], [], 5)
        if len(self.signals) != (1 if outcome == "signal" else 0):
            os._exit(99)
    if "queued-second" in hooks and not state.get("second_sent"):
        state["second_sent"] = True
        # A second, distinguishable owner signal is delivered AND drained before
        # the abort starts (no reliance on coalescing or timing).
        os.kill(os.getpid(), signal.SIGINT)
        select.select([self.wake_read], [], [], 5)
        self.pump(0)
        if len(self.signals) < (2 if outcome == "signal" else 1):
            os._exit(99)
    return original_abort(self, child, life_read, outcome)


original_pump = module.GuardedRun.pump


def pump(self, timeout):
    # Persistent monitor failure: every wait fails once the command is ready
    # (break-pump) or once an abort has begun (break-pump-in-grace).
    if "break-pump" in hooks and os.path.exists(os.environ["BOUNDARY_READY"]):
        raise RuntimeError("secret-argument")
    if "break-pump-in-grace" in hooks and state.get("aborting"):
        raise RuntimeError("secret-argument")
    if "break-pump-after-reap" in hooks and state.get("reaped"):
        raise RuntimeError("secret-argument")
    if "break-pump" in hooks:
        timeout = min(timeout, 0.05)  # re-check the ready file promptly
    return original_pump(self, timeout)


module.GuardedRun.pump = pump
module.GuardedRun.abort = abort
module.subprocess.Popen = RecordingPopen
module.GuardedRun.run_command = run_command
module.GuardedRun.reap = reap
module.GuardedRun.watch_exit = watch_exit
module.GuardedRun.has_exited = has_exited
sys.exit(module.main(sys.argv[2:]))
"""


@unittest.skipUnless(sys.platform == "darwin", "native lockf and kqueue tests require macOS")
class GuardedRunExitBoundaryTests(unittest.TestCase):
    """Events queued exactly when the command's exit becomes visible."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="xbuild-boundary-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.lock = self.base / "boundary.lock"
        self.cookie = f"xbuild-boundary-{uuid.uuid4().hex}"
        self.sentinel = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(lambda: (self.sentinel.kill(), self.sentinel.wait()))
        self.addCleanup(self.kill_owned)
        self.seen_workers = set()

    def kill_owned(self):
        for pid, _, command in GuardedRunTests.process_table():
            if self.cookie in command:  # private per-test marker, never a bare pid
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def run_boundary(self, hooks, leftover=True, script=None, options=None):
        worker_pid = self.base / "worker.pid"
        self.pids = self.base / "children.pids"
        replacement = self.base / "replacement"
        replacement.write_text("replacement")
        # The leader exits at once and, unless told otherwise, leaves a worker
        # holding the group, the inherited lock descriptor and the lifeline.
        if script is None:
            script = (f"{sys.executable} -c 'import time; time.sleep(60)' {self.cookie} "
                      f">/dev/null 2>&1 & echo $! > {worker_pid}") if leftover else "exit 0"
        process = subprocess.run(
            [sys.executable, "-B", "-c", BOUNDARY_DRIVER, str(BIN / "xbuild-guarded-run.py"),
             "--lock", str(self.lock), *(options or ["--max-wait", "5", "--max-run", "30",
                                                      "--grace", "2"]),
             "--", "/bin/bash", "-c", script],
            cwd=self.base, text=True, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
            preexec_fn=default_interrupt_signals,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.base),
                 "BOUNDARY_HOOKS": ",".join(hooks), "BOUNDARY_LOCK": str(self.lock),
                 "BOUNDARY_REPLACEMENT": str(replacement), "BOUNDARY_PIDS": str(self.pids)})
        return process, (int(worker_pid.read_text()) if worker_pid.exists() else None)

    def lock_is_held(self):
        return subprocess.run([LOCKF, "-k", "-s", "-t", "0", str(self.lock), "/usr/bin/true"]
                              ).returncode == 75

    def lock_free_within(self, seconds):
        return subprocess.run([LOCKF, "-k", "-s", "-t", str(seconds), str(self.lock),
                               "/usr/bin/true"]).returncode == 0

    def popen_boundary(self, hooks, script, options, ready=None):
        self.pids = self.base / "children.pids"
        replacement = self.base / "replacement"
        replacement.write_text("replacement")
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", BOUNDARY_DRIVER, str(BIN / "xbuild-guarded-run.py"),
             "--lock", str(self.lock), *options, "--", "/bin/bash", "-c", script],
            cwd=self.base, text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, preexec_fn=default_interrupt_signals,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.base),
                 "BOUNDARY_HOOKS": ",".join(hooks), "BOUNDARY_LOCK": str(self.lock),
                 "BOUNDARY_REPLACEMENT": str(replacement), "BOUNDARY_PIDS": str(self.pids),
                 "BOUNDARY_READY": str(ready or self.base / "unused-ready")})
        self.addCleanup(lambda: (process.kill() if process.poll() is None else None,
                                 process.communicate()))
        return process

    def stubborn_script(self, ready):
        # Ignores TERM and INT; only SIGKILL or a normal exit ends it.
        program = self.base / f"stubborn-{ready.name}.py"
        program.write_text(
            "import pathlib, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
            f"pathlib.Path({str(ready)!r}).touch()\n"
            "time.sleep(60)\n")
        return f"exec {sys.executable} {program} {self.cookie}"

    def wait_ready(self, ready, process):
        deadline = time.monotonic() + 10
        while not ready.exists():
            if process.poll() is not None:
                self.fail(f"exited early: {process.communicate()}")
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)

    def assert_prompt_escalation(self, process, expected, result, started):
        _, error = process.communicate(timeout=5)  # the configured grace is 30 s
        self.assertEqual(process.returncode, expected, error)
        self.assertIn(f"result={result} exit={expected}", error)
        self.assertLess(time.monotonic() - started, 5)
        self.children_gone()
        self.assertTrue(self.lock_free_within(10))
        self.assertIsNone(self.sentinel.poll())

    def worker_and_stubborn_leader(self, ready, detached=False):
        # Files are unique per ready label, so a later subtest can never read an
        # earlier worker's pid. The worker records its pid only after it ignores
        # TERM/INT (and, when detached, after it left the command's session); the
        # leader signals readiness only after that, so nothing is killed by an
        # early TERM and the pid in the file is always this run's worker.
        worker = self.base / f"worker-{ready.name}.py"
        pidfile = self.base / f"worker-{ready.name}.pid"
        self.assertFalse(pidfile.exists())
        worker.write_text("import os, signal, time\n"
                          + ("os.setsid()\n" if detached else "")
                          + "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                          "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
                          f"open({str(pidfile)!r} + '.tmp', 'w').write(str(os.getpid()))\n"
                          f"os.rename({str(pidfile)!r} + '.tmp', {str(pidfile)!r})\n"
                          "time.sleep(60)\n")
        return (f"{sys.executable} {worker} {self.cookie} >/dev/null 2>&1 & "
                f"while [ ! -s {pidfile} ]; do /bin/sleep 0.01; done; "
                + self.stubborn_script(ready)), pidfile

    def current_worker(self, pidfile):
        """The pid of this run's worker, never one seen before."""
        pid = int(pidfile.read_text())
        self.assertNotIn(pid, self.seen_workers)
        self.seen_workers.add(pid)
        return pid

    def assert_emergency_cleanup(self, process, worker, expected, result):
        _, error = process.communicate(timeout=15)
        self.assertEqual(process.returncode, expected, error)
        self.assertEqual(error.strip().splitlines()[-1].split(" detail=")[0],
                         f"xbuild-run: result={result} exit={expected}")
        self.assertIn("event monitoring failed (RuntimeError)", error)
        self.assertNotIn("command-exit", error)
        self.assertNotIn("Traceback", error)
        self.assertNotIn("secret-argument", error)
        self.assertTrue(process_gone(worker))  # this run's TERM-ignoring worker
        self.children_gone()  # the leader (and any lockf) of this run
        self.assertTrue(self.lock_free_within(10))
        self.assertIsNone(self.sentinel.poll())
        return error

    def test_persistent_monitor_failure_in_a_normal_run_still_kills_the_group(self):
        ready = self.base / "ready"
        script, pidfile = self.worker_and_stubborn_leader(ready)
        process = self.popen_boundary(
            ["break-pump"], script, ["--max-wait", "5", "--max-run", "60", "--grace", "2"],
            ready=ready)
        self.wait_ready(ready, process)
        worker = self.current_worker(pidfile)
        self.assert_emergency_cleanup(process, worker, 1, "error")

    def test_persistent_monitor_failure_during_the_grace_wait_keeps_the_classification(self):
        # Test-only timeout profile: 3 s, not 0.5 s. The budget starts at spawn and
        # two cold Python starts (worker, then leader) must fit before readiness; a
        # shorter budget made the run time out before ready (diagnosed setup flake).
        # It is not a production budget change and the persistent-failure assertions
        # are unchanged.
        for label, options, expected, result in (
                ("owner-signal", ["--max-wait", "5", "--max-run", "60", "--grace", "2"],
                 143, "signal"),
                ("timeout", ["--max-wait", "5", "--max-run", "3", "--grace", "2"],
                 124, "run-timeout")):
            with self.subTest(label=label):
                ready = self.base / f"ready-{label}"
                script, pidfile = self.worker_and_stubborn_leader(ready)
                process = self.popen_boundary(["break-pump-in-grace"], script, options,
                                              ready=ready)
                self.wait_ready(ready, process)
                worker = self.current_worker(pidfile)
                if label == "owner-signal":
                    process.send_signal(signal.SIGTERM)
                self.assert_emergency_cleanup(process, worker, expected, result)

    def test_a_holder_outside_the_command_session_is_reported_and_left_alone(self):
        ready = self.base / "ready-outside"
        script, pidfile = self.worker_and_stubborn_leader(ready, detached=True)
        process = self.popen_boundary(
            ["break-pump"], script, ["--max-wait", "5", "--max-run", "60", "--grace", "2"],
            ready=ready)
        self.wait_ready(ready, process)
        holder = self.current_worker(pidfile)
        _, error = process.communicate(timeout=15)
        self.assertEqual(process.returncode, 1, error)
        self.assertEqual(error.strip().splitlines()[-1], "xbuild-run: result=error exit=1 "
                         "detail=unexpected RuntimeError")
        self.assertIn("event monitoring failed (RuntimeError)", error)
        self.assertIn("processes holding the command's descriptors remain", error)
        self.assertNotIn("Traceback", error)
        self.assertNotIn("secret-argument", error)
        self.children_gone()  # the owned leader was killed and collected
        self.assertFalse(process_gone(holder))  # the outside holder is never signalled
        self.assertTrue(self.lock_is_held())  # so the report was truthful
        self.assertIsNone(self.sentinel.poll())  # teardown kills it by cookie only

    def masked_signal_run(self, name, mode, script, options=None, ready=None):
        """Start the CLI in a child that inherited `name` blocked (see the driver)."""
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", MASKED_SIGNAL_DRIVER, str(BIN / "xbuild-guarded-run.py"),
             name, mode, "--lock", str(self.lock),
             *(options or ["--max-wait", "5", "--max-run", "30", "--grace", "1"]),
             "--", "/bin/bash", "-c", script],
            cwd=self.base, text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, preexec_fn=default_interrupt_signals,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.base)})
        self.addCleanup(lambda: (process.kill() if process.poll() is None else None,
                                 process.communicate()))
        return process

    def test_an_owner_signal_blocked_and_pending_at_start_cancels_before_the_command(self):
        for name in ("SIGTERM", "SIGINT", "SIGHUP"):
            with self.subTest(signal=name):
                marker = self.base / f"marker-{name}"
                process = self.masked_signal_run(name, "pending", f"touch {marker}")
                _, error = process.communicate(timeout=20)
                number = int(getattr(signal, name))
                self.assertEqual(process.returncode, 128 + number, error)
                self.assertEqual(error.strip().splitlines()[-1],
                                 f"xbuild-run: result=signal exit={128 + number} detail={name}")
                self.assertFalse(marker.exists())  # the command never ran
                self.assertNotIn("Traceback", error)
                self.assertTrue(self.lock_free_within(10))
                self.assertIsNone(self.sentinel.poll())

    def test_a_blocked_owner_signal_still_cancels_a_live_command_group(self):
        for name in ("SIGTERM", "SIGINT", "SIGHUP"):
            with self.subTest(signal=name):
                ready = self.base / f"ready-masked-{name}"
                self.lock = self.base / f"masked-{name}.lock"
                script, pidfile = self.worker_and_stubborn_leader(ready)
                process = self.masked_signal_run(name, "blocked", script, ready=ready)
                self.wait_ready(ready, process)
                worker = self.current_worker(pidfile)
                process.send_signal(getattr(signal, name))
                _, error = process.communicate(timeout=15)
                number = int(getattr(signal, name))
                self.assertEqual(process.returncode, 128 + number, error)
                self.assertIn(f"result=signal exit={128 + number}", error)
                self.assertTrue(process_gone(worker))  # the whole group, not just the leader
                self.assertTrue(self.lock_free_within(10))
                self.assertIsNone(self.sentinel.poll())

    def test_failing_to_unblock_the_owner_signals_fails_closed(self):
        for mode in ("mask-error", "mask-stuck"):
            with self.subTest(mode=mode):
                marker = self.base / f"marker-{mode}"
                process = self.masked_signal_run("SIGTERM", mode, f"touch {marker}")
                _, error = process.communicate(timeout=20)
                self.assertEqual(process.returncode, 1, error)
                self.assertEqual(error.strip().splitlines()[-1],
                                 "xbuild-run: result=error exit=1 "
                                 "detail=cannot unblock the owner signals")
                self.assertFalse(marker.exists())
                self.assertNotIn("secret-argument", error)
                self.assertFalse(self.lock.exists())  # nothing was opened

    def test_leftovers_are_reported_even_when_the_monitor_fails_after_the_reap(self):
        for leftover in (True, False):
            with self.subTest(leftover=leftover):
                self.lock = self.base / f"after-reap-{leftover}.lock"
                process, worker = self.run_boundary(["break-pump-after-reap"], leftover=leftover)
                self.assertEqual(process.returncode, 1, process.stderr)
                self.assertEqual(self.last_line(process),
                                 "xbuild-run: result=error exit=1 detail=unexpected RuntimeError")
                self.assertNotIn("secret-argument", process.stderr)
                self.assertNotIn("Traceback", process.stderr)
                self.assertEqual("processes started by the command are still running"
                                 in process.stderr, leftover)  # never a false warning
                self.assertEqual(self.lock_is_held(), leftover)
                if leftover:
                    self.assertFalse(process_gone(worker))  # left alone: no group kill after the reap
                self.assertIsNone(self.sentinel.poll())
                self.kill_owned()

    def test_a_second_signal_delivered_before_the_abort_escalates_at_once(self):
        ready = self.base / "ready"
        process = self.popen_boundary(
            ["queued-second"], self.stubborn_script(ready),
            ["--max-wait", "5", "--max-run", "60", "--grace", "30"])
        self.wait_ready(ready, process)
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)  # the initiating signal: result 128+15
        self.assert_prompt_escalation(process, 143, "signal", started)

    def test_a_delivered_but_undrained_second_signal_escalates_without_a_pre_pump(self):
        for label, expected, result in (("signal", 143, "signal"),
                                        ("integrity", 70, "integrity-abort")):
            with self.subTest(label=label):
                ready = self.base / f"ready-pending-{label}"
                process = self.popen_boundary(
                    ["pending-second"], self.stubborn_script(ready),
                    ["--max-wait", "5", "--max-run", "60", "--grace", "30"])
                self.wait_ready(ready, process)
                started = time.monotonic()
                if label == "integrity":
                    (self.base / "replacement").write_text("replacement")
                    os.rename(self.base / "replacement", self.lock)
                else:
                    process.send_signal(signal.SIGTERM)
                self.assert_prompt_escalation(process, expected, result, started)
                if self.lock.exists():
                    self.lock.unlink()

    def test_preparing_an_abort_is_pure_bookkeeping(self):
        run = helper.GuardedRun.__new__(helper.GuardedRun)  # no descriptors needed
        run.pump = lambda *_: self.fail("begin_abort must not do I/O")
        run.signals = [signal.SIGTERM, signal.SIGINT]
        run.begin_abort("signal")
        self.assertEqual(run.signals, [signal.SIGINT])  # only the initiator consumed
        run.begin_abort("integrity")
        run.begin_abort("timeout")
        self.assertEqual(run.signals, [signal.SIGINT])  # nothing dropped

    def test_queued_owner_signal_survives_an_integrity_or_timeout_abort(self):
        for label, options, expected, result in (
                ("integrity", ["--max-wait", "5", "--max-run", "60", "--grace", "30"], 70,
                 "integrity-abort"),
                ("timeout", ["--max-wait", "5", "--max-run", "0.5", "--grace", "30"], 124,
                 "run-timeout")):
            with self.subTest(label=label):
                ready = self.base / f"ready-{label}"
                process = self.popen_boundary(["queued-second"], self.stubborn_script(ready),
                                              options)
                self.wait_ready(ready, process)
                started = time.monotonic()
                if label == "integrity":
                    os.rename(self.base / "replacement", self.lock)
                self.assert_prompt_escalation(process, expected, result, started)
                if label == "integrity":
                    self.lock.unlink()

    def test_a_single_initial_signal_still_grants_the_command_its_grace(self):
        ready, termed, release = (self.base / "ready", self.base / "termed",
                                  self.base / "release")
        done = self.base / "exited-normally"
        program = self.base / "graceful.py"
        program.write_text(
            "import pathlib, signal, sys, time\n"
            "def handler(*_):\n"
            f"    pathlib.Path({str(termed)!r}).touch()\n"
            f"    while not pathlib.Path({str(release)!r}).exists():\n"
            "        time.sleep(0.01)\n"
            f"    pathlib.Path({str(done)!r}).touch()\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, handler)\n"
            f"pathlib.Path({str(ready)!r}).touch()\n"
            "time.sleep(60)\n")
        script = f"exec {sys.executable} {program} {self.cookie}"
        process = self.popen_boundary([], script, ["--max-wait", "5", "--max-run", "60",
                                                    "--grace", "30"])
        self.wait_ready(ready, process)
        process.send_signal(signal.SIGTERM)
        self.wait_ready(termed, process)  # the command saw the forwarded TERM: abort is in grace
        self.assertIsNone(process.poll())  # not mistaken for an escalation
        release.touch()
        _, error = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 143, error)
        self.assertTrue(done.exists())  # it exited by itself, was never SIGKILLed
        self.assertIn("result=signal exit=143", error)

    def assert_group_cancelled(self, worker):
        # The runner settled before returning; these only verify its effects.
        self.assertTrue(process_gone(worker))
        self.assertIsNone(self.sentinel.poll())

    def test_signal_queued_at_the_exit_boundary_is_never_success(self):
        process, worker = self.run_boundary(["signal"])
        self.assertEqual(process.returncode, 143, process.stderr)
        self.assertIn("result=signal exit=143", process.stderr)
        self.assertNotIn("command-exit", process.stderr)
        self.assert_group_cancelled(worker)
        self.assertEqual(subprocess.run(
            [LOCKF, "-k", "-s", "-t", "10", str(self.lock), "/usr/bin/true"]).returncode, 0)

    def test_lock_loss_at_the_exit_boundary_cancels_the_owned_group(self):
        for hook in ("replace", "delete"):
            with self.subTest(hook=hook):
                if self.lock.exists():
                    self.lock.unlink()
                process, worker = self.run_boundary([hook])
                self.assertEqual(process.returncode, 70, process.stderr)
                self.assertIn("result=integrity-abort exit=70", process.stderr)
                self.assertNotIn("command-exit", process.stderr)
                self.assert_group_cancelled(worker)
                if hook == "delete":
                    self.assertFalse(self.lock.exists())  # never recreated
                else:
                    self.assertEqual(self.lock.read_text(), "replacement")

    def test_integrity_outranks_a_signal_at_the_exit_boundary(self):
        process, worker = self.run_boundary(["signal", "replace"])
        self.assertEqual(process.returncode, 70, process.stderr)
        self.assertIn("result=integrity-abort", process.stderr)
        self.assert_group_cancelled(worker)

    # --- after the commit point (leader already reaped): never a kill ----------
    def assert_leftover_left_alone(self, process, worker):
        self.assertIn("may keep the build lock held until they exit", process.stderr)
        self.assertFalse(process_gone(worker))  # alive: its group id is no longer reserved
        self.assertTrue(self.lock_is_held())
        self.assertIsNone(self.sentinel.poll())
        self.kill_owned()  # only this test's cookie-marked worker
        self.assertTrue(self.lock_free_within(10))

    def test_late_signal_after_the_commit_point_fails_but_leaves_leftovers_alone(self):
        process, worker = self.run_boundary(["late-signal"])
        self.assertEqual(process.returncode, 143, process.stderr)
        self.assertIn("result=signal exit=143", process.stderr)
        self.assertNotIn("command-exit", process.stderr)
        self.assert_leftover_left_alone(process, worker)

    def test_late_lock_loss_after_the_commit_point_fails_and_warns(self):
        for hook in ("late-replace", "late-delete"):
            with self.subTest(hook=hook):
                if self.lock.exists():
                    self.lock.unlink()
                process, worker = self.run_boundary([hook])
                self.assertEqual(process.returncode, 70, process.stderr)
                self.assertIn("result=integrity-abort exit=70", process.stderr)
                self.assertIn("after the command exited", process.stderr)
                self.assertNotIn("while the command ran", process.stderr)
                if hook == "late-delete":
                    self.assertFalse(self.lock.exists())  # never recreated
                    self.assertIn("may keep the build lock held", process.stderr)
                    self.assertFalse(process_gone(worker))
                    self.assertIsNone(self.sentinel.poll())
                    self.kill_owned()
                else:
                    # The worker still holds the (old, unlinked-by-rename) inode.
                    self.assert_late_replace(process, worker)

    def assert_late_replace(self, process, worker):
        self.assertIn("may keep the build lock held until they exit", process.stderr)
        self.assertFalse(process_gone(worker))
        self.assertEqual(self.lock.read_text(), "replacement")
        self.assertIsNone(self.sentinel.poll())
        self.kill_owned()

    def test_late_signal_without_leftovers_has_no_false_warning(self):
        process, _ = self.run_boundary(["late-signal"], leftover=False)
        self.assertEqual(process.returncode, 143, process.stderr)
        self.assertIn("result=signal exit=143", process.stderr)
        self.assertNotIn("warning", process.stderr)
        self.assertTrue(self.lock_free_within(10))

    # --- every controlled return ends with the result line ----------------------
    def last_line(self, process):
        return process.stderr.strip().splitlines()[-1]

    def children_gone(self):
        self.assertTrue(self.pids.exists())
        for pid in self.pids.read_text().split():
            self.assertTrue(process_gone(int(pid)), pid)

    def test_prerequisite_and_construction_failures_end_with_a_result_line(self):
        for hook, detail in (("lockf-missing", "result=error exit=1"),
                             ("kqueue-error", "result=error exit=1 detail=unexpected OSError")):
            with self.subTest(hook=hook):
                process, _ = self.run_boundary([hook])
                self.assertEqual(process.returncode, 1, process.stderr)
                self.assertEqual(self.last_line(process), f"xbuild-run: {detail}")
                self.assertNotIn("secret-argument", process.stderr)
                self.assertNotIn("Traceback", process.stderr)
                self.assertFalse(self.lock.exists())  # nothing opened the lock

    def test_unexpected_error_while_waiting_for_the_lock_stops_the_native_wait(self):
        holder_ready, holder_gate = self.base / "held", self.base / "gate"
        holder = subprocess.Popen([
            LOCKF, "-k", str(self.lock), sys.executable, "-c",
            "import pathlib, time\n"
            f"pathlib.Path({str(holder_ready)!r}).touch()\n"
            "deadline = time.monotonic() + 30\n"
            f"while not pathlib.Path({str(holder_gate)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n", self.cookie])
        self.addCleanup(lambda: (holder_gate.touch(), holder.wait(timeout=20)))
        deadline = time.monotonic() + 10
        while not holder_ready.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        # The second watched child is the blocking lockf; its supervision fails.
        process, _ = self.run_boundary(["raise-watch-2"], options=[
            "--max-wait", "20", "--max-run", "30", "--grace", "2"])
        self.assertEqual(process.returncode, 1, process.stderr)
        self.assertEqual(self.last_line(process),
                         "xbuild-run: result=error exit=1 detail=unexpected RuntimeError")
        self.assertNotIn("secret-argument", process.stderr)
        self.children_gone()  # no orphaned native lock wait
        self.assertIsNone(holder.poll())

    def test_unexpected_error_while_the_command_runs_stops_its_group(self):
        marker = self.base / "started"
        script = f"touch {marker}; exec {sys.executable} -c 'import time; time.sleep(60)' {self.cookie}"
        process, _ = self.run_boundary(["raise-watch-2"], script=script)
        self.assertEqual(process.returncode, 1, process.stderr)
        self.assertEqual(self.last_line(process),
                         "xbuild-run: result=error exit=1 detail=unexpected RuntimeError")
        self.assertNotIn("secret-argument", process.stderr)
        self.children_gone()
        self.assertTrue(self.lock_free_within(10))
        self.assertIsNone(self.sentinel.poll())

    def test_clean_exit_boundary_is_unchanged(self):
        process, worker = self.run_boundary([])
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("result=command-exit exit=0", process.stderr)
        # No abort: the leftover is only reported and left alone.
        self.assertIn("may keep the build lock held", process.stderr)
        self.assertFalse(process_gone(worker))
        self.kill_owned()


# A caller may start the runner with SIGCHLD ignored (inherited disposition). The
# driver does that in ITS OWN process only, before the helper is even loaded;
# the unittest process itself is never changed.
SIGCHLD_DRIVER = """
import errno, importlib.util, os, signal, sys
signal.signal(signal.SIGCHLD, signal.SIG_IGN)
assert signal.getsignal(signal.SIGCHLD) == signal.SIG_IGN
mode = os.environ.get("CHLD_MODE", "")
spec = importlib.util.spec_from_file_location("xbuild_guarded_run", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
if mode.startswith("lose-"):
    # Simulate a foreign reaper: the real child is collected, then ECHILD is
    # reported for the Nth blocking waitpid (1 = lock attempt, 2 = command).
    target = 1 if mode == "lose-lock-status" else 2
    calls = {"count": 0}
    original_waitpid = os.waitpid

    def waitpid(pid, flags, *rest):
        result = original_waitpid(pid, flags, *rest)
        if flags == 0:
            calls["count"] += 1
            if calls["count"] == target:
                raise ChildProcessError(errno.ECHILD, "lost")
        return result
    os.waitpid = waitpid
if mode == "chld-stuck":
    original_signal = signal.signal

    def refuse(number, handler):
        if number == signal.SIGCHLD:
            raise OSError(errno.EPERM, "refused")
        return original_signal(number, handler)
    module.signal.signal = refuse
sys.exit(module.main(sys.argv[2:]))
"""


PENDING_ALARM_CHILD = r"""
import importlib.util, json, signal, subprocess, sys, time
spec = importlib.util.spec_from_file_location("xbuild_guarded_run", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
leader = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
run = module.GuardedRun("/unused", 1, 1, 0.3)
try:
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    signal.raise_signal(signal.SIGALRM)  # pending; default action would terminate us
    assert signal.SIGALRM in signal.sigpending()
    if sys.argv[2] == "survives":
        run.send_group = lambda *_: None  # the leader outlives the group kill
    started = time.monotonic()
    run.emergency_stop(leader)
    print(json.dumps({
        "returncode": leader.returncode, "seconds": time.monotonic() - started,
        "itimer": list(signal.getitimer(signal.ITIMER_REAL)),
        "handler": signal.getsignal(signal.SIGALRM).name,
        "blocked_again": signal.SIGALRM in signal.pthread_sigmask(signal.SIG_BLOCK, set()),
        "pending_left": signal.SIGALRM in signal.sigpending()}))
finally:
    leader.kill()
    leader.wait()
    run.close()
"""


@unittest.skipUnless(sys.platform == "darwin", "native lockf and kqueue tests require macOS")
class GuardedRunEmergencyStopTests(unittest.TestCase):
    """The monitor-independent stop, driven directly on private children."""

    def setUp(self):
        self.run = helper.GuardedRun("/unused", 1, 1, 0.3)
        self.addCleanup(self.run.close)
        self.previous_alarm = lambda *_: None
        self.addCleanup(signal.signal, signal.SIGALRM, signal.getsignal(signal.SIGALRM))
        signal.signal(signal.SIGALRM, self.previous_alarm)

    def child(self):
        process = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(lambda: (process.kill(), process.wait()))
        return process

    def emergency_stop(self, process):
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.run.emergency_stop(process)
        self.assertTrue(self.run.emergency_done)
        # The timer, the SIGALRM handler and the signal mask are all put back.
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        self.assertIs(signal.getsignal(signal.SIGALRM), self.previous_alarm)
        return log.getvalue()

    def test_it_kills_and_collects_the_leader_with_the_group_still_reserved(self):
        process = self.child()
        self.assertEqual(self.emergency_stop(process), "")
        self.assertEqual(process.returncode, -signal.SIGKILL)

    def test_a_blocked_and_already_pending_sigalrm_is_neither_fatal_nor_unbounded(self):
        # Always a private child process: it blocks SIGALRM, leaves one pending
        # (as an inherited exec state could), and keeps the default disposition.
        for label, survives in (("collects", False), ("bounded", True)):
            with self.subTest(label=label):
                process = subprocess.run(
                    [sys.executable, "-B", "-c", PENDING_ALARM_CHILD, str(BIN / "xbuild-guarded-run.py"),
                     "survives" if survives else "dies"],
                    capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
                self.assertEqual(process.returncode, 0, process.stderr)
                report = json.loads(process.stdout)
                self.assertEqual(report["returncode"], None if survives else -9)
                self.assertEqual(report["itimer"], [0.0, 0.0])
                self.assertEqual(report["handler"], "SIG_DFL")
                self.assertTrue(report["blocked_again"])
                self.assertFalse(report["pending_left"])  # consumed, not left to kill us later
                self.assertLess(report["seconds"], 5)

    def test_it_stops_waiting_when_the_leader_survives_sigkill(self):
        process = self.child()
        started = time.monotonic()
        with mock.patch.object(helper.GuardedRun, "send_group"):  # nothing dies
            message = self.emergency_stop(process)
        self.assertIn("did not exit after SIGKILL", message)
        self.assertIsNone(process.returncode)
        self.assertLess(time.monotonic() - started, 5)

    def test_it_never_signals_a_group_whose_leader_was_already_collected(self):
        process = self.child()
        process.kill()
        process.wait()
        with mock.patch.object(helper.GuardedRun, "send_group") as send:
            message = self.emergency_stop(process)
        send.assert_not_called()
        self.assertIn("already collected", message)

    def test_it_reports_a_leader_status_collected_elsewhere(self):
        process = self.child()
        process.kill()
        os.waitpid(process.pid, 0)  # collected behind the runner's back
        with mock.patch.object(helper.GuardedRun, "send_group"):
            message = self.emergency_stop(process)
        self.assertIn("exit status was lost", message)
        self.assertEqual(process.returncode, 0)

    def lifeline(self, holder):
        """A private lifeline pipe; with holder, a separate-session process keeps it open."""
        read, write = os.pipe()
        os.set_blocking(read, False)
        self.addCleanup(os.close, read)
        if holder:
            process = subprocess.Popen(["/bin/sleep", "60"], pass_fds=(write,),
                                       start_new_session=True)
            self.addCleanup(lambda: (process.kill(), process.wait()))
        os.close(write)
        return read

    def emergency_stop_with_lifeline(self, process, read):
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.run.emergency_stop(process, read)
        return log.getvalue()

    def test_it_reports_a_holder_that_survives_the_group_kill(self):
        process = self.child()
        message = self.emergency_stop_with_lifeline(process, self.lifeline(holder=True))
        self.assertEqual(process.returncode, -signal.SIGKILL)
        self.assertIn("processes holding the command's descriptors remain", message)
        self.assertNotIn("sleep", message)  # no command text

    def test_it_says_nothing_when_no_descriptor_holder_is_left(self):
        process = self.child()
        self.assertEqual(self.emergency_stop_with_lifeline(process, self.lifeline(holder=False)),
                         "")
        self.assertEqual(process.returncode, -signal.SIGKILL)

    def test_a_collected_leader_is_not_signalled_but_its_holders_are_reported(self):
        for holder in (True, False):
            with self.subTest(holder=holder):
                process = self.child()
                process.kill()
                process.wait()
                with mock.patch.object(helper.GuardedRun, "send_group") as send:
                    message = self.emergency_stop_with_lifeline(process,
                                                                self.lifeline(holder=holder))
                send.assert_not_called()
                self.assertEqual("processes holding the command's descriptors remain" in message,
                                 holder)


@unittest.skipUnless(sys.platform == "darwin", "native lockf and kqueue tests require macOS")
class GuardedRunInheritedSigchldTests(unittest.TestCase):
    """The runner started with SIGCHLD ignored must still see real child statuses."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="xbuild-sigchld-test-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.lock = self.base / "sigchld.lock"
        self.marker = self.base / "command-ran"
        self.cookie = f"xbuild-sigchld-{uuid.uuid4().hex}"
        self.started = []
        self.addCleanup(self.cleanup_owned)
        self.sentinel = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(lambda: (self.sentinel.kill(), self.sentinel.wait()))

    def cleanup_owned(self):
        for process in self.started:
            if process.poll() is None:
                process.kill()
            process.communicate()
        for pid, _, command in GuardedRunTests.process_table():
            if self.cookie in command:  # private per-test marker, never a bare pid
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def start(self, command, mode="", wait="5", run="20", grace="2"):
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", SIGCHLD_DRIVER, str(BIN / "xbuild-guarded-run.py"),
             "--lock", str(self.lock), "--max-wait", wait, "--max-run", run, "--grace", grace,
             "--", *command],
            cwd=self.base, text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, preexec_fn=default_interrupt_signals,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.base), "CHLD_MODE": mode})
        self.started.append(process)
        return process

    def run_driver(self, command, **options):
        process = self.start(command, **options)
        _, error = process.communicate(timeout=30)
        return process.returncode, error

    def start_holder(self):
        ready, gate = self.base / "holder-ready", self.base / "holder-gate"
        holder = subprocess.Popen([
            LOCKF, "-k", str(self.lock), sys.executable, "-c",
            "import pathlib, time\n"
            f"pathlib.Path({str(ready)!r}).touch()\n"
            "deadline = time.monotonic() + 30\n"
            f"while not pathlib.Path({str(gate)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n", self.cookie])
        self.started.append(holder)
        deadline = time.monotonic() + 10
        while not ready.exists():
            self.assertLess(time.monotonic(), deadline, "holder never started")
            time.sleep(0.005)
        return holder, gate

    def test_command_status_is_preserved_under_an_inherited_ignored_sigchld(self):
        status, error = self.run_driver(["/bin/bash", "-c", "exit 37"])
        self.assertEqual(status, 37, error)
        self.assertIn("result=command-exit exit=37", error)
        status, error = self.run_driver(["/bin/bash", "-c", "kill -KILL $$"])
        self.assertEqual(status, 137, error)
        self.assertIn("result=command-signal exit=137", error)
        status, error = self.run_driver(["/usr/bin/true"])
        self.assertEqual(status, 0, error)

    def test_a_held_lock_is_never_mistaken_for_acquired(self):
        holder, gate = self.start_holder()
        for wait in ("0", "0.3"):
            status, error = self.run_driver(["/usr/bin/touch", str(self.marker)], wait=wait)
            self.assertEqual(status, 75, error)
            self.assertIn("result=queue-timeout exit=75", error)
            self.assertFalse(self.marker.exists())  # the command never ran
            self.assertIsNone(holder.poll())
        gate.touch()
        holder.wait(timeout=20)
        status, error = self.run_driver(["/usr/bin/touch", str(self.marker)])
        self.assertEqual(status, 0, error)
        self.assertTrue(self.marker.exists())

    def test_timeout_and_cancel_still_stop_only_the_owned_group(self):
        pidfile = self.base / "worker.pid"
        script = (f"{sys.executable} -c 'import time; time.sleep(60)' {self.cookie} & "
                  f"echo $! > {pidfile}; wait")
        status, error = self.run_driver(["/bin/bash", "-c", script], run="0.5")
        self.assertEqual(status, 124, error)
        self.assertIn("result=run-timeout exit=124", error)
        self.assertNotIn("may remain", error)
        self.assertTrue(process_gone(int(pidfile.read_text())))
        self.assertEqual(subprocess.run(
            [LOCKF, "-k", "-s", "-t", "10", str(self.lock), "/usr/bin/true"]).returncode, 0)
        ready = self.base / "ready"
        running = self.start(["/bin/bash", "-c", f"touch {ready}; {script}"], run="30")
        deadline = time.monotonic() + 10
        while not ready.exists() or not pidfile.read_text().strip():
            if running.poll() is not None:
                self.fail(f"exited early: {running.communicate()}")
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        running.send_signal(signal.SIGTERM)
        _, error = running.communicate(timeout=20)
        self.assertEqual(running.returncode, 143, error)
        self.assertIn("result=signal exit=143", error)
        self.assertTrue(process_gone(int(pidfile.read_text())))
        self.assertIsNone(self.sentinel.poll())

    def test_a_status_lost_later_fails_closed_instead_of_reporting_success(self):
        for mode, label in (("lose-lock-status", "lock attempt"), ("lose-command-status", "command")):
            with self.subTest(mode=mode):
                if self.marker.exists():
                    self.marker.unlink()
                status, error = self.run_driver(["/usr/bin/touch", str(self.marker)], mode=mode)
                self.assertEqual(status, 1, error)
                self.assertIn("result=error exit=1", error)
                self.assertIn("exit status was lost", error)
                self.assertEqual(self.marker.exists(), mode == "lose-command-status", label)

    def test_failure_to_make_children_waitable_stops_before_any_work(self):
        status, error = self.run_driver(["/usr/bin/touch", str(self.marker)], mode="chld-stuck")
        self.assertEqual(status, 1, error)
        self.assertIn("cannot make child exit statuses waitable", error)
        self.assertEqual(error.strip().splitlines()[-1].split(" detail=")[0],
                         "xbuild-run: result=error exit=1")
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.lock.exists())  # the lock was never opened


BASH5 = "/opt/homebrew/bin/bash"


@unittest.skipUnless(os.access(BASH5, os.X_OK), "no existing bash 5 installed")
class GuardedRunBash5Tests(GuardedRunTests):
    """The ordinary-wrapper tests again, with a newer bash first on PATH."""

    BASH = BASH5

    def setUp(self):
        if not any(key in self._testMethodName for key in (
                "ordinary", "tty", "watchdog", "stopped", "sigkill", "guard_setup",
                "simulator", "normal_completion")):
            self.skipTest("helper-only test; bash independent")
        super().setUp()

    def test_bash5_cancels_stopped_work_without_any_signal_to_the_wrapper(self):
        # Bash >= 5 `wait` reports a stop; the wrapper must cancel, not spin.
        build = self.start_gated_build()
        stub = int((self.jobs / "xcodebuild.pid").read_text())
        os.kill(stub, signal.SIGSTOP)
        status, _, error = self.finish(build)
        self.assertEqual(status, 125, error)
        self.assertIn("was stopped", error)
        self.assertTrue(process_gone(stub))
        self.assertEqual(self.watchdogs(), [])
        self.assertTrue(self.lock_free_within(10))
        self.assertFalse((self.jobs / "xcrun.argv").exists())

    def test_bash5_cancels_a_wholly_stopped_work_group_including_the_watchdog(self):
        # SIGSTOP of the whole group also stops the watchdog, so the wrapper must
        # SIGKILL its own (un-reaped, reserved) group itself instead of spinning.
        build = self.start_gated_build()
        stub = int((self.jobs / "xcodebuild.pid").read_text())
        group = os.getpgid(stub)
        self.assertNotEqual(group, build.pid)
        os.killpg(group, signal.SIGSTOP)
        status, _, error = self.finish(build)
        self.assertEqual(status, 125, error)
        self.assertIn("was stopped", error)
        self.wait_group_empty(group)
        self.assertTrue(process_gone(stub))
        self.assertEqual(self.watchdogs(), [])
        self.assertTrue(self.lock_free_within(10))
        self.assertFalse((self.jobs / "xcrun.argv").exists())
        self.assertIsNone(self.sentinel.poll())


if __name__ == "__main__":
    unittest.main(verbosity=2)
