from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from behaves_like.comparison import classify_text, compare_observations
from behaves_like.model import FileChange, FileState, Observation


def obs(
    out: bytes = b"", err: bytes = b"", code: int = 0, files: tuple[FileChange, ...] = ()
) -> Observation:
    return Observation(exit_code=code, stdout=out, stderr=err, files=files)


@given(st.binary(max_size=200), st.binary(max_size=60), st.integers(0, 255))
def test_an_observation_agrees_with_itself(out: bytes, err: bytes, code: int) -> None:
    assert compare_observations(obs(out, err, code), obs(out, err, code)) is None


@pytest.mark.parametrize(
    ("expected", "actual", "kind"),
    [
        ("a\nb\n", "", "missing"),
        ("", "a\n", "unexpected"),
        ("a\nb\n", "a\nb", "final-newline"),
        ("a\nb\n", "b\na\n", "line-order"),
        ("a  b\n", "a b\n", "whitespace"),
        ("Total\n", "total\n", "case"),
        ("a\nb\n", "a\n", "line-count"),
        ("a\nb\n", "a\nc\n", "content"),
    ],
)
def test_text_differences_are_classified(expected: str, actual: str, kind: str) -> None:
    assert classify_text(expected, actual) == kind
    found = compare_observations(obs(expected.encode()), obs(actual.encode()))
    assert found is not None and found.signature == f"stdout:{kind}"


def test_status_and_stderr_modes() -> None:
    ref, cand = obs(err=b"tool: bad\n", code=1), obs(err=b"tool: wrong\n", code=2)
    found = compare_observations(ref, cand)
    assert found is not None
    assert found.signature == "status:exit:1->exit:2;stderr:content"
    assert compare_observations(ref, cand, stderr="presence").signature == "status:exit:1->exit:2"  # type: ignore[union-attr]
    quiet = obs(code=1)
    assert compare_observations(ref, quiet, stderr="presence").signature == "stderr:missing"  # type: ignore[union-attr]
    assert compare_observations(ref, quiet, stderr="ignore") is None
    with pytest.raises(ValueError):
        compare_observations(ref, cand, stderr="loose")


def test_timeouts_and_signals_are_statuses() -> None:
    hung = Observation(exit_code=None, timed_out=True)
    found = compare_observations(obs(), hung)
    assert found is not None and found.signature == "status:exit:0->timeout"
    killed = Observation(exit_code=None, signal=11)
    assert killed.status == "signal:SIGSEGV"


def test_file_differences() -> None:
    def created(content: bytes, mode: int = 0o644) -> FileChange:
        return FileChange("out.txt", "created", FileState("file", mode, content))

    ref = obs(files=(created(b"a\nb\n"),))
    assert compare_observations(ref, obs(files=(created(b"a\nb\n"),))) is None
    assert compare_observations(ref, obs()).signature == "files:not-created"  # type: ignore[union-attr]
    assert compare_observations(obs(), ref).signature == "files:unexpectedly-created"  # type: ignore[union-attr]
    assert (
        compare_observations(ref, obs(files=(created(b"a\nb"),))).signature
        == "files:content-final-newline"
    )  # type: ignore[union-attr]
    assert (
        compare_observations(ref, obs(files=(created(b"a\nb\n", 0o600),))).signature == "files:mode"
    )  # type: ignore[union-attr]
    deleted = obs(files=(FileChange("out.txt", "deleted"),))
    assert compare_observations(ref, deleted).signature == "files:change"  # type: ignore[union-attr]
