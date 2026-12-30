"""Run one case under a command and observe what it does.

Every run gets its own run root containing ``work/`` (the scratch directory and working
directory of the command), ``home/`` and ``tmp/`` (HOME and TMPDIR).  The command runs in its
own session with a fixed environment, stdin attached to a regular file, a wall-clock limit
and a cap on captured output.  When the run ends, for whatever reason, the whole process
group is killed and the run root is removed, so a looping or runaway program cannot stall
the tool or leave children behind.
"""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Sequence
from typing import IO

from behaves_like.model import Case, FileChange, FileState, Observation, RunConfig

SCRATCH_TOKEN = "<SCRATCH>"
_CHUNK = 65536


def resolve_command(command: str, cwd: str | None = None) -> tuple[str, ...]:
    """Split a command string and make paths that exist relative to ``cwd`` absolute.

    Runs happen in a scratch directory, so ``python3 tools/wc.py`` must become
    ``python3 /abs/tools/wc.py``.  A token is rewritten only when it names an existing file
    or directory relative to ``cwd``; option-like tokens are never touched.
    """
    tokens = shlex.split(command)
    if not tokens:
        raise ValueError("empty command")
    base = cwd or os.getcwd()
    resolved = []
    for index, token in enumerate(tokens):
        candidate = os.path.join(base, token)
        is_path = os.sep in token or index > 0 or shutil.which(token) is None
        if (
            not os.path.isabs(token)
            and not token.startswith("-")
            and is_path
            and os.path.exists(candidate)
        ):
            resolved.append(os.path.abspath(candidate))
        else:
            resolved.append(token)
    return tuple(resolved)


def reference_command(command: str) -> list[str]:
    """``command`` resolved for running, after checking that its program can be started.

    A candidate that cannot be started fails every input, which is a result.  A reference
    that cannot be started is not an oracle: that is an error of the invocation.
    """
    argv = list(resolve_command(command))
    if shutil.which(argv[0]) is None:
        raise ValueError(f"reference command cannot be executed: {argv[0]}")
    return argv


class _Collector(threading.Thread):
    """Drain a pipe, keep at most ``limit`` bytes and report when the limit is exceeded."""

    def __init__(self, pipe: IO[bytes], limit: int, overflow: threading.Event) -> None:
        super().__init__(daemon=True)
        self._pipe = pipe
        self._limit = limit
        self._overflow = overflow
        self._chunks: list[bytes] = []
        self.size = 0

    def run(self) -> None:
        try:
            while True:
                chunk = os.read(self._pipe.fileno(), _CHUNK)
                if not chunk:
                    break
                if self.size < self._limit:
                    self._chunks.append(chunk[: self._limit - self.size])
                self.size += len(chunk)
                if self.size > self._limit:
                    self._overflow.set()
        except (OSError, ValueError):
            pass

    @property
    def data(self) -> bytes:
        return b"".join(self._chunks)

    @property
    def truncated(self) -> bool:
        return self.size > self._limit


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _safe_relative(name: str) -> bool:
    parts = name.split("/")
    return bool(name) and not os.path.isabs(name) and ".." not in parts and "\0" not in name


def _snapshot(work: str, config: RunConfig) -> dict[str, FileState]:
    """State of every entry below the scratch directory, keyed by relative POSIX path."""
    found: dict[str, FileState] = {}
    for dirpath, dirnames, filenames in os.walk(work):
        dirnames.sort()
        for name in sorted(dirnames + filenames):
            if len(found) >= config.max_files:
                return found
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, work).replace(os.sep, "/")
            try:
                info = os.lstat(full)
            except OSError:
                continue
            mode = stat.S_IMODE(info.st_mode)
            if stat.S_ISLNK(info.st_mode):
                found[rel] = FileState("symlink", mode, os.fsencode(os.readlink(full)))
            elif stat.S_ISDIR(info.st_mode):
                found[rel] = FileState("dir", mode)
            elif stat.S_ISREG(info.st_mode):
                try:
                    with open(full, "rb") as handle:
                        content = handle.read(config.max_file_bytes + 1)
                except OSError:
                    found[rel] = FileState("file", mode, b"", truncated=True)
                    continue
                truncated = len(content) > config.max_file_bytes
                found[rel] = FileState("file", mode, content[: config.max_file_bytes], truncated)
            else:
                found[rel] = FileState("other", mode)
    return found


def _listing(directory: str, prefix: str, limit: int = 16) -> list[str]:
    names: list[str] = []
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames.sort()
        for name in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, name), directory).replace(os.sep, "/")
            names.append(prefix + rel)
            if len(names) >= limit:
                return names
    return names


def _remove_tree(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)
    if os.path.exists(path):  # entries made unreadable by the program: restore access, retry
        for dirpath, dirnames, _ in os.walk(path):
            for name in dirnames:
                with contextlib.suppress(OSError):
                    os.chmod(os.path.join(dirpath, name), 0o700)
        shutil.rmtree(path, ignore_errors=True)


