#!/usr/bin/env python3
"""Private-fixture tests for `xbuild run` and the lock identity checks.

Every lock lives in a per-test TemporaryDirectory selected through TMPDIR. Only
the real /usr/bin/lockf is native; xcodebuild/xcrun are stubs and no simulator,
Xcode or shared xbuild lock is ever touched. The attacker steps only rename,
unlink or symlink the fixture's own lock path.
"""

import json
import os
from pathlib import Path
import plistlib
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest


sys.dont_write_bytecode = True
BIN = Path(__file__).resolve().parents[1] / "bin"
LOCKF = "/usr/bin/lockf"

JOB = f"""#!{sys.executable}
import json, os, pathlib, signal, subprocess, sys, time
base = pathlib.Path(os.environ["JOB_DIR"])
name = os.environ["JOB_NAME"]
mode = os.environ.get("JOB_MODE", "gate")
(base / f"{{name}}.argv").write_text(json.dumps(sys.argv[1:]))
(base / f"{{name}}.pid").write_text(str(os.getpid()))
(base / f"{{name}}.env-run-active").write_text(os.environ.get("XBUILD_RUN_ACTIVE", ""))
lock = os.environ["JOB_LOCK"]
if mode == "ignore-term":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
tree = []
if mode in ("tree", "ignore-term"):
    # close_fds=False: descendants inherit the supervisor's lifeline descriptor.
    tree.append(subprocess.Popen(["/bin/sleep", "60"], close_fds=False).pid)
    tree.append(int(subprocess.check_output(
        ["/bin/bash", "-c", "/bin/sleep 60 >/dev/null 2>&1 & echo $!"],
        text=True, close_fds=False)))
if mode == "detach":
    tree.append(subprocess.Popen(
        ["/bin/sleep", "60"], start_new_session=True, close_fds=False,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid)
(base / f"{{name}}.tree").write_text(json.dumps(tree))
if mode == "replace-then-exit":
    os.rename(base / "attacker-file", lock)
    sys.exit(0)
if mode == "nested":
    result = subprocess.run([os.environ["JOB_XBUILD"], "build"], capture_output=True, text=True)
    (base / f"{{name}}.nested").write_text(json.dumps([result.returncode, result.stderr]))
    sys.exit(0)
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
(base / f"{{name}}.ino").write_text(json.dumps(
    [os.stat(lock).st_dev, os.stat(lock).st_ino]))
(base / f"{{name}}.done").touch()
sys.exit(int(os.environ.get("JOB_EXIT", "0")))
"""

XCODEBUILD = f"""#!{sys.executable}
import json, os, pathlib, sys, time
base = pathlib.Path(os.environ["JOB_DIR"])
(base / "xcodebuild.argv").write_text(json.dumps(sys.argv[1:]))
action = os.environ.get("STUB_LOCK_ACTION")
lock = os.environ["JOB_LOCK"]
if action == "replace":
    os.rename(base / "attacker-file", lock)
elif action == "delete":
    os.unlink(lock)
elif action == "symlink":
    os.unlink(lock)
    os.symlink(base / "attacker-file", lock)
if os.environ.get("BUILD_READY"):
    pathlib.Path(os.environ["BUILD_READY"]).touch()
    deadline = time.monotonic() + 30
    while not pathlib.Path(os.environ["BUILD_RELEASE"]).exists():
        if time.monotonic() > deadline:
            sys.exit(94)
        time.sleep(0.01)
sys.exit(int(os.environ.get("BUILD_EXIT", "0")))
"""

XCRUN = f"""#!{sys.executable}
import json, os, pathlib, sys
pathlib.Path(os.environ["JOB_DIR"], "xcrun.argv").write_text(json.dumps(sys.argv[1:]))
"""


