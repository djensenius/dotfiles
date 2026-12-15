#!/usr/bin/env python3
"""Run one command under the shared xbuild lock with lifetime supervision.

Started by `xbuild run [options] -- COMMAND [ARGS...]`; it is not a replacement
for ordinary `xbuild <xcodebuild args>`, which needs no Python. Requires
Python 3.11+ and macOS kqueue; a missing prerequisite fails before any work.

Protocol
  1. Open the shared lock path without truncation or symlink-following and
     record its device/inode.
  2. Register kqueue vnode notifications for the lock file and its directory
     BEFORE acquisition.
  3. Run /usr/bin/lockf in descriptor-only mode (implies -k) on that
     descriptor, then keep the descriptor held. This is the same BSD lock
     domain as the shell wrapper's `lockf 9`.
  4. Run the command in its own session/process group, inherited lock
     descriptor included, and abort with TERM, then KILL, then reap if the
     lock pathname is deleted/renamed/replaced/symlinked, a signal arrives, or
     the finite run budget expires.

Nothing here unlinks, recreates or retries the shared lock file, runs
simulator tools, or prints the command's arguments or environment.
"""

import argparse
import math
import os
import select
import signal
import stat
import subprocess
import sys
import time

LOCKF = "/usr/bin/lockf"
MAX_SECONDS = 7 * 24 * 3600
DEFAULT_GRACE_SECONDS = 10.0
MAX_GRACE_SECONDS = 300.0
HANDLED_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_INTEGRITY = 70
EXIT_QUEUE_TIMEOUT = 75
EXIT_RUN_TIMEOUT = 124
EXIT_NOT_EXECUTABLE = 126
EXIT_NOT_FOUND = 127


def log(message):
    print(f"xbuild-run: {message}", file=sys.stderr, flush=True)


class Finish(Exception):
    """Unwinds to main() with the already-classified result."""

    def __init__(self, result, code, detail=None):
        super().__init__(result)
        self.result = result
        self.code = code
        self.detail = detail


def seconds(text, *, maximum, allow_zero=False):
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number of seconds") from None
    if not math.isfinite(value) or value > maximum or value < 0 or (value == 0 and not allow_zero):
        low = "0" if allow_zero else "greater than 0"
        raise argparse.ArgumentTypeError(f"must be {low} and at most {maximum:g}")
    return value


def parse(argv):
    if "--" not in argv:
        raise SystemExit(usage_error("missing `--` before the command"))
    split = argv.index("--")
    options, command = argv[:split], argv[split + 1:]
    if sum(item == "--lock" or item.startswith("--lock=") for item in options) != 1:
        raise SystemExit(usage_error("exactly one --lock PATH is required (xbuild supplies it; never pass your own)"))
    parser = argparse.ArgumentParser(
        prog="xbuild run", allow_abbrev=False, add_help=False,
        usage="xbuild run --max-wait SECONDS --max-run SECONDS [--grace SECONDS] -- COMMAND [ARGS...]",
    )
    parser.add_argument("--lock", required=True)
    parser.add_argument("--max-wait", required=True,
                        type=lambda t: seconds(t, maximum=MAX_SECONDS, allow_zero=True))
    parser.add_argument("--max-run", required=True,
                        type=lambda t: seconds(t, maximum=MAX_SECONDS))
    parser.add_argument("--grace", default=DEFAULT_GRACE_SECONDS,
                        type=lambda t: seconds(t, maximum=MAX_GRACE_SECONDS))
    try:
        parsed = parser.parse_args(options)
    except SystemExit:
        raise SystemExit(EXIT_USAGE) from None
    if not command or not command[0]:
        raise SystemExit(usage_error("missing command after `--`"))
    if not os.path.isabs(parsed.lock) or "\0" in parsed.lock:
        raise SystemExit(usage_error("--lock must be an absolute path"))
    if any("\0" in part for part in command):
        raise SystemExit(usage_error("command contains a NUL byte"))
    return parsed, command


def usage_error(message):
    print(f"xbuild run: {message}\n"
          "usage: xbuild run --max-wait SECONDS --max-run SECONDS [--grace SECONDS] "
          "-- COMMAND [ARGS...]", file=sys.stderr)
    return EXIT_USAGE


