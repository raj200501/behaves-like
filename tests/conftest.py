"""Shared fixtures: tiny text utilities written to a temporary directory."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from behaves_like.model import RunConfig

REFERENCE = """
import sys

USAGE = "usage: shout [-n] [-r] [--sep CHAR] [FILE]"


def main(argv):
    number = reverse = False
    sep = " "
    paths = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--help":
            print(USAGE)
            print()
            print("options:")
            print("  -n          number the output lines")
            print("  -r          reverse the line order")
            print("  --sep CHAR  separator between number and text")
            return 0
        if arg == "-n":
            number = True
        elif arg == "-r":
            reverse = True
        elif arg == "--sep":
            i += 1
            if i >= len(argv):
                print("shout: --sep needs a value", file=sys.stderr)
                return 2
            sep = argv[i]
        elif arg.startswith("-") and arg != "-":
            print(f"shout: unknown option {arg}", file=sys.stderr)
            return 2
        else:
            paths.append(arg)
        i += 1
    if paths:
        try:
            with open(paths[0], "rb") as handle:
                data = handle.read()
        except OSError:
            print(f"shout: cannot read {paths[0]}", file=sys.stderr)
            return 1
    else:
        data = sys.stdin.buffer.read()
    text = data.decode("utf-8", "surrogateescape")
    lines = text.split("\\n")
    final = lines and lines[-1] == ""
    if final:
        lines.pop()
    if reverse:
        lines.reverse()
    out = []
    for index, line in enumerate(lines, start=1):
        shown = index
        out.append((f"{shown}{sep}" if number else "") + line.upper())
    body = "\\n".join(out) + ("\\n" if final and out else "")
    sys.stdout.buffer.write(body.encode("utf-8", "surrogateescape"))
    return 0


sys.exit(main(sys.argv[1:]))
"""


def _write(path: Path, source: str) -> str:
    path.write_text(textwrap.dedent(source).lstrip())
    return f"{sys.executable} {path}"


@pytest.fixture
def reference_cmd(tmp_path: Path) -> str:
    """A line-shouting utility: uppercases lines, optional numbering and reversal."""
    return _write(tmp_path / "shout_ref.py", REFERENCE)


@pytest.fixture
def equivalent_cmd(tmp_path: Path) -> str:
    """Same program text under another name: behaves identically by construction."""
    return _write(tmp_path / "shout_same.py", REFERENCE)


@pytest.fixture
def divergent_cmd(tmp_path: Path) -> str:
    """Variant with one planted change: -r combined with -n numbers before reversing."""
    source = REFERENCE.replace(
        "shown = index", "shown = len(lines) - index + 1 if reverse else index"
    )
    assert source != REFERENCE
    return _write(tmp_path / "shout_bug.py", source)


@pytest.fixture
def seeds_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "seeds"
    directory.mkdir()
    (directory / "plain.txt").write_text("alpha\nbeta\ngamma\n")
    (directory / "numbered.case.json").write_text('{"args": ["-n"], "stdin": "one\\ntwo\\n"}')
    return directory


@pytest.fixture
def fast() -> RunConfig:
    return RunConfig(timeout=3.0, max_output=20_000)


def script(tmp_path: Path, name: str, source: str) -> str:
    """Write a throwaway Python program and return the command that runs it."""
    return _write(tmp_path / name, source)