def process_gone(pid):
    """True when the pid no longer exists or is only an unreaped zombie."""
    state = subprocess.run(
        ["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True,
    ).stdout.strip()
    return state == "" or state.startswith("Z")


@unittest.skipUnless(sys.platform == "darwin", "native lockf and kqueue tests require macOS")
class GuardedRunTests(unittest.TestCase):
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
            ("python3", sys.executable), ("bash", "/bin/bash"), ("lockf", LOCKF),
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
            "PYTHONDONTWRITEBYTECODE": "1",
        }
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
        # Fixture-owned leftovers only: pids recorded by this test's own jobs.
        for record in self.jobs.glob("*.tree"):
            for pid in json.loads(record.read_text()):
                if not process_gone(pid):
                    os.kill(pid, signal.SIGKILL)

    # --- process helpers -------------------------------------------------
    def popen(self, argv, env=None):
        process = subprocess.Popen(
            argv, cwd=self.base, env=env or self.env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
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
            argv, cwd=self.base, env=env or self.env, text=True, capture_output=True, timeout=30)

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
        queued = self.start_run("queued")
        self.assert_waiting(queued)
        build = self.popen([str(self.wrapper), "build"], self.env)
        self.assert_waiting(build)
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        gate.touch()
        self.assertEqual(self.finish(holder)[0], 0)
        self.wait_for(self.jobs / "queued.ready", queued)
        self.assertIsNone(build.poll())
        self.assertFalse((self.jobs / "xcodebuild.argv").exists())
        self.release("queued")
        self.assertEqual(self.finish(queued)[0], 0)
        self.assertEqual(self.finish(build)[0], 0)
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
        first = self.start_holder("first")
        identity = self.lock_identity()
        others = [self.start_run(name) for name in ("second", "third")]
        for other in others:
            self.assert_waiting(other)
        entered = {"first"}
        order = ["first"]
        runs = {"first": first, "second": others[0], "third": others[1]}
        self.release("first")
        for _ in range(2):
            self.assertEqual(self.finish(runs[order[-1]])[0], 0)
            deadline = time.monotonic() + 15
            current = None
            while current is None:
                ready = {p.stem for p in self.jobs.glob("*.ready")} - entered
                if len(ready) == 1:
                    current = ready.pop()
                elif time.monotonic() > deadline or len(ready) > 1:
                    self.fail(f"no single next entrant: {ready}")
                else:
                    time.sleep(0.005)
            entered.add(current)
            order.append(current)
            self.release(current)
        self.assertEqual(self.finish(runs[order[-1]])[0], 0)
        self.assertEqual(sorted(order), ["first", "second", "third"])
        for name in order:
            self.assertEqual(json.loads((self.jobs / f"{name}.ino").read_text()), list(identity))
        self.assertEqual(self.lock_identity(), identity)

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
        run = self.start_run("stubborn", mode="ignore-term", options=self.run_args(grace=0.3))
        self.wait_for(self.jobs / "stubborn.ready", run)
        run.send_signal(signal.SIGTERM)
        self.assert_aborted(run, "stubborn", 143, "signal")
        self.assertTrue(process_gone(self.job_pid("stubborn")))
        for pid in self.tree("stubborn"):
            self.assertTrue(process_gone(pid), pid)

    def test_session_detached_descendants_are_reported_not_hidden(self):
        run = self.start_run("detached", mode="detach", options=self.run_args(grace=0.3))
        self.wait_for(self.jobs / "detached.ready", run)
        run.send_signal(signal.SIGTERM)
        error = self.assert_aborted(run, "detached", 143, "signal")
        self.assertIn("descendants may remain", error)
        self.assertTrue(process_gone(self.job_pid("detached")))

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
                self.assertFalse(self.lock.exists())
                self.assertFalse((self.jobs / "invalid.pid").exists())
        missing = self.run_to_end(
            [str(self.wrapper), "run", *good, "--", str(self.base / "absent")])
        self.assertEqual(missing.returncode, 127, missing.stderr)
        plain = self.base / "plain"
        plain.write_text("not executable")
        self.assertEqual(self.run_to_end(
            [str(self.wrapper), "run", *good, "--", str(plain)]).returncode, 126)
        self.assertFalse(self.lock.exists())
        # Direct helper use needs an absolute, explicit lock path.
        helper = BIN / "xbuild-guarded-run.py"
        relative = self.run_to_end([sys.executable, str(helper), "--lock", "relative.lock",
                                    *good, "--", str(self.job)])
        self.assertEqual(relative.returncode, 2, relative.stderr)
        self.assertFalse((self.base / "relative.lock").exists())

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