def command_available(command):
    """Best-effort pre-check so an unusable command never waits in the queue.

    Returns None when some candidate is a regular executable file; otherwise
    126 if a candidate exists but cannot be run (directory, other object, no
    execute permission, access denied) and 127 only when nothing exists (ENOENT,
    a dangling symlink, or a non-directory path component). Candidates are only
    stat'ed (never opened or executed), and an unusable PATH entry never hides a
    later valid executable.
    """
    name = command[0]
    if "/" in name:
        candidates = [name]
    else:
        candidates = [os.path.join(part or ".", name) for part in os.get_exec_path()]
    found = False
    for candidate in candidates:
        try:
            info = os.stat(candidate)  # follows symlinks
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            found = True  # exists or cannot be inspected: permission, symlink loop...
            continue
        found = True
        if stat.S_ISREG(info.st_mode) and os.access(candidate, os.X_OK):
            return None
    return EXIT_NOT_EXECUTABLE if found else EXIT_NOT_FOUND


class EmergencyTimeout(Exception):
    """Raised by the emergency stop's interval timer to bound its blocking wait."""


class GuardedRun:
    def __init__(self, lock_path, max_wait, max_run, grace):
        self.lock_path = lock_path
        self.max_wait = max_wait
        self.max_run = max_run
        self.grace = grace
        self.fd = None
        self.directory_fd = None
        self.identity = None
        self.kq = select.kqueue()
        self.wake_read, self.wake_write = os.pipe()
        os.set_blocking(self.wake_read, False)
        os.set_blocking(self.wake_write, False)
        # Children whose exit was observed but that are not reaped yet, so
        # their pids stay reserved. Fed only by kqueue (no waitid/polling).
        self.exited = set()
        self.emergency_done = False
        self.signals = []
        self.first_signal = None
        self.integrity_error = None
        self.old_handlers = {}

    # Signals are reported through a nonblocking pipe watched by kqueue, so
    # they are never lost between spawning a child and recording its pid.
    def install_signals(self):
        # Precondition for every child we start: our own SIGCHLD must not be
        # ignored. An inherited SIG_IGN (or SA_NOCLDWAIT) makes the kernel reap
        # children at exit, so their status is lost, subprocess reports 0, and
        # their pids stop being reserved. SIG_DFL keeps them waitable until we
        # decide. Only this process' own disposition is changed, and SIGCHLD is
        # deliberately not one of HANDLED_SIGNALS (a child exit is no abort).
        try:
            signal.signal(signal.SIGCHLD, signal.SIG_DFL)
            if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
                raise OSError("SIGCHLD disposition did not change")
        except (OSError, ValueError, RuntimeError):
            raise Finish("error", EXIT_ERROR,
                         "cannot make child exit statuses waitable") from None
        signal.set_wakeup_fd(self.wake_write, warn_on_full_buffer=False)
        for number in HANDLED_SIGNALS:
            self.old_handlers[number] = signal.signal(number, lambda *_: None)
        self.kq.control([select.kevent(
            self.wake_read, select.KQ_FILTER_READ, select.KQ_EV_ADD)], 0, 0)
        # A signal mask survives exec: an owner signal blocked (or already pending)
        # in the process that started us would never reach the handlers above, and
        # a cancelled command would run to success. Unblock only our own handled
        # signals, now that everything that receives them exists; a pending one is
        # delivered here and is seen before any command starts. The command
        # inherits this unblocked mask. If the mask cannot be made so, fail closed.
        try:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, HANDLED_SIGNALS)
            blocked = signal.pthread_sigmask(signal.SIG_BLOCK, set())
            if any(number in blocked for number in HANDLED_SIGNALS):
                raise OSError("owner signals are still blocked")
        except (OSError, ValueError, RuntimeError):
            raise Finish("error", EXIT_ERROR, "cannot unblock the owner signals") from None

    def open_lock(self):
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        try:
            self.fd = os.open(self.lock_path, flags, 0o666)
            info = os.fstat(self.fd)
        except OSError as error:
            raise Finish("error", EXIT_ERROR, f"cannot open lock: {error.strerror}") from None
        os.set_blocking(self.fd, True)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink < 1:
            raise Finish("integrity-abort", EXIT_INTEGRITY,
                         "lock path is not a regular file owned by this user")
        self.identity = (info.st_dev, info.st_ino)
        problem = self.identity_problem()
        if problem:
            raise Finish("integrity-abort", EXIT_INTEGRITY, problem)
        directory = os.path.dirname(self.lock_path)
        try:
            self.directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except OSError as error:
            raise Finish("error", EXIT_ERROR, f"cannot watch lock directory: {error.strerror}") from None
        clear = select.KQ_EV_ADD | select.KQ_EV_CLEAR
        file_notes = (select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME | select.KQ_NOTE_REVOKE
                      | select.KQ_NOTE_LINK | select.KQ_NOTE_ATTRIB)
        directory_notes = select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME | select.KQ_NOTE_WRITE
        self.kq.control([
            select.kevent(self.fd, select.KQ_FILTER_VNODE, clear, file_notes),
            select.kevent(self.directory_fd, select.KQ_FILTER_VNODE, clear, directory_notes),
        ], 0, 0)
        problem = self.identity_problem()
        if problem:
            raise Finish("integrity-abort", EXIT_INTEGRITY, problem)

    def identity_problem(self):
        """Return why the lock pathname no longer names our descriptor, or None."""
        try:
            named = os.lstat(self.lock_path)
            held = os.fstat(self.fd)
        except FileNotFoundError:
            return "lock path no longer exists"
        except OSError as error:
            return f"cannot inspect lock path: {error.strerror}"
        if stat.S_ISLNK(named.st_mode):
            return "lock path became a symbolic link"
        if not stat.S_ISREG(named.st_mode) or (named.st_dev, named.st_ino) != self.identity:
            return "lock path now names a different file"
        if (held.st_dev, held.st_ino) != self.identity or held.st_nlink < 1:
            return "lock file was unlinked"
        return None

    def note_integrity(self):
        if self.integrity_error is None:
            self.integrity_error = self.identity_problem()

    def drain_signals(self):
        try:
            data = os.read(self.wake_read, 64)
        except BlockingIOError:
            return
        self.signals.extend(data)
        if self.first_signal is None and data:
            self.first_signal = data[0]

    def pump(self, timeout):
        """One kqueue wait; records signals and lock-identity loss."""
        for event in self.kq.control(None, 16, timeout):
            if event.filter == select.KQ_FILTER_READ and event.ident == self.wake_read:
                self.drain_signals()
            elif event.filter == select.KQ_FILTER_PROC:
                self.exited.add(event.ident)
            elif event.filter == select.KQ_FILTER_VNODE:
                # Losing the file or its directory is fatal even if the name
                # is later restored: another holder could have entered meanwhile.
                lost = select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME | select.KQ_NOTE_REVOKE
                if event.fflags & lost and self.integrity_error is None:
                    what = "lock file" if event.ident == self.fd else "lock directory"
                    self.integrity_error = f"{what} was deleted, renamed or revoked"
                self.note_integrity()

    def watch_exit(self, pid):
        """Register for the exit of our own, not yet reaped child.

        kqueue refuses to register a process that already exited (ESRCH). Since
        this child is unreaped, its pid cannot have been reused, so ESRCH means
        "already exited": record it instead of waiting for an event that will
        never come. Together with the NOTE_EXIT event this closes the
        fast-exit race without os.waitid, which Darwin CPython 3.11 lacks.
        """
        self.exited.discard(pid)
        try:
            self.kq.control([select.kevent(
                pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                select.KQ_NOTE_EXIT)], 0, 0)
        except ProcessLookupError:
            self.exited.add(pid)

    def has_exited(self, pid):
        """True once the child exited; it stays unreaped (pid reserved) until reap()."""
        return pid in self.exited

    def reap(self, child, needs_status=True):
        """Collect a child's status. Callers only wait after has_exited() or a SIGKILL.

        waitpid is called directly: Popen.wait() reports 0 when the child was
        already reaped elsewhere (ECHILD), which would turn a lost status into
        success. A status that matters fails closed instead.
        """
        try:
            _, raw = os.waitpid(child.pid, 0)
        except ChildProcessError:
            self.exited.discard(child.pid)
            if needs_status:
                raise Finish("error", EXIT_ERROR,
                             "a child's exit status was lost (reaped elsewhere)") from None
            child.returncode = 0
            return 0
        self.exited.discard(child.pid)
        child.returncode = os.waitstatus_to_exitcode(raw)
        return child.returncode

    def wait_until(self, condition, deadline, mode="run"):
        """Block event-driven; return ok, timeout, signal or integrity.

        run: signals and lock-identity loss end the wait (and the work).
        grace: already aborting; a further signal ends the wait (escalation).
        final: already killed; nothing interrupts the bounded wait.
        """
        while True:
            if mode == "run":
                if self.integrity_error:
                    return "integrity"
                if self.signals:
                    return "signal"
            elif self.signals:
                self.signals.clear()
                if mode == "grace":
                    return "signal"
            if condition():
                return "ok"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "timeout"
            self.pump(remaining)

    def begin_abort(self, outcome):
        """Consume only the initiating signal; keep everything else queued.

        Pure bookkeeping (no I/O before the first signal to the command). Owner
        signals that were recorded stay in self.signals; bytes still pending in
        the level-triggered wake pipe are drained by the grace wait itself, so
        either kind escalates it at once. Integrity/timeout/error aborts drop
        nothing. first_signal still decides 128+N.
        """
        if outcome == "signal" and self.signals:
            self.signals.pop(0)

    def finish_for(self, outcome, queue):
        if outcome == "integrity":
            raise Finish("integrity-abort", EXIT_INTEGRITY, self.integrity_error)
        if outcome == "signal":
            number = self.first_signal
            raise Finish("signal", 128 + number, signal.Signals(number).name)
        raise Finish("queue-timeout" if queue else "run-timeout",
                     EXIT_QUEUE_TIMEOUT if queue else EXIT_RUN_TIMEOUT)

    def lockf(self, arguments, deadline):
        """Run descriptor-mode lockf; return its status once it has exited."""
        child = subprocess.Popen(
            [LOCKF, *arguments, str(self.fd)], pass_fds=(self.fd,), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, start_new_session=True,
        )
        try:
            self.watch_exit(child.pid)
            outcome = self.wait_until(lambda: self.has_exited(child.pid), deadline)
            if outcome != "ok":
                # lockf is our own child, blocked only in flock(2): stop and reap it.
                self.begin_abort(outcome)
                child.terminate()
                if self.wait_until(lambda: self.has_exited(child.pid),
                                   time.monotonic() + self.grace, mode="grace") != "ok":
                    child.kill()
                self.reap(child, needs_status=False)
                self.finish_for(outcome, queue=True)
            return self.reap(child)
        except Finish:
            raise
        except BaseException:
            # An unexpected supervisor error must not leave a native lock wait behind.
            if child.returncode is None:
                child.kill()
                child.wait()
            raise

    def acquire(self):
        deadline = time.monotonic() + self.max_wait
        # The immediate attempt is not limited by a zero queue budget.
        status = self.lockf(["-s", "-t", "0"], time.monotonic() + self.grace)
        if status == 75:
            log("another build is running; waiting for the lock...")
            if time.monotonic() >= deadline:
                raise Finish("queue-timeout", EXIT_QUEUE_TIMEOUT)
            status = self.lockf(["-s"], deadline)
        if status != 0:
            raise Finish("error", EXIT_ERROR, f"lockf failed with status {status}")
        self.pump(0)
        self.note_integrity()
        if self.integrity_error:
            raise Finish("integrity-abort", EXIT_INTEGRITY, self.integrity_error)
        if self.signals:
            self.finish_for("signal", queue=True)

    def run_command(self, command):
        life_read, life_write = os.pipe()
        os.set_blocking(life_read, False)
        env = dict(os.environ, XBUILD_RUN_ACTIVE="1")
        try:
            # The command keeps the lock descriptor: if this supervisor is
            # killed without cleanup, the lock stays held while the tree runs.
            child = subprocess.Popen(
                command, pass_fds=(self.fd, life_write), start_new_session=True, env=env)
        except OSError as error:
            os.close(life_read)
            os.close(life_write)
            code = EXIT_NOT_FOUND if isinstance(error, FileNotFoundError) else EXIT_NOT_EXECUTABLE
            raise Finish("spawn-failed", code, f"cannot start command: {error.strerror}") from None
        try:
            try:
                os.close(life_write)
                self.watch_exit(child.pid)
                outcome = self.wait_until(
                    lambda: self.has_exited(child.pid), time.monotonic() + self.max_run)
                if outcome == "ok":
                    # The leader has exited but is NOT reaped yet, so its pid still
                    # reserves the group. Decide on everything queued at this
                    # boundary first: a lost lock vnode (even if the name was
                    # restored) or a signal must not become a success, and any
                    # residual workers must be cancelled while killpg is safe.
                    # Integrity outranks a signal, as in wait_until.
                    self.pump(0)
                    self.note_integrity()
                    if self.integrity_error:
                        outcome = "integrity"
                    elif self.signals:
                        outcome = "signal"
                if outcome != "ok":
                    self.abort(child, life_read, outcome)
                    self.finish_for(outcome, queue=False)
                status = self.reap(child)
            except Finish:
                raise
            except BaseException:
                # An unexpected supervisor error must not orphan the command.
                # abort() has its own independent fallback; never retry it
                # through a monitor that has already failed.
                if child.returncode is None and not self.emergency_done:
                    self.abort(child, life_read, "error")
                raise
            # The pre-reap decision above is the completion commit point. Events
            # seen from here arrived AFTER the command exited: they still fail
            # the result (never a false success), but the leader is reaped, so
            # its group id is no longer reserved and the group is never
            # signalled. Leftovers are always reported first, then left alone.
            # Report leftovers first and on their own: this is a plain nonblocking
            # read, so a failing monitor below cannot suppress the warning.
            self.report_leftovers(life_read)
            self.pump(0)
            self.note_integrity()
            if self.integrity_error:
                raise Finish("integrity-abort", EXIT_INTEGRITY,
                             f"{self.integrity_error} after the command exited; its result "
                             "is not trusted and leftover processes were not stopped")
            if self.signals:
                self.finish_for("signal", queue=False)
        finally:
            os.close(life_read)
        if status < 0:
            raise Finish("command-signal", 128 - status, signal.Signals(-status).name)
        raise Finish("command-exit", status)

    def report_leftovers(self, life_read):
        try:
            closed = self.lifeline_closed(life_read)
        except OSError:
            return  # cannot tell: say nothing untrue
        if not closed:
            log("warning: processes started by the command are still running and may "
                "keep the build lock held until they exit (they are left alone)")

    def lifeline_closed(self, life_read):
        while True:
            try:
                data = os.read(life_read, 4096)
            except BlockingIOError:
                return False
            if not data:
                return True

    def abort(self, child, life_read, outcome):
        """Stop only the command's own session, then reap it before releasing."""
        pgid = child.pid  # session leader, so its pid is the group id
        first = self.first_signal if outcome == "signal" else signal.SIGTERM
        # The unreaped leader keeps pgid reserved, so killpg cannot hit a reused id.
        self.begin_abort(outcome)
        try:
            self.send_group(pgid, first)
            self.wait_until(lambda: self.has_exited(child.pid),
                            time.monotonic() + self.grace, mode="grace")
            self.send_group(pgid, signal.SIGKILL)
            leader_gone = self.wait_until(lambda: self.has_exited(child.pid),
                                          time.monotonic() + self.grace, mode="final") == "ok"
            if leader_gone:
                self.reap(child, needs_status=False)
            # Only now watch the lifeline: edge-triggered, so an early EOF from a
            # leader that closed it cannot spin the earlier waits.
            self.kq.control([select.kevent(
                life_read, select.KQ_FILTER_READ, select.KQ_EV_ADD | select.KQ_EV_CLEAR)], 0, 0)
            holders_gone = self.wait_until(lambda: self.lifeline_closed(life_read),
                                           time.monotonic() + self.grace, mode="final") == "ok"
        except Exception as error:
            # The event monitor itself failed (pump/kevent/wait): finish the stop
            # without it. The original outcome stays the reported result.
            log(f"warning: event monitoring failed ({type(error).__name__}); "
                "stopping the command group directly")
            self.emergency_stop(child, life_read)
            return
        if not leader_gone:
            log("the command did not exit after SIGKILL; it was not reaped and may keep "
                "the build lock held")
        elif not holders_gone:
            log("processes outside the command's session may remain and may keep the build "
                "lock held until they exit (they are left alone)")

    def emergency_stop(self, child, life_read=None):
        """SIGKILL the still-owned group and collect its leader without the monitor.

        Used only after the kqueue/pump/wait machinery failed. It needs nothing
        from that machinery: a direct killpg while the unreaped leader still
        reserves the group id, then one blocking waitpid bounded by a one-shot
        interval timer (no polling, no new process). If the leader is already
        reaped the group id is no longer ours, so nothing is signalled. A process
        the kernel cannot kill (uninterruptible sleep) or one that left the
        group cannot be dealt with here and is only reported; the lifeline pipe
        (a plain nonblocking read, not the monitor) tells whether any holder
        of the command's descriptors is left.
        """
        self.emergency_done = True
        if child.returncode is None:
            self.send_group(child.pid, signal.SIGKILL)
            self.collect_without_monitor(child)
        elif life_read is None:
            log("the command was already collected, so its group can no longer be signalled "
                "safely; leftover processes may keep the build lock held")
        if child.returncode is not None and life_read is not None:
            try:
                closed = self.lifeline_closed(life_read)
            except OSError:
                closed = True  # cannot tell: say nothing untrue
            if not closed:
                log("processes holding the command's descriptors remain (group members "
                    "still exiting, or processes outside the command's session); they were "
                    "not signalled and may keep the build lock held")

    def collect_without_monitor(self, child):
        """Collect the killed leader with one blocking waitpid bounded by SIGALRM."""
        armed = False

        def expire(*_):
            if armed:  # a stale inherited alarm delivered earlier is ignored
                raise EmergencyTimeout

        signal.set_wakeup_fd(-1)  # the monitor is gone; nothing reads the wake pipe now
        previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, set())
        # The handler goes in BEFORE SIGALRM is unblocked, so an alarm that was
        # blocked and already pending when we were started cannot kill us with the
        # inherited default action; it is delivered here and ignored (not armed).
        previous = signal.signal(signal.SIGALRM, expire)
        try:
            try:
                signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
                armed = True
                signal.setitimer(signal.ITIMER_REAL, self.grace)
                try:
                    _, raw = os.waitpid(child.pid, 0)
                    child.returncode = os.waitstatus_to_exitcode(raw)
                finally:
                    # One-shot, so the handler can fire at most once and only before
                    # this call completes; the outer except then still catches it.
                    signal.setitimer(signal.ITIMER_REAL, 0)
            except EmergencyTimeout:
                pass
            except ChildProcessError:
                child.returncode = 0
                log("the command's exit status was lost; its group was killed")
        finally:
            armed = False
            signal.signal(signal.SIGALRM, previous)
            signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
        if child.returncode is None:
            # The timer may have fired just as the leader exited: one final
            # non-blocking check (not a poll loop) before reporting it as alive.
            try:
                collected, raw = os.waitpid(child.pid, os.WNOHANG)
            except ChildProcessError:
                child.returncode = 0
                log("the command's exit status was lost; its group was killed")
            else:
                if collected:
                    child.returncode = os.waitstatus_to_exitcode(raw)
                else:
                    log("the command did not exit after SIGKILL; it was not collected "
                        "and may keep the build lock held")

    @staticmethod
    def send_group(pgid, number):
        try:
            os.killpg(pgid, number)
        except (ProcessLookupError, PermissionError):
            pass

    def close(self):
        for descriptor in (self.fd, self.directory_fd, self.wake_read, self.wake_write):
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
        self.kq.close()


