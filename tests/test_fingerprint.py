"""Behavior fingerprints: coarse, and independent of scratch paths and concrete values."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from behaves_like import api
from behaves_like.fingerprint import fingerprint, stderr_class
from behaves_like.model import Case, Observation, RunConfig
from behaves_like.runner import canonical_root, run_case
from conftest import script

PY = sys.executable

REPORTER = """
import os, sys
data = sys.stdin.read()
target = sys.argv[1] if len(sys.argv) > 1 else "out.txt"
staging = target + "." + str(os.getpid()) + ".tmp"
with open(staging, "w") as handle:
    handle.write(data.upper())
os.replace(staging, target)
sys.stderr.write("report: wrote %d lines via %s\\n" % (data.count("\\n"), os.path.abspath(staging)))
print(os.getcwd())
"""


def test_the_scratch_directory_name_does_not_reach_the_fingerprint(fast: RunConfig) -> None:
    case = Case(args=("-c", REPORTER), stdin=b"a\nb\n")
    first = run_case([PY], case, fast, label="a")
    second = run_case([PY], case, fast, label="bb")
    assert first.root != second.root and first.stderr != second.stderr
    assert fingerprint(case, first) == fingerprint(case, second)
    assert fingerprint(case, first) == fingerprint(case, canonical_root(first))
    assert "bl-" not in fingerprint(case, first)


def test_inputs_that_print_a_scratch_path_share_classes(tmp_path: Path, fast: RunConfig) -> None:
    command = script(tmp_path, "reporter.py", REPORTER)
    first, again = (
        api.explore(command, run=fast, budget=30, seed=5, clock_wait=0.0) for _ in range(2)
    )
    # the staging file name holds a process id and the scratch path: neither names a class
    assert [c.fingerprint for c in first.classes] == [c.fingerprint for c in again.classes]
    assert [c.class_id for c in first.cases] == [c.class_id for c in again.cases]
    assert len(first.classes) <= 12  # not one class per input
    assert not any(c.flaky for c in first.cases)
    assert {mask.kind for _, mask in first.all_masks()} == {"path"}


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("tool: started 2026-12-30T10:59:58Z", "tool: started 2027-01-02T11:00:01Z"),
        ("tool: object at 0x7f3a2c1d9e80 is busy", "tool: object at 0x55d0c8a1b2f0 is busy"),
        ("tool: staged in /var/tmp/job.4711.tmp", "tool: staged in /var/tmp/x/job.52.tmp"),
        ("tool: took 12.5 ms", "tool: took 7 ms"),
        ("tool: worker 4711 exited", "tool: worker 52 exited"),
        ("tool: session 3f9a0c1e7b2d ended", "tool: session a01b23c45d6e ended"),
    ],
)
def test_stderr_class_ignores_concrete_values(one: str, other: str) -> None:
    assert stderr_class(Case(), one.encode()) == stderr_class(Case(), other.encode())


def test_stderr_class_keeps_the_wording_and_the_kind_of_value() -> None:
    labels = {
        stderr_class(Case(), text.encode())
        for text in (
            "tool: cannot read x",
            "tool: cannot write x",
            "tool: took 7 ms",
            "tool: took /a/b ms",
            "tool: took 0x7f3a2c1d ms",
            "tool: took 10:59:58 ms",
        )
    }
    assert len(labels) == 6
    assert stderr_class(Case(), b"") == "-" and stderr_class(Case(), b" \n") == "-"


def test_stderr_class_replaces_words_taken_from_the_input() -> None:
    one = stderr_class(Case(args=("alpha.txt",)), b"tool: alpha.txt: cannot read\n")
    other = stderr_class(Case(args=("beta.txt",)), b"tool: beta.txt: cannot read\n")
    assert one == other and "alpha" not in one
    from_stdin = stderr_class(Case(stdin=b"id,lemon\n"), b"tool: unknown column lemon\n")
    from_file = stderr_class(
        Case(args=("t.csv",), files=(("t.csv", b"id,melon\n"),)), b"tool: unknown column melon\n"
    )
    assert from_stdin == from_file == "tool : unknown column @"


def test_digits_inside_a_word_do_not_split_it() -> None:
    assert stderr_class(Case(), b"csv2json: line 3: bad\n") == "# : line 0 : bad"
    assert stderr_class(Case(), b"job-k3x9q2 failed\n") == stderr_class(
        Case(), b"job-ab12cd failed\n"
    )


@given(
    st.binary(max_size=200),
    st.binary(max_size=200),
    st.integers(0, 3),
    st.sampled_from(["/tmp/bl-a-k3x9q2", "/var/tmp/claude/bl-bb-0_zz81"]),
)
def test_fingerprint_is_total_and_ignores_the_root(
    out: bytes, err: bytes, code: int, root: str
) -> None:
    tail = b" " + root.encode() + b"/work/f.txt\n"
    obs = Observation(exit_code=code, stdout=out + tail, stderr=err + tail, root=root)
    other_root = "/elsewhere/bl-cccc-7h2m1p"
    other_tail = b" " + other_root.encode() + b"/work/f.txt\n"
    other = Observation(
        exit_code=code, stdout=out + other_tail, stderr=err + other_tail, root=other_root
    )
    label = fingerprint(Case(), obs)
    assert label == fingerprint(Case(), other)
    assert label.startswith(f"exit:{code} | err: ") and len(label) < 200