def base_environment(root: str, config: RunConfig) -> dict[str, str]:
    """The fixed environment of every run; nothing else is inherited from the caller."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.path.join(root, "home"),
        "TMPDIR": os.path.join(root, "tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
    }
    env.update(dict(config.env))
    return env


def run_case(
    command: str | Sequence[str],
    case: Case,
    config: RunConfig | None = None,
    *,
    label: str = "run",
) -> Observation:
    """Run ``command`` on ``case`` and return what was observed.

    ``label`` becomes part of the scratch directory name; replicate runs use labels of
    different lengths so that output depending on the path is exposed.
    """
    config = config or RunConfig()
    argv = list(resolve_command(command)) if isinstance(command, str) else list(command)
    root = os.path.realpath(tempfile.mkdtemp(prefix=f"bl-{label}-"))
    work = os.path.join(root, "work")
    started = time.monotonic()
    try:
        for name in ("work", "home", "tmp"):
            os.mkdir(os.path.join(root, name))
        before: dict[str, FileState] = {}
        for name, content in case.files:
            if not _safe_relative(name):
                continue
            path = os.path.join(work, name)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as handle:
                    handle.write(content)
                os.chmod(path, 0o644)
            except (OSError, ValueError):
                # A name that cannot be a file here: ".", one that ends in "/", one that is
                # too long, or one below another input file.  The program runs without it.
                continue
        before = _snapshot(work, config)
        stdin_path = os.path.join(root, "stdin")
        with open(stdin_path, "wb") as handle:
            handle.write(case.stdin)
        with open(stdin_path, "rb") as stdin_file:
            try:
                proc = subprocess.Popen(
                    [*argv, *case.args],
                    stdin=stdin_file,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=work,
                    env=base_environment(root, config),
                    start_new_session=True,
                )
            except (OSError, ValueError) as exc:
                reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
                message = f"behaves-like: cannot execute {argv[0]}: {reason}\n"
                return Observation(exit_code=127, stderr=message.encode(), root=root)
        assert proc.stdout is not None and proc.stderr is not None
        overflow = threading.Event()
        out = _Collector(proc.stdout, config.max_output, overflow)
        err = _Collector(proc.stderr, config.max_output, overflow)
        out.start()
        err.start()
        deadline = started + config.timeout
        timed_out = False
        while proc.poll() is None:
            if overflow.is_set():
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            overflow.wait(0.002 if time.monotonic() - started < 0.2 else 0.02)
        _kill_group(proc.pid)  # also reaps children the command left behind
        proc.wait()
        out.join(timeout=2.0)
        err.join(timeout=2.0)
        proc.stdout.close()
        proc.stderr.close()
        truncated = out.truncated or err.truncated
        code = proc.returncode
        after = _snapshot(work, config)
        changes = []
        for path in sorted(set(before) | set(after)):
            old, new = before.get(path), after.get(path)
            if new is None:
                changes.append(FileChange(path, "deleted"))
            elif old is None:
                changes.append(FileChange(path, "created", new))
            elif old != new:
                changes.append(FileChange(path, "modified", new))
        escapes = _listing(os.path.join(root, "home"), "~/")
        escapes += _listing(os.path.join(root, "tmp"), "$TMPDIR/")
        killed = timed_out or truncated
        return Observation(
            exit_code=None if killed or code < 0 else code,
            signal=-code if code < 0 and not killed else None,
            timed_out=timed_out and not truncated,
            stdout=out.data,
            stderr=err.data,
            stdout_truncated=out.truncated,
            stderr_truncated=err.truncated,
            files=tuple(changes),
            root=root,
            escapes=tuple(escapes),
            duration=time.monotonic() - started,
        )
    finally:
        _remove_tree(root)


def canonical_root(obs: Observation) -> Observation:
    """Replace the run root wherever it occurs by ``<SCRATCH>`` so stored suites are stable."""
    if not obs.root or obs.root == SCRATCH_TOKEN:
        return obs
    old, new = os.fsencode(obs.root), SCRATCH_TOKEN.encode()
    files = tuple(
        FileChange(
            f.path,
            f.change,
            None
            if f.state is None
            else FileState(
                f.state.kind, f.state.mode, f.state.content.replace(old, new), f.state.truncated
            ),
        )
        for f in obs.files
    )
    return Observation(
        exit_code=obs.exit_code,
        signal=obs.signal,
        timed_out=obs.timed_out,
        stdout=obs.stdout.replace(old, new),
        stderr=obs.stderr.replace(old, new),
        stdout_truncated=obs.stdout_truncated,
        stderr_truncated=obs.stderr_truncated,
        files=files,
        root=SCRATCH_TOKEN,
        escapes=obs.escapes,
        duration=obs.duration,
    )
