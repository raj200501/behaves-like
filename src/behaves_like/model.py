"""Core data model: test inputs (cases) and what a run is observed to do.

A :class:`Case` is everything the tool controls about one run: arguments, stdin and the
input files placed in the scratch directory.  An :class:`Observation` is everything the tool
compares afterwards: exit status, stdout, stderr and the changes made to the scratch
directory.  Both are immutable and round-trip through JSON so that suites can be saved and
replayed without the generator.
"""

from __future__ import annotations

import base64
import hashlib
import json
import signal as _signal
from dataclasses import dataclass, field
from typing import Any

JsonBytes = str | dict[str, str]


def encode_bytes(data: bytes) -> JsonBytes:
    """Encode bytes for JSON: a plain string when valid UTF-8, else ``{"base64": ...}``."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return {"base64": base64.b64encode(data).decode("ascii")}


def decode_bytes(value: Any) -> bytes:
    """Inverse of :func:`encode_bytes`."""
    if isinstance(value, str):
        return value.encode("utf-8", "surrogateescape")
    if isinstance(value, dict) and isinstance(value.get("base64"), str):
        return base64.b64decode(value["base64"])
    raise ValueError(f"cannot decode bytes from {type(value).__name__}")


def text_of(data: bytes) -> str:
    """Lossless bytes-to-str view used for text processing (undone by :func:`bytes_of`)."""
    return data.decode("utf-8", "surrogateescape")


def bytes_of(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def show(data: bytes, limit: int = 200) -> str:
    """Human-readable rendering of bytes for reports (never raises, never emits raw controls)."""
    clipped = data[:limit]
    text = clipped.decode("utf-8", "backslashreplace")
    out = []
    for ch in text:
        if ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(ch)
    rendered = "".join(out)
    if len(data) > limit:
        rendered += f"... ({len(data)} bytes)"
    return rendered


@dataclass(frozen=True)
class Case:
    """One test input: arguments, stdin and input files (relative paths in the scratch dir)."""

    args: tuple[str, ...] = ()
    stdin: bytes = b""
    files: tuple[tuple[str, bytes], ...] = ()

    def __post_init__(self) -> None:
        ordered = tuple(sorted(dict(self.files).items()))
        object.__setattr__(self, "files", ordered)
        object.__setattr__(self, "args", tuple(self.args))

    def key(self) -> str:
        """Stable content hash, used to deduplicate inputs and name suite entries."""
        h = hashlib.blake2b(digest_size=10)
        for arg in self.args:
            h.update(b"a")
            h.update(bytes_of(arg))
            h.update(b"\0")
        h.update(b"s")
        h.update(len(self.stdin).to_bytes(8, "big"))
        h.update(self.stdin)
        for name, content in self.files:
            h.update(b"f")
            h.update(bytes_of(name))
            h.update(b"\0")
            h.update(len(content).to_bytes(8, "big"))
            h.update(content)
        return h.hexdigest()

    def size(self) -> int:
        """Reproducer size: argument count plus all input bytes (arguments, stdin, files)."""
        total = len(self.args) + sum(len(bytes_of(a)) for a in self.args) + len(self.stdin)
        for name, content in self.files:
            total += 1 + len(bytes_of(name)) + len(content)
        return total

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"args": list(self.args)}
        if self.stdin:
            out["stdin"] = encode_bytes(self.stdin)
        if self.files:
            out["files"] = {name: encode_bytes(content) for name, content in self.files}
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Case:
        args = data.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise ValueError("case.args must be a list of strings")
        files = data.get("files", {})
        if not isinstance(files, dict):
            raise ValueError("case.files must be an object mapping names to contents")
        return cls(
            args=tuple(args),
            stdin=decode_bytes(data.get("stdin", "")),
            files=tuple((str(name), decode_bytes(content)) for name, content in files.items()),
        )

    def describe(self, limit: int = 120) -> str:
        """One-line summary for reports."""
        parts = ["args=" + json.dumps(list(self.args), ensure_ascii=True)]
        if self.stdin:
            parts.append(f'stdin="{show(self.stdin, limit)}"')
        for name, content in self.files:
            parts.append(f'file {name}="{show(content, limit)}"')
        return " ".join(parts)


@dataclass(frozen=True)
class FileState:
    """State of one entry in the scratch directory."""

    kind: str  # "file" | "dir" | "symlink" | "other"
    mode: int  # permission bits
    content: bytes = b""  # file bytes (capped) or symlink target
    truncated: bool = False

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "mode": f"{self.mode:04o}"}
        if self.kind in ("file", "symlink"):
            out["content"] = encode_bytes(self.content)
        if self.truncated:
            out["truncated"] = True
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FileState:
        return cls(
            kind=str(data["kind"]),
            mode=int(str(data["mode"]), 8),
            content=decode_bytes(data.get("content", "")),
            truncated=bool(data.get("truncated", False)),
        )


@dataclass(frozen=True)
class FileChange:
    """A difference between the scratch directory before and after the run."""

    path: str
    change: str  # "created" | "modified" | "deleted"
    state: FileState | None = None  # None when deleted

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path, "change": self.change}
        if self.state is not None:
            out["state"] = self.state.to_json()
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FileChange:
        state = data.get("state")
        return cls(
            path=str(data["path"]),
            change=str(data["change"]),
            state=FileState.from_json(state) if state is not None else None,
        )


@dataclass(frozen=True)
class Observation:
    """Observable behavior of one run."""

    exit_code: int | None = 0  # None when the process did not exit on its own
    signal: int | None = None  # terminating signal, when the process died from one
    timed_out: bool = False
    stdout: bytes = b""
    stderr: bytes = b""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    files: tuple[FileChange, ...] = ()
    root: str = ""  # absolute run root of this run; lets path masks canonicalize it
    escapes: tuple[str, ...] = ()  # writes noticed outside the scratch directory (informational)
    duration: float = field(default=0.0, compare=False)

    @property
    def status(self) -> str:
        """Exit status as one comparable token."""
        if self.timed_out:
            return "timeout"
        if self.stdout_truncated or self.stderr_truncated:
            return "output-limit"
        if self.signal is not None:
            try:
                return "signal:" + _signal.Signals(self.signal).name
            except ValueError:
                return f"signal:{self.signal}"
        return f"exit:{self.exit_code}"

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": self.status,
            "exit_code": self.exit_code,
            "stdout": encode_bytes(self.stdout),
            "stderr": encode_bytes(self.stderr),
            "files": [f.to_json() for f in self.files],
            "root": self.root,
        }
        if self.signal is not None:
            out["signal"] = self.signal
        if self.timed_out:
            out["timed_out"] = True
        if self.stdout_truncated:
            out["stdout_truncated"] = True
        if self.stderr_truncated:
            out["stderr_truncated"] = True
        if self.escapes:
            out["escapes"] = list(self.escapes)
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Observation:
        code = data.get("exit_code")
        sig = data.get("signal")
        return cls(
            exit_code=int(code) if code is not None else None,
            signal=int(sig) if sig is not None else None,
            timed_out=bool(data.get("timed_out", False)),
            stdout=decode_bytes(data.get("stdout", "")),
            stderr=decode_bytes(data.get("stderr", "")),
            stdout_truncated=bool(data.get("stdout_truncated", False)),
            stderr_truncated=bool(data.get("stderr_truncated", False)),
            files=tuple(FileChange.from_json(f) for f in data.get("files", [])),
            root=str(data.get("root", "")),
            escapes=tuple(str(e) for e in data.get("escapes", [])),
        )


@dataclass(frozen=True)
class RunConfig:
    """Limits and fixed environment applied to every run."""

    timeout: float = 5.0  # seconds of wall-clock time per run
    max_output: int = 1 << 20  # bytes kept per output stream; exceeding it stops the run
    max_file_bytes: int = 1 << 20  # bytes kept per file found in the scratch directory
    max_files: int = 256  # scratch directory entries recorded per run
    env: tuple[tuple[str, str], ...] = ()  # extra environment variables (after the fixed base)

    def to_json(self) -> dict[str, Any]:
        return {
            "timeout": self.timeout,
            "max_output": self.max_output,
            "max_file_bytes": self.max_file_bytes,
            "max_files": self.max_files,
            "env": dict(self.env),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RunConfig:
        env = data.get("env", {})
        return cls(
            timeout=float(data.get("timeout", 5.0)),
            max_output=int(data.get("max_output", 1 << 20)),
            max_file_bytes=int(data.get("max_file_bytes", 1 << 20)),
            max_files=int(data.get("max_files", 256)),
            env=tuple(sorted((str(k), str(v)) for k, v in env.items())),
        )
