from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from behaves_like.minimization import ddmin, minimize_case
from behaves_like.model import Case


@given(st.lists(st.integers(0, 30), max_size=40), st.sets(st.integers(0, 30), max_size=4))
def test_ddmin_finds_exactly_the_needed_elements(items: list[int], needed: set[int]) -> None:
    needed &= set(items)

    def test(part: list[int]) -> bool:
        return needed <= set(part)

    result = ddmin(items, test)
    assert test(result) and len(result) == len(needed)


@given(st.lists(st.integers(0, 9), min_size=1, max_size=24), st.integers(1, 60))
def test_ddmin_result_is_one_minimal_for_any_predicate(items: list[int], threshold: int) -> None:
    total = sum(items)

    def test(part: list[int]) -> bool:  # not monotone in general: depends on sum and parity
        return sum(part) >= min(threshold, total) and (
            len(part) % 2 == len(items) % 2 or sum(part) == total
        )

    result = ddmin(items, test)
    assert test(result)
    for index in range(len(result)):
        assert not test(result[:index] + result[index + 1 :])


def test_minimize_case_shrinks_every_component() -> None:
    case = Case(
        args=("-v", "--mode=fast", "-n", "data.txt", "extra.txt"),
        stdin=b"one\ntwo\nthree needle four\nfive\n",
        files=(("data.txt", b"x\ny\nBAD\nz\n"), ("extra.txt", b"unused\n")),
    )

    def fails(c: Case) -> bool:
        return (
            "-n" in c.args and b"needle" in c.stdin and b"BAD" in dict(c.files).get("data.txt", b"")
        )

    result = minimize_case(case, fails)
    assert result.case == Case(args=("-n",), stdin=b"needle", files=(("data.txt", b"BAD"),))
    assert result.one_minimal and result.size < result.original_size
    assert result.size == result.case.size()


@settings(max_examples=40, deadline=None)
@given(st.binary(max_size=300), st.binary(min_size=1, max_size=3))
def test_minimized_stdin_is_one_minimal(noise: bytes, needle: bytes) -> None:
    case = Case(args=("-a", "-b"), stdin=noise + needle + noise)

    def fails(c: Case) -> bool:
        return needle in c.stdin

    result = minimize_case(case, fails, max_tests=5000)
    assert result.one_minimal and fails(result.case) and result.case.args == ()
    text = result.case.stdin.decode("utf-8", "surrogateescape")
    for index in range(len(text)):
        shorter = (text[:index] + text[index + 1 :]).encode("utf-8", "surrogateescape")
        assert not fails(Case(stdin=shorter))


def test_test_budget_is_respected_and_reported() -> None:
    calls = 0

    def fails(c: Case) -> bool:
        nonlocal calls
        calls += 1
        return b"k" in c.stdin

    result = minimize_case(Case(stdin=b"a\n" * 200 + b"k\n" + b"b\n" * 200), fails, max_tests=5)
    assert calls == 5 and result.tests == 5 and not result.one_minimal and fails(result.case)


def test_an_option_and_its_value_are_removed_together() -> None:
    # "--sep" and ":" straddle the chunk boundary of ddmin and neither can go alone: without
    # the value the option swallows "-n", without the option ":" is an operand
    def fails(case: Case) -> bool:
        args = list(case.args)
        if "--sep" in args:
            at = args.index("--sep")
            if at + 1 >= len(args):
                return False
            del args[at : at + 2]
        return sorted(args) == ["-n", "-r"]

    result = minimize_case(Case(("-r", "--sep", ":", "-n")), fails)
    assert result.case.args == ("-r", "-n") and result.one_minimal


def _unterminated_file(case: Case) -> bool:
    """Fails when a FILE argument names a non-empty file that does not end with a newline."""
    files = dict(case.files)
    return any(files.get(arg) and not files[arg].endswith(b"\n") for arg in case.args)


def test_equal_defects_shrink_to_the_same_reproducer() -> None:
    one = minimize_case(Case(("-l", "in2.txt"), files=(("in2.txt", b"x\n3"),)), _unterminated_file)
    other = minimize_case(
        Case(("in1.txt", "-w"), files=(("in1.txt", b"hello\nm"), ("in3.txt", b"q"))),
        _unterminated_file,
    )
    # names and characters the failure does not depend on are replaced by fixed ones
    assert one.case == other.case == Case(("a",), files=(("a", b"a"),))
    assert one.one_minimal and other.one_minimal and one.size == one.case.size() == 5


