"""Properties that the documentation states in words, checked on generated data."""

from __future__ import annotations

import json
import random
import re

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from behaves_like.comparison import classify_text, compare_observations
from behaves_like.fingerprint import fingerprint, output_shape
from behaves_like.masking import learn_masks
from behaves_like.model import Case, FileChange, FileState, Observation, show
from behaves_like.score import score_outcomes


def test_a_plain_run_tests_the_same_examples_on_every_machine(
    request: pytest.FixtureRequest,
) -> None:
    """The profiles of ``conftest.py``: deterministic unless new examples are asked for."""
    randomized = request.config.getoption("hypothesis_profile", None) == "randomized"
    assert settings.default.derandomize is not randomized
    assert settings.default.deadline is None and settings.default.database is None
    if randomized:
        assert request.config.getoption("hypothesis_seed") is not None  # chosen and printed


LINE = st.text(alphabet=st.characters(blacklist_characters="\n", blacklist_categories=["Cs"]))
WORD = st.from_regex(r"[a-z]{2,8}", fullmatch=True)
NAME = st.from_regex(r"[a-z]{1,6}(\.[a-z]{1,3})?", fullmatch=True)
STATE = st.builds(
    FileState,
    kind=st.sampled_from(["file", "symlink"]),
    mode=st.integers(0, 0o777),
    content=st.binary(max_size=40),
    truncated=st.booleans(),
)
CHANGE = st.one_of(
    st.builds(FileChange, path=NAME, change=st.just("deleted")),
    st.builds(FileChange, path=NAME, change=st.sampled_from(["created", "modified"]), state=STATE),
)
OBSERVATION = st.builds(
    Observation,
    exit_code=st.one_of(st.none(), st.integers(0, 255)),
    signal=st.one_of(st.none(), st.integers(1, 31)),
    timed_out=st.booleans(),
    stdout=st.binary(max_size=80),
    stderr=st.binary(max_size=80),
    stdout_truncated=st.booleans(),
    stderr_truncated=st.booleans(),
    files=st.lists(CHANGE, max_size=3).map(tuple),
    root=st.just("<SCRATCH>"),
    escapes=st.lists(NAME, max_size=2).map(tuple),
)
CASE = st.builds(
    Case,
    args=st.lists(st.text(max_size=8), max_size=4).map(tuple),
    stdin=st.binary(max_size=60),
    files=st.dictionaries(NAME, st.binary(max_size=30), max_size=3).map(
        lambda files: tuple(sorted(files.items()))
    ),
)


def out(text: str, **fields: object) -> Observation:
    return Observation(stdout=text.encode("utf-8", "surrogateescape"), **fields)  # type: ignore[arg-type]


@given(OBSERVATION)
def test_observations_survive_the_json_round_trip(observation: Observation) -> None:
    stored = json.loads(json.dumps(observation.to_json()))
    assert Observation.from_json(stored) == observation


@given(CASE)
def test_inputs_survive_the_json_round_trip(case: Case) -> None:
    stored = json.loads(json.dumps(case.to_json()))
    assert Case.from_json(stored) == case
    assert Case.from_json(stored).key() == case.key()


@given(st.lists(LINE, min_size=1, max_size=12), st.randoms(use_true_random=False), st.booleans())
def test_the_stdout_shape_does_not_depend_on_line_order(
    lines: list[str], rng: random.Random, final_newline: bool
) -> None:
    shuffled = list(lines)
    rng.shuffle(shuffled)
    end = "\n" if final_newline else ""
    assume(final_newline or (lines[-1] != "" and shuffled[-1] != ""))
    one = "\n".join(lines) + end
    other = "\n".join(shuffled) + end
    case = Case(stdin=b"x\ny\n")
    assert output_shape(case, one.encode("utf-8")) == output_shape(case, other.encode("utf-8"))


@given(CASE, OBSERVATION)
def test_a_fingerprint_is_printable_and_stable(case: Case, observation: Observation) -> None:
    label = fingerprint(case, observation)
    assert label.isprintable() and label == fingerprint(case, observation)
    assert label.count(" | ") >= 3


@given(OBSERVATION, OBSERVATION)
def test_two_observations_differ_in_both_directions_or_in_none(
    one: Observation, other: Observation
) -> None:
    forward = compare_observations(one, other)
    backward = compare_observations(other, one)
    assert (forward is None) == (backward is None)
    if forward is not None and backward is not None:
        assert {d.aspect for d in forward.differences} == {d.aspect for d in backward.differences}
    assert compare_observations(one, one) is None


@given(st.lists(LINE, min_size=1, max_size=8), st.lists(LINE, min_size=1, max_size=8))
def test_text_differences_get_the_most_specific_name(want: list[str], got: list[str]) -> None:
    expected, actual = "\n".join(want), "\n".join(got)
    assume(expected != actual and expected and actual)
    kind = classify_text(expected, actual)
    assert kind in {"final-newline", "line-order", "whitespace", "case", "line-count", "content"}
    if expected.rstrip("\n") == actual.rstrip("\n"):
        assert kind == "final-newline"
    elif sorted(want) == sorted(got):
        assert kind == "line-order"
    if kind == "line-count":
        assert len(want) != len(got)
    if kind == "case":
        assert expected.lower() == actual.lower()
    assert classify_text(expected, "") == "missing" and classify_text("", actual) == "unexpected"