def emit(result, code, detail=None):
    """Every controlled return of the runner ends with this result line."""
    log(f"result={result} exit={code}" + (f" detail={detail}" if detail else ""))
    return code


def main(argv):
    try:
        options, command = parse(argv)  # never touches the lock
    except SystemExit as stop:
        return emit("usage", stop.code if isinstance(stop.code, int) else EXIT_USAGE)
    if sys.version_info < (3, 11) or sys.platform != "darwin" or not hasattr(select, "kqueue"):
        log("`xbuild run` requires Python 3.11+ on macOS with kqueue")
        return emit("error", EXIT_ERROR)
    if not os.access(LOCKF, os.X_OK):
        log(f"{LOCKF} is required")
        return emit("error", EXIT_ERROR)
    unavailable = command_available(command)
    if unavailable:
        log("command not found or not executable")
        return emit("spawn-failed", unavailable)
    run = None
    result, code, detail = "error", EXIT_ERROR, None
    try:
        run = GuardedRun(options.lock, options.max_wait, options.max_run, options.grace)
        run.install_signals()
        run.open_lock()
        run.acquire()
        run.run_command(command)
    except Finish as finish:
        result, code, detail = finish.result, finish.code, finish.detail
    except KeyboardInterrupt:
        # Only possible before the signal handlers exist, so no work is running.
        result, code, detail = "signal", 130, "SIGINT"
    except Exception as error:
        # Class name only: messages may contain paths or arguments. Children
        # started by acquire()/run_command() were stopped and reaped there.
        detail = f"unexpected {type(error).__name__}"
    finally:
        # The lock is released here, after the command tree has been reaped.
        if run is not None:
            run.close()
    return emit(result, code, detail)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
