"""Shared fixtures: tiny text utilities written to a temporary directory."""

from __future__ import annotations

import random
import sys
import textwrap
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

from behaves_like.model import RunConfig

# Hypothesis draws new examples on every run and derandomizes itself only where it detects a
# CI system, so the same commit would be tested on other examples on a developer's machine
# than on CI.  The default profile is therefore deterministic everywhere, and new examples
# are drawn only on request: `pytest -m hypothesis --hypothesis-profile=randomized` prints
# the seed it used, and `--hypothesis-seed=N` repeats that run.
# Neither profile lets time decide a test: no deadline per example and no check of how long
# generation takes, since a loaded machine is slow without the property being wrong.  There
# is no example database either: a failure stored by an earlier run would be replayed on
# that machine only.
_UNTIMED = {"deadline": None, "database": None, "suppress_health_check": [HealthCheck.too_slow]}
settings.register_profile("deterministic", derandomize=True, **_UNTIMED)  # type: ignore[arg-type]
settings.register_profile("randomized", derandomize=False, print_blob=True, **_UNTIMED)  # type: ignore[arg-type]
settings.load_profile("deterministic")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Give a randomized run a seed of its own, so that the run can name it."""
    if (
        config.getoption("hypothesis_profile", None) == "randomized"
        and config.getoption("hypothesis_seed", None) is None
    ):
        config.option.hypothesis_seed = str(random.SystemRandom().randrange(2**32))


def _seed_line(config: pytest.Config) -> str | None:
    if config.getoption("hypothesis_profile", None) != "randomized":
        return None
    seed = config.getoption("hypothesis_seed", None)
    again = f"--hypothesis-profile=randomized --hypothesis-seed={seed}"
    return f"hypothesis seed: {seed} (repeat with {again})"


def pytest_report_header(config: pytest.Config) -> str | None:
    return _seed_line(config)


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    line = _seed_line(config)  # the header is not shown in quiet mode, the summary always is
    if line is not None:
        terminalreporter.write_line(line)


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


# The limit for programs that are meant to finish.  A run of these small programs takes a
# few hundredths of a second; the limit is hundreds of times that, so that only a program
# that hangs reaches it and a busy machine does not.  Tests of the limit itself set their
# own, short one.
GENEROUS = 30.0


@pytest.fixture
def fast() -> RunConfig:
    return RunConfig(timeout=GENEROUS, max_output=20_000)


def script(tmp_path: Path, name: str, source: str) -> str:
    """Write a throwaway Python program and return the command that runs it."""
    return _write(tmp_path / name, source)