@settings(max_examples=60)
@given(
    st.lists(WORD, min_size=1, max_size=5),
    st.lists(WORD, min_size=1, max_size=5),
    st.lists(st.integers(0, 10**6), min_size=3, max_size=3, unique=True),
    WORD,
)
def test_a_number_mask_hides_that_number_and_nothing_else(
    before: list[str], after: list[str], values: list[int], other: str
) -> None:
    def line(value: int, words: list[str] = before) -> str:
        return " ".join([*words, str(value), *after]) + "\n"

    first, second, third = values
    masks, unexplained = learn_masks([out(line(first)), out(line(second))])
    assert unexplained == [] and [m.kind for m in masks] == ["number"]
    assert set(masks[0].evidence) == {str(first), str(second)}
    # a value that was never seen is covered: the reference was measured to vary here
    assert compare_observations(out(line(first)), out(line(third)), masks) is None
    # any change to the wording around it is still a difference
    assume(other != before[0])
    reworded = [other, *before[1:]]
    assert compare_observations(out(line(first)), out(line(first, reworded)), masks) is not None
    # and so is a missing line or another exit status
    assert compare_observations(out(line(first)), out(""), masks) is not None
    assert compare_observations(out(line(first)), out(line(third), exit_code=3), masks) is not None


@settings(max_examples=60)
@given(st.lists(WORD, min_size=2, max_size=8, unique=True), st.randoms(use_true_random=False), WORD)
def test_an_unordered_mask_accepts_permutations_and_nothing_else(
    lines: list[str], rng: random.Random, extra: str
) -> None:
    def text(items: list[str]) -> str:
        return "".join(item + "\n" for item in items)

    reordered = list(reversed(lines))
    masks, unexplained = learn_masks([out(text(lines)), out(text(reordered))])
    assert unexplained == [] and [m.kind for m in masks] == ["unordered"]
    again = list(lines)
    rng.shuffle(again)
    assert compare_observations(out(text(lines)), out(text(again)), masks) is None
    assert compare_observations(out(text(lines)), out(text(again[1:])), masks) is not None
    assume(extra not in lines)
    assert compare_observations(out(text(lines)), out(text([extra, *again[1:]])), masks) is not None
    assert compare_observations(out(text(lines)), out(text([*again, again[0]])), masks) is not None


@given(
    st.lists(st.tuples(st.sampled_from("abcdef"), st.booleans()), min_size=1, max_size=40),
    st.data(),
)
def test_fixing_an_input_never_lowers_a_score(
    outcomes: list[tuple[str, bool]], data: st.DataObject
) -> None:
    failing = [index for index, (_, agrees) in enumerate(outcomes) if not agrees]
    assume(failing)
    fixed = list(outcomes)
    index = data.draw(st.sampled_from(failing))
    fixed[index] = (fixed[index][0], True)
    before, after = score_outcomes(outcomes), score_outcomes(fixed)
    assert after.classes.value >= before.classes.value
    assert after.cases.value > before.cases.value
    assert after.classes.total == before.classes.total
    assert 0 <= before.classes.low <= before.classes.value <= before.classes.high <= 1


def unshow(text: str) -> bytes:
    """The bytes that :func:`show` rendered, read back from the rendering."""
    out = bytearray()
    index = 0
    while index < len(text):
        char = text[index]
        if char != "\\":
            out += char.encode("utf-8")
            index += 1
        elif text[index + 1] == "x":
            out.append(int(text[index + 2 : index + 4], 16))
            index += 4
        else:
            out += {"n": b"\n", "t": b"\t", "r": b"\r", "\\": b"\\", '"': b'"'}[text[index + 1]]
            index += 2
    return bytes(out)


@given(st.one_of(st.binary(max_size=60), st.text(max_size=40).map(lambda t: t.encode("utf-8"))))
def test_shown_bytes_can_be_read_back_and_are_printable(data: bytes) -> None:
    shown = show(data)
    assert unshow(shown) == data
    assert shown.isprintable()
    assert re.fullmatch(r'(?:[^"\\]|\\.)*', shown)  # no quote or backslash on its own


def test_a_reproducer_is_shown_without_ambiguity() -> None:
    assert show(b"a\\nb") == "a\\\\nb" and show(b"a\nb") == "a\\nb"
    assert show(b'say "hi"') == 'say \\"hi\\"'
    assert show(b"\x1b[31m\x00\x7f") == "\\x1b[31m\\x00\\x7f"
    assert show(b"\xff\xfe") == "\\xff\\xfe"
    # characters that a terminal or a reader cannot see are shown as their bytes
    assert (
        show("a\u00a0b\u200b\u2028\u009b".encode())
        == "a\\xc2\\xa0b\\xe2\\x80\\x8b\\xe2\\x80\\xa8\\xc2\\x9b"
    )
    assert show("café 日本".encode()) == "café 日本"
    assert show(b"x" * 300, 10) == "xxxxxxxxxx... (300 bytes)"
    case = Case(args=('a"b',), stdin=b'{"k": "v\\n"}\n')
    assert case.describe() == 'args=["a\\"b"] stdin="{\\"k\\": \\"v\\\\n\\"}\\n"'