def test_normalization_keeps_what_the_failure_depends_on() -> None:
    def fails(case: Case) -> bool:
        named = [arg for arg in case.args if arg.endswith(".csv") and arg in dict(case.files)]
        return bool(named) and re.search(rb"[1-9][A-Z]", case.stdin) is not None

    case = Case(("x", "table.csv"), stdin=b"ab 5Q cd\n", files=(("table.csv", b"1,2\n"),))
    result = minimize_case(case, fails)
    # the extension is needed, so it stays; the digit must not be 0 and the letter not lower case
    assert result.case == Case(("a.csv",), stdin=b"5Q", files=(("a.csv", b""),))
    assert result.one_minimal


def test_a_digit_that_must_stay_a_digit_becomes_zero() -> None:
    result = minimize_case(Case(stdin=b"total 7 items\n"), lambda c: re.search(rb"\d", c.stdin))
    assert result.case == Case(stdin=b"0") and result.one_minimal


def test_normalization_that_runs_out_of_tests_keeps_the_one_minimal_result() -> None:
    calls = 0

    def fails(case: Case) -> bool:
        nonlocal calls
        calls += 1
        return case.stdin.count(b"x") >= 12 and case.stdin.isalpha() and b"a" not in case.stdin

    result = minimize_case(Case(stdin=b"x" * 12), fails, max_tests=14)
    # twelve removals were tried (one-minimal); the budget ended while characters were replaced
    assert result.case == Case(stdin=b"x" * 12) and result.one_minimal and calls == 14


@settings(max_examples=40, deadline=None)
@given(
    st.lists(st.sampled_from(["-a", "-b", "in1.txt", "in2.txt", "x9"]), max_size=4),
    st.binary(max_size=40),
    st.binary(min_size=1, max_size=3),
)
def test_normalized_reproducers_still_fail_and_are_one_minimal(
    args: list[str], noise: bytes, needle: bytes
) -> None:
    case = Case(
        tuple(args),
        stdin=noise + needle + noise,
        files=(("in1.txt", noise), ("in2.txt", needle + noise)),
    )

    def fails(c: Case) -> bool:
        return needle in c.stdin or any(needle in dict(c.files).get(arg, b"") for arg in c.args)

    result = minimize_case(case, fails, max_tests=5000)
    assert result.one_minimal and fails(result.case) and result.size <= case.size()
    assert minimize_case(result.case, fails, max_tests=5000).case == result.case  # a fixpoint
    shrunk = result.case
    for index in range(len(shrunk.args)):
        assert not fails(
            Case(shrunk.args[:index] + shrunk.args[index + 1 :], shrunk.stdin, shrunk.files)
        )
    text = shrunk.stdin.decode("utf-8", "surrogateescape")
    for index in range(len(text)):  # the units of content are characters, not bytes
        shorter = (text[:index] + text[index + 1 :]).encode("utf-8", "surrogateescape")
        assert not fails(Case(shrunk.args, shorter, shrunk.files))


def test_an_argument_shrinks_to_the_empty_string_when_its_content_does_not_matter() -> None:
    def fails(case: Case) -> bool:  # a second argument after a first one without "%"
        return len(case.args) >= 2 and "%" not in case.args[0]

    one = minimize_case(Case(("d", "0")), fails)
    other = minimize_case(Case(("xyz", "2", "7")), fails)
    assert one.case == other.case == Case(("", ""))
    assert one.one_minimal and one.size == 2


def test_operands_are_normalized_and_options_are_not() -> None:
    def fails(case: Case) -> bool:
        if len(case.args) != 2 or case.args[0] != "-D":
            return False
        name, equals, value = case.args[1].partition("=")
        return name.isalpha() and bool(equals) and bool(value)

    result = minimize_case(Case(("-D", "name=World", "x")), fails)
    assert result.case == Case(("-D", "a=a")) and result.one_minimal


def test_an_operand_keeps_the_characters_the_failure_needs() -> None:
    def fails(case: Case) -> bool:
        if len(case.args) != 3 or case.args[0] != "-k":
            return False
        return case.args[1].strip("0").isdigit() and case.args[2][:1].isupper()

    result = minimize_case(Case(("-k", "77", "Zed")), fails)
    assert result.case == Case(("-k", "7", "Z")) and result.one_minimal


def test_leftover_punctuation_is_normalized_too() -> None:
    def fails(case: Case) -> bool:  # any input that does not end in a newline
        return bool(case.stdin) and not case.stdin.endswith(b"\n")

    results = [minimize_case(Case(stdin=data), fails) for data in (b"x\n?", b"one\ntwo!", b"\x01")]
    assert [r.case for r in results] == [Case(stdin=b"a")] * 3
    assert all(r.one_minimal for r in results)


def test_punctuation_the_failure_needs_stays() -> None:
    def fails(case: Case) -> bool:
        return case.stdin.count(b",") >= 2 and b";" in case.stdin

    result = minimize_case(Case(stdin=b"x,y,z;w\n"), fails)
    assert result.case == Case(stdin=b",,;") and result.one_minimal
