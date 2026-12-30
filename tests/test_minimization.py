from __future__ import annotations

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
